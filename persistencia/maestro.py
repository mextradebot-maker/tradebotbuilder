"""Base de conocimiento, imagenes, dudas y uso diario del Mentor (agente capacitador de MexTradeBot).

Pruebas de la logica pura: `MTB_SIN_MIGRACIONES=1 python -m persistencia.maestro`. Las consultas SQL se verifican en el servidor
(endpoint /api/v1/maestro/probar): no hay Postgres local.

Capas (orden de prioridad): 1 MexTradeBot, 2 Joel Sigala, 3 Eladio Rocha, 4 Camilo Rodriguez, 5 Alex Ruiz, 6 HobbieCode.
Niveles: `publico` (lo ve cualquiera) y `privado` (solo alumno de paga). El nivel lo decide el SERVIDOR, nunca el modelo.
"""
import re

from .conexion import get_conn

CAPAS = (1, 2, 3, 4, 5, 6)
NIVELES = ("publico", "privado")
MAX_FRAGMENTO = 3000      # caracteres de texto que ve el modelo por fragmento
MAX_RESULTADOS = 4
_TSV = "to_tsvector('spanish', titulo || ' ' || tema || ' ' || texto)"
_PALABRA = re.compile(r"[a-z0-9áéíóúüñ]{3,}", re.IGNORECASE)
_VACIAS = {"que", "qué", "como", "cómo", "cual", "cuál", "cuales", "para", "por", "con", "los", "las", "una", "uno", "del", "este",
           "esta", "esto", "son", "hay", "puedo", "puede", "tiene", "tienen", "mas", "más", "muy", "pero", "sobre", "entre", "cuando",
           "cuándo", "donde", "dónde", "quiero", "saber", "dime", "explica", "explicame", "explícame", "me", "mi", "tu", "sus"}


# ---- logica pura ----

def palabras(consulta: str) -> list[str]:
    """Palabras utiles de la consulta (sin vacias ni repetidas, max 12), en minusculas y solo letras/numeros."""
    vistas: list[str] = []
    for w in _PALABRA.findall((consulta or "")[:500].lower()):
        if w not in _VACIAS and w not in vistas:
            vistas.append(w)
    return vistas[:12]


def consulta_or(consulta: str) -> str:
    """Cadena para to_tsquery: las palabras utiles unidas con ' | ' (cualquiera sirve). Vacia si no hay ninguna."""
    return " | ".join(palabras(consulta))


def recortar(texto: str, n: int = MAX_FRAGMENTO) -> str:
    return texto if len(texto) <= n else texto[:n].rsplit(" ", 1)[0] + " [...]"


def fila_valida(f: dict) -> str | None:
    """Motivo por el que una fila de conocimiento no se acepta, o None si esta bien."""
    if not isinstance(f, dict):
        return "no_es_objeto"
    if f.get("capa") not in CAPAS:
        return "capa_invalida"
    if f.get("nivel") not in NIVELES:
        return "nivel_invalido"
    for k in ("fuente", "titulo", "texto"):
        if not isinstance(f.get(k), str) or not f[k].strip():
            return f"{k}_vacio"
    if len(f["texto"]) > 60000 or len(f["titulo"]) > 300 or len(f["fuente"]) > 200:
        return "demasiado_largo"
    return None


# ---- conocimiento ----

def upsert_conocimiento(filas: list[dict]) -> int:
    n = 0
    with get_conn() as conn:
        for f in filas:
            conn.execute(
                """INSERT INTO maestro_conocimiento (capa, nivel, fuente, tema, titulo, texto, url_origen, etiquetas)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (fuente, titulo) DO UPDATE SET capa = EXCLUDED.capa, nivel = EXCLUDED.nivel, tema = EXCLUDED.tema,
                       texto = EXCLUDED.texto, url_origen = EXCLUDED.url_origen, etiquetas = EXCLUDED.etiquetas, actualizado_en = now()""",
                (f["capa"], f["nivel"], f["fuente"].strip(), (f.get("tema") or "").strip(), f["titulo"].strip(), f["texto"],
                 (f.get("url_origen") or "").strip(), (f.get("etiquetas") or "").strip()))
            n += 1
    return n


def _consultar(conn, tsquery_sql: str, arg: str, capa: int, solo_publico: bool, limite: int) -> list[dict]:
    filas = conn.execute(
        f"""SELECT capa, nivel, fuente, tema, titulo, texto, ts_rank({_TSV}, q) AS r
            FROM maestro_conocimiento, {tsquery_sql} q
            WHERE capa = %s AND {_TSV} @@ q {"AND nivel = 'publico'" if solo_publico else ""}
            ORDER BY r DESC, id LIMIT %s""", (arg, capa, limite)).fetchall()
    return [{"capa": c, "nivel": n, "fuente": fu, "tema": t, "titulo": ti, "texto": recortar(tx), "relevancia": round(float(r), 3)}
            for c, n, fu, t, ti, tx, r in filas]


def buscar(consulta: str, nivel: str, capa: int | None = None, limite: int = MAX_RESULTADOS) -> dict:
    """Busca por capas en orden y se detiene en la primera que responde. `nivel` publico = solo contenido publico.

    Devuelve {"resultados": [...], "capa": n|None, "hay_mas_privado": bool}. `hay_mas_privado` solo es True para un visitante cuando
    existe contenido privado que coincide (el modelo no recibe su texto: solo sabe que el curso tiene mas).
    """
    solo_publico = nivel != "privado"
    capas = (capa,) if capa in CAPAS else CAPAS
    limite = max(1, min(int(limite), MAX_RESULTADOS))
    or_q = consulta_or(consulta)
    with get_conn() as conn:
        for modo, sql, arg in (("and", "websearch_to_tsquery('spanish', %s)", (consulta or "")[:300]),
                               ("or", "to_tsquery('spanish', %s)", or_q)):
            if not arg:
                continue
            for c in capas:
                res = _consultar(conn, sql, arg, c, solo_publico, limite)
                if modo == "or":
                    res = [x for x in res if x["relevancia"] >= 0.05]
                if res:
                    mas = False
                    if solo_publico:
                        mas = bool(conn.execute(
                            f"""SELECT 1 FROM maestro_conocimiento, {sql} q WHERE nivel = 'privado' AND {_TSV} @@ q LIMIT 1""",
                            (arg,)).fetchone())
                    return {"resultados": res, "capa": c, "hay_mas_privado": mas}
        mas = False
        if solo_publico and (consulta_or(consulta)):
            mas = bool(conn.execute(
                f"""SELECT 1 FROM maestro_conocimiento, to_tsquery('spanish', %s) q WHERE nivel = 'privado' AND {_TSV} @@ q LIMIT 1""",
                (or_q,)).fetchone())
    return {"resultados": [], "capa": None, "hay_mas_privado": mas}


def contar_conocimiento() -> dict:
    with get_conn() as conn:
        filas = conn.execute("SELECT capa, nivel, count(*) FROM maestro_conocimiento GROUP BY capa, nivel ORDER BY capa, nivel").fetchall()
    return {f"capa{c}_{n}": int(k) for c, n, k in filas}


# ---- imagenes (lista blanca) ----

def upsert_imagen(clave: str, nivel: str, descripcion: str, mime: str, datos: bytes) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO maestro_imagenes (clave, nivel, descripcion, mime, datos) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (clave) DO UPDATE SET nivel = EXCLUDED.nivel, descripcion = EXCLUDED.descripcion, mime = EXCLUDED.mime,
                   datos = EXCLUDED.datos, actualizado_en = now()""", (clave, nivel, descripcion, mime, datos))


def listar_imagenes(nivel: str) -> list[dict]:
    with get_conn() as conn:
        filas = conn.execute("SELECT clave, nivel, descripcion FROM maestro_imagenes " + ("WHERE nivel = 'publico' " if nivel != "privado" else "")
                             + "ORDER BY clave").fetchall()
    return [{"clave": c, "nivel": n, "descripcion": d} for c, n, d in filas]


def obtener_imagen(clave: str, nivel: str) -> dict | None:
    with get_conn() as conn:
        f = conn.execute("SELECT clave, nivel, mime, datos FROM maestro_imagenes WHERE clave = %s", (clave,)).fetchone()
    if f is None or (f[1] == "privado" and nivel != "privado"):
        return None
    return {"clave": f[0], "nivel": f[1], "mime": f[2], "datos": bytes(f[3])}


# ---- dudas sin respuesta y uso diario ----

def registrar_duda(nivel: str, consulta: str) -> None:
    """Pregunta sin respuesta en el conocimiento: se guarda sin datos personales para decidir que contenido grabar."""
    with get_conn() as conn:
        conn.execute("INSERT INTO maestro_dudas (nivel, consulta) VALUES (%s, %s)", (nivel, (consulta or "")[:300]))


def reservar_uso(chat_id: int, tope: int) -> bool:
    """Cuenta un mensaje del dia UTC para ese chat; False (sin contar) si ya llego al tope. Atomico."""
    with get_conn() as conn:
        r = conn.execute(
            """INSERT INTO maestro_uso (chat_id, dia, n) VALUES (%s, (now() AT TIME ZONE 'utc')::date, 1)
               ON CONFLICT (chat_id, dia) DO UPDATE SET n = maestro_uso.n + 1 WHERE maestro_uso.n < %s
               RETURNING n""", (chat_id, tope)).fetchone()
    return r is not None


def devolver_uso(chat_id: int) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE maestro_uso SET n = GREATEST(n - 1, 0) WHERE chat_id = %s AND dia = (now() AT TIME ZONE 'utc')::date", (chat_id,))


def alumno_por_chat(chat_id: int) -> dict | None:
    """Alumno del panel que vinculo ese chat de Telegram (alumnos.telegram_chat_id), o None si es un visitante."""
    with get_conn() as conn:
        f = conn.execute("SELECT id, correo, nombre_completo FROM alumnos WHERE telegram_chat_id = %s ORDER BY id LIMIT 1", (chat_id,)).fetchone()
    return None if f is None else {"id": f[0], "correo": f[1], "nombre": f[2]}


def demo() -> None:
    assert palabras("¿Qué es la liquidez y cómo se busca la liquidez?") == ["liquidez", "busca"], palabras("¿Qué es la liquidez y cómo se busca la liquidez?")
    assert palabras("") == [] and palabras(None) == []
    assert consulta_or("riesgo por operación en XM") == "riesgo | operación | xm" or consulta_or("riesgo por operación en XM") == "riesgo | operación"
    assert consulta_or("de la y") == ""
    assert "'" not in consulta_or("x'; drop table y; --") and ";" not in consulta_or("x'; drop table y; --")
    assert recortar("a b c", 10) == "a b c" and recortar("aaa bbb ccc ddd", 8).endswith("[...]")
    ok = {"capa": 1, "nivel": "publico", "fuente": "f", "titulo": "t", "texto": "x"}
    assert fila_valida(ok) is None
    assert fila_valida({**ok, "capa": 9}) == "capa_invalida" and fila_valida({**ok, "nivel": "x"}) == "nivel_invalido"
    assert fila_valida({**ok, "texto": " "}) == "texto_vacio" and fila_valida("x") == "no_es_objeto"
    print("persistencia.maestro.demo() OK")


if __name__ == "__main__":
    demo()
