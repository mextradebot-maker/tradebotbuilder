"""Mayordomo MTB: estado de cuenta, perfil, ajustes de administracion y avisos al alumno.

`alumno` sale siempre de la sesion. Los reembolsos y contracargos de Mercado Pago no se procesan solos: el dueno ajusta el saldo
a mano con procesar_admin (ajuste). Los avisos son texto fijo (nunca texto del modelo ni datos del alumno
mas alla de su correo/chat) y de mejor esfuerzo: `avisar` nunca lanza y no registra direcciones ni tokens.
"""
import logging
import os

_log = logging.getLogger("mtb.mayordomo")

MAX_DELTA = 10_000
MAX_MOTIVO = 80

AVISOS = {
    "poco_gratis": "Te quedan pocos mensajes gratis con tu Mayordomo.",
    "uso_comprados": "Ya terminaste tus mensajes gratis y empezaste a usar los que compraste.",
    "saldo_bajo": "Tu saldo de mensajes con el Mayordomo es bajo.",
    "sin_saldo": "Te quedaste sin mensajes con el Mayordomo; puedes comprar mas desde tu panel.",
    "creditos_acreditados": "Tus mensajes con el Mayordomo ya fueron acreditados.",
}


AVISO_PROGRAMA = ("Los 30 mensajes gratis son para quienes compran el programa de MexTradeBot. "
                  "Compra el programa para activarlos.")  # sin enlace: el repo no tiene la URL de compra del programa


def _paquetes() -> list:
    try:
        from api import mayordomo_pagos  # import perezoso: evita el ciclo

        return [{"id": k, "mensajes": v["mensajes"], "mxn": v["mxn"]} for k, v in mayordomo_pagos.paquetes().items()]
    except Exception:
        return []


def procesar_estado(headers: dict, sesion=None, libro=None, paquetes=None, es_comprador=None) -> tuple[int, dict]:
    """`es_alumno` = comprador del programa (membresia Hotmart, correo admin del dueño o licencia real/vip manual activa): solo a ellos se les dan los 30 gratis."""
    if sesion is None:
        from api.alumnos import _alumno as sesion
    if libro is None:
        from persistencia import mayordomo as libro
    if es_comprador is None:
        from api import mayordomo  # perezoso: evita el ciclo; es el mismo consultor que usa el chat

        es_comprador = mayordomo.es_comprador
    alumno = sesion(headers)
    if not alumno:
        return 401, {"error": "sin_sesion"}
    aid = alumno["id"]
    try:
        comprador = bool(es_comprador(alumno.get("correo") or ""))  # si la consulta falla: 502 y no se da nada
        if comprador:
            libro.activar_bienvenida(aid)  # idempotente: se dan una sola vez, la primera vez que ya es comprador
        e = libro.estado(aid)
        p = libro.perfil(aid)
    except Exception as ex:
        _log.error("mayordomo: estado fallo alumno=%s tipo=%s", aid, type(ex).__name__)
        return 502, {"error": "no_disponible"}
    cuerpo = {"alumno": {"id": aid, "nombre": alumno.get("nombre")}, "es_alumno": comprador,
                 "gratis": e["gratis"], "comprado": e["comprado"], "total": e["total"],
                 "movimientos": e["movimientos"],  # fechas ya son str ISO
                 "perfil": p, "paquetes": (paquetes or _paquetes)()}
    if not comprador:
        cuerpo["aviso"] = AVISO_PROGRAMA
    return 200, cuerpo


def procesar_guardar_perfil(datos: dict, headers: dict, sesion=None, libro=None) -> tuple[int, dict]:
    if sesion is None:
        from api.alumnos import _alumno as sesion
    if libro is None:
        from persistencia import mayordomo as libro
    alumno = sesion(headers)
    if not alumno:
        return 401, {"error": "sin_sesion"}
    prefs = datos.get("perfil", datos) if isinstance(datos, dict) else {}
    try:
        return 200, {"perfil": libro.guardar_perfil(alumno["id"], prefs if isinstance(prefs, dict) else {})}
    except Exception as ex:
        _log.error("mayordomo: guardar perfil fallo alumno=%s tipo=%s", alumno["id"], type(ex).__name__)
        return 502, {"error": "no_disponible"}


def procesar_admin(datos: dict, headers: dict, libro=None) -> tuple[int, dict]:
    from api.licencias import _clave_ok, _h

    if not _clave_ok(_h(headers, "X-Admin-Key"), "MTB_ADMIN_KEY"):
        return 401, {"error": "se requiere X-Admin-Key"}
    if libro is None:
        from persistencia import mayordomo as libro
    datos = datos if isinstance(datos, dict) else {}
    delta, motivo, correo = datos.get("delta"), datos.get("motivo"), datos.get("correo")
    if not isinstance(delta, int) or isinstance(delta, bool) or delta == 0 or abs(delta) > MAX_DELTA:
        return 400, {"error": "delta_invalido"}
    if not isinstance(motivo, str) or not motivo.strip() or len(motivo.strip()) > MAX_MOTIVO:
        return 400, {"error": "motivo_invalido"}
    if not isinstance(correo, str) or not correo.strip():
        return 400, {"error": "correo_invalido"}
    try:
        aid = libro.alumno_id_por_correo(correo.strip())
        if aid is None:
            return 404, {"error": "alumno_no_encontrado"}
        libro.ajuste(aid, delta, motivo.strip())
        return 200, {"movimiento": libro.estado(aid, 1)["movimientos"][0]}
    except Exception as ex:
        _log.error("mayordomo: ajuste admin fallo tipo=%s", type(ex).__name__)
        return 502, {"error": "no_disponible"}


def _chat_telegram(alumno_id: int):
    from persistencia.conexion import get_conn

    with get_conn() as conn:
        row = conn.execute("SELECT telegram_chat_id FROM alumnos WHERE id = %s", (alumno_id,)).fetchone()
    return int(row[0]) if row and row[0] else None


def avisar(alumno: dict, evento: str, correo=None, telegram=None, chat=None) -> None:
    """Correo y Telegram, mejor esfuerzo. Nunca lanza; no registra direcciones, tokens ni claves."""
    aid = alumno.get("id") if isinstance(alumno, dict) else None
    texto = AVISOS.get(evento)
    if texto is None:
        return
    try:
        if correo is None:
            from api.auth_alumnos import enviar_correo as correo
        if alumno.get("correo"):
            correo(alumno["correo"], "Tu Mayordomo MTB", f"<p>{texto}</p>")
    except Exception as e:
        _log.warning("mayordomo: aviso por correo fallo alumno=%s tipo=%s", aid, type(e).__name__)
    try:
        token = os.environ.get("MTB_TELEGRAM_BOT_TOKEN", "")
        chat_id = (chat or _chat_telegram)(aid) if token or chat else None
        if chat_id:
            if telegram is None:
                from api.alumnos import _enviar_tg as telegram
            telegram(token, {"chat_id": chat_id, "text": texto})
    except Exception as e:
        _log.warning("mayordomo: aviso por telegram fallo alumno=%s tipo=%s", aid, type(e).__name__)


def avisar_eventos(alumno: dict, eventos: list) -> None:
    """Adaptador para `responder(avisador=...)`: una llamada a `avisar` por evento."""
    for ev in eventos:
        avisar(alumno, ev)


# ---- autoprueba ----

class _Libro:
    def __init__(self):
        self.ajustes, self.perfiles, self.ids, self.activaciones = [], {}, {"ana@x.com": 7}, []

    def activar_bienvenida(self, aid):
        self.activaciones.append(aid)
        return True
    def estado(self, aid, limite=20):
        return {"gratis": 30, "comprado": 0, "total": 30,
                "movimientos": ([{"fecha": "2026-12-05T00:00:00", "motivo": f"ajuste: {self.ajustes[-1][1]}", "delta": self.ajustes[-1][0],
                                  "bolsa": "comprado", "ref": "r"}] if self.ajustes else [])}
    def perfil(self, aid): return self.perfiles.get(aid, {})
    def guardar_perfil(self, aid, p):
        from persistencia.mayordomo import _sanear
        self.perfiles.setdefault(aid, {}).update(_sanear(p))
        return self.perfiles[aid]
    def alumno_id_por_correo(self, c): return self.ids.get(c)
    def ajuste(self, aid, delta, motivo): self.ajustes.append((delta, motivo))


def demo() -> None:
    A = {"id": 7, "correo": "ana@x.com", "nombre": "Ana"}
    ses = lambda h: A if h.get("Cookie") else None  # noqa: E731
    paq = lambda: [{"id": "p100", "mensajes": 100, "mxn": 99}]  # noqa: E731
    l = _Libro()
    SI = lambda correo: True  # noqa: E731  (comprador del programa; nunca la BD real)

    assert procesar_estado({}, sesion=ses, libro=l, es_comprador=SI)[0] == 401
    st, c = procesar_estado({"Cookie": "x"}, sesion=ses, libro=l, paquetes=paq, es_comprador=SI)
    assert st == 200 and c["gratis"] == 30 and c["paquetes"] == paq() and c["perfil"] == {} and c["alumno"]["id"] == 7
    assert c["es_alumno"] is True and "aviso" not in c and l.activaciones == [7]
    assert procesar_estado({"Cookie": "x"}, sesion=ses, libro=l, es_comprador=SI)[1]["paquetes"] == []  # sin paquetes configurados -> []

    # no comprador (cuenta gratis): sin bienvenida, es_alumno False y el aviso del programa; la consulta recibe el correo de la sesion
    class _LibroVacio(_Libro):
        def estado(self, aid, limite=20): return {"gratis": 0, "comprado": 0, "total": 0, "movimientos": []}
    lv, visto = _LibroVacio(), []
    st, c = procesar_estado({"Cookie": "x"}, sesion=ses, libro=lv, paquetes=paq, es_comprador=lambda correo: visto.append(correo) or False)
    assert st == 200 and c["es_alumno"] is False and c["gratis"] == 0 and c["total"] == 0 and c["aviso"] == AVISO_PROGRAMA
    assert c["aviso"] == "Los 30 mensajes gratis son para quienes compran el programa de MexTradeBot. Compra el programa para activarlos."
    assert lv.activaciones == [] and visto == ["ana@x.com"]
    # si la consulta de membresia falla: 502, sin bienvenida (no se asume que no compro ni que si)
    def cae(correo): raise RuntimeError("bd caida")
    lv = _LibroVacio()
    assert procesar_estado({"Cookie": "x"}, sesion=ses, libro=lv, es_comprador=cae) == (502, {"error": "no_disponible"}) and lv.activaciones == []
    previo_activo = os.environ.get("MAYORDOMO_ACTIVO")
    os.environ["MAYORDOMO_ACTIVO"] = "0"  # interruptor del chat apagado: el estado de cuenta (saldo, compras) sigue funcionando
    try:
        assert procesar_estado({"Cookie": "x"}, sesion=ses, libro=l, paquetes=paq, es_comprador=SI)[0] == 200
    finally:
        if previo_activo is None:
            os.environ.pop("MAYORDOMO_ACTIVO", None)
        else:
            os.environ["MAYORDOMO_ACTIVO"] = previo_activo
    previo = os.environ.get("MTB_MAYORDOMO_PAQUETES")
    os.environ["MTB_MAYORDOMO_PAQUETES"] = '{"p100": {"mensajes": 100, "mxn": 99}, "malo": {"mensajes": 0, "mxn": 1}}'
    try:  # forma que pinta el panel: [{id, mensajes, mxn}], desde api.mayordomo_pagos.paquetes()
        assert procesar_estado({"Cookie": "x"}, sesion=ses, libro=l, es_comprador=SI)[1]["paquetes"] == [{"id": "p100", "mensajes": 100, "mxn": 99}]
    finally:
        os.environ.pop("MTB_MAYORDOMO_PAQUETES") if previo is None else os.environ.__setitem__("MTB_MAYORDOMO_PAQUETES", previo)

    assert procesar_guardar_perfil({"tono": "formal"}, {}, sesion=ses, libro=l)[0] == 401
    assert procesar_guardar_perfil({"tono": "formal", "rol": "admin"}, {"Cookie": "x"}, sesion=ses, libro=l) == (200, {"perfil": {"tono": "formal"}})

    os.environ["MTB_ADMIN_KEY"] = "clave-de-prueba"
    ok = {"X-Admin-Key": "clave-de-prueba"}
    d = {"correo": "ana@x.com", "delta": 5, "motivo": "cortesia"}
    assert procesar_admin(d, {}, libro=l)[0] == 401 and procesar_admin(d, {"X-Admin-Key": "mala"}, libro=l)[0] == 401
    assert procesar_admin({**d, "correo": "no@x.com"}, ok, libro=l)[0] == 404
    for malo in ("5", 2.5, True, 0, 10_001, None):
        assert procesar_admin({**d, "delta": malo}, ok, libro=l)[0] == 400, malo
    for malo in ("", "  ", "x" * 81, None, 5):
        assert procesar_admin({**d, "motivo": malo}, ok, libro=l)[0] == 400, malo
    assert l.ajustes == []
    st, c = procesar_admin(d, ok, libro=l)
    assert st == 200 and l.ajustes == [(5, "cortesia")] and c["movimiento"]["motivo"] == "ajuste: cortesia"

    # avisar: una frase por evento, nunca lanza aunque los servicios fallen
    def roto(*a, **k): raise RuntimeError("caido")
    previo = os.environ.get("MTB_TELEGRAM_BOT_TOKEN")
    os.environ["MTB_TELEGRAM_BOT_TOKEN"] = "token-de-prueba"
    try:
        for ev in AVISOS:
            avisar(A, ev, correo=roto, telegram=roto, chat=lambda aid: 99)
        avisar(A, "evento_raro", correo=roto)
        enviados = []
        avisar(A, "sin_saldo", correo=lambda p, a, h: enviados.append(("c", p)) or True,
               telegram=lambda t, b: enviados.append(("t", b["chat_id"])) or (200, {}), chat=lambda aid: 99)
        assert enviados == [("c", "ana@x.com"), ("t", 99)]
        enviados.clear()
        avisar(A, "sin_saldo", correo=lambda p, a, h: True, telegram=lambda t, b: enviados.append(1), chat=lambda aid: None)
        assert enviados == []  # sin chat de Telegram no se manda
    finally:
        if previo is None:
            os.environ.pop("MTB_TELEGRAM_BOT_TOKEN", None)
        else:
            os.environ["MTB_TELEGRAM_BOT_TOKEN"] = previo
    print("api.mayordomo_cuenta.demo() OK")


if __name__ == "__main__":
    demo()
