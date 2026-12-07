"""Libro de créditos y perfil del Mayordomo MTB (asistente de chat del panel).

Pruebas: `MTB_SIN_MIGRACIONES=1 uv run python -m persistencia.mayordomo` (importar `persistencia` migra
DATABASE_URL si no se pone esa variable). Las pruebas con BD solo corren con MTB_SIN_MIGRACIONES=1 y
MTB_TEST_DATABASE_URL (base desechable; nunca la de produccion).

Reglas: 30 mensajes gratis (una sola vez, no se renuevan) SOLO para quien compro el programa: el llamador (api.mayordomo /
api.mayordomo_cuenta) llama a `activar_bienvenida` unicamente con membresia Hotmart validada; aqui no se consulta. Bolsas compradas que no vencen.
Reembolsos y contracargos no se procesan solos: el dueno ajusta el saldo a mano con `ajuste`.
Se gasta primero `gratis`, luego `comprado`; con saldo total <= 0 no se gasta nada. Se debita ANTES de responder; si la respuesta falla, el
llamador usa `devolver_uso`. El saldo es la suma del libro (`mayordomo_creditos`), nunca un contador.
"""

import json
import re
import uuid

from .conexion import get_conn

BIENVENIDA = 30
_LOCK = 1_204_042_902  # pg_advisory_xact_lock(int4, int4): _LOCK debe caber en int4 (< 2**31); serializa los movimientos de un alumno
BOLSAS = ("gratis", "comprado")

_OPCIONES = {
    "tono": ("formal", "cercano", "directo"),
    "nivel": ("principiante", "intermedio", "avanzado"),
    "reportes": ("ninguno", "diario", "semanal"),
    "canal": ("web", "telegram"),
    "idioma": ("es", "en"),
}
_MAX_ACTIVOS = 10
_ACTIVO = re.compile(r"^[A-Za-z0-9._]{1,20}$")


# ---- lógica pura ----

def saldos(movs: list[tuple[str, int]]) -> dict:
    s = {"gratis": 0, "comprado": 0}
    for bolsa, delta in movs:
        s[bolsa] += delta
    return {**s, "total": s["gratis"] + s["comprado"]}


def bolsa_a_gastar(s: dict) -> str | None:
    if s["total"] <= 0:  # saldo total <= 0 (p. ej. gratis 5 y comprado -10 tras un ajuste del dueno): no se gasta de ninguna bolsa (spec 5.4.6)
        return None
    if s["gratis"] > 0:
        return "gratis"
    if s["comprado"] > 0:
        return "comprado"
    return None


def _sanear(preferencias: dict) -> dict:
    """Deja solo claves y valores permitidos; lo demás se descarta en silencio."""
    out: dict = {}
    for clave, valores in _OPCIONES.items():
        if preferencias.get(clave) in valores:
            out[clave] = preferencias[clave]
    activos = preferencias.get("activos")
    if isinstance(activos, list):
        vistos = []
        for a in activos:
            if isinstance(a, str) and _ACTIVO.match(a) and a not in vistos:
                vistos.append(a)
        out["activos"] = vistos[:_MAX_ACTIVOS]
    return out


# ---- libro de créditos ----

def _movs(conn, alumno_id: int) -> list[tuple[str, int]]:
    return conn.execute("SELECT bolsa, delta FROM mayordomo_creditos WHERE alumno_id = %s", (alumno_id,)).fetchall()


def _insertar(conn, alumno_id: int, bolsa: str, delta: int, motivo: str, ref: str) -> bool:
    return bool(conn.execute(
        """INSERT INTO mayordomo_creditos (alumno_id, bolsa, delta, motivo, ref) VALUES (%s, %s, %s, %s, %s)
           ON CONFLICT (alumno_id, motivo, ref) DO NOTHING""",
        (alumno_id, bolsa, delta, motivo, ref),
    ).rowcount)


def alumno_id_por_correo(correo: str) -> int | None:
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM alumnos WHERE lower(correo) = lower(%s)", (correo,)).fetchone()
    return row[0] if row else None


def activar_bienvenida(alumno_id: int) -> bool:
    """Da los 30 gratis una sola vez; False si ya se dieron. El llamador debe haber validado que compro el programa."""
    with get_conn() as conn:
        return _insertar(conn, alumno_id, "gratis", BIENVENIDA, "bienvenida", str(alumno_id))


def debitar(alumno_id: int) -> str | None:
    """Gasta 1 mensaje (gratis primero). Devuelve el ref del uso, o None si no hay saldo."""
    with get_conn() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s::int, %s::int)", (_LOCK, alumno_id))
        bolsa = bolsa_a_gastar(saldos(_movs(conn, alumno_id)))
        if bolsa is None:
            return None
        ref = str(uuid.uuid4())
        _insertar(conn, alumno_id, bolsa, -1, "uso", ref)
        return ref


def devolver_uso(alumno_id: int, ref: str) -> None:
    """Reintegra el mensaje a la misma bolsa de la que salió (idempotente por ref)."""
    with get_conn() as conn:
        row = conn.execute("SELECT bolsa FROM mayordomo_creditos WHERE alumno_id = %s AND motivo = 'uso' AND ref = %s",
                           (alumno_id, ref)).fetchone()
        if row:
            _insertar(conn, alumno_id, row[0], 1, "devolucion", ref)


def _positivo(mensajes) -> None:
    if not isinstance(mensajes, int) or isinstance(mensajes, bool) or mensajes <= 0:
        raise ValueError("mensajes debe ser un entero mayor que 0")


def acreditar(alumno_id: int, mensajes: int, ref: str) -> bool:
    """Compra aprobada. False si ese ref ya se acreditó (Mercado Pago reintenta)."""
    _positivo(mensajes)
    with get_conn() as conn:
        return _insertar(conn, alumno_id, "comprado", mensajes, "compra", ref)


def ajuste(alumno_id: int, delta: int, motivo: str) -> None:
    """Ajuste manual del dueno (tambien para reembolsos/contracargos): puede dejar el saldo negativo."""
    with get_conn() as conn:
        conn.execute("INSERT INTO mayordomo_creditos (alumno_id, bolsa, delta, motivo, ref) VALUES (%s, 'comprado', %s, %s, %s)",
                     (alumno_id, delta, f"ajuste: {motivo}", str(uuid.uuid4())))


def estado(alumno_id: int, limite: int = 20) -> dict:
    with get_conn() as conn:
        s = saldos(_movs(conn, alumno_id))
        rows = conn.execute(
            """SELECT creado_en, motivo, delta, bolsa, ref FROM mayordomo_creditos
               WHERE alumno_id = %s ORDER BY id DESC LIMIT %s""", (alumno_id, limite)).fetchall()
    return {**s, "movimientos": [{"fecha": r[0].isoformat(), "motivo": r[1], "delta": r[2], "bolsa": r[3], "ref": r[4]} for r in rows]}


# ---- perfil ----

def perfil(alumno_id: int) -> dict:
    with get_conn() as conn:
        row = conn.execute("SELECT preferencias FROM mayordomo_perfiles WHERE alumno_id = %s", (alumno_id,)).fetchone()
    return row[0] if row else {}


def guardar_perfil(alumno_id: int, preferencias: dict) -> dict:
    """Mezcla las preferencias saneadas con las que ya había y devuelve el perfil completo."""
    nuevas = _sanear(preferencias)
    with get_conn() as conn:
        row = conn.execute(
            """INSERT INTO mayordomo_perfiles (alumno_id, preferencias) VALUES (%s, %s::jsonb)
               ON CONFLICT (alumno_id) DO UPDATE SET preferencias = mayordomo_perfiles.preferencias || EXCLUDED.preferencias,
                   actualizado_en = now()
               RETURNING preferencias""", (alumno_id, json.dumps(nuevas))).fetchone()
    return row[0]


# ---- autoprueba ----

def demo() -> None:
    import os
    import sys
    import threading

    assert saldos([("gratis", 30), ("gratis", -1), ("comprado", 100)]) == {"gratis": 29, "comprado": 100, "total": 129}
    assert bolsa_a_gastar({"gratis": 1, "comprado": 9, "total": 10}) == "gratis"
    assert bolsa_a_gastar({"gratis": 0, "comprado": 5, "total": 5}) == "comprado"
    assert bolsa_a_gastar({"gratis": 0, "comprado": 0, "total": 0}) is None
    assert bolsa_a_gastar({"gratis": 5, "comprado": -10, "total": -5}) is None  # un ajuste dejo el total negativo: sin chat
    assert bolsa_a_gastar({"gratis": 5, "comprado": -5, "total": 0}) is None
    assert bolsa_a_gastar({"gratis": 5, "comprado": -4, "total": 1}) == "gratis"
    assert bolsa_a_gastar(saldos([("gratis", 5), ("comprado", 100), ("comprado", -105)])) is None  # via saldos(), como lo usa debitar()
    assert _sanear({"rol": "admin", "tono": "grosero", "nivel": "avanzado"}) == {"nivel": "avanzado"}
    assert _sanear({"activos": [f"S{i}" for i in range(15)] + ["EURUSD", "EURUSD"]})["activos"] == [f"S{i}" for i in range(10)]
    assert _sanear({"activos": ["DROP TABLE;", 5, "GOLD", "GOLD"]}) == {"activos": ["GOLD"]}

    for malo in (0, -5, 2.5, True, "3"):
        try:
            acreditar(1, malo, "x")
        except ValueError:
            continue
        raise AssertionError(("acreditar", malo))

    url = os.environ.get("MTB_TEST_DATABASE_URL")
    previa = os.environ.get("DATABASE_URL")
    if not url:
        print("pruebas de BD omitidas (falta MTB_TEST_DATABASE_URL)", file=sys.stdout)
    elif os.environ.get("MTB_SIN_MIGRACIONES") != "1":
        print("pruebas de BD omitidas (poner MTB_SIN_MIGRACIONES=1)", file=sys.stdout)
    elif previa and previa != url:
        print("pruebas de BD omitidas (DATABASE_URL distinta de MTB_TEST_DATABASE_URL)", file=sys.stdout)
    else:
        os.environ["DATABASE_URL"] = url  # get_conn() solo lee DATABASE_URL: aqui apunta a la base de pruebas
        from .migraciones import _SQL_MAYORDOMO

        with get_conn() as conn:
            for sql in _SQL_MAYORDOMO:
                conn.execute(sql)
        ids = [2_000_000_001, 2_000_000_002, 2_000_000_003, 2_000_000_004]
        a, b, c, d = ids
        try:
            with get_conn() as conn:
                conn.execute("DELETE FROM mayordomo_creditos WHERE alumno_id = ANY(%s)", (ids,))
                conn.execute("DELETE FROM mayordomo_perfiles WHERE alumno_id = ANY(%s)", (ids,))
            # (a) bienvenida una sola vez
            assert activar_bienvenida(a) is True and activar_bienvenida(a) is False
            assert estado(a)["gratis"] == 30
            # (b) con 1 credito, dos hilos a la vez: solo uno gasta
            ajuste(b, 1, "prueba")
            res = []
            barrera = threading.Barrier(2)

            def _gastar():
                barrera.wait()
                res.append(debitar(b))
            hilos = [threading.Thread(target=_gastar) for _ in range(2)]
            [h.start() for h in hilos]
            [h.join() for h in hilos]
            assert sorted(r is None for r in res) == [False, True], res
            assert estado(b)["total"] == 0
            # (c) acreditar idempotente por ref; el ajuste manual del dueno resta (reembolsos a mano)
            assert acreditar(b, 100, "hotmart-1") is True and acreditar(b, 100, "hotmart-1") is False
            assert estado(b)["comprado"] == 100
            ajuste(b, -100, "reembolso manual")
            assert estado(b)["comprado"] == 0
            # (d) devolver_uso restaura el saldo (y solo una vez)
            ref = debitar(a)
            assert estado(a)["gratis"] == 29
            devolver_uso(a, ref)
            devolver_uso(a, ref)
            assert estado(a)["gratis"] == 30
            # (e) sin gratis, toma de comprado
            ajuste(c, 5, "prueba")
            r2 = debitar(c)
            e = estado(c)
            assert r2 and e["gratis"] == 0 and e["comprado"] == 4 and e["movimientos"][0]["motivo"] == "uso"
            # (f) total negativo (ajuste del dueno tras gastar): no se debita aunque queden gratis
            activar_bienvenida(d)
            ajuste(d, -40, "prueba")
            assert estado(d)["total"] == -10 and debitar(d) is None and estado(d)["gratis"] == 30
            # perfil: guarda saneado y mezcla
            assert guardar_perfil(a, {"tono": "formal", "rol": "admin"}) == {"tono": "formal"}
            assert guardar_perfil(a, {"nivel": "avanzado"}) == {"tono": "formal", "nivel": "avanzado"}
            assert perfil(a) == {"tono": "formal", "nivel": "avanzado"} and perfil(b) == {}
            with get_conn() as conn:
                hay_alumnos = conn.execute("SELECT to_regclass('alumnos')").fetchone()[0]
            if hay_alumnos:
                assert alumno_id_por_correo("no-existe-mayordomo@example.invalid") is None
            assert isinstance(estado(a)["movimientos"][0]["fecha"], str)
        finally:
            try:
                with get_conn() as conn:
                    conn.execute("DELETE FROM mayordomo_creditos WHERE alumno_id = ANY(%s)", (ids,))
                    conn.execute("DELETE FROM mayordomo_perfiles WHERE alumno_id = ANY(%s)", (ids,))
            finally:
                if previa is None:
                    os.environ.pop("DATABASE_URL", None)
                else:
                    os.environ["DATABASE_URL"] = previa
    print("persistencia.mayordomo.demo() OK", file=sys.stdout)


if __name__ == "__main__":
    demo()
