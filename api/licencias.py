"""Endpoints del cerebro de licencias — despachados desde api/analizar.py.

  POST /api/v1/auth        (bot cliente)  Authorization: Bearer <token>
       {"account": 318680674, "mode": "real"|"demo", "robot": "seguidor-smc",
        "symbol": "XAUUSD", "type": "buy"|"sell",
        # opcionales — si vienen, el servidor calcula los lotes con la regla única
        # (conectividad.riesgo.dimensionar) y el bot NO calcula lotes por su cuenta:
        "balance": 1000, "riesgo_pct": 1.0, "entrada": F, "stop": F,
        "tick_size": F, "tick_value": F, "vol_min": F, "vol_max": F, "vol_step": F}
       → 200 {"autorizado": true, "lotes": 0.05, "viable": true, "motivo": "ok", "expira_en": ...}
       → 403 {"autorizado": false, "motivo": "revocada"|"expirada"|"kill_switch"|...}

  GET  /api/v1/licencias   (admin)  X-Admin-Key: <MTB_ADMIN_KEY>  → licencias + kill switch + eventos
  POST /api/v1/licencias   (admin)  X-Admin-Key: <MTB_ADMIN_KEY>
       {"accion": "emitir", "cliente", "cuenta"?: sin ella se amarra al primer uso, "tipo": "demo|real|vip", "robot", "vigencia_dias": 30|null}
       {"accion": "revocar", "id"} | {"accion": "reautorizar", "id", "vigencia_dias"?} | {"accion": "liberar", "id"}
       {"accion": "kill_switch", "activo": true|false, "motivo"?}

  /api/setups — ver gate_setups(): con Bearer valida la licencia; sin Bearer
  exige X-MTB-Service-Key (n8n, panel) una vez que MTB_SERVICE_KEY existe en el entorno (EasyPanel).

Todo falla cerrado: sin BD, sin MTB_ADMIN_KEY o con datos incompletos → no se autoriza.
"""

import hmac
import os

from conectividad.riesgo import dimensionar, techo_pct, tope_riesgo

_CAMPOS_LOTES = ("balance", "riesgo_pct", "entrada", "stop", "tick_size", "tick_value", "vol_min", "vol_max", "vol_step")


def _h(headers: dict, nombre: str) -> str:
    nombre = nombre.lower()
    return next((v for k, v in headers.items() if k.lower() == nombre), "") or ""


def _bearer(headers: dict) -> str:
    valor = _h(headers, "Authorization")
    return valor[7:].strip() if valor.lower().startswith("bearer ") else ""


def _ip(headers: dict) -> str | None:
    return (_h(headers, "x-forwarded-for").split(",")[0].strip()) or None


def _clave_ok(recibida: str, env: str) -> bool:
    esperada = os.environ.get(env, "")
    return bool(esperada) and hmac.compare_digest(recibida.encode(), esperada.encode())


def _verificar(token: str, cuenta, modo, robot, ip, detalle) -> tuple[bool, str, dict | None]:
    from persistencia import licencias  # import tardío: aplica migraciones solo cuando se usa

    return licencias.verificar(token, cuenta, modo, robot, ip, detalle)


def _identidad(datos: dict) -> tuple[int, str, str]:
    cuenta = int(datos.get("account") or datos.get("cuenta") or 0)
    modo = str(datos.get("mode") or datos.get("modo") or "").lower()
    robot = str(datos.get("robot") or "")
    if cuenta <= 0 or modo not in ("demo", "real") or not robot:
        raise ValueError("faltan account, mode (demo|real) o robot")
    return cuenta, modo, robot


def procesar_auth(datos: dict, headers: dict) -> tuple[int, dict]:
    token = _bearer(headers)
    if not token:
        return 401, {"autorizado": False, "motivo": "falta_token"}
    try:
        cuenta, modo, robot = _identidad(datos)
    except (TypeError, ValueError) as e:
        return 400, {"autorizado": False, "motivo": str(e)}

    detalle = {"symbol": datos.get("symbol"), "type": datos.get("type")}
    try:
        ok, motivo, lic = _verificar(token, cuenta, modo, robot, _ip(headers), detalle)
    except Exception as e:  # BD caída o sin DATABASE_URL → falla cerrado
        from slack_avisos import avisar
        avisar(f"Cerebro de licencias no disponible ({type(e).__name__}): los robots no pueden autorizarse.",
               clave="cerebro_503", cada_s=900)
        return 503, {"autorizado": False, "motivo": f"cerebro_no_disponible: {type(e).__name__}"}
    if not ok:
        return 403, {"autorizado": False, "motivo": motivo}

    cuerpo = {"autorizado": True, "motivo": "ok", "expira_en": lic["expira_en"]}
    if all(datos.get(c) is not None for c in _CAMPOS_LOTES):
        try:
            d = {c: float(datos[c]) for c in _CAMPOS_LOTES}
            if d["tick_size"] <= 0:
                raise ValueError("tick_size inválido")
            costo = abs(d["entrada"] - d["stop"]) / d["tick_size"] * d["tick_value"]
            pct = min(d["riesgo_pct"] / 100.0, techo_pct(d["balance"]))  # el alumno elige su riesgo (sin techo con >= $300; 10 % por debajo)
            rm = datos.get("riesgo_max_pct")
            # sin temporalidad en el payload: tope de la regla con SL (2 %); sube con capital < $300 o con el riesgo que pidio el alumno
            tope = tope_riesgo("Scalping 15m", d["balance"], pct, None if rm in (None, "") else float(rm) / 100.0)
            lotaje = dimensionar(d["balance"], pct, costo, d["vol_min"], d["vol_max"], d["vol_step"], pct_tope=tope)
        except (TypeError, ValueError) as e:
            return 400, {"autorizado": False, "motivo": f"datos de lotes inválidos: {e}"}
        cuerpo.update(lotes=lotaje.lotes, viable=lotaje.viable, motivo_lotes=lotaje.motivo,
                      capital_minimo=round(lotaje.capital_minimo, 2))
    return 200, cuerpo


def gate_setups(datos: dict, headers: dict) -> tuple[int, dict] | None:
    """None = puede pasar a /api/setups; tupla = respuesta de rechazo."""
    token = _bearer(headers)
    if token:
        try:
            cuenta, modo, robot = _identidad(datos)
        except (TypeError, ValueError) as e:
            return 400, {"error": str(e)}
        try:
            ok, motivo, _ = _verificar(token, cuenta, modo, robot, _ip(headers), {"endpoint": "setups"})
        except Exception as e:
            return 503, {"error": f"cerebro_no_disponible: {type(e).__name__}"}
        return None if ok else (403, {"error": "licencia_rechazada", "motivo": motivo})

    # ponytail: mientras MTB_SERVICE_KEY no exista en el entorno (EasyPanel), /api/setups sigue abierto
    # (n8n T-01 y EAs viejos). Al crearla, todo cliente sin licencia ni clave queda fuera.
    if not os.environ.get("MTB_SERVICE_KEY"):
        return None
    if _clave_ok(_h(headers, "X-MTB-Service-Key"), "MTB_SERVICE_KEY"):
        return None
    return 401, {"error": "se requiere licencia (Authorization: Bearer) o X-MTB-Service-Key"}


def procesar_admin(metodo: str, datos: dict, headers: dict) -> tuple[int, dict]:
    if not os.environ.get("MTB_ADMIN_KEY"):
        return 503, {"error": "MTB_ADMIN_KEY no configurada en el servidor"}
    if not _clave_ok(_h(headers, "X-Admin-Key"), "MTB_ADMIN_KEY"):
        return 401, {"error": "clave de administrador inválida"}

    from persistencia import licencias

    try:
        if metodo == "GET":
            return 200, _con_robots(licencias.estado_panel())

        accion = datos.get("accion")
        dias = int(datos["vigencia_dias"]) if datos.get("vigencia_dias") else None
        if accion == "emitir":
            cuenta = int(datos["cuenta"]) if str(datos.get("cuenta") or "").strip() else None
            token, lic = licencias.emitir(str(datos.get("cliente", "")), cuenta,
                                          str(datos.get("tipo", "")).lower(), str(datos.get("robot", "")), dias)
            _avisar_admin(f"Licencia emitida (id {lic.get('id')}, tipo {str(datos.get('tipo', '')).lower()})")
            return 200, {"token": token, "licencia": lic,
                         "aviso": "Guarda el token ahora: no se puede volver a mostrar."}
        if accion == "liberar":
            licencias.liberar(int(datos["id"]))
            _avisar_admin(f"Licencia liberada (id {int(datos['id'])})")
            return 200, {"ok": True}
        if accion == "revocar":
            licencias.revocar(int(datos["id"]))
            _avisar_admin(f"Licencia revocada (id {int(datos['id'])})")
            return 200, {"ok": True}
        if accion == "reautorizar":
            licencias.reautorizar(int(datos["id"]), dias)
            _avisar_admin(f"Licencia reautorizada (id {int(datos['id'])})")
            return 200, {"ok": True}
        if accion == "kill_switch":
            licencias.fijar_kill_switch(bool(datos.get("activo")), datos.get("motivo"))
            _avisar_admin(("KILL SWITCH ACTIVADO: ningun robot opera" if datos.get("activo") else "Kill switch desactivado")
                          + (f" — motivo: {str(datos.get('motivo'))[:120]}" if datos.get("motivo") else ""))
            return 200, {"ok": True}
        return 400, {"error": "accion debe ser emitir | revocar | reautorizar | liberar | kill_switch"}
    except (KeyError, TypeError, ValueError) as e:
        return 400, {"error": str(e)}


def modo_de_tipo(tipo: str) -> str:
    """La ficha registra descargas por modo: licencia demo → 'demo'; real / vip → 'real'."""
    return "demo" if tipo == "demo" else "real"


def _con_robots(estado: dict) -> dict:
    """Cada licencia del panel admin lleva `robots` para que el boton Robot ofrezca "Oro (XAUUSD) · Swing (S)"
    en un clic en vez de volver a elegir. Junta (sin repetir, más reciente primero):
      - lo que el admin ya bajó para ESA licencia (licencias_robots; las de admin no tienen correo), y
      - lo que su alumno bajó desde la ficha (descargas por correo, en el modo de la licencia).
    """
    from api.catalogo import robot_legible

    lics = estado.get("licencias") or []
    try:
        from persistencia import licencias

        por_licencia = licencias.robots_de_licencias([l.get("id") for l in lics])
    except Exception:  # sin la tabla o BD caída: el panel sigue, el modal cae a los selectores
        por_licencia = []
    try:
        from persistencia import membresias

        por_correo = membresias.robots_de_correos([l.get("correo") for l in lics])
    except Exception:
        por_correo = []
    for l in lics:
        correo, modo = str(l.get("correo") or "").strip().lower(), modo_de_tipo(l.get("tipo"))
        filas = [f for f in por_licencia if f["licencia_id"] == l.get("id")] + \
                [f for f in por_correo if correo and f["correo"] == correo and f["modo"] == modo]
        filas.sort(key=lambda f: str(f.get("creada_en") or ""), reverse=True)
        vistos, l["robots"] = set(), []
        for f in filas:
            if (f["simbolo"], f["temporalidad"]) not in vistos:
                vistos.add((f["simbolo"], f["temporalidad"]))
                l["robots"].append(robot_legible(f["simbolo"], f["temporalidad"]))
    return estado


def _pedir_compilacion(url: str, clave: str, token: str, presets: dict | None = None) -> tuple[bytes, bool, bool]:
    """(ex5, entiende presets, entiende "master") — marcas: X-Compilador-Presets: 1 y X-Compilador-Master: 1."""
    import json
    import urllib.request

    req = urllib.request.Request(
        url, data=json.dumps({"token": token, **(presets or {})}).encode(), method="POST",
        # User-Agent propio: Cloudflare bloquea "Python-urllib" (error 1010)
        headers={"Content-Type": "application/json", "X-Compilador-Key": clave, "User-Agent": "MexTradeBot-API/1.0"},
    )
    with urllib.request.urlopen(req, timeout=150) as r:
        return r.read(), r.headers.get("X-Compilador-Presets") == "1", r.headers.get("X-Compilador-Master") == "1"


def compilar_token(token: str, presets: dict | None = None) -> tuple[int, bytes | dict]:
    """.ex5 con ese token y, opcional, presets {simbolo, temporalidad, capital} ya validados."""
    import urllib.error

    url, clave = os.environ.get("COMPILADOR_URL", ""), os.environ.get("COMPILADOR_KEY", "")
    if not url or not clave:
        return 503, {"error": "compilador no configurado (COMPILADOR_URL / COMPILADOR_KEY)"}
    try:
        ex5, con_presets, *resto = _pedir_compilacion(url, clave, token, presets)
        con_master = resto[0] if resto else True
    except urllib.error.HTTPError as e:
        _avisar_compilador(f"el compilador respondió {e.code}")
        return 502, {"error": f"compilador respondió {e.code}: {e.read()[:200].decode(errors='replace')}"}
    except OSError as e:
        _avisar_compilador("el compilador del VPS no está disponible")
        return 502, {"error": f"compilador no disponible: {e}"}
    if presets and presets.get("master") and not con_master:  # VPS sin reiniciar: ignoró master y el robot saldría apagado
        _avisar_compilador("el compilador del VPS no conoce el preset master (falta reiniciar MTB-ServidorLocal)")
        return 503, {"error": "generador_actualizando"}
    if presets and not con_presets:  # VPS con el compilador viejo: ignoró los presets
        _avisar_compilador("el compilador del VPS es una versión vieja (ignora los presets)")
        return 503, {"error": "generador_actualizando"}
    return 200, ex5


def _avisar_compilador(motivo: str) -> None:
    from slack_avisos import avisar
    avisar(f"Falla al generar un robot: {motivo}.", clave="compilador", cada_s=900)


def _avisar_admin(texto: str) -> None:
    from slack_avisos import avisar
    avisar(texto)  # acciones del administrador: sin nombres ni correos de clientes


ERROR_SIN_PRESETS = ("elige el activo y la temporalidad del robot: sin ellos el .ex5 saldria con los valores "
                     "de fabrica (XAUUSD / Intraday 1H) y habria que configurarlo a mano")


def faltan_presets(simbolo, temporalidad) -> bool:
    return not simbolo or not temporalidad


def compilar_robot(licencia_id: int, simbolo=None, temporalidad=None, master=False) -> tuple[int, bytes | dict]:
    """.ex5 compilado con el token de esa licencia (lo usan el admin y "Mis robots" del alumno).

    simbolo + temporalidad son OBLIGATORIOS: el .ex5 siempre sale configurado para ese par/marco
    (InpSimboloConsulta / InpTemporalidad / InpTF); InpCapital se queda en 0 (el robot usa el balance
    de la cuenta). Un alumno no sabe arreglar un robot mal configurado, así que sin presets → 400, y
    si el VPS tiene el compilador viejo (ignora presets) → 503 generador_actualizando (compilar_token).
    """
    if faltan_presets(simbolo, temporalidad):
        return 400, {"error": ERROR_SIN_PRESETS}
    if not os.environ.get("COMPILADOR_URL") or not os.environ.get("COMPILADOR_KEY"):
        return 503, {"error": "compilador no configurado (COMPILADOR_URL / COMPILADOR_KEY)"}
    from compilador import validar_presets
    from persistencia import licencias

    try:
        simbolo, temporalidad, _ = validar_presets(simbolo, temporalidad)
        token = licencias.token_de_licencia(int(licencia_id))
    except (TypeError, ValueError) as e:
        return 400, {"error": str(e)}
    presets = {"simbolo": simbolo, "temporalidad": temporalidad}
    if master:  # robot que nace en modo Master (InpModoMaster = true)
        presets["master"] = True
    return compilar_token(token, presets)


def nombre_ex5(licencia_id, cuenta=None, simbolo=None, temporalidad=None) -> str:
    """MTB_<cuenta>_<SIMBOLO>_<temporalidad sin espacios ni paréntesis>.ex5

    MT5 muestra el nombre del archivo en el Navegador: así se ve de un golpe a qué terminal y
    a qué par pertenece cada robot (antes todos se llamaban MexTradeBot_SeguidorSMC.ex5 y se
    confundían entre terminales). Sin cuenta amarrada usa MTB_lic<id>.
    """
    import re

    partes = [f"MTB_{cuenta}" if cuenta else f"MTB_lic{licencia_id}"]
    if simbolo:
        partes.append(str(simbolo))
    if temporalidad:
        partes.append(re.sub(r"[^A-Za-z0-9]", "", str(temporalidad)))
    return re.sub(r"[^A-Za-z0-9_]", "", "_".join(partes)) + ".ex5"


def procesar_robot(datos: dict, headers: dict) -> tuple[int, bytes | dict]:
    """GET /api/v1/licencias/robot?id=N&simbolo=XAUUSD&temporalidad=Swing+(S) (admin)

    simbolo y temporalidad son obligatorios (400 sin ellos): ya no existe el robot "sin configurar".
    200 → {"ex5": bytes, "nombre": "MTB_108460538_XAUUSD_SwingS.ex5"}; api/analizar.py lo manda
    como descarga con ese nombre y la cabecera X-MTB-Nombre (la que lee el panel).
    """
    if not os.environ.get("MTB_ADMIN_KEY"):
        return 503, {"error": "MTB_ADMIN_KEY no configurada en el servidor"}
    if not _clave_ok(_h(headers, "X-Admin-Key"), "MTB_ADMIN_KEY"):
        return 401, {"error": "clave de administrador inválida"}
    if "id" not in datos:
        return 400, {"error": "falta id"}
    simbolo, temporalidad = datos.get("simbolo") or None, datos.get("temporalidad") or None
    if faltan_presets(simbolo, temporalidad):  # antes de tocar el compilador
        return 400, {"error": ERROR_SIN_PRESETS}
    status, cuerpo = compilar_robot(datos["id"], simbolo, temporalidad, str(datos.get("master", "")).lower() in ("1", "true"))
    if status != 200:
        return status, cuerpo
    from persistencia import licencias

    try:  # para el "un clic" del modal la proxima vez; NO cuenta en los limites de alumnos (tabla aparte)
        licencias.registrar_robot(int(datos["id"]), simbolo, temporalidad)
    except Exception:  # el .ex5 ya está: no se pierde la descarga por no poder anotarla
        pass
    try:
        cuenta = licencias.cuenta_de_licencia(int(datos["id"]))
    except Exception:  # el .ex5 ya está: el nombre cae a MTB_lic<id> antes que perder la descarga
        cuenta = None
    return 200, {"ex5": cuerpo, "nombre": nombre_ex5(datos["id"], cuenta, simbolo, temporalidad)}


def demo() -> None:
    """Self-check sin BD: parsing, claves y cálculo de lotes con verificación simulada."""
    global _verificar
    original = _verificar
    lic_ok = {"expira_en": None}
    _verificar = lambda token, *a: (True, "ok", lic_ok) if token == "MTB-BUENO" else (False, "token_invalido", None)
    try:
        base = {"account": 318680674, "mode": "demo", "robot": "seguidor-smc"}
        assert procesar_auth(base, {})[0] == 401
        assert procesar_auth({"account": 1}, {"Authorization": "Bearer MTB-BUENO"})[0] == 400
        assert procesar_auth(base, {"authorization": "Bearer MTB-MALO"}) == (403, {"autorizado": False, "motivo": "token_invalido"})

        st, body = procesar_auth(base, {"Authorization": "Bearer MTB-BUENO"})
        assert st == 200 and body["autorizado"] and "lotes" not in body

        # GOLD $10,000, 1%, SL $10 → 0.10 lotes (misma regla que el coordinador)
        con_lotes = {**base, "balance": 10000, "riesgo_pct": 1.0, "entrada": 2650.0, "stop": 2640.0,
                     "tick_size": 0.01, "tick_value": 1.0, "vol_min": 0.01, "vol_max": 100, "vol_step": 0.01}
        st, body = procesar_auth(con_lotes, {"Authorization": "Bearer MTB-BUENO"})
        assert st == 200 and body["lotes"] == 0.10 and body["viable"], body

        # el alumno elige su riesgo (antes se recortaba al 2 %): $10,000 × 5% / $1,000 = 0.50; con >= $300 ya no hay techo: 20% → 2.00
        st, body = procesar_auth({**con_lotes, "riesgo_pct": 5.0}, {"Authorization": "Bearer MTB-BUENO"})
        assert st == 200 and body["lotes"] == 0.50, body
        st, body = procesar_auth({**con_lotes, "riesgo_pct": 20.0}, {"Authorization": "Bearer MTB-BUENO"})
        assert st == 200 and body["lotes"] == 2.00, body

        # $50 con oro (SL $10 = $1,000 por lote): el lote minimo arriesgaria 20 % > techo 10 % -> no viable, pide $100
        st, body = procesar_auth({**con_lotes, "balance": 50}, {"Authorization": "Bearer MTB-BUENO"})
        assert st == 200 and body["lotes"] == 0.0 and not body["viable"] and body["capital_minimo"] > 50, body
        # $50 con EURUSD, SL 30 pips ($300 por lote): lote minimo = $3 = 6 % -> viable (se opera desde $50)
        eur = {**con_lotes, "balance": 50, "entrada": 1.1050, "stop": 1.1020, "tick_size": 0.00001}
        st, body = procesar_auth(eur, {"Authorization": "Bearer MTB-BUENO"})
        assert st == 200 and body["viable"] and body["lotes"] == 0.01, body
        # el alumno fija su tope en 3 %: ese lote minimo ya no cabe
        st, body = procesar_auth({**eur, "riesgo_max_pct": 3.0}, {"Authorization": "Bearer MTB-BUENO"})
        assert st == 200 and not body["viable"], body

        os.environ.pop("MTB_SERVICE_KEY", None)
        assert gate_setups({}, {}) is None  # transición: abierto sin clave configurada
        os.environ["MTB_SERVICE_KEY"] = "svc"
        assert gate_setups({}, {})[0] == 401
        assert gate_setups({}, {"X-MTB-Service-Key": "svc"}) is None
        assert gate_setups(base, {"Authorization": "Bearer MTB-MALO"})[0] == 403
        assert gate_setups(base, {"Authorization": "Bearer MTB-BUENO"}) is None

        os.environ.pop("MTB_ADMIN_KEY", None)
        assert procesar_admin("GET", {}, {})[0] == 503
        os.environ["MTB_ADMIN_KEY"] = "adm"
        assert procesar_admin("GET", {}, {"X-Admin-Key": "otra"})[0] == 401

        import sys as _s
        import types as _t
        llamadas = []
        falso = _t.SimpleNamespace(
            liberar=lambda i: llamadas.append(("liberar", i)),
            emitir=lambda c, cu, t, r, d: (llamadas.append(("emitir", cu)) or ("MTB-T", {"id": 1})),
        )
        previos = {k: _s.modules.get(k) for k in ("persistencia", "persistencia.licencias", "persistencia.membresias")}
        _s.modules["persistencia"] = _t.SimpleNamespace(licencias=falso)
        _s.modules["persistencia.licencias"] = falso
        try:
            h = {"X-Admin-Key": "adm"}
            # listado admin: cada licencia trae los robots que su alumno ya bajó (en el modo de la licencia)
            falso.estado_panel = lambda: {"licencias": [
                {"id": 1, "tipo": "demo", "correo": "Ana@x.com"}, {"id": 2, "tipo": "vip", "correo": "ana@x.com"},
                {"id": 3, "tipo": "real", "correo": None}, {"id": 4, "tipo": "real", "correo": None}], "eventos": []}
            bajadas = [{"correo": "ana@x.com", "modo": "demo", "simbolo": "XAUUSD", "temporalidad": "Swing (S)", "creada_en": "2026-10-02"},
                       {"correo": "ana@x.com", "modo": "real", "simbolo": "US30", "temporalidad": "Intraday 4H", "creada_en": "2026-10-01"},
                       {"correo": "otro@x.com", "modo": "demo", "simbolo": "EURUSD", "temporalidad": "Intraday 1H", "creada_en": "2026-10-01"}]
            del_admin = [{"licencia_id": 3, "simbolo": "XAUUSD", "temporalidad": "Swing (S)", "creada_en": "2026-10-06"},
                         {"licencia_id": 2, "simbolo": "US30", "temporalidad": "Intraday 4H", "creada_en": "2026-10-05"},
                         {"licencia_id": 2, "simbolo": "BTCUSD", "temporalidad": "Intraday D", "creada_en": "2026-09-30"}]
            pedidos_correos, pedidos_ids = [], []
            falso.robots_de_licencias = lambda ids: (pedidos_ids.append(sorted(ids)), del_admin)[1]
            _s.modules["persistencia"].membresias = _t.SimpleNamespace(
                robots_de_correos=lambda cs: (pedidos_correos.append(sorted(c for c in cs if c)), bajadas)[1])
            _s.modules["persistencia.membresias"] = _s.modules["persistencia"].membresias
            st, est = procesar_admin("GET", {}, h)
            r = {l["id"]: [x["etiqueta"] for x in l["robots"]] for l in est["licencias"]}
            assert st == 200 and r[1] == ["Oro (XAUUSD) · Swing (S)"], r
            # licencia de admin sin correo (el caso de prod): lo que el admin ya bajó para ella
            assert r[3] == ["Oro (XAUUSD) · Swing (S)"] and r[4] == [], r
            # se juntan admin + ficha, sin repetir, más reciente primero
            assert r[2] == ["Dow Jones 30 (US30) · Intraday 4H", "Bitcoin (BTCUSD) · Intraday D"], r
            assert pedidos_correos == [["Ana@x.com", "ana@x.com"]] and pedidos_ids == [[1, 2, 3, 4]]  # una consulta c/u
            _s.modules["persistencia"].membresias = _t.SimpleNamespace(
                robots_de_correos=lambda cs: (_ for _ in ()).throw(RuntimeError("BD caída")))
            _s.modules["persistencia.membresias"] = _s.modules["persistencia"].membresias
            assert [x["simbolo"] for x in procesar_admin("GET", {}, h)[1]["licencias"][2]["robots"]] == ["XAUUSD"]
            falso.robots_de_licencias = lambda ids: (_ for _ in ()).throw(RuntimeError("BD caída"))
            assert all(l["robots"] == [] for l in procesar_admin("GET", {}, h)[1]["licencias"])  # el panel no se cae
            assert procesar_admin("POST", {"accion": "liberar", "id": 7}, h) == (200, {"ok": True})
            assert procesar_admin("POST", {"accion": "emitir", "cliente": "x", "cuenta": "", "tipo": "demo", "robot": "r"}, h)[0] == 200
            assert llamadas == [("liberar", 7), ("emitir", None)], llamadas

            # robot personalizado: regenera el token y lo manda al compilador
            falso.token_de_licencia = lambda i: "MTB-ABCDE-FGHJK-LMNPQ-RS234"
            falso.cuenta_de_licencia = lambda i: 108460538
            anotados = []
            falso.registrar_robot = lambda i, s, t: anotados.append((i, s, t))
            enviados = []
            global _pedir_compilacion
            original_pedir = _pedir_compilacion
            _pedir_compilacion = lambda url, clave, token, presets=None: (enviados.append((url, clave, token, presets)) or (b"EX5", False))
            listo = {"simbolo": "XAUUSD", "temporalidad": "Swing (S)"}
            try:
                os.environ.pop("COMPILADOR_URL", None)
                assert procesar_robot({"id": "3", **listo}, h)[0] == 503
                os.environ["COMPILADOR_URL"], os.environ["COMPILADOR_KEY"] = "https://c/compilar", "ck"
                # nunca un robot sin configurar: id solo, o presets vacios → 400 claro, sin llamar al compilador
                for sin in ({}, {"simbolo": "", "temporalidad": ""}, {"simbolo": "XAUUSD", "temporalidad": ""},
                            {"simbolo": None, "temporalidad": "Swing (S)"}):
                    st, cuerpo = procesar_robot({"id": "3", **sin}, h)
                    assert st == 400 and cuerpo == {"error": ERROR_SIN_PRESETS}, (sin, st, cuerpo)
                assert compilar_robot(3) == (400, {"error": ERROR_SIN_PRESETS})
                assert "activo y la temporalidad" in ERROR_SIN_PRESETS
                assert enviados == [], enviados
                assert procesar_robot({"id": "3", **listo}, {"X-Admin-Key": "mala"})[0] == 401
                # compilador viejo (sin la marca X-Compilador-Presets): el .ex5 que ignoro los presets no sale
                st, cuerpo = procesar_robot({"id": "3", **listo}, h)
                assert (st, cuerpo) == (503, {"error": "generador_actualizando"}), (st, cuerpo)
                assert enviados == [("https://c/compilar", "ck", "MTB-ABCDE-FGHJK-LMNPQ-RS234", listo)], enviados
                # presets: sin la marca X-Compilador-Presets el .ex5 no se entrega
                p = {"simbolo": "XAUUSD", "temporalidad": "Intraday 1H", "capital": 1000.0}
                assert compilar_token("MTB-T", p) == (503, {"error": "generador_actualizando"})
                assert procesar_robot({"id": "3", "simbolo": "XAUUSD", "temporalidad": "Swing (S)"}, h) == \
                    (503, {"error": "generador_actualizando"})  # VPS con el compilador viejo

                _pedir_compilacion = lambda url, clave, token, presets=None: (enviados.append(presets) or (b"EX5P", True))
                assert compilar_token("MTB-T", p) == (200, b"EX5P")
                # preset master: un compilador que no lo conoce (sin la marca X-Compilador-Master) no entrega nada
                pm = {**p, "master": True}
                _pedir_compilacion = lambda url, clave, token, presets=None: (b"EX5M", True, False)
                assert compilar_token("MTB-T", pm) == (503, {"error": "generador_actualizando"})
                _pedir_compilacion = lambda url, clave, token, presets=None: (b"EX5M", True, True)
                assert compilar_token("MTB-T", pm) == (200, b"EX5M")
                _pedir_compilacion = lambda url, clave, token, presets=None: (b"EX5N", True, False)
                assert compilar_token("MTB-T", p) == (200, b"EX5N")  # sin master pedido, la marca no importa
                _pedir_compilacion = lambda url, clave, token, presets=None: (enviados.append(presets) or (b"EX5P", True))

                # listo para arrastrar: simbolo + temporalidad viajan al compilador, capital NO
                # (InpCapital se queda en 0 = balance de la cuenta) y el nombre identifica el terminal
                enviados.clear()
                assert anotados == []  # 400, 401 y compilador viejo: no se anota nada
                st, cuerpo = procesar_robot({"id": "3", "simbolo": "XAUUSD", "temporalidad": "Swing (S)"}, h)
                assert st == 200 and cuerpo == {"ex5": b"EX5P", "nombre": "MTB_108460538_XAUUSD_SwingS.ex5"}, cuerpo
                assert enviados == [{"simbolo": "XAUUSD", "temporalidad": "Swing (S)"}], enviados
                assert anotados == [(3, "XAUUSD", "Swing (S)")], anotados  # por licencia, no en descargas (limites)
                falso.registrar_robot = lambda i, s, t: (_ for _ in ()).throw(RuntimeError("BD caída"))
                assert procesar_robot({"id": "3", "simbolo": "XAUUSD", "temporalidad": "Swing (S)"}, h)[0] == 200
                falso.registrar_robot = lambda i, s, t: anotados.append((i, s, t))

                # presets a medias o fuera del catalogo: 400 antes de tocar el compilador
                enviados.clear()
                for malo in ({}, {"simbolo": "XAUUSD"}, {"temporalidad": "Swing (S)"}, {"simbolo": "GOLD", "temporalidad": "Swing (S)"},
                             {"simbolo": "XAUUSD", "temporalidad": "Swing"}, {"simbolo": 'XAUUSD"', "temporalidad": "Swing (S)"}):
                    assert procesar_robot({"id": "3", **malo}, h)[0] == 400, malo
                assert enviados == [], enviados

                # sin cuenta amarrada el nombre cae a MTB_lic<id>; si la BD falla, igual se entrega
                falso.cuenta_de_licencia = lambda i: None
                assert procesar_robot({"id": "3", "simbolo": "US100", "temporalidad": "Scalping 15m"}, h)[1]["nombre"] \
                    == "MTB_lic3_US100_Scalping15m.ex5"
                falso.cuenta_de_licencia = lambda i: (_ for _ in ()).throw(RuntimeError("BD caída"))
                assert procesar_robot({"id": "7", **listo}, h)[1]["nombre"] == "MTB_lic7_XAUUSD_SwingS.ex5"
                falso.cuenta_de_licencia = lambda i: 108460538

                # el nombre nunca arrastra caracteres raros al Content-Disposition
                assert nombre_ex5('3"; x', '1"; x') == "MTB_1x.ex5"
                for t, esperado in (("Swing (M)", "SwingM"), ("Intraday 4H", "Intraday4H"), ("Intraday D", "IntradayD")):
                    assert nombre_ex5(3, 1, "EURUSD", t) == f"MTB_1_EURUSD_{esperado}.ex5"
            finally:
                _pedir_compilacion = original_pedir
                os.environ.pop("COMPILADOR_URL", None)
                os.environ.pop("COMPILADOR_KEY", None)
        finally:
            for k, v in previos.items():
                if v is None:
                    _s.modules.pop(k, None)
                else:
                    _s.modules[k] = v
    finally:
        _verificar = original
        os.environ.pop("MTB_SERVICE_KEY", None)
        os.environ.pop("MTB_ADMIN_KEY", None)

    # el selector del panel admin tiene que ofrecer exactamente el catalogo que acepta el compilador
    import re as _re
    from pathlib import Path as _P

    from compilador import SIMBOLOS, TF_POR_TEMPORALIDAD

    html = (_P(__file__).resolve().parent.parent / "public" / "master.html").read_text(encoding="utf-8")
    def _lista(nombre):
        bloque = _re.search(rf"var {nombre} = \[(.*?)\];", html, _re.S)
        assert bloque, f"public/master.html ya no define var {nombre}"
        return _re.findall(r"'([^']*)'", bloque.group(1))
    assert _lista("MTB_SIMBOLOS") == list(SIMBOLOS), _lista("MTB_SIMBOLOS")
    assert _lista("MTB_TEMPORALIDADES") == list(TF_POR_TEMPORALIDAD), _lista("MTB_TEMPORALIDADES")
    # el modal Robot ofrece primero los robots ya grabados (un clic) y deja los selectores tras "Otro activo"
    assert "lic.robots" in html and "data-grabado" in html and ">Otro activo<" in html and "robotSin" not in html
    print("api.licencias.demo() OK")


if __name__ == "__main__":
    demo()
