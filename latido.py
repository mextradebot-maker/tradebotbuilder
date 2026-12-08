"""Latidos de las piezas del VPS + vigilante que avisa a Slack cuando una calla.

Cada pieza llama `marcar("<pieza>")` cuando completa su ciclo (tabla `latidos`). El vigilante de mtb-api revisa cada
5 minutos y, si una pieza lleva mas del umbral sin latir (o nunca ha latido), avisa a Slack y repite cada hora hasta que
vuelva; al volver avisa una vez. Un ciclo que falla NO marca: "viva pero rota" tambien dispara el aviso.

ponytail: un umbral fijo por pieza; si algun dia hay falsos avisos por mercado cerrado, que dependa del calendario.
"""
import logging
import os
import threading
import time
from datetime import datetime, timezone

# pieza -> segundos maximos sin latir. Colector: velas de BTCUSD (24/7) llegan cada 15 min; el resto corre cada 5.
UMBRAL_S = {"colector": 2700, "coordinador": 900, "motor": 900, "servidor_local": 900}
REVISION_S = 300
REPETIR_S = 3600
CANAL_ALERTAS = "C0CATH8BGH4"  # #alertas-sistema
CHAT_TELEGRAM = "943121056"  # chat de Ricardo; el bot es OTRO (LATIDOS_TELEGRAM_TOKEN), solo tecnico; LATIDOS_TELEGRAM_CHAT lo cambia
_caidas: set[str] = set()


def marcar(pieza: str) -> None:
    """Registra que la pieza esta viva ahora. Nunca tumba a quien la llama."""
    try:
        from persistencia.conexion import get_conn
        with get_conn() as conn:
            conn.execute("INSERT INTO latidos (pieza, visto_en) VALUES (%s, now()) "
                         "ON CONFLICT (pieza) DO UPDATE SET visto_en = now()", (pieza,))
    except Exception as e:
        logging.warning("latido %s no se pudo registrar: %s", pieza, e)


def vencidas(vistos: dict, ahora: datetime, umbrales: dict | None = None) -> list[tuple[str, float | None]]:
    """[(pieza, segundos sin latir | None si nunca ha latido)] de las que pasaron su umbral."""
    fuera = []
    for pieza, limite in (umbrales or UMBRAL_S).items():
        visto = vistos.get(pieza)
        edad = None if visto is None else (ahora - visto).total_seconds()
        if edad is None or edad > limite:
            fuera.append((pieza, edad))
    return fuera


def _texto(pieza: str, edad: float | None) -> str:
    if edad is None:
        return f"🔴 {pieza}: NUNCA ha reportado latido. Revisar la tarea en el VPS."
    horas, mins = divmod(int(edad // 60), 60)
    lapso = f"{horas} h {mins} min" if horas else f"{mins} min"
    return f"🔴 {pieza}: sin latido hace {lapso} (limite {UMBRAL_S[pieza] // 60} min). Revisar la tarea en el VPS."


def _telegram(texto: str) -> None:
    """Copia del aviso a Telegram. Nunca tumba al vigilante; sin token no hace nada."""
    token = os.environ.get("LATIDOS_TELEGRAM_TOKEN", "").strip()
    if not token:
        return
    try:
        import json
        import urllib.request
        chat = os.environ.get("LATIDOS_TELEGRAM_CHAT", "").strip() or CHAT_TELEGRAM
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", method="POST",
                                     data=json.dumps({"chat_id": chat, "text": texto}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            if not json.loads(r.read()).get("ok"):
                logging.warning("latido: Telegram rechazo el aviso")
    except Exception as e:
        logging.warning("latido: no se pudo avisar a Telegram (%s)", type(e).__name__)


def revisar(leer=None, avisar=None, ahora=None) -> list[str]:
    """Una vuelta del vigilante. Devuelve las piezas caidas."""
    if avisar is None:
        import slack_avisos

        def avisar(texto, clave=None, cada_s=0, canal=None):
            slack_avisos.avisar(texto, clave=clave, cada_s=cada_s, canal=canal)
            # mismo throttle que Slack: una copia por pieza y hora (ponytail: _toca es privado, mismo repo)
            if slack_avisos._toca(clave and clave + "-tg", cada_s, time.monotonic()):
                _telegram(texto)
    if leer is None:
        def leer():
            from persistencia.conexion import get_conn
            with get_conn() as conn:
                return dict(conn.execute("SELECT pieza, visto_en FROM latidos").fetchall())
    ahora = ahora or datetime.now(timezone.utc)
    fuera = vencidas(leer(), ahora)
    nombres = {p for p, _ in fuera}
    for pieza, edad in fuera:
        avisar(_texto(pieza, edad), clave=f"latido-{pieza}", cada_s=REPETIR_S, canal=CANAL_ALERTAS)
    for pieza in sorted(_caidas - nombres):
        avisar(f"🟢 {pieza}: volvio a latir.", canal=CANAL_ALERTAS)
    _caidas.clear()
    _caidas.update(nombres)
    return sorted(nombres)


def bucle(pausa=time.sleep, vueltas: int | None = None) -> None:
    n = 0
    while vueltas is None or n < vueltas:
        pausa(REVISION_S)
        n += 1
        try:
            revisar()
        except Exception:
            logging.exception("vigilante de latidos fallo")


def iniciar() -> threading.Thread | None:
    """Arranca el vigilante en mtb-api (LATIDOS_ACTIVO=0 lo apaga)."""
    if os.environ.get("LATIDOS_ACTIVO", "1") == "0":
        return None
    hilo = threading.Thread(target=bucle, name="vigilante-latidos", daemon=True)
    hilo.start()
    logging.info("vigilante de latidos activo (cada %d s)", REVISION_S)
    return hilo


def demo() -> None:
    t0 = datetime(2026, 12, 7, 23, 40, tzinfo=timezone.utc)
    vivo = lambda s: datetime.fromtimestamp(t0.timestamp() - s, timezone.utc)
    # todo al dia: nada vencido
    assert vencidas({p: vivo(60) for p in UMBRAL_S}, t0) == []
    # el coordinador lleva 6 h callado, el motor nunca latio
    v = {"colector": vivo(60), "coordinador": vivo(6 * 3600), "servidor_local": vivo(60)}
    assert vencidas(v, t0) == [("coordinador", 6 * 3600), ("motor", None)]
    # colector: 40 min aun es normal (umbral 45), 50 min no
    assert vencidas({**{p: vivo(1) for p in UMBRAL_S}, "colector": vivo(2400)}, t0) == []
    assert [p for p, _ in vencidas({**{p: vivo(1) for p in UMBRAL_S}, "colector": vivo(3000)}, t0)] == ["colector"]
    # revisar: avisa a la que cayo, repite con throttle por clave y avisa cuando vuelve
    _caidas.clear()
    envios = []
    av = lambda texto, clave=None, cada_s=0, canal=None: envios.append((texto, clave, canal))
    leer = lambda: v
    assert revisar(leer, av, t0) == ["coordinador", "motor"]
    assert [c for _, c, _ in envios] == ["latido-coordinador", "latido-motor"] and "6 h 0 min" in envios[0][0]
    assert "NUNCA" in envios[1][0]
    envios.clear()
    todo_ok = lambda: {p: vivo(10) for p in UMBRAL_S}
    assert revisar(todo_ok, av, t0) == [] and [t for t, _, _ in envios] == ["🟢 coordinador: volvio a latir.", "🟢 motor: volvio a latir."]
    _caidas.clear()
    print("latido.demo() OK — umbrales, nunca-latio, repeticion y recuperacion funcionan")


if __name__ == "__main__":
    demo()
