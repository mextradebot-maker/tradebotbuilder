"""API — router único para todo /api/*.

Un solo handler atiende TODAS las rutas bajo /api/* (lo monta app.py en el VPS);
no se descubre cada archivo de api/ como endpoint propio. Por eso este módulo
despacha por path hacia la lógica de cada endpoint:

  POST /api/analizar          — analiza OHLC ya provisto (esta misma vela abajo)
  GET/POST /api/setups?simbolo=XAUUSD — ver api/setups.py (trae datos + analiza)
  GET/POST /api/tendencia?simbolo=XAUUSD&tipo=Intraday — ver api/tendencia.py
  GET/POST /api/backtest?simbolo=XAUUSD&direccion=compra — ver api/backtest.py
  GET/POST /api/calendario?simbolo=XAUUSD&horas=24 — ver api/calendario.py
  GET/POST /api/mejor-indicador?simbolo=XAUUSD&direccion=compra — ver api/mejor_indicador.py
  POST /api/v1/master/pulso (robot), /api/v1/master/oportunidad (servicio), GET/POST /api/v1/master/admin — despachador, ver api/master.py
  POST /api/v1/auth, GET/POST /api/v1/licencias — cerebro de licencias, ver api/licencias.py
  GET /api/v1/licencias/robot?id=N&simbolo&temporalidad — .ex5 personalizado y ya configurado
      (admin; simbolo y temporalidad obligatorios), nombrado MTB_<cuenta>_<SIMBOLO>_<TF>.ex5; ver api/licencias.procesar_robot
  GET /api/v1/mis-licencias (licencias + robots ya bajados) — alumno con sesión del panel, ver api/alumnos.py
  GET /api/v1/mi-robot?simbolo&temporalidad&modo&capital — ficha de descarga (.ex5 con presets), ver api/alumnos.py
  POST /api/v1/telegram/enlace y /api/v1/telegram/enviar (X-MTB-Service-Key), POST /api/v1/vincular-telegram (cookie) — ver api/alumnos.py
  GET /api/v1/estado-carga (X-MTB-Service-Key) — avance de la carga historica y del backtest largo — ver api/estado_carga.py
  GET /api/v1/master/trading (X-Admin-Key) — posiciones e historial de las cuentas demo del Master Trader — ver api/master_trading.py
  GET /api/v1/operacion-en-vivo (cookie del alumno) — lo mismo sin número de cuenta ni servidor
  GET /api/v1/grafica — velas + capas SMC para la pantalla Análisis técnico (sesión de alumno), ver api/grafica.py
  POST /api/v1/velas-xm — velas cerradas 15m/1H del MT5 de XM desde el colector del VPS (X-MTB-Service-Key), ver api/velas_xm.py
  POST /api/v1/velas-xm/carga — historial completo de XM por lotes (X-MTB-Service-Key), ver conectividad/historial_xm.py
  GET /api/v1/reporte-setups — setups vigentes de todos los activos para T-01 (X-MTB-Service-Key), ver api/reporte.py
  POST /api/v1/leads — formulario público de la landing de ventas (nombre, correo, WhatsApp), ver api/leads.py
  POST /api/v1/afiliados — solicitud de afiliación desde la landing de afiliados, ver api/leads.py
  POST /api/v1/hotmart (X-HOTMART-HOTTOK) — webhook de Hotmart: activa/pausa membresías, ver api/hotmart.py
  GET /api/v1/mayordomo/estado, POST /api/v1/mayordomo/{chat,perfil,comprar,verificar} (cookie del alumno), /admin (X-Admin-Key) — ver api/mayordomo*.py
  POST /api/v1/mayordomo/pagos (x-signature) — webhook de Mercado Pago, sin cookie, cuerpo <= 64 KB, ver api/mayordomo_pagos.py
  /api/setups pasa antes por api.licencias.gate_setups (licencia o clave de servicio)
"""

import json
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import pandas as pd

from motor_smc import analizar, detectar_setups

RUTA_SETUPS = "/api/setups"
RUTA_TENDENCIA = "/api/tendencia"
RUTA_BACKTEST = "/api/backtest"
RUTA_CALENDARIO = "/api/calendario"
RUTA_MEJOR_INDICADOR = "/api/mejor-indicador"
RUTA_REFRESCAR_SNAPSHOT = "/api/refrescar-snapshot"
RUTA_CATALOGO = "/api/catalogo"
RUTA_AUTH = "/api/v1/auth"
RUTA_LICENCIAS = "/api/v1/licencias"
RUTA_ROBOT = "/api/v1/licencias/robot"
RUTA_MIS_LICENCIAS = "/api/v1/mis-licencias"
RUTA_MI_ROBOT = "/api/v1/mi-robot"
RUTA_REPORTE = "/api/v1/reporte-setups"
RUTA_TELEGRAM_ENLACE = "/api/v1/telegram/enlace"
RUTA_VINCULAR_TELEGRAM = "/api/v1/vincular-telegram"
RUTA_TELEGRAM_ENVIAR = "/api/v1/telegram/enviar"
RUTA_ESTADO_CARGA = "/api/v1/estado-carga"
RUTA_MASTER_TRADING = "/api/v1/master/trading"
RUTA_MASTER_PULSO = "/api/v1/master/pulso"
RUTA_MASTER_OPORTUNIDAD = "/api/v1/master/oportunidad"
RUTA_MASTER_ADMIN = "/api/v1/master/admin"
RUTA_MASTER_ACEPTAR = "/api/v1/master/aceptar"
RUTA_MASTER_AUTORIZACIONES = "/api/v1/master/autorizaciones"
RUTA_OPERACION_EN_VIVO = "/api/v1/operacion-en-vivo"
RUTA_HOTMART = "/api/v1/hotmart"
RUTA_VELAS_XM = "/api/v1/velas-xm"
RUTA_VELAS_XM_CARGA = "/api/v1/velas-xm/carga"
RUTA_GRAFICA = "/api/v1/grafica"
RUTA_ORDENES_MASTER = "/api/v1/ordenes-master"
RUTA_LEADS = "/api/v1/leads"
RUTA_AFILIADOS = "/api/v1/afiliados"
RUTA_MAYORDOMO = "/api/v1/mayordomo"  # + /estado (GET) y /chat /perfil /comprar /verificar /admin /pagos (POST)
MAX_BODY_MAYORDOMO = 64 * 1024
RUTA_MAESTRO = "/api/v1/maestro"  # POST /telegram (webhook), /admin (importar, X-Admin-Key) y /probar (X-Admin-Key) — ver api/maestro.py
MAX_BODY_MAESTRO = 64 * 1024
MAX_BODY_MAESTRO_ADMIN = 12 * 1024 * 1024  # imagenes en base64


def procesar(payload: dict) -> tuple[int, dict]:
    """POST /api/analizar — analiza OHLC ya provisto en el body."""
    velas = payload.get("ohlc")
    if not velas:
        return 400, {"error": "falta 'ohlc': lista de velas con open/high/low/close"}
    try:
        ohlc = pd.DataFrame(velas)
        resultado = analizar(ohlc, swing_length=payload.get("swing_length", 50))
        setups = detectar_setups(ohlc, resultado, ventana_fvg=payload.get("ventana_fvg", 5))
    except (ValueError, KeyError) as e:
        return 400, {"error": str(e)}
    return 200, {"setups": setups.to_dict(orient="records")}


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        partes = urlparse(self.path)
        ruta = partes.path.rstrip("/")
        qs = {k: v[0] for k, v in parse_qs(partes.query).items()}

        if ruta == RUTA_SETUPS:
            from api.licencias import gate_setups
            from api.setups import procesar as procesar_setups

            status, body = gate_setups(qs, dict(self.headers)) or procesar_setups(qs)
        elif ruta == RUTA_GRAFICA:
            from api.grafica import procesar as procesar_grafica

            status, body = procesar_grafica(qs, dict(self.headers))
        elif ruta == RUTA_ORDENES_MASTER:
            from api.ordenes_master import procesar as procesar_ordenes_master

            status, body = procesar_ordenes_master(qs, dict(self.headers))
        elif ruta == RUTA_REPORTE:
            from api.reporte import procesar_reporte

            status, body = procesar_reporte(dict(self.headers), qs)
        elif ruta == "/api/calendario-mercado":
            from master.calendario import calendario

            status, body = 200, calendario()
        elif ruta == "/api/setups-ahora":
            from api.reporte import procesar_publico

            status, body = procesar_publico()
        elif ruta == RUTA_MIS_LICENCIAS:
            from api.alumnos import procesar_mis_licencias

            status, body = procesar_mis_licencias(dict(self.headers))
        elif ruta == RUTA_MI_ROBOT:
            from api.alumnos import procesar_mi_robot

            status, body = procesar_mi_robot(qs, dict(self.headers))
            if status == 200 and "ex5" in body:  # ficha (y "Descargar de nuevo"): .ex5 configurado, nombre y cabeceras
                return self._responder_archivo(body["ex5"], body["nombre"], body["cabeceras"])
        elif ruta == "/api/v1/traders-nova":
            from api.traders_nova import procesar_lista

            status, body = procesar_lista(dict(self.headers))
        elif ruta == "/api/v1/traders-nova/descargar":
            from api.traders_nova import procesar_descarga

            status, body = procesar_descarga(qs, dict(self.headers))
            if status == 200:
                return self._responder_archivo(body["archivo"], body["nombre"])
        elif ruta == RUTA_ROBOT:
            from api.licencias import procesar_robot

            status, body = procesar_robot(qs, dict(self.headers))
            if status == 200 and "ex5" in body:  # nombre por cuenta/simbolo/temporalidad
                return self._responder_archivo(body["ex5"], body["nombre"], {"X-MTB-Nombre": body["nombre"]})
        elif ruta == RUTA_LICENCIAS:
            from api.licencias import procesar_admin

            status, body = procesar_admin("GET", qs, dict(self.headers))
        elif ruta == RUTA_MASTER_ADMIN:
            from api.master import procesar_admin as procesar_master_admin

            status, body = procesar_master_admin("GET", qs, dict(self.headers))
        elif ruta == RUTA_MASTER_AUTORIZACIONES:
            from api.master import procesar_autorizaciones

            status, body = procesar_autorizaciones(qs, dict(self.headers))
        elif ruta == RUTA_MASTER_ACEPTAR:
            from api.master import procesar_aceptar_get

            status, html = procesar_aceptar_get(qs)
            return self._responder_html(status, html)
        elif ruta == RUTA_TENDENCIA:
            from api.tendencia import procesar as procesar_tendencia

            status, body = procesar_tendencia(qs)
        elif ruta == RUTA_BACKTEST:
            from api.backtest import procesar as procesar_backtest

            status, body = procesar_backtest(qs)
        elif ruta == RUTA_CALENDARIO:
            from api.calendario import procesar as procesar_calendario

            status, body = procesar_calendario(qs)
        elif ruta == RUTA_MEJOR_INDICADOR:
            from api.mejor_indicador import procesar as procesar_mejor_indicador

            status, body = procesar_mejor_indicador(qs)
        elif ruta == RUTA_REFRESCAR_SNAPSHOT:
            from api.refrescar_snapshot import procesar as procesar_refrescar

            status, body = procesar_refrescar(qs, dict(self.headers))
        elif ruta == RUTA_CATALOGO:
            from api.catalogo import procesar as procesar_catalogo

            status, body = procesar_catalogo(qs)
        elif ruta == RUTA_ESTADO_CARGA:
            from api.estado_carga import procesar as procesar_estado_carga

            status, body = procesar_estado_carga(dict(self.headers))
        elif ruta == RUTA_MASTER_TRADING:
            from api.master_trading import procesar as procesar_master_trading

            status, body = procesar_master_trading(dict(self.headers))
        elif ruta == RUTA_OPERACION_EN_VIVO:
            from api.master_trading import procesar_alumnos

            status, body = procesar_alumnos(dict(self.headers))
        elif ruta == f"{RUTA_MAYORDOMO}/estado":
            from api.mayordomo_cuenta import procesar_estado

            status, body = procesar_estado(dict(self.headers))
        else:
            status, body = 200, {"uso": "POST /api/analizar con {'ohlc': [...]}. GET/POST /api/setups, /api/tendencia, /api/backtest, /api/catalogo — ver README"}
        self._responder(status, body)

    def do_POST(self):
        partes = urlparse(self.path)
        ruta = partes.path.rstrip("/")
        largo = int(self.headers.get("Content-Length", 0))
        if ruta.startswith(RUTA_MAYORDOMO + "/") and not 0 <= largo <= MAX_BODY_MAYORDOMO:
            self._responder(413, {"error": "body demasiado grande"})
            return
        if ruta.startswith(RUTA_MAESTRO + "/") and not 0 <= largo <= (MAX_BODY_MAESTRO_ADMIN if ruta == f"{RUTA_MAESTRO}/admin" else MAX_BODY_MAESTRO):
            self._responder(413, {"error": "body demasiado grande"})
            return
        try:
            payload = json.loads(self.rfile.read(largo) or b"{}")
        except json.JSONDecodeError:
            self._responder(400, {"error": "body inválido, se esperaba JSON"})
            return

        if ruta == RUTA_SETUPS:
            from api.licencias import gate_setups
            from api.setups import procesar as procesar_setups

            status, body = gate_setups(payload, dict(self.headers)) or procesar_setups(payload)
        elif ruta == RUTA_AUTH:
            from api.licencias import procesar_auth

            status, body = procesar_auth(payload, dict(self.headers))
        elif ruta == RUTA_TELEGRAM_ENLACE:
            from api.alumnos import procesar_telegram_enlace

            status, body = procesar_telegram_enlace(payload, dict(self.headers))
        elif ruta == RUTA_TELEGRAM_ENVIAR:
            from api.alumnos import procesar_telegram_enviar

            status, body = procesar_telegram_enviar(payload, dict(self.headers))
        elif ruta == RUTA_VINCULAR_TELEGRAM:
            from api.alumnos import procesar_vincular_telegram

            status, body = procesar_vincular_telegram(payload, dict(self.headers))
        elif ruta == RUTA_MASTER_PULSO:
            from api.master import procesar_pulso

            status, body = procesar_pulso(payload, dict(self.headers))
            if status not in (200, 401, 403):
                print(f"[master/pulso] HTTP {status} {str(body)[:160]}", flush=True)  # rastro en los logs de EasyPanel para cruzar con los avisos del robot
        elif ruta == RUTA_MASTER_ACEPTAR:
            from api.master import procesar_aceptar_post

            status, body = procesar_aceptar_post(payload, headers=dict(self.headers))
        elif ruta == RUTA_MASTER_OPORTUNIDAD:
            from api.master import procesar_oportunidad

            status, body = procesar_oportunidad(payload, dict(self.headers))
        elif ruta == RUTA_MASTER_ADMIN:
            from api.master import procesar_admin as procesar_master_admin

            status, body = procesar_master_admin("POST", payload, dict(self.headers))
        elif ruta == RUTA_VELAS_XM:
            from api.velas_xm import procesar as procesar_velas_xm

            status, body = procesar_velas_xm(payload, dict(self.headers))
        elif ruta == RUTA_VELAS_XM_CARGA:
            from conectividad.historial_xm import procesar_carga as procesar_carga_xm

            status, body = procesar_carga_xm(payload, dict(self.headers))
        elif ruta == RUTA_HOTMART:
            from api.hotmart import procesar as procesar_hotmart

            status, body = procesar_hotmart(payload, dict(self.headers))
        elif ruta == RUTA_LICENCIAS:
            from api.licencias import procesar_admin

            status, body = procesar_admin("POST", payload, dict(self.headers))
        elif ruta == RUTA_TENDENCIA:
            from api.tendencia import procesar as procesar_tendencia

            status, body = procesar_tendencia(payload)
        elif ruta == RUTA_BACKTEST:
            from api.backtest import procesar as procesar_backtest

            status, body = procesar_backtest(payload)
        elif ruta == RUTA_CALENDARIO:
            from api.calendario import procesar as procesar_calendario

            status, body = procesar_calendario(payload)
        elif ruta == RUTA_MEJOR_INDICADOR:
            from api.mejor_indicador import procesar as procesar_mejor_indicador

            status, body = procesar_mejor_indicador(payload)
        elif ruta == RUTA_REFRESCAR_SNAPSHOT:
            from api.refrescar_snapshot import procesar as procesar_refrescar

            status, body = procesar_refrescar(payload, dict(self.headers))
        elif ruta == RUTA_CATALOGO:
            from api.catalogo import procesar as procesar_catalogo

            status, body = procesar_catalogo(payload)
        elif ruta == RUTA_LEADS:
            from api.leads import procesar as procesar_lead

            status, body = procesar_lead(payload, getattr(self, "_ip", lambda: "")())
        elif ruta == RUTA_AFILIADOS:
            from api.leads import procesar_afiliado

            status, body = procesar_afiliado(payload, getattr(self, "_ip", lambda: "")())
        elif ruta == f"{RUTA_MAYORDOMO}/pagos":  # webhook de Mercado Pago: sin cookie; la firma se valida adentro
            from api.mayordomo_pagos import procesar_webhook

            query = {k: v[0] for k, v in parse_qs(partes.query).items()}
            status, body = procesar_webhook(payload if isinstance(payload, dict) else {}, dict(self.headers), query)
        elif ruta == f"{RUTA_MAYORDOMO}/chat":
            from api.mayordomo import procesar_chat

            status, body = procesar_chat(payload if isinstance(payload, dict) else {}, dict(self.headers))
        elif ruta == f"{RUTA_MAYORDOMO}/perfil":
            from api.mayordomo_cuenta import procesar_guardar_perfil

            status, body = procesar_guardar_perfil(payload if isinstance(payload, dict) else {}, dict(self.headers))
        elif ruta == f"{RUTA_MAYORDOMO}/comprar":
            from api.mayordomo_pagos import procesar_comprar

            status, body = procesar_comprar(payload if isinstance(payload, dict) else {}, dict(self.headers))
        elif ruta == f"{RUTA_MAYORDOMO}/verificar":
            from api.mayordomo_pagos import procesar_verificar

            status, body = procesar_verificar(payload if isinstance(payload, dict) else {}, dict(self.headers))
        elif ruta == f"{RUTA_MAESTRO}/telegram":  # webhook de Telegram del Mentor: sin cookie; el secreto va en la cabecera y se valida adentro
            from api.maestro import procesar_telegram

            status, body = procesar_telegram(payload if isinstance(payload, dict) else {}, dict(self.headers))
        elif ruta == f"{RUTA_MAESTRO}/admin":
            from api.maestro import procesar_admin as procesar_maestro_admin

            status, body = procesar_maestro_admin(payload if isinstance(payload, dict) else {}, dict(self.headers))
        elif ruta == f"{RUTA_MAESTRO}/probar":
            from api.maestro import procesar_probar

            status, body = procesar_probar(payload if isinstance(payload, dict) else {}, dict(self.headers))
        elif ruta == f"{RUTA_MAYORDOMO}/admin":
            from api.mayordomo_cuenta import procesar_admin as procesar_mayordomo_admin

            status, body = procesar_mayordomo_admin(payload if isinstance(payload, dict) else {}, dict(self.headers))
        else:
            status, body = procesar(payload)
        self._responder(status, body)

    def _responder_archivo(self, datos: bytes, nombre: str, cabeceras: dict | None = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{nombre}"')
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (cabeceras or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(datos)

    def _responder_html(self, status: int, html: str) -> None:
        cuerpo = html.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _responder(self, status: int, payload: dict) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        # separators compactos: el parser mínimo del EA busca '"campo":valor' sin espacio
        # (con el default '": "' nunca encontraba "setups_confirmados" ni "lotes").
        # default=str: fechas de licencias.
        self.wfile.write(json.dumps(payload, default=str, separators=(",", ":")).encode())


def demo_mayordomo() -> None:
    """Rutas del Mayordomo contra un servidor local real, con los procesar_* sustituidos por falsos."""
    import http.client
    import threading
    from http.server import ThreadingHTTPServer

    from api import maestro, mayordomo, mayordomo_cuenta, mayordomo_pagos

    vistos: list[tuple] = []

    def falso(nombre):
        def f(*args, **kw):
            vistos.append((nombre, args))
            return 218, {"ruta": nombre}
        return f

    originales = {(m, n): getattr(m, n) for m, n in [(mayordomo, "procesar_chat"), (mayordomo_cuenta, "procesar_estado"),
                  (mayordomo_cuenta, "procesar_guardar_perfil"), (mayordomo_cuenta, "procesar_admin"),
                  (mayordomo_pagos, "procesar_comprar"), (mayordomo_pagos, "procesar_verificar"), (mayordomo_pagos, "procesar_webhook"),
                  (maestro, "procesar_telegram"), (maestro, "procesar_admin"), (maestro, "procesar_probar")]}
    for (m, n) in originales:
        setattr(m, n, falso(n))
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()

    def pedir(metodo, ruta, cuerpo=None, cab=None, crudo=None):
        c = http.client.HTTPConnection("127.0.0.1", servidor.server_port, timeout=10)
        datos = crudo if crudo is not None else (json.dumps(cuerpo).encode() if cuerpo is not None else None)
        c.request(metodo, ruta, body=datos, headers=cab or {})
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")

    try:
        assert pedir("GET", "/api/v1/mayordomo/estado") == (218, {"ruta": "procesar_estado"})
        for accion, nombre in [("chat", "procesar_chat"), ("perfil", "procesar_guardar_perfil"), ("comprar", "procesar_comprar"),
                               ("verificar", "procesar_verificar"), ("admin", "procesar_admin")]:
            vistos.clear()
            assert pedir("POST", f"/api/v1/mayordomo/{accion}/", {"mensaje": "hola"}) == (218, {"ruta": nombre}), accion
            assert vistos[0][1][0] == {"mensaje": "hola"}  # el cuerpo llega como dict
        vistos.clear()  # webhook: el query llega como dict de str, sin cookie, con la firma en las cabeceras
        st, _ = pedir("POST", "/api/v1/mayordomo/pagos?data.id=9001&type=payment", {"type": "payment"}, {"x-signature": "ts=1,v1=ab"})
        assert st == 218 and vistos[0][1][0] == {"type": "payment"}
        assert vistos[0][1][2] == {"data.id": "9001", "type": "payment"}
        assert {k.lower(): v for k, v in vistos[0][1][1].items()}["x-signature"] == "ts=1,v1=ab"
        for accion, nombre in [("telegram", "procesar_telegram"), ("admin", "procesar_admin"), ("probar", "procesar_probar")]:  # Mentor
            vistos.clear()
            assert pedir("POST", f"/api/v1/maestro/{accion}", {"mensaje": "hola"}) == (218, {"ruta": nombre}), accion
            assert vistos[0][1][0] == {"mensaje": "hola"}
        assert pedir("POST", "/api/v1/maestro/telegram", crudo=b"x" * (MAX_BODY_MAESTRO + 1))[0] == 413
        assert pedir("POST", "/api/v1/maestro/probar", crudo=b"x" * (MAX_BODY_MAESTRO + 1))[0] == 413
        vistos.clear()
        assert pedir("POST", "/api/v1/maestro/admin", crudo=json.dumps({"x": "y" * (MAX_BODY_MAESTRO + 10)}).encode()) == (218, {"ruta": "procesar_admin"})
        vistos.clear()  # tope de cuerpo: 413 sin llegar al modulo (mayordomo)
        assert pedir("POST", "/api/v1/mayordomo/pagos", crudo=b"x" * (MAX_BODY_MAYORDOMO + 1))[0] == 413
        assert pedir("POST", "/api/v1/mayordomo/chat", crudo=b"{no es json")[0] == 400
        assert vistos == []
        # no es "uso" por defecto, y una ruta desconocida del prefijo si lo es
        assert "uso" in pedir("GET", "/api/v1/mayordomo/nada")[1]
    finally:
        servidor.shutdown()
        for (m, n), f in originales.items():
            setattr(m, n, f)

    # sin los falsos: estado sin cookie -> 401 (la sesion real, sin tocar la base)
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    try:
        assert pedir("GET", "/api/v1/mayordomo/estado")[0] == 401
    finally:
        servidor.shutdown()
    print("api.analizar.demo_mayordomo() OK — 7 rutas, topes de cuerpo y 401 sin cookie")


def demo() -> None:
    import numpy as np

    rng = np.random.default_rng(190)
    n = 500
    tramo = np.concatenate([np.linspace(0, 40, 120), np.linspace(40, -20, 160), np.linspace(-20, 30, 220)])
    close = 2000 + tramo + np.cumsum(rng.normal(0, 0.8, n))
    # vectorizado (no por fila) — para reproducir el mismo escenario del seed 190
    # ya validado en motor_smc.setup_ob_fvg.demo(); llamar rng.* dentro de un loop
    # por fila desordena la secuencia y deja de garantizar al menos un setup.
    open_ = close + rng.normal(0, 0.5, n)
    high = close + rng.uniform(0.5, 2.5, n)
    low = close - rng.uniform(0.5, 2.5, n)
    volumen = rng.uniform(100, 1000, n)
    velas = [
        {"open": float(open_[i]), "high": float(high[i]), "low": float(low[i]), "close": float(close[i]), "volume": float(volumen[i])}
        for i in range(n)
    ]

    # swing_length=8 reproduce el mismo escenario ya validado en
    # motor_smc.setup_ob_fvg.demo() para este seed; el default (50) es para
    # datos reales de más velas, no para este fixture sintético de 500.
    status, body = procesar({"ohlc": velas, "swing_length": 8})
    assert status == 200
    assert "setups" in body and len(body["setups"]) >= 1

    status_vacio, body_vacio = procesar({})
    assert status_vacio == 400 and "error" in body_vacio

    print(f"api.analizar.demo() OK — status={status}, {len(body['setups'])} setups")
    demo_mayordomo()


if __name__ == "__main__":
    demo()
