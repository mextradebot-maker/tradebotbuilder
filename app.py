"""Servidor único de MexTradeBot en el VPS (EasyPanel).

  /api/*                 → router de siempre (api/analizar.py), sin cambios de lógica
  GET /alumnos, GET /webhook/panel-alumnos → Panel de Alumnos (plantillas/panel-alumnos.html, api/alumnos.py)
  /webhook/*             → n8n: registro, login, logout y demás webhooks
  /salud                 → healthcheck para EasyPanel
  todo lo demás          → archivos estáticos de public/ (panel, master.html, manuales)

Además arranca el refresco de snapshots SMC en segundo plano (refresco.py).
Variables: PORT (8000), N8N_URL, REFRESCO_ACTIVO=0 para apagarlo, REFRESCO_PROCESOS=N (por defecto 1) reparte el refresco entre N procesos en paralelo (pide CPU >= N),
BACKTEST_LARGO_ACTIVO=0 apaga el backtest largo incremental (backtest_largo.py), REFRESCO_HILOS (hilos del
refresco, I/O-bound; por defecto 6, 1 = en serie; REFRESCO_WORKERS es alias obsoleto), más las de la API
(DATABASE_URL, MTB_ADMIN_KEY, MTB_SERVICE_KEY).
"""

import http.client
import json
import logging
import multiprocessing
import os
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from api.analizar import handler as ApiHandler

PUBLICO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "public")
N8N = urlsplit(os.environ.get("N8N_URL", "https://chatbotventas-n8n.h0w0dc.easypanel.host"))
RUTAS_N8N = {"/alumnos": "/webhook/panel-alumnos"}
RUTAS_PANEL = {"/alumnos", "/webhook/panel-alumnos"}  # GET: la página la arma mtb-api; POST (registro) sigue a n8n
_SIN_REENVIO = {"host", "connection", "keep-alive", "transfer-encoding", "content-length", "accept-encoding"}

# Limite por IP para /api/* sin autenticar (analizar, tendencia, backtest, setups, catalogo...): sin esto
# cualquiera podia automatizar llamadas sin freno (hallazgo de la auditoria de seguridad, 6 nov 2026).
# Una peticion ya autenticada (cookie de alumno, Authorization del robot, o las X-* de servicio/admin/Hotmart)
# no cuenta — ese llamador ya esta identificado y su propio endpoint decide si lo deja pasar.
_RATE_LIMITE = int(os.environ.get("MTB_API_RATE_LIMIT", "30"))  # peticiones
_RATE_VENTANA = int(os.environ.get("MTB_API_RATE_WINDOW", "10"))  # segundos
_rate_lock = threading.Lock()
_rate_marcas: dict[str, list[float]] = {}
_CABECERAS_AUTH = ("authorization", "x-mtb-service-key", "x-admin-key", "x-hotmart-hottok", "x-signature", "cookie", "x-telegram-bot-api-secret-token")  # x-signature: webhook de Mercado Pago; el secreto del Mentor lo valida api/maestro.py


def _excedido(ip: str, ahora: float, limite: int = _RATE_LIMITE, ventana: int = _RATE_VENTANA) -> bool:
    """Ventana deslizante por IP, en memoria. Logica pura (sin tocar la peticion HTTP) para poder
    probarla sin levantar un servidor; _limite_api la envuelve con la IP y el reloj reales."""
    with _rate_lock:
        marcas = [t for t in _rate_marcas.get(ip, ()) if ahora - t < ventana]
        excedido = len(marcas) >= limite
        if not excedido:
            marcas.append(ahora)
        _rate_marcas[ip] = marcas
    return excedido


class Handler(SimpleHTTPRequestHandler):
    _responder = ApiHandler._responder
    _responder_archivo = ApiHandler._responder_archivo  # descargas (.ex5) del router de la API
    _responder_html = ApiHandler._responder_html        # paginas HTML del router (aceptacion del Master)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=PUBLICO, **kwargs)

    def end_headers(self) -> None:
        # Un solo punto para TODA respuesta (estaticos, API, descargas, HTML): send_response/send_header/
        # end_headers es el flujo que usan por igual SimpleHTTPRequestHandler y los _responder* de arriba.
        # Cabeceras que faltaban (auditoria de seguridad, 6 nov 2026). Sin CSP: el sitio usa scripts inline
        # y CDNs (Tailwind, Google Fonts) y retocar eso a ciegas puede romper paginas; no se pidio en la auditoria.
        self.send_header("Strict-Transport-Security", "max-age=63072000; includeSubDomains; preload")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        # Sin esto el navegador cachea por heuristica (Last-Modified) y puede seguir mostrando el sitio viejo tras un despliegue:
        # "no-cache" = revalidar siempre (304 si no cambio). Solo si la respuesta no fijo ya su propio Cache-Control (no-store).
        if not any(h.lower().startswith(b"cache-control") for h in getattr(self, "_headers_buffer", [])):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _ruta(self) -> str:
        return urlsplit(self.path).path

    def _es_n8n(self) -> bool:
        r = self._ruta().rstrip("/")
        return r in RUTAS_N8N or r.startswith("/webhook/")

    def _ip(self) -> str:
        return (self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
                or self.client_address[0])

    def _limite_api(self) -> bool:
        """True si hay que frenar esta peticion a /api/* (429). Deja pasar sin contar a quien ya trae
        una cabecera de autenticacion; cada endpoint protegido sigue validandola por su cuenta."""
        if any(self.headers.get(h) for h in _CABECERAS_AUTH):
            return False
        return _excedido(self._ip(), time.monotonic())

    def _responder_limite(self) -> None:
        cuerpo = json.dumps({"error": "demasiadas peticiones, intenta de nuevo en unos segundos"}).encode()
        self.send_response(429)
        self.send_header("Content-Type", "application/json")
        self.send_header("Retry-After", str(_RATE_VENTANA))
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        ruta = self._ruta()
        if ruta.startswith("/api/"):
            if self._limite_api():
                return self._responder_limite()
            return ApiHandler.do_GET(self)
        if ruta.rstrip("/") == "/restablecer":  # enlace del correo de recuperacion de contrasena
            self.path = "/restablecer.html" + (f"?{urlsplit(self.path).query}" if urlsplit(self.path).query else "")
            return super().do_GET()
        from api import auth_alumnos

        if auth_alumnos.maneja(ruta, "GET"):  # logout
            return self._auth({})
        if ruta.rstrip("/") in RUTAS_PANEL:
            return self._panel()
        if self._es_n8n():
            return self._a_n8n("GET")
        if ruta == "/salud":
            return self._responder(200, {"ok": True})
        return super().do_GET()

    def do_HEAD(self):
        if self._es_n8n():
            return self._a_n8n("HEAD")
        return super().do_HEAD()

    def do_POST(self):
        from api import auth_alumnos

        if auth_alumnos.maneja(self._ruta(), "POST"):  # registro, login, recuperacion de contrasena
            largo = int(self.headers.get("Content-Length", 0) or 0)
            crudo = self.rfile.read(min(largo, 20000)).decode("utf-8", "replace")
            if "json" in (self.headers.get("Content-Type") or "").lower():
                try:
                    datos = json.loads(crudo or "{}")
                except ValueError:
                    datos = {}
            else:
                datos = {k: v[0] for k, v in parse_qs(crudo, keep_blank_values=True).items()}
            return self._auth(datos if isinstance(datos, dict) else {})
        if self._es_n8n():
            return self._a_n8n("POST")
        if self._ruta().startswith("/api/") and self._limite_api():
            return self._responder_limite()
        return ApiHandler.do_POST(self)

    def _auth(self, datos: dict) -> None:
        from api import auth_alumnos

        status, destino, cookie = auth_alumnos.procesar(self._ruta(), datos, self._ip())
        self.send_response(status)
        self.send_header("Location", destino)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _panel(self) -> None:
        from api.alumnos import pagina_panel

        datos = pagina_panel(dict(self.headers), urlsplit(self.path).query).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def _a_n8n(self, metodo: str) -> None:
        partes = urlsplit(self.path)
        destino = RUTAS_N8N.get(partes.path.rstrip("/"), partes.path) + (f"?{partes.query}" if partes.query else "")
        cuerpo = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) if metodo == "POST" else None
        cabeceras = {k: v for k, v in self.headers.items() if k.lower() not in _SIN_REENVIO}
        cabeceras["X-Forwarded-For"] = self.client_address[0]
        Conexion = http.client.HTTPSConnection if N8N.scheme == "https" else http.client.HTTPConnection
        conn = Conexion(N8N.netloc, timeout=60)
        try:
            conn.request(metodo, destino, body=cuerpo, headers=cabeceras)
            r = conn.getresponse()
            datos = r.read()
        except OSError as e:
            return self._responder(502, {"error": f"n8n no disponible: {e}"})
        finally:
            conn.close()
        self.send_response(r.status)
        for k, v in r.getheaders():  # getheaders conserva cada Set-Cookie por separado
            if k.lower() not in _SIN_REENVIO:
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        if metodo != "HEAD":
            self.wfile.write(datos)


CONCILIACION_S = 3600  # Mercado Pago: pagos aprobados cuyo webhook no llego (cada hora, ventana de 48 h)


def _bucle_conciliacion(conciliar=None, pausa=time.sleep, intervalo: int = CONCILIACION_S, vueltas: int | None = None) -> None:
    """Hilo daemon: acredita los pagos aprobados que el webhook no entrego. Nunca tumba el proceso; el log lleva solo la clase del error
    (sin cuerpos, cabeceras ni referencias)."""
    if conciliar is None:
        from api.mayordomo_pagos import conciliar
    while vueltas is None or vueltas > 0:
        try:
            n = conciliar()
            if n:
                logging.info("conciliacion mayordomo: %d pagos acreditados", n)
        except Exception as e:
            logging.warning("conciliacion mayordomo fallo tipo=%s", type(e).__name__)
        pausa(intervalo)
        vueltas = None if vueltas is None else vueltas - 1


def _iniciar_conciliacion() -> threading.Thread | None:
    if os.environ.get("MAYORDOMO_CONCILIACION", "1") == "0":
        return None
    if not os.environ.get("MTB_MP_ACCESS_TOKEN"):
        logging.info("conciliacion mayordomo omitida: falta MTB_MP_ACCESS_TOKEN")
        return None
    hilo = threading.Thread(target=_bucle_conciliacion, name="conciliacion-mayordomo", daemon=True)
    hilo.start()
    logging.info("conciliacion de pagos del Mayordomo activa (cada %d s)", CONCILIACION_S)
    return hilo


def _segundo_plano(grupo: tuple[int, int] | None = None, solo_refresco: bool = False, sin_refresco: bool = False) -> None:
    """Proceso hijo: refresco y backtest largo (o solo el refresco de un grupo de activos). Fuera del proceso HTTP para que su CPU no le quite el
    GIL a /salud (healthcheck de 4 s → Swarm reinicia el contenedor → 502 de Cloudflare). nice 10: el kernel prefiere
    al servidor web cuando compiten por el CPU del contenedor."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    if hasattr(os, "nice"):  # Linux (contenedor); no existe en Windows
        os.nice(10)
    sys.setswitchinterval(0.001)  # entre los hilos del hijo (el refresco cede al backtest largo)
    if os.environ.get("REFRESCO_ACTIVO", "1") != "0" and not sin_refresco:
        import refresco

        refresco.iniciar_en_segundo_plano(grupo) if grupo else refresco.iniciar_en_segundo_plano()
        logging.info("refresco de snapshots SMC activo%s", f" (grupo {grupo[0] + 1}/{grupo[1]})" if grupo else "")
    if solo_refresco:
        threading.Event().wait()
    if os.environ.get("BACKTEST_LARGO_ACTIVO", "1") != "0" and os.environ.get("DATABASE_URL"):
        import backtest_largo

        backtest_largo.iniciar_en_segundo_plano()
        logging.info("backtest largo incremental activo")
    if os.environ.get("DATABASE_URL"):
        _iniciar_conciliacion()
        import latido
        latido.iniciar()
    threading.Event().wait()  # los hilos son daemon: el hijo vive mientras ellos trabajan


VIGILANCIA_HIJOS_S = 30  # cada cuanto revisa el vigilante si los procesos de fondo siguen vivos


def _arrancar(ctx, target, args=(), kwargs=None, name=None) -> dict:
    kwargs = kwargs or {}
    proc = ctx.Process(target=target, args=args, kwargs=kwargs, name=name, daemon=True)
    proc.start()
    return {"target": target, "args": args, "kwargs": kwargs, "name": name, "proc": proc}


def _revisar_hijos(ctx, specs: list[dict]) -> None:
    """Una pasada: relanza con la misma receta cualquier hijo que ya no este vivo.
    Antes nadie lo hacia (hallazgo 6 nov 2026: el refresco quedo caido en silencio varios dias
    tras un solo fallo de conexion a Postgres) — el servidor web seguia respondiendo normal,
    asi que nada lo delataba salvo revisar los logs a mano."""
    for spec in specs:
        if not spec["proc"].is_alive():
            logging.warning("proceso de fondo '%s' murio (exitcode=%s); relanzando",
                            spec["name"], spec["proc"].exitcode)
            spec["proc"] = _arrancar(ctx, spec["target"], spec["args"], spec["kwargs"], spec["name"])["proc"]


def _vigilar_hijos(ctx, specs: list[dict]) -> None:
    while True:
        time.sleep(VIGILANCIA_HIJOS_S)
        _revisar_hijos(ctx, specs)


def _errores_a_archivo(carpeta: str | None = None) -> str | None:
    """Copia WARNING+ (con traza) del proceso web a <MTB_LOG_DIR|logs>/errores.log, rotado (1 MB x 5).
    Motivo: el visor de EasyPanel solo muestra la cola reciente; un 503 de las 3 a.m. se perdia antes de revisarlo.
    ponytail: solo el proceso web (donde ocurre el 503); los hijos de fondo siguen solo a stdout."""
    from logging.handlers import RotatingFileHandler

    ruta = os.path.join(carpeta or os.environ.get("MTB_LOG_DIR", "logs"), "errores.log")
    try:
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        h = RotatingFileHandler(ruta, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    except OSError as e:  # sin permisos / disco: el servidor arranca igual, solo sin archivo
        logging.warning("no se pudo abrir %s: %s", ruta, e)
        return None
    h.setLevel(logging.WARNING)
    h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logging.getLogger().addHandler(h)
    return ruta


def _migrar_en_padre(importar=lambda: __import__("persistencia")) -> bool:
    """El proceso padre migra el esquema UNA vez y los hijos lo omiten (MTB_SIN_MIGRACIONES=1, ver persistencia/__init__.py).
    Antes el padre importaba persistencia de forma perezosa (primera peticion) y cada hijo spawn (refresco-0, refresco-1,
    segundo-plano) la importaba al arrancar: 4 procesos con ALTER TABLE (bloqueo exclusivo) a la vez, en paralelo con los
    UPDATE licencias de los pulsos -> DeadlockDetected y 503 al robot (traza del 2 dic 2026). Si migrar falla (BD caida) NO
    se pone la variable: los hijos lo reintentan como antes. Devuelve True si migro."""
    try:
        importar()
    except Exception:
        logging.exception("migraciones del arranque fallaron; los hijos las reintentaran")
        return False
    os.environ["MTB_SIN_MIGRACIONES"] = "1"  # spawn copia el entorno al crear cada hijo
    return True


def _migrar_y_lanzar(ctx, specs: list) -> None:
    """En un hilo: el servidor HTTP no espera a las migraciones (el healthcheck de /salud es de 4 s)."""
    _migrar_en_padre()
    _lanzar_hijos(ctx, specs)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    _errores_a_archivo()
    ctx = multiprocessing.get_context("spawn")
    specs: list = []  # lo llena _migrar_y_lanzar; el vigilante lo recorre cada VIGILANCIA_HIJOS_S
    threading.Thread(target=_migrar_y_lanzar, args=(ctx, specs), name="migrar-y-lanzar", daemon=True).start()
    threading.Thread(target=_vigilar_hijos, args=(ctx, specs), name="vigilante-hijos", daemon=True).start()
    puerto = int(os.environ.get("PORT", 8000))
    logging.info("MexTradeBot escuchando en :%d", puerto)
    ThreadingHTTPServer(("0.0.0.0", puerto), Handler).serve_forever()


def _lanzar_hijos(ctx, specs: list) -> None:
    try:
        n = max(1, int(os.environ.get("REFRESCO_PROCESOS", "1")))
    except ValueError:
        n = 1
    if n == 1 or os.environ.get("REFRESCO_ACTIVO", "1") == "0":
        specs.append(_arrancar(ctx, _segundo_plano, name="segundo-plano"))
    else:
        # n procesos de refresco, cada uno con su reparto de activos (el calculo es CPU: los hilos de un solo
        # proceso comparten GIL y solo solapan la espera de red), mas el hijo de carga historica y backtest largo.
        # Necesita CPU >= n en el contenedor.
        for i in range(n):
            specs.append(_arrancar(ctx, _segundo_plano, args=((i, n), True), name=f"refresco-{i}"))
        specs.append(_arrancar(ctx, _segundo_plano, kwargs={"sin_refresco": True}, name="segundo-plano"))


def demo() -> None:
    """Self-check del limite por IP (sin levantar servidor): python -c "import app; app.demo()" """
    _rate_marcas.clear()
    ip, t0 = "1.2.3.4", 1000.0
    for _ in range(30):  # hasta el limite: pasa
        assert _excedido(ip, t0, limite=30, ventana=10) is False
    assert _excedido(ip, t0, limite=30, ventana=10) is True  # peticion 31: se frena
    assert _excedido("otra.ip", t0, limite=30, ventana=10) is False  # otra IP no comparte el cupo
    assert _excedido(ip, t0 + 11, limite=30, ventana=10) is False  # pasada la ventana, vuelve a dejar pasar
    _rate_marcas.clear()

    # cabeceras de seguridad: servidor local real, una peticion de verdad
    import urllib.request

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{servidor.server_port}/salud") as r:
            for cab, esperado in [("Strict-Transport-Security", "max-age"), ("X-Content-Type-Options", "nosniff"),
                                   ("X-Frame-Options", "DENY"), ("Referrer-Policy", "strict-origin"),
                                   ("Permissions-Policy", "camera=()")]:
                assert esperado in r.headers.get(cab, ""), f"falta {cab} en la respuesta"
    finally:
        servidor.shutdown()

    # vigilante de hijos: un proceso "muerto" se relanza con la misma receta (sin multiprocessing real)
    class _ProcesoFalso:
        def __init__(self, vivo):
            self._vivo = vivo
            self.exitcode = None if vivo else 1

        def is_alive(self):
            return self._vivo

        def start(self):
            self._vivo = True

    class _CtxFalso:
        def Process(self, target, args=(), kwargs=None, name=None, daemon=None):
            return _ProcesoFalso(vivo=False)  # el relanzado "nace" vivo via start()

    vivo = _ProcesoFalso(vivo=True)
    muerto = _ProcesoFalso(vivo=False)
    specs = [{"target": lambda: None, "args": (), "kwargs": {}, "name": "vivo", "proc": vivo},
             {"target": lambda: None, "args": (), "kwargs": {}, "name": "muerto", "proc": muerto}]
    _revisar_hijos(_CtxFalso(), specs)
    assert specs[0]["proc"] is vivo  # no se toca el que seguia vivo
    assert specs[1]["proc"] is not muerto and specs[1]["proc"].is_alive()  # el muerto se reemplazo por uno vivo

    # conciliacion: sigue tras un fallo (solo la clase en el log), cuenta vueltas, y el hilo se omite con MAYORDOMO_CONCILIACION=0 / sin token
    llamadas, dormidas = [], []

    def conciliar_falso():
        llamadas.append(1)
        if len(llamadas) == 1:
            raise RuntimeError("token=secreto-xyz")
        return 2

    class _Cap(logging.Handler):
        def __init__(self):
            super().__init__()
            self.r = []

        def emit(self, rec):
            self.r.append(rec.getMessage())

    cap = _Cap()
    logging.getLogger().addHandler(cap)
    previo = logging.getLogger().level
    logging.getLogger().setLevel(logging.INFO)
    try:
        _bucle_conciliacion(conciliar_falso, pausa=dormidas.append, intervalo=7, vueltas=3)
        assert len(llamadas) == 3 and dormidas == [7, 7, 7]
        assert any("RuntimeError" in m for m in cap.r) and not any("secreto" in m for m in cap.r)
        viejo = {k: os.environ.pop(k, None) for k in ("MAYORDOMO_CONCILIACION", "MTB_MP_ACCESS_TOKEN")}
        try:
            assert _iniciar_conciliacion() is None  # sin token
            os.environ["MTB_MP_ACCESS_TOKEN"], os.environ["MAYORDOMO_CONCILIACION"] = "t", "0"
            assert _iniciar_conciliacion() is None  # apagada
        finally:
            for k, v in viejo.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    finally:
        logging.getLogger().removeHandler(cap)
        logging.getLogger().setLevel(previo)

    # migraciones: el padre migra una vez y los hijos las omiten; si migrar falla, NO se pone la variable
    previo = os.environ.pop("MTB_SIN_MIGRACIONES", None)
    try:
        def _bd_caida():
            raise ConnectionError("postgres caido")

        assert _migrar_en_padre(_bd_caida) is False and "MTB_SIN_MIGRACIONES" not in os.environ  # los hijos reintentan
        llamadas = []
        assert _migrar_en_padre(lambda: llamadas.append(1)) is True and llamadas == [1]
        assert os.environ.get("MTB_SIN_MIGRACIONES") == "1"  # lo heredan los hijos que se creen a partir de ahora
    finally:
        os.environ.pop("MTB_SIN_MIGRACIONES", None)
        if previo is not None:
            os.environ["MTB_SIN_MIGRACIONES"] = previo

    print("app.demo() OK — limite por IP, cabeceras de seguridad, vigilante de hijos, conciliacion y migraciones en el padre funcionan")


if __name__ == "__main__":
    main()
