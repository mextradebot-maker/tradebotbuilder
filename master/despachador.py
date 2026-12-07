"""Despachador del Master Trader: recibe oportunidades (setups confirmados del motor SMC), busca los robots VIVOS y
ACTIVADOS de ese activo y temporalidad, y les entrega una orden cuando el robot pregunta (pulso cada pocos segundos).

El robot MQL5 no puede recibir mensajes: pregunta. En cada pulso manda su estado (balance, equity, resultado del dia,
racha, specs del simbolo) y las confirmaciones de lo que hizo con la orden anterior; el servidor responde con a lo mas
UNA orden (ya con lotes y pasada por la compuerta) o ninguna. Toda orden lleva un orden_id: entregarla dos veces no la
duplica (el robot la ignora si ya la tiene) y una orden no confirmada se reentrega hasta que expire.

Persistencia detras de un `repo` (RepoPg en produccion, MemRepo en las pruebas): la logica no toca SQL.
"""
import json
import uuid
from datetime import date, datetime, timedelta, timezone

from master import riesgo as compuerta

TTL_ORDEN_S = 300   # cierres y entradas a mercado (swing express): se vuelven a emitir si caducan
# Vida de una orden de ENTRADA hasta que el robot la recoge. 5 min era menos que una caida del API: el 16 y el 19 nov 2026 el API
# respondio HTTP 503 ~5 min justo despues de crear la orden (el robot lo registra en su log) y la orden expiro sin entregarse.
# Cuanto mas lenta la vela, mas margen: el robot pone su orden pendiente al precio de entrada, no a mercado.
TTL_ORDEN_POR_TF = {"Scalping 15m": 1200, "Scalping 30m": 2400, "Intraday 1H": 3600}   # 20 min / 40 min / 1 h
TTL_ORDEN_DEFAULT_S = 7200                                                              # 4H, diario y swing: 2 h
VIVO_S = 30         # un robot que no pregunta en 30 s no cuenta como vivo
TF_SWING = ("Swing (S)", "Swing (M)")


def ttl_orden_s(temporalidad: str) -> int:
    return TTL_ORDEN_POR_TF.get(temporalidad, TTL_ORDEN_DEFAULT_S)
PCT_MAX = 2.0       # riesgo por operacion por defecto (%) cuando el robot no manda el suyo; el alumno puede pedir mas (hasta conectividad.riesgo.PCT_ABS_MAX)


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def clave_oportunidad(s: dict) -> str:
    return f"{s['direccion']}|{float(s['entrada']):.8g}|{float(s['stop']):.8g}"


MAX_EDAD_VELAS = 20      # misma caducidad que la orden pendiente del EA (InpVelasExpiracion): velas desde que el setup fue conocido
MAX_DISTANCIA_R = 3.0    # entrada a mas de 3 veces el riesgo del propio setup (|entrada-stop|) del precio actual: casi nunca se llena
# (medido nov 2026 en 154 setups: se llena 72 % a <1 R, ~22 % a 1-3 R, 13 % a 3-5 R, 3 % a >5 R; un % fijo no sirve: en swing mensual
# lo normal es nacer a 10-50 %, en 15m a 0.2 %)
# Antiguedad maxima de la ZONA (velas desde indice_confirmacion), no desde que se hizo operable. Tope de seguridad por criterio
# (la distancia en R hace el trabajo fino; la muestra de swing es chica). Temporalidad sin entrada: sin tope de zona.
# En swing el riesgo del setup es enorme (~12 %), asi que 3 R deja pasar entradas a 25-30 % del precio, que no se llenan: tope en % solo ahi.
MAX_DISTANCIA_PCT_SWING = 15.0
MAX_AVANCE_TP = 0.5      # el precio ya recorrio >= 50 % del camino entrada→objetivo: la ganancia que queda no paga el riesgo (JP225 Diario, 6 dic 2026: 59 %, R:R real 0.49)
MAX_ZONA_VELAS = {"Scalping 15m": 40, "Scalping 30m": 40, "Intraday 1H": 40, "Intraday 4H": 60, "Intraday D": 60,
                  "Swing (S)": 26, "Swing (M)": 12}


def motivo_descarte(s: dict, velas, ref_cierre, temporalidad: str | None = None) -> str | None:
    """Por que un setup NO sirve para operar: "solo_compras" (venta en Swing), "resuelto" (ya llenado, cancelado o expirado), "edad" (conocido hace mas de
    MAX_EDAD_VELAS velas), "zona_vieja" (zona confirmada hace mas de MAX_ZONA_VELAS[temporalidad] velas), "distancia" (entrada a
    mas de MAX_DISTANCIA_R veces su riesgo del precio actual) o None si sirve.
    Es LA regla de vigencia: la usan el despachador (robots) y api/reporte.py (Telegram), para que ambos vean lo mismo.
    Sin velas / ref_cierre / temporalidad no filtra por ese dato."""
    if temporalidad in ("Swing (S)", "Swing (M)") and s.get("direccion") in ("short", "venta"):
        return "solo_compras"  # regla de negocio: Swing solo se opera en compra (antes vivia solo en T-04 de n8n; el despachador no la tenia)
    if s.get("resultado", "sin_llenar") != "sin_llenar":
        return "resuelto"  # el motor ya los quita de setups_confirmados; por si algun dia llega uno
    idx = s.get("indice_conocido", s.get("indice_confirmacion"))
    if velas and idx is not None and velas - 1 - int(idx) > MAX_EDAD_VELAS:
        return "edad"
    tope = MAX_ZONA_VELAS.get(temporalidad)
    if velas and tope and s.get("indice_confirmacion") is not None and velas - 1 - int(s["indice_confirmacion"]) > tope:
        return "zona_vieja"
    if (ref_cierre and s.get("entrada") and temporalidad in ("Swing (S)", "Swing (M)")
            and abs(float(s["entrada"]) - float(ref_cierre)) / float(ref_cierre) * 100 > MAX_DISTANCIA_PCT_SWING):
        return "distancia"
    riesgo = abs(float(s["entrada"]) - float(s["stop"])) if s.get("entrada") and s.get("stop") else 0
    if ref_cierre and riesgo and abs(float(s["entrada"]) - float(ref_cierre)) / riesgo > MAX_DISTANCIA_R:
        return "distancia"
    if ref_cierre and s.get("entrada") and s.get("tp") is not None:  # "corrido": el precio ya recorrio buena parte del camino entrada→objetivo
        e, tp, p = float(s["entrada"]), float(s["tp"]), float(ref_cierre)
        if tp != e and (p - e) / (tp - e) >= MAX_AVANCE_TP:
            return "corrido"
    return None


def vigentes(confirmados: list[dict], velas, ref_cierre, temporalidad: str | None = None) -> list[dict]:
    """Los setups que pasan motivo_descarte (camino automatico de refresco.py y reporte diario)."""
    return [s for s in confirmados if motivo_descarte(s, velas, ref_cierre, temporalidad) is None]


def recibir_oportunidades(repo, simbolo: str, temporalidad: str, confirmados: list[dict],
                          ref_ts=None, ref_cierre=None, ahora: datetime | None = None) -> dict:
    """Crea una orden pendiente por cada robot activado de ese activo/temporalidad para el ULTIMO setup confirmado
    (el mismo que toma el EA hoy). Repetir la misma oportunidad no crea nada nuevo."""
    ahora = ahora or _ahora()
    if not confirmados:
        return {"ordenes": 0, "robots": 0}
    s = confirmados[-1]
    if s.get("direccion") not in ("long", "short") or not s.get("entrada") or not s.get("stop"):
        return {"ordenes": 0, "robots": 0, "error": "setup incompleto"}
    clave = clave_oportunidad(s)
    robots = repo.robots_activados(simbolo, temporalidad)
    nuevas = 0
    for r in robots:
        if repo.crear_orden({
                "orden_id": "M" + uuid.uuid4().hex[:14], "licencia_id": r["licencia_id"], "cuenta": r.get("cuenta"),
                "simbolo": simbolo, "temporalidad": temporalidad, "direccion": s["direccion"],
                "entrada": float(s["entrada"]), "stop": float(s["stop"]), "tp": float(s["tp"]) if s.get("tp") else None,
                "clave": clave, "ref_ts": ref_ts, "ref_cierre": ref_cierre,
                "expira_en": ahora + timedelta(seconds=ttl_orden_s(temporalidad))}):
            nuevas += 1
    return {"ordenes": nuevas, "robots": len(robots)}


def recibir_tendencia_swing_express(repo, simbolo: str, temporalidad: str, direccion: str,
                                     ref_cierre: float | None, ahora: datetime | None = None) -> dict:
    """Swing Express no usa setups del motor SMC: abre/cierra segun la tendencia que manda refresco.py.
    'compra' abre (si no hay ya posicion o algo en vuelo); 'venta' cierra (si hay posicion); cualquier otro valor no hace nada."""
    ahora = ahora or _ahora()
    if ref_cierre is None:
        return {"aperturas": 0, "cierres": 0, "robots": 0}
    robots = repo.robots_swing_express(simbolo, temporalidad)
    aperturas = cierres = 0
    for r in robots:
        if direccion == "compra":
            if r["posicion_abierta"] or repo.orden_para_entregar(r["licencia_id"], simbolo, temporalidad, ahora) is not None:
                continue
            if repo.crear_orden({
                    "orden_id": "M" + uuid.uuid4().hex[:14], "licencia_id": r["licencia_id"], "cuenta": r.get("cuenta"),
                    "simbolo": simbolo, "temporalidad": temporalidad, "direccion": "long",
                    "entrada": float(ref_cierre), "stop": float(ref_cierre), "tp": None, "estrategia": "swing_express",
                    "clave": f"swing_express|{int(ahora.timestamp())}", "ref_ts": None, "ref_cierre": ref_cierre,
                    "expira_en": ahora + timedelta(seconds=TTL_ORDEN_S)}):
                aperturas += 1
        elif direccion == "venta":
            if not r["posicion_abierta"]:
                continue
            if ordenar_cierre(repo, r["licencia_id"], simbolo, temporalidad,
                               "Swing Express: tendencia cambió a venta", ahora) is not None:
                cierres += 1
        # cualquier otro valor de direccion ("sin_definir", etc.): no-op, el robot se cuenta pero no se toca
    return {"aperturas": aperturas, "cierres": cierres, "robots": len(robots)}


TF_VELA_MEDIANOCHE = "Diario"
VELA_MEDIANOCHE_STOP_PCT = 0.98   # stop de emergencia de la regla (spec Sec. 2): 2 % bajo la entrada, no es gestion de riesgo
VELA_MEDIANOCHE_CIERRE_HORAS = 7


def estrategia_por_defecto(temporalidad: str, estrategia: str | None) -> str | None:
    """"Diario" es exclusiva de Vela de Medianoche: un robot en esa temporalidad que nadie etiqueto explicitamente
    (activacion por Telegram, primer pulso) es vela_medianoche. Para el resto, None = la regla de siempre."""
    return estrategia or ("vela_medianoche" if temporalidad == TF_VELA_MEDIANOCHE else None)


def recibir_candidato_vela_medianoche(repo, simbolo: str, pdh: float, dia_anterior: date, ventana_hasta: datetime,
                                       ahora: datetime | None = None) -> dict:
    """Vela de Medianoche: una orden larga diaria por robot activado, entrada en el PDH (maximo del dia anterior) con
    stop al 2 % debajo. El cierre no es por tendencia (eso es Swing Express) sino por tiempo, ver pulso(). Repetir el
    mismo dia_anterior no crea una segunda orden (clave = vela_medianoche|dia_anterior).

    La orden vive hasta ventana_hasta (09:00 Barcelona), no los 5 min de TTL_ORDEN_S: si el robot no pulsa a tiempo
    (VPS o MT5 reiniciando) la recoge despues, en vez de perder el dia (la clave impide recrearla).
    Con la ventana ya cerrada no se crea nada: no se gasta la clave del dia en una orden que el broker rechazaria."""
    ahora = ahora or _ahora()
    if ventana_hasta <= ahora:
        return {"aperturas": 0, "robots": 0}
    robots = repo.robots_vela_medianoche(simbolo, TF_VELA_MEDIANOCHE)
    clave = f"vela_medianoche|{dia_anterior}"
    aperturas = 0
    for r in robots:
        if r["posicion_abierta"] or repo.orden_para_entregar(r["licencia_id"], simbolo, TF_VELA_MEDIANOCHE, ahora) is not None:
            continue
        if repo.crear_orden({
                "orden_id": "M" + uuid.uuid4().hex[:14], "licencia_id": r["licencia_id"], "cuenta": r.get("cuenta"),
                "simbolo": simbolo, "temporalidad": TF_VELA_MEDIANOCHE, "direccion": "long",
                "entrada": float(pdh), "stop": float(pdh) * VELA_MEDIANOCHE_STOP_PCT, "tp": None,
                "estrategia": "vela_medianoche", "clave": clave, "ref_ts": None, "ref_cierre": pdh,
                "expira_en": ventana_hasta}):
            aperturas += 1
    return {"aperturas": aperturas, "robots": len(robots)}


def _tope(est: dict, temporalidad: str, riesgo_pct: float) -> float:
    """Tope de riesgo (fraccion) de ESTE robot: lo que el alumno fijo (`riesgo_max_pct` en el pulso, opcional) o el de la regla,
    que sube con poco capital (< $300) y con el riesgo que el alumno pidio. Ver conectividad.riesgo.tope_riesgo."""
    from conectividad.riesgo import tope_riesgo
    rm = est.get("riesgo_max_pct")
    return tope_riesgo(temporalidad, float(est["balance"]), riesgo_pct / 100.0, None if rm in (None, "") else float(rm) / 100.0)


def _lotes(est: dict, orden: dict, riesgo_pct: float) -> tuple[float, str]:
    from conectividad.riesgo import dimensionar
    costo = abs(orden["entrada"] - orden["stop"]) / float(est["tick_size"]) * float(est["tick_value"])
    # adaptable al capital: si el lote minimo no cabe en el riesgo pedido, sube hasta el tope (2 % con SL, 3 % swing; hasta 10 % con
    # menos de $300 o si el alumno lo pidio) -- asi un robot opera desde $50 sin un capital minimo fijo
    lot = dimensionar(float(est["balance"]), riesgo_pct / 100.0, costo,
                      float(est["vol_min"]), float(est["vol_max"]), float(est["vol_step"]),
                      pct_tope=_tope(est, orden["temporalidad"], riesgo_pct))
    return (lot.lotes, "") if lot.viable else (0.0, lot.motivo or "capital insuficiente para el lote minimo")


# Entrada A MERCADO (25 nov 2026): en Diario la orden limite se llenaba ~18 % y perdia los movimientos que no retroceden; a mercado, con el
# mismo stop y TP, la simulacion da +25 R en 168 operaciones (limite: +17 R en 32), positivo en las dos mitades de los datos.
# El robot ajusta los lotes para que el riesgo en $ sea el planeado aunque el precio ya se haya movido de la entrada del setup.
ENTRADA_A_MERCADO = ("Intraday D",)


def modo_entrada(estrategia, temporalidad) -> str:
    """'mercado' | 'limite'. Swing Express y Vela de Medianoche tienen su propia mecanica; Swing (S)/(M) siguen en limite."""
    return "mercado" if temporalidad in ENTRADA_A_MERCADO and estrategia in (None, "", "estructural") else "limite"


def _publica(o: dict, temporalidad=None) -> dict:
    pub = {k: o.get(k) for k in ("orden_id", "direccion", "entrada", "stop", "tp", "lotes", "ref_ts", "ref_cierre", "estrategia")}
    pub["modo_entrada"] = modo_entrada(o.get("estrategia"), temporalidad or o.get("temporalidad"))
    return pub


def ordenar_cierre(repo, licencia_id: int, simbolo: str, temporalidad: str, motivo: str,
                   ahora: datetime | None = None) -> dict | None:
    """Pide al robot que cierre todo lo suyo (posiciones y ordenes pendientes) en su proximo pulso.
    None si ya hay un cierre pendiente. Salir siempre debe ser posible: no pasa por la compuerta."""
    ahora = ahora or _ahora()
    c = {"cierre_id": "C" + uuid.uuid4().hex[:14], "licencia_id": licencia_id, "simbolo": simbolo,
         "temporalidad": temporalidad, "motivo": motivo[:200], "expira_en": ahora + timedelta(seconds=TTL_ORDEN_S)}
    return c if repo.crear_cierre(c) else None


def _abierto(simbolo: str, ahora: datetime) -> bool:
    """Mercado abierto segun master/calendario.py; un simbolo sin calendario no se bloquea."""
    from master.calendario import abierto
    try:
        return abierto(simbolo, ahora)
    except ValueError:
        return True


def pulso(repo, licencia_id: int, cuenta: int, simbolo: str, temporalidad: str, est: dict,
          acks: list[dict] | None = None, habilitado: bool = True, ahora: datetime | None = None,
          cfg: dict | None = None, cierre_auto: bool = False) -> dict:
    """Un pulso del robot. -> {"orden": {...}|None, "cierre": {...}|None, "estado": "...", "motivos": [...]}

    cierre_auto: con un freno duro activo en la cuenta (drawdown o racha), el Master pide cerrar lo abierto."""
    ahora = ahora or _ahora()
    repo.upsert_robot(licencia_id, simbolo, temporalidad, cuenta, est, ahora)
    for a in acks or []:
        repo.aplicar_ack(licencia_id, a)
    repo.expirar(ahora)
    robot = repo.robot(licencia_id, simbolo, temporalidad)
    if not habilitado or not robot or not robot["activo"]:
        return {"orden": None, "cierre": None, "estado": "sin_activar" if habilitado else "master_apagado", "motivos": []}

    posiciones = int(est.get("posiciones") or 0)
    pendientes = int(est.get("pendientes") or 0)
    if robot.get("estrategia") == "vela_medianoche":
        # El ack "colocada" solo dice que el BUY STOP existe en el broker; la posicion nace cuando se llena, y eso
        # solo se ve aqui: posiciones pasa de 0 a 1. Desde ese pulso corre el reloj de las 7 h.
        if posiciones > 0 and not robot.get("posicion_abierta_en"):
            repo.marcar_posicion_abierta(licencia_id, simbolo, temporalidad, ahora)
            robot = {**robot, "posicion_abierta": True, "posicion_abierta_en": ahora}
        # Sin posicion NI orden pendiente (stop de emergencia, cierre manual, BUY STOP vencido): nada que contar.
        # Con el BUY STOP aun esperando (pendientes > 0), posiciones == 0 es lo normal: no se toca nada.
        elif posiciones == 0 and pendientes == 0 and (robot.get("posicion_abierta") or robot.get("posicion_abierta_en")):
            repo.reconciliar_posicion(licencia_id, simbolo, temporalidad)
            robot = {**robot, "posicion_abierta": False, "posicion_abierta_en": None}
    # Swing Express: si el EA ya no reporta ninguna posicion (cierre forzado -3%, cierre manual) pero el repo la
    # seguia marcando abierta, se corrige aqui -- sin esto el robot nunca volveria a entrar aunque la tendencia siga
    # alcista (recibir_tendencia_swing_express no abre con posicion_abierta=True). Entra a mercado: nunca hay pendiente.
    elif robot.get("estrategia") == "swing_express" and robot.get("posicion_abierta") and posiciones == 0:
        repo.reconciliar_posicion(licencia_id, simbolo, temporalidad)

    c = repo.cuenta(cuenta) or {"pico_equity": 0.0, "halt": None}
    pico = max(float(c.get("pico_equity") or 0), float(est.get("equity") or 0))
    est = {**est, "pico_equity": pico, "halt": c.get("halt")}

    # cierre ordenado: tiene prioridad sobre cualquier orden nueva (los cierres nunca se bloquean)
    cierre = repo.cierre_pendiente(licencia_id, simbolo, temporalidad, ahora)
    if cierre is None and cierre_auto and c.get("halt") and (posiciones > 0 or pendientes):
        cierre = ordenar_cierre(repo, licencia_id, simbolo, temporalidad, "FRENO de la cuenta: " + str(c["halt"]), ahora)
    # el cierre a las 7 h es la regla de salida de la estrategia, no un freno opcional: no depende de cierre_auto
    if cierre is None and robot.get("estrategia") == "vela_medianoche" and robot.get("posicion_abierta_en") \
            and ahora - robot["posicion_abierta_en"] >= timedelta(hours=VELA_MEDIANOCHE_CIERRE_HORAS):
        cierre = ordenar_cierre(repo, licencia_id, simbolo, temporalidad,
                                "Vela de Medianoche: 7 horas desde la entrada", ahora)
    # Salida universal del Swing estructural (misma regla del coordinador para las cuentas demo, ahora tambien para los
    # robots de alumnos): el swing no lleva SL y solo compra; si el motor pasa la tendencia a "venta" con posicion abierta
    # (CHoCH inverso), se ordena cerrar. El robot reporta sus posiciones reales en cada pulso, asi que no hay estado que guardar.
    if cierre is None and posiciones > 0 and temporalidad in TF_SWING and robot.get("estrategia", "estructural") == "estructural" \
            and repo.tendencia(simbolo, temporalidad) == "venta":
        cierre = ordenar_cierre(repo, licencia_id, simbolo, temporalidad,
                                "Swing: CHoCH inverso (la tendencia cambio a venta)", ahora)
    if cierre:
        repo.guardar_cuenta(cuenta, pico, c.get("halt"))
        return {"orden": None, "cierre": {"cierre_id": cierre["cierre_id"], "motivo": cierre["motivo"]},
                "estado": "cierre", "motivos": []}

    orden = repo.orden_para_entregar(licencia_id, simbolo, temporalidad, ahora)
    if orden is not None and not _abierto(simbolo, ahora):  # no se manda senal con el mercado cerrado: espera la apertura o caduca
        repo.guardar_cuenta(cuenta, pico, c.get("halt"))
        return {"orden": None, "cierre": None, "estado": "mercado_cerrado",
                "motivos": [f"Mercado cerrado ({simbolo}): la orden espera la apertura"]}
    if orden is None:
        repo.guardar_cuenta(cuenta, pico, c.get("halt"))
        return {"orden": None, "cierre": None, "estado": "sin_orden", "motivos": []}

    if orden["estado"] == "entregada":   # ya calculada y entregada: se reentrega igual hasta que el robot confirme
        repo.guardar_cuenta(cuenta, pico, c.get("halt"))
        return {"orden": _publica(orden, temporalidad), "cierre": None, "estado": "reentrega", "motivos": []}

    from conectividad.riesgo import techo_pct
    base = min(float(est.get("riesgo_pct") or PCT_MAX), techo_pct(float(est["balance"])) * 100)  # el alumno elige su riesgo; sin techo con >= $300
    es_swing_express = orden.get("estrategia") == "swing_express"
    riesgo_pct_compuerta = 0.0 if es_swing_express else base
    # con poco capital el lote minimo arriesga mas que el 2 % nominal: el limite de riesgo abierto se escala (2 posiciones al tope)
    cfg = {"riesgo_abierto_max_pct": max(compuerta.CFG["riesgo_abierto_max_pct"], 2 * _tope(est, temporalidad, base) * 100), **(cfg or {})}
    rr = None
    if orden.get("tp") and orden["entrada"] != orden["stop"]:
        rr = abs(orden["tp"] - orden["entrada"]) / abs(orden["entrada"] - orden["stop"])
    v = compuerta.evaluar(est, riesgo_pct_compuerta, rr, cfg)
    repo.guardar_cuenta(cuenta, pico, v["halt"] or c.get("halt"))
    if not v["ok"]:
        repo.marcar(orden["orden_id"], "bloqueada", "; ".join(v["motivos"]))
        return {"orden": None, "cierre": None, "estado": "bloqueada", "motivos": v["motivos"]}
    # ponytail: lote fijo para swing_express (sin SL real que dimensionar); _lotes() para el resto
    lotes, motivo = (0.01, "") if es_swing_express else _lotes(est, orden, base * v["factor"])
    if lotes <= 0:
        repo.marcar(orden["orden_id"], "sin_lotes", motivo)
        return {"orden": None, "cierre": None, "estado": "sin_lotes", "motivos": [motivo]}
    orden = repo.marcar(orden["orden_id"], "entregada", None, lotes, ahora)
    return {"orden": _publica(orden, temporalidad), "cierre": None, "estado": "entregada", "motivos": []}


# --------------------------------------------------------------------------- repos
class MemRepo:
    """Repo en memoria: pruebas y demo."""

    def __init__(self, activados=()):
        self.robots, self.ordenes, self.cuentas, self.cierres, self.historial = {}, {}, {}, {}, []
        for lic, sim, tf, cuenta in activados:
            self.robots[(lic, sim, tf)] = {"licencia_id": lic, "cuenta": cuenta, "activo": True, "visto_en": None}

    def robots_activados(self, simbolo, tf):
        return [r for (_, s, t), r in self.robots.items()
                if s == simbolo and t == tf and r["activo"]
                and r.get("estrategia", "estructural") not in ("swing_express", "vela_medianoche")]

    def robots_swing_express(self, simbolo, tf):
        return [{"licencia_id": r["licencia_id"], "cuenta": r["cuenta"], "posicion_abierta": r.get("posicion_abierta", False)}
                for (_, s, t), r in self.robots.items()
                if s == simbolo and t == tf and r["activo"] and r.get("estrategia", "estructural") == "swing_express"]

    def robots_vela_medianoche(self, simbolo, tf):
        return [{"licencia_id": r["licencia_id"], "cuenta": r["cuenta"], "posicion_abierta": r.get("posicion_abierta", False),
                 "posicion_abierta_en": r.get("posicion_abierta_en")}
                for (_, s, t), r in self.robots.items()
                if s == simbolo and t == tf and r["activo"] and r.get("estrategia", "estructural") == "vela_medianoche"]

    def crear_orden(self, o):
        if any(x["licencia_id"] == o["licencia_id"] and x["clave"] == o["clave"] for x in self.ordenes.values()):
            return False
        self.ordenes[o["orden_id"]] = {**o, "estrategia": o.get("estrategia") or "estructural",
                                        "estado": "pendiente", "lotes": None, "motivo": None, "ticket": None}
        return True

    def upsert_robot(self, lic, sim, tf, cuenta, est, ahora):
        nuevo = {"licencia_id": lic, "cuenta": cuenta, "activo": False}
        e = estrategia_por_defecto(tf, None)
        if e:
            nuevo["estrategia"] = e
        r = self.robots.setdefault((lic, sim, tf), nuevo)
        r.update(cuenta=cuenta, visto_en=ahora, estado=est)

    def robot(self, lic, sim, tf):
        return self.robots.get((lic, sim, tf))

    def tendencia(self, sim, tf):
        return getattr(self, "tendencias", {}).get((sim, tf))

    def aplicar_ack(self, lic, a):
        if a.get("cierre_id"):
            c = self.cierres.get(a["cierre_id"])
            if c and c["licencia_id"] == lic:
                c["estado"] = "ejecutado" if a.get("estado") == "ejecutado" else "fallido"
                if c["estado"] == "ejecutado":
                    r = self.robots.get((lic, c["simbolo"], c["temporalidad"]))
                    if r:
                        r["posicion_abierta"] = False
                        r["posicion_abierta_en"] = None
                    # sin robot registrado no hay estrategia de referencia: no se agrega fila de historial para
                    # esa posicion (espejo del null-guard de RepoPg cuando no encuentra la ultima orden 'colocada').
                    if r:
                        for p in a.get("posiciones") or []:
                            self.historial.append({
                                "licencia_id": lic, "simbolo": c["simbolo"], "temporalidad": c["temporalidad"],
                                "estrategia": r.get("estrategia"), "ticket": p.get("ticket"),
                                "precio_cierre": p.get("precio_cierre"), "profit_usd": p.get("profit_usd"),
                                "razon_cierre": c["motivo"]})
            return
        o = self.ordenes.get(a.get("orden_id"))
        if o and o["licencia_id"] == lic:
            o["estado"] = "colocada" if a.get("estado") == "colocada" else "rechazada"
            o["ticket"], o["motivo"] = a.get("ticket"), a.get("motivo")
            # Swing Express entra a mercado: "colocada" = posicion abierta (el ack de cierre la pone en False).
            # Vela de Medianoche NO: "colocada" es solo el BUY STOP pendiente; la posicion la marca pulso() al llenarse.
            if o["estado"] == "colocada" and o.get("estrategia") == "swing_express":
                r = self.robots.get((lic, o["simbolo"], o["temporalidad"]))
                if r:
                    r["posicion_abierta"] = True

    def marcar_posicion_abierta(self, lic, sim, tf, ahora):
        """Vela de Medianoche: el BUY STOP se lleno (pulso() vio posiciones pasar de 0 a 1) -> arranca el reloj de 7 h."""
        r = self.robots.get((lic, sim, tf))
        if r:
            r["posicion_abierta"] = True
            r["posicion_abierta_en"] = ahora

    def crear_cierre(self, c):
        if any(x["licencia_id"] == c["licencia_id"] and x["simbolo"] == c["simbolo"] and x["temporalidad"] == c["temporalidad"]
               and x["estado"] == "pendiente" and x["expira_en"] > c["expira_en"] - timedelta(seconds=TTL_ORDEN_S)
               for x in self.cierres.values()):   # "ahora" = el de la creacion del nuevo (la prueba usa hora fija)
            return False
        self.cierres[c["cierre_id"]] = {**c, "estado": "pendiente"}
        return True

    def cierre_pendiente(self, lic, sim, tf, ahora):
        for c in self.cierres.values():
            if c["licencia_id"] == lic and c["simbolo"] == sim and c["temporalidad"] == tf \
                    and c["estado"] == "pendiente" and c["expira_en"] > ahora:
                return c
        return None

    def expirar(self, ahora):
        for o in self.ordenes.values():
            if o["estado"] in ("pendiente", "entregada") and o["expira_en"] <= ahora:
                o["estado"] = "expirada"

    def orden_para_entregar(self, lic, sim, tf, ahora):
        c = [o for o in self.ordenes.values() if o["licencia_id"] == lic and o["simbolo"] == sim and o["temporalidad"] == tf
             and o["estado"] in ("pendiente", "entregada") and o["expira_en"] > ahora]
        return min(c, key=lambda o: o["expira_en"]) if c else None

    def marcar(self, orden_id, estado, motivo=None, lotes=None, ahora=None):
        o = self.ordenes[orden_id]
        o["estado"], o["motivo"] = estado, motivo
        if lotes is not None:
            o["lotes"] = lotes
        return o

    def cuenta(self, cuenta):
        return self.cuentas.get(cuenta)

    def guardar_cuenta(self, cuenta, pico, halt):
        self.cuentas[cuenta] = {"pico_equity": pico, "halt": halt}

    def activar(self, lic, sim, tf, activo, estrategia=None):
        r = self.robots.setdefault((lic, sim, tf), {"licencia_id": lic, "cuenta": None, "activo": False})
        r["activo"] = bool(activo)
        estrategia = estrategia_por_defecto(tf, estrategia)
        if estrategia:
            r["estrategia"] = estrategia

    def reconciliar_posicion(self, lic, sim, tf):
        """Corrige posicion_abierta a False cuando el EA ya no reporta ninguna posicion (ver pulso()),
        aunque el cierre no haya pasado por ordenar_cierre/aplicar_ack (cierre forzado, manual, expiracion)."""
        r = self.robots.get((lic, sim, tf))
        if r:
            r["posicion_abierta"] = False
            r["posicion_abierta_en"] = None

    def registrar_autorizacion(self, lic, sim, tf, evento, chat_id, huella, ip, ua):
        self.autorizaciones = getattr(self, "autorizaciones", [])
        self.autorizaciones.append({"licencia_id": lic, "simbolo": sim, "temporalidad": tf, "evento": evento,
                                    "chat_id": chat_id, "texto_huella": huella, "ip": ip, "user_agent": ua})

    def ultima_autorizacion(self, lic, sim, tf):
        """Ultimo evento 'aceptada' / 'rechazada' de ese robot (None si nunca respondio)."""
        for a in reversed(getattr(self, "autorizaciones", [])):
            if (a["licencia_id"], a["simbolo"], a["temporalidad"]) == (lic, sim, tf) and a["evento"] != "solicitada" and a["chat_id"]:
                return a["evento"]
        return None


COLS_AUT = ("id", "registrada_en", "evento", "simbolo", "temporalidad", "alumno", "correo", "robot", "cuenta", "licencia_id",
            "chat_id", "texto_huella", "ip", "user_agent")


def filtros_autorizaciones(desde=None, hasta=None, usuario=None, nombre=None, activo=None, evento=None, **_) -> tuple[str, list]:
    """WHERE parametrizado del buscador (todo opcional, se combina con AND).
    desde/hasta: fecha AAAA-MM-DD (hasta incluye ese dia); usuario: parte del correo; nombre: parte del nombre del alumno o del robot;
    activo: simbolo exacto (GOLD, EURUSD...); evento: solicitada | aceptada | rechazada."""
    cond, p = [], []
    if desde:
        cond.append("registrada_en >= %s::date"); p.append(desde)
    if hasta:
        cond.append("registrada_en < (%s::date + 1)"); p.append(hasta)
    if usuario:
        cond.append("lower(correo) LIKE %s"); p.append(f"%{usuario.lower()}%")
    if nombre:
        cond.append("(alumno ILIKE %s OR robot ILIKE %s)"); p += [f"%{nombre}%"] * 2
    if activo:
        cond.append("upper(simbolo) = %s"); p.append(activo.upper())
    if evento:
        cond.append("evento = %s"); p.append(evento)
    return ("WHERE " + " AND ".join(cond) if cond else ""), p


def _filas_historial(lic, sim, tf, motivo, ult, posiciones):
    """Filas (en orden de columnas de master_historial, sin id/cerrada_en) a insertar para un cierre ejecutado.
    `ult` es la tupla (estrategia, direccion, lotes) de la ultima orden 'colocada' de esa licencia/simbolo/temporalidad,
    o None si no se encontro ninguna. Sin ella no hay valor para columnas NOT NULL (estrategia/direccion/lotes):
    devuelve [] en vez de filas con None, para no violar la restriccion al insertar."""
    if not ult:
        return []
    estrategia, direccion, lotes = ult
    return [(lic, sim, tf, estrategia, direccion, lotes, p.get("ticket"), p.get("precio_cierre"), p.get("profit_usd"), motivo)
            for p in posiciones or []]


class RepoPg:
    """Postgres (tablas master_* de persistencia/migraciones.py)."""

    def __init__(self):
        from persistencia.conexion import get_conn
        self._conn = get_conn

    def robots_activados(self, simbolo, tf):
        with self._conn() as c:
            filas = c.execute(
                """SELECT m.licencia_id, l.cuenta FROM master_robots m JOIN licencias l ON l.id = m.licencia_id
                   WHERE m.simbolo = %s AND m.temporalidad = %s AND m.activo AND l.revocada_en IS NULL
                     AND m.estrategia NOT IN ('swing_express', 'vela_medianoche')
                     AND (l.expira_en IS NULL OR l.expira_en > now())""", (simbolo, tf)).fetchall()
        return [{"licencia_id": f[0], "cuenta": f[1]} for f in filas]

    def robots_swing_express(self, simbolo, tf):
        with self._conn() as c:
            filas = c.execute(
                """SELECT m.licencia_id, l.cuenta, m.posicion_abierta FROM master_robots m JOIN licencias l ON l.id = m.licencia_id
                   WHERE m.simbolo = %s AND m.temporalidad = %s AND m.activo AND l.revocada_en IS NULL
                     AND m.estrategia = 'swing_express'
                     AND (l.expira_en IS NULL OR l.expira_en > now())""", (simbolo, tf)).fetchall()
        return [{"licencia_id": f[0], "cuenta": f[1], "posicion_abierta": f[2]} for f in filas]

    def robots_vela_medianoche(self, simbolo, tf):
        with self._conn() as c:
            filas = c.execute(
                """SELECT m.licencia_id, l.cuenta, m.posicion_abierta, m.posicion_abierta_en
                   FROM master_robots m JOIN licencias l ON l.id = m.licencia_id
                   WHERE m.simbolo = %s AND m.temporalidad = %s AND m.activo AND l.revocada_en IS NULL
                     AND m.estrategia = 'vela_medianoche'
                     AND (l.expira_en IS NULL OR l.expira_en > now())""", (simbolo, tf)).fetchall()
        return [{"licencia_id": f[0], "cuenta": f[1], "posicion_abierta": f[2], "posicion_abierta_en": f[3]} for f in filas]

    def crear_orden(self, o):
        o = {**o, "estrategia": o.get("estrategia") or "estructural"}
        with self._conn() as c:
            n = c.execute(
                """INSERT INTO master_ordenes (orden_id, licencia_id, cuenta, simbolo, temporalidad, direccion, entrada, stop, tp,
                       estrategia, clave, ref_ts, ref_cierre, expira_en)
                   VALUES (%(orden_id)s, %(licencia_id)s, %(cuenta)s, %(simbolo)s, %(temporalidad)s, %(direccion)s, %(entrada)s,
                       %(stop)s, %(tp)s, %(estrategia)s, %(clave)s, %(ref_ts)s, %(ref_cierre)s, %(expira_en)s)
                   ON CONFLICT (licencia_id, clave) DO NOTHING""", o).rowcount
        return n == 1

    def upsert_robot(self, lic, sim, tf, cuenta, est, ahora):
        resumen = {k: est.get(k) for k in ("balance", "equity", "pnl_hoy", "racha", "riesgo_abierto_pct", "posiciones", "version")}
        with self._conn() as c:
            # fila nueva: estrategia derivada de la temporalidad ("Diario" -> vela_medianoche); una existente no se toca
            c.execute(
                """INSERT INTO master_robots (licencia_id, simbolo, temporalidad, cuenta, visto_en, estado, estrategia)
                   VALUES (%s, %s, %s, %s, %s, %s, COALESCE(%s, 'estructural'))
                   ON CONFLICT (licencia_id, simbolo, temporalidad)
                   DO UPDATE SET cuenta = EXCLUDED.cuenta, visto_en = EXCLUDED.visto_en, estado = EXCLUDED.estado""",
                (lic, sim, tf, cuenta, ahora, json.dumps(resumen), estrategia_por_defecto(tf, None)))

    def robot(self, lic, sim, tf):
        with self._conn() as c:
            f = c.execute("""SELECT activo, estrategia, posicion_abierta, posicion_abierta_en FROM master_robots
                             WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s""", (lic, sim, tf)).fetchone()
        return {"activo": f[0], "estrategia": f[1], "posicion_abierta": f[2], "posicion_abierta_en": f[3]} if f else None

    def tendencia(self, sim, tf):
        """Ultima tendencia del motor ("compra"/"venta"/...) para ese activo y temporalidad, o None si no hay snapshot."""
        with self._conn() as c:
            f = c.execute("SELECT tendencia_actual FROM smc_snapshot WHERE simbolo = %s AND temporalidad = %s", (sim, tf)).fetchone()
        return f[0] if f else None

    def reconciliar_posicion(self, lic, sim, tf):
        """Corrige posicion_abierta a False cuando el EA ya no reporta ninguna posicion (ver pulso()),
        aunque el cierre no haya pasado por ordenar_cierre/aplicar_ack (cierre forzado, manual, expiracion).
        Tambien limpia posicion_abierta_en (Vela de Medianoche): posicion cerrada por otra via, sin marca que contar."""
        with self._conn() as c:
            c.execute("""UPDATE master_robots SET posicion_abierta = false, posicion_abierta_en = NULL
                        WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s""", (lic, sim, tf))

    def crear_cierre(self, c):
        with self._conn() as conn:
            hay = conn.execute(
                """SELECT 1 FROM master_cierres WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s
                   AND estado = 'pendiente' AND expira_en > now()""",
                (c["licencia_id"], c["simbolo"], c["temporalidad"])).fetchone()
            if hay:
                return False
            conn.execute(
                """INSERT INTO master_cierres (cierre_id, licencia_id, simbolo, temporalidad, motivo, expira_en)
                   VALUES (%(cierre_id)s, %(licencia_id)s, %(simbolo)s, %(temporalidad)s, %(motivo)s, %(expira_en)s)""", c)
        return True

    def cierre_pendiente(self, lic, sim, tf, ahora):
        with self._conn() as conn:
            f = conn.execute(
                """SELECT cierre_id, motivo FROM master_cierres WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s
                   AND estado = 'pendiente' AND expira_en > %s ORDER BY creada_en LIMIT 1""", (lic, sim, tf, ahora)).fetchone()
        return {"cierre_id": f[0], "motivo": f[1]} if f else None

    def aplicar_ack(self, lic, a):
        if a.get("cierre_id"):
            estado_c ="ejecutado" if a.get("estado") == "ejecutado" else "fallido"
            with self._conn() as c:
                f = c.execute("""UPDATE master_cierres SET estado = %s WHERE cierre_id = %s AND licencia_id = %s
                                  RETURNING simbolo, temporalidad, motivo""", (estado_c, a["cierre_id"], lic)).fetchone()
                if f and estado_c == "ejecutado":
                    sim, tf, motivo = f
                    c.execute("""UPDATE master_robots SET posicion_abierta = false, posicion_abierta_en = NULL
                                  WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s""",
                              (lic, sim, tf))
                    ult = c.execute("""SELECT estrategia, direccion, lotes FROM master_ordenes
                                        WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s AND estado = 'colocada'
                                        ORDER BY creada_en DESC LIMIT 1""", (lic, sim, tf)).fetchone()
                    for fila in _filas_historial(lic, sim, tf, motivo, ult, a.get("posiciones")):
                        c.execute("""INSERT INTO master_historial
                                      (licencia_id, simbolo, temporalidad, estrategia, direccion, lotes, ticket, precio_cierre, profit_usd, razon_cierre)
                                      VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", fila)
            return
        estado = "colocada" if a.get("estado") == "colocada" else "rechazada"
        with self._conn() as c:
            f = c.execute("""UPDATE master_ordenes SET estado = %s, ticket = %s, motivo = %s
                              WHERE orden_id = %s AND licencia_id = %s
                              RETURNING simbolo, temporalidad, estrategia""",
                          (estado, a.get("ticket"), (a.get("motivo") or None), a.get("orden_id"), lic)).fetchone()
            # Swing Express entra a mercado: "colocada" = posicion abierta (el ack de cierre la pone en false).
            # Vela de Medianoche NO: "colocada" es solo el BUY STOP pendiente; la posicion la marca pulso() al llenarse.
            if f and estado == "colocada" and f[2] == "swing_express":
                c.execute("UPDATE master_robots SET posicion_abierta = true WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s",
                          (lic, f[0], f[1]))

    def marcar_posicion_abierta(self, lic, sim, tf, ahora):
        """Vela de Medianoche: el BUY STOP se lleno (pulso() vio posiciones pasar de 0 a 1) -> arranca el reloj de 7 h.
        Solo si aun no tenia marca: dos pulsos concurrentes no reinician el reloj."""
        with self._conn() as c:
            c.execute("""UPDATE master_robots SET posicion_abierta = true, posicion_abierta_en = %s
                         WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s AND posicion_abierta_en IS NULL""",
                      (ahora, lic, sim, tf))

    def expirar(self, ahora):
        with self._conn() as c:
            c.execute("UPDATE master_ordenes SET estado = 'expirada' WHERE estado IN ('pendiente','entregada') AND expira_en <= %s", (ahora,))

    _COLS = "orden_id, estado, direccion, entrada, stop, tp, lotes, ref_ts, ref_cierre, licencia_id, estrategia"

    def _dict(self, f):
        return dict(zip(self._COLS.split(", "), f)) if f else None

    def orden_para_entregar(self, lic, sim, tf, ahora):
        with self._conn() as c:
            f = c.execute(f"""SELECT {self._COLS} FROM master_ordenes WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s
                              AND estado IN ('pendiente','entregada') AND expira_en > %s ORDER BY expira_en LIMIT 1""",
                          (lic, sim, tf, ahora)).fetchone()
        return self._dict(f)

    def marcar(self, orden_id, estado, motivo=None, lotes=None, ahora=None):
        with self._conn() as c:
            f = c.execute(f"""UPDATE master_ordenes SET estado = %s, motivo = %s, lotes = COALESCE(%s, lotes),
                              entregada_en = CASE WHEN %s = 'entregada' THEN now() ELSE entregada_en END
                              WHERE orden_id = %s RETURNING {self._COLS}""", (estado, motivo, lotes, estado, orden_id)).fetchone()
        return self._dict(f)

    def cuenta(self, cuenta):
        with self._conn() as c:
            f = c.execute("SELECT pico_equity, halt FROM master_cuentas WHERE cuenta = %s", (cuenta,)).fetchone()
        return {"pico_equity": f[0], "halt": f[1]} if f else None

    def guardar_cuenta(self, cuenta, pico, halt):
        with self._conn() as c:
            c.execute("""INSERT INTO master_cuentas (cuenta, pico_equity, halt) VALUES (%s, %s, %s)
                         ON CONFLICT (cuenta) DO UPDATE SET pico_equity = EXCLUDED.pico_equity, halt = EXCLUDED.halt,
                         actualizado_en = now()""", (cuenta, pico, halt))

    # -- admin
    def activar(self, lic, sim, tf, activo: bool, estrategia: str | None = None):
        """estrategia: None preserva la que ya tenga el robot (o 'estructural' si es nuevo); se usa para crear/
        reactivar un robot Swing Express (ver api/master.py, accion 'activar'). En "Diario" None = vela_medianoche
        (estrategia_por_defecto): la activacion por Telegram no manda estrategia y debe quedar bien etiquetada."""
        estrategia = estrategia_por_defecto(tf, estrategia)
        with self._conn() as c:
            c.execute("""INSERT INTO master_robots (licencia_id, simbolo, temporalidad, activo, estrategia)
                         VALUES (%s, %s, %s, %s, COALESCE(%s, 'estructural'))
                         ON CONFLICT (licencia_id, simbolo, temporalidad) DO UPDATE
                         SET activo = EXCLUDED.activo, estrategia = COALESCE(%s, master_robots.estrategia)""",
                      (lic, sim, tf, activo, estrategia, estrategia))

    def reanudar(self, cuenta):
        with self._conn() as c:
            c.execute("UPDATE master_cuentas SET halt = NULL, actualizado_en = now() WHERE cuenta = %s", (cuenta,))

    def registrar_autorizacion(self, lic, sim, tf, evento, chat_id, huella, ip, ua):
        """Usuario = el alumno DUENO DEL TELEGRAM que respondio (no el dueno de la licencia): es quien firmo."""
        with self._conn() as c:
            n = c.execute("""INSERT INTO master_autorizaciones
                                 (licencia_id, simbolo, temporalidad, evento, chat_id, texto_huella, ip, user_agent, correo, alumno, robot, cuenta)
                             SELECT l.id, %s, %s, %s, %s, %s, %s, %s, a.correo, a.nombre_completo, l.cliente, l.cuenta
                             FROM licencias l LEFT JOIN alumnos a ON a.telegram_chat_id = %s WHERE l.id = %s""",
                          (sim, tf, evento, chat_id, huella, ip, (ua or "")[:300], chat_id, lic)).rowcount
            if n != 1:
                raise ValueError("licencia no encontrada")

    def ultima_autorizacion(self, lic, sim, tf):
        with self._conn() as c:
            r = c.execute("""SELECT evento FROM master_autorizaciones
                             WHERE licencia_id = %s AND simbolo = %s AND temporalidad = %s AND evento <> 'solicitada' AND chat_id IS NOT NULL
                             ORDER BY registrada_en DESC, id DESC LIMIT 1""", (lic, sim, tf)).fetchone()
        return r[0] if r else None

    def buscar_autorizaciones(self, **f):
        """Busqueda del historial de confirmaciones (ver filtros_autorizaciones)."""
        where, params = filtros_autorizaciones(**f)
        with self._conn() as c:
            rows = c.execute(f"""SELECT id, registrada_en, evento, simbolo, temporalidad, alumno, correo, robot, cuenta, licencia_id,
                                        chat_id, texto_huella, ip, user_agent
                                 FROM master_autorizaciones {where} ORDER BY registrada_en DESC, id DESC LIMIT %s OFFSET %s""",
                             params + [f["limite"], f["salto"]]).fetchall()
        return [dict(zip(COLS_AUT, r)) for r in rows]

    def panel(self):
        with self._conn() as c:
            robots = c.execute(
                """SELECT licencia_id, simbolo, temporalidad, cuenta, activo, visto_en,
                          coalesce(visto_en > now() - make_interval(secs => %s), false) AS vivo, estado
                   FROM master_robots ORDER BY licencia_id, simbolo""", (VIVO_S,)).fetchall()
            ordenes = c.execute(
                """SELECT orden_id, licencia_id, simbolo, temporalidad, direccion, entrada, lotes, estado, motivo, creada_en
                   FROM master_ordenes ORDER BY creada_en DESC LIMIT 30""").fetchall()
            cuentas = c.execute("SELECT cuenta, pico_equity, halt, actualizado_en FROM master_cuentas ORDER BY cuenta").fetchall()
            auts = c.execute("""SELECT licencia_id, simbolo, temporalidad, evento, chat_id, texto_huella, ip, registrada_en, alumno
                                FROM master_autorizaciones ORDER BY registrada_en DESC LIMIT 25""").fetchall()
        return {"autorizaciones": [dict(zip(("licencia_id", "simbolo", "temporalidad", "evento", "chat_id", "texto_huella", "ip", "registrada_en", "alumno"), a)) for a in auts],
                "robots": [dict(zip(("licencia_id", "simbolo", "temporalidad", "cuenta", "activo", "visto_en", "vivo", "estado"), r)) for r in robots],
                "ordenes": [dict(zip(("orden_id", "licencia_id", "simbolo", "temporalidad", "direccion", "entrada", "lotes", "estado", "motivo", "creada_en"), r)) for r in ordenes],
                "cuentas": [dict(zip(("cuenta", "pico_equity", "halt", "actualizado_en"), r)) for r in cuentas]}


def demo() -> None:
    # vigentes(): casos reales (30 oct y 24 nov 2026; distancia en veces el riesgo, zona por temporalidad)
    oro_m = {"direccion": "long", "entrada": 1905.4, "stop": 1750.9, "indice_conocido": 79, "indice_confirmacion": 52}
    assert vigentes([oro_m], 83, 3883.74, "Swing (M)") == []                                    # 6.3 R lejos y zona de 31 meses
    assert motivo_descarte(oro_m, 83, 3883.74, "Swing (M)") == "zona_vieja"
    assert motivo_descarte({**oro_m, "indice_confirmacion": 75}, 83, 3883.74, "Swing (M)") == "distancia"
    fresco = {"direccion": "short", "entrada": 1.1156, "stop": 1.1162, "indice_conocido": 4220, "indice_confirmacion": 4200}
    assert vigentes([fresco], 4224, 1.1151, "Scalping 15m") == [fresco]                         # 3 velas, 0.8 R, zona de 23 velas
    assert vigentes([{**fresco, "indice_conocido": 4100}], 4224, 1.1151, "Scalping 15m") == []  # 123 velas: ya expiro
    assert vigentes([{**fresco, "entrada": 1.1213, "stop": 1.1218}], 4224, 1.1151, "Scalping 15m") == []  # 12 R: no se llena
    assert motivo_descarte({"direccion": "short", "entrada": 1.0, "stop": 1.1, "indice_conocido": 80, "indice_confirmacion": 75}, 84, 1.0, "Swing (M)") == "solo_compras"
    assert motivo_descarte({"direccion": "short", "entrada": 1.0, "stop": 1.1, "indice_conocido": 80, "indice_confirmacion": 75}, 84, 1.0, "Intraday D") is None  # Diario si vende
    swing_ok = {"direccion": "long", "entrada": 1.05, "stop": 0.99, "indice_conocido": 80, "indice_confirmacion": 75}
    assert vigentes([swing_ok], 84, 1.12, "Swing (M)") == [swing_ok]                            # swing mensual a 6 % = 1.2 R: normal, no se descarta
    wmt = {"direccion": "long", "entrada": 91.56, "stop": 70.0, "indice_conocido": 83, "indice_confirmacion": 80}
    assert motivo_descarte(wmt, 84, 131.35, "Swing (M)") == "distancia"                         # 1.8 R pero 30 % lejos: tope % de swing
    assert motivo_descarte(wmt, 84, 131.35, "Intraday D") is None                               # el tope % es solo de swing
    # "corrido": JP225 Diario real de hoy (venta, entrada 68492, stop 71956, tp 54256, precio 60084 = 59 % del camino) NO es vigente
    jp = {"direccion": "short", "entrada": 68492.0, "stop": 71956.14286, "tp": 54256.0, "indice_conocido": 80, "indice_confirmacion": 79}
    assert motivo_descarte(jp, 82, 60084.0, "Intraday D") == "corrido"
    assert motivo_descarte(jp, 82, 68000.0, "Intraday D") is None                                # 3 % del camino: todavia sirve
    cp = {**jp, "direccion": "long", "entrada": 100.0, "stop": 95.0, "tp": 115.0}
    assert motivo_descarte(cp, 82, 108.0, "Intraday D") == "corrido"                              # compra, 53 % del camino
    assert motivo_descarte(cp, 82, 103.0, "Intraday D") is None                                   # compra, 20 %: sirve
    assert motivo_descarte(cp, 82, 99.0, "Intraday D") is None                                    # precio aun por debajo de la entrada: sirve
    assert vigentes([fresco], None, None) == [fresco]                                           # API vieja / sin dato: no filtra
    assert filtros_autorizaciones() == ("", [])
    w, p = filtros_autorizaciones(desde="2026-10-01", hasta="2026-10-31", usuario="Ricardo", nombre="Oro", activo="gold", evento="aceptada")
    assert w.count("%s") == len(p) == 7 and w.startswith("WHERE ") and p[-2:] == ["GOLD", "aceptada"] and p[2] == "%ricardo%", (w, p)
    assert "'" not in w and ";" not in w   # nada se pega al SQL: todo va como parametro
    t0 = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
    est = {"balance": 10000, "equity": 10000, "pnl_hoy": 0, "racha": 0, "riesgo_abierto_pct": 0, "posiciones": 0, "riesgo_pct": 2.0,
           "tick_size": 0.00001, "tick_value": 1.0, "vol_min": 0.01, "vol_max": 100, "vol_step": 0.01}
    setup = {"direccion": "long", "entrada": 1.1000, "stop": 1.0990, "tp": 1.1020}   # SL de 100 ticks = 100 USD por lote
    repo = MemRepo(activados=[(7, "EURUSD", "Scalping 15m", 111)])
    repo.robots[(8, "EURUSD", "Scalping 15m")] = {"licencia_id": 8, "cuenta": 222, "activo": False}     # no aceptada
    repo.robots[(9, "GBPUSD", "Scalping 15m")] = {"licencia_id": 9, "cuenta": 333, "activo": True}     # otro activo
    # 1. oportunidad -> solo el robot activado de ese activo/temporalidad; repetirla no duplica
    assert recibir_oportunidades(repo, "EURUSD", "Scalping 15m", [setup], 1, 1.1, t0) == {"ordenes": 1, "robots": 1}
    assert recibir_oportunidades(repo, "EURUSD", "Scalping 15m", [setup], 1, 1.1, t0) == {"ordenes": 0, "robots": 1}
    assert recibir_oportunidades(repo, "EURUSD", "Scalping 15m", [], None, None, t0) == {"ordenes": 0, "robots": 0}
    # 2. pulso: entrega con lotes (2 % de 10000 = 200 USD; 100 USD por lote -> 2 lotes)
    r = pulso(repo, 7, 111, "EURUSD", "Scalping 15m", est, ahora=t0 + timedelta(seconds=5))
    assert r["estado"] == "entregada" and abs(r["orden"]["lotes"] - 2.0) < 1e-9, r
    oid = r["orden"]["orden_id"]
    # 3. reentrega idempotente (mismo orden_id y lotes) hasta que el robot confirme
    r2 = pulso(repo, 7, 111, "EURUSD", "Scalping 15m", est, ahora=t0 + timedelta(seconds=10))
    assert r2["estado"] == "reentrega" and r2["orden"]["orden_id"] == oid and r2["orden"]["lotes"] == r["orden"]["lotes"], r2
    # 4. ack colocada -> ya no se entrega
    r3 = pulso(repo, 7, 111, "EURUSD", "Scalping 15m", est, [{"orden_id": oid, "estado": "colocada", "ticket": 99}],
               ahora=t0 + timedelta(seconds=15))
    assert r3["orden"] is None and repo.ordenes[oid]["estado"] == "colocada" and repo.ordenes[oid]["ticket"] == 99, r3
    # 5. robot no activado: pulsa, aparece vivo, no recibe nada
    r = pulso(repo, 8, 222, "EURUSD", "Scalping 15m", est, ahora=t0)
    assert r["estado"] == "sin_activar" and repo.robots[(8, "EURUSD", "Scalping 15m")]["visto_en"] == t0
    # 6. master apagado: nada se entrega
    recibir_oportunidades(repo, "EURUSD", "Scalping 15m", [{**setup, "entrada": 1.2, "stop": 1.199}], 1, 1.1, t0)
    assert pulso(repo, 7, 111, "EURUSD", "Scalping 15m", est, habilitado=False, ahora=t0)["estado"] == "master_apagado"
    # 7. racha de 5 -> bloquea y deja freno; sigue bloqueando aunque la racha baje, hasta que una persona lo levante
    r = pulso(repo, 7, 111, "EURUSD", "Scalping 15m", {**est, "racha": 5}, ahora=t0 + timedelta(seconds=20))
    assert r["estado"] == "bloqueada" and repo.cuentas[111]["halt"], r
    recibir_oportunidades(repo, "EURUSD", "Scalping 15m", [{**setup, "entrada": 1.3, "stop": 1.299}], 1, 1.1, t0 + timedelta(seconds=25))
    r = pulso(repo, 7, 111, "EURUSD", "Scalping 15m", est, ahora=t0 + timedelta(seconds=30))
    assert r["estado"] == "bloqueada" and "FRENO activo" in r["motivos"][0], r
    repo.cuentas[111]["halt"] = None
    recibir_oportunidades(repo, "EURUSD", "Scalping 15m", [{**setup, "entrada": 1.4, "stop": 1.399}], 1, 1.1, t0 + timedelta(seconds=35))
    r = pulso(repo, 7, 111, "EURUSD", "Scalping 15m", {**est, "racha": 3}, ahora=t0 + timedelta(seconds=40))
    assert r["estado"] == "entregada" and abs(r["orden"]["lotes"] - 1.0) < 1e-9, r   # racha 3: mitad de riesgo (1 % = 1 lote)
    # 8. sin lotes: capital que no alcanza ni para el lote minimo
    repo2 = MemRepo(activados=[(7, "EURUSD", "Scalping 15m", 111)])
    recibir_oportunidades(repo2, "EURUSD", "Scalping 15m", [setup], 1, 1.1, t0)
    r = pulso(repo2, 7, 111, "EURUSD", "Scalping 15m", {**est, "balance": 10, "equity": 10}, ahora=t0)
    assert r["estado"] == "sin_lotes", r
    # 8b. capital ajustable: desde $50 opera con el lote minimo (SL de 30 pips = $3 = 6 % de $50, sobre el 2 % nominal), el alumno
    # puede fijar su tope (riesgo_max_pct) y debajo de $50 no se opera
    ancho = {**setup, "entrada": 1.1, "stop": 1.097, "tp": 1.106}
    for bal, extra, esperado in ((50, {}, "entregada"), (50, {"riesgo_max_pct": 3}, "sin_lotes"), (50, {"riesgo_max_pct": 6}, "entregada"),
                                 (49, {}, "sin_lotes"), (300, {}, "entregada")):
        repo_p = MemRepo(activados=[(7, "EURUSD", "Scalping 15m", 111)])
        recibir_oportunidades(repo_p, "EURUSD", "Scalping 15m", [ancho], 1, 1.1, t0)
        r = pulso(repo_p, 7, 111, "EURUSD", "Scalping 15m", {**est, "balance": bal, "equity": bal, **extra}, ahora=t0)
        assert r["estado"] == esperado, (bal, extra, r)
        if esperado == "entregada":
            assert abs(r["orden"]["lotes"] - (0.01 if bal == 50 else 0.02)) < 1e-9, (bal, r)   # $300 al 2 %: $6 / $300 = 0.02
    # 9. expira: una orden que nadie recoge a tiempo no se entrega; a tiempo = 20 min en 15m (no 5): sobrevive a una caida corta del API
    repo3 = MemRepo(activados=[(7, "EURUSD", "Scalping 15m", 111)])
    recibir_oportunidades(repo3, "EURUSD", "Scalping 15m", [setup], 1, 1.1, t0)
    r = pulso(repo3, 7, 111, "EURUSD", "Scalping 15m", est, ahora=t0 + timedelta(seconds=TTL_ORDEN_S + 1))
    assert r["estado"] == "entregada", r   # pasaron mas de 5 min (caida del API) y la orden sigue viva
    repo3b = MemRepo(activados=[(7, "EURUSD", "Scalping 15m", 111)])
    recibir_oportunidades(repo3b, "EURUSD", "Scalping 15m", [setup], 1, 1.1, t0)
    r = pulso(repo3b, 7, 111, "EURUSD", "Scalping 15m", est, ahora=t0 + timedelta(seconds=ttl_orden_s("Scalping 15m") + 1))
    assert r["estado"] == "sin_orden", r
    assert ttl_orden_s("Scalping 15m") == 1200 and ttl_orden_s("Intraday 1H") == 3600 and ttl_orden_s("Swing (M)") == 7200
    # 10. cierre ordenado: el robot lo recibe primero, aunque haya una orden pendiente; el ack lo cierra
    repo4 = MemRepo(activados=[(7, "EURUSD", "Scalping 15m", 111)])
    recibir_oportunidades(repo4, "EURUSD", "Scalping 15m", [setup], 1, 1.1, t0)
    assert ordenar_cierre(repo4, 7, "EURUSD", "Scalping 15m", "prueba", t0) is not None
    assert ordenar_cierre(repo4, 7, "EURUSD", "Scalping 15m", "otra vez", t0) is None  # ya hay uno pendiente
    r = pulso(repo4, 7, 111, "EURUSD", "Scalping 15m", est, ahora=t0 + timedelta(seconds=1))
    assert r["estado"] == "cierre" and r["orden"] is None and r["cierre"]["motivo"] == "prueba", r
    cid = r["cierre"]["cierre_id"]
    r = pulso(repo4, 7, 111, "EURUSD", "Scalping 15m", est, [{"cierre_id": cid, "estado": "ejecutado"}], ahora=t0 + timedelta(seconds=6))
    assert repo4.cierres[cid]["estado"] == "ejecutado" and r["estado"] == "entregada", r  # despues del cierre sigue la orden
    # 11. cierre automatico: con freno activo y posiciones abiertas, el Master pide cerrar (solo si cierre_auto)
    repo5 = MemRepo(activados=[(7, "EURUSD", "Scalping 15m", 111)])
    repo5.cuentas[111] = {"pico_equity": 10000, "halt": "drawdown 16 %"}
    r = pulso(repo5, 7, 111, "EURUSD", "Scalping 15m", {**est, "posiciones": 1}, ahora=t0)
    assert r["estado"] == "sin_orden", r  # apagado por defecto
    r = pulso(repo5, 7, 111, "EURUSD", "Scalping 15m", {**est, "posiciones": 1}, ahora=t0, cierre_auto=True)
    assert r["estado"] == "cierre" and "FRENO" in r["cierre"]["motivo"], r
    # 12. robots_activados excluye swing_express; robots_swing_express solo trae esos
    repoX = MemRepo(activados=[(1, "EURUSD", "Scalping 15m", 111)])
    repoX.robots[(1, "EURUSD", "Scalping 15m")]["estrategia"] = "estructural"
    repoX.robots[(2, "EURUSD", "Scalping 15m")] = {"licencia_id": 2, "cuenta": 222, "activo": True, "estrategia": "swing_express"}
    assert [r["licencia_id"] for r in repoX.robots_activados("EURUSD", "Scalping 15m")] == [1], "swing_express no debe salir aqui"
    assert [r["licencia_id"] for r in repoX.robots_swing_express("EURUSD", "Scalping 15m")] == [2]
    # 12b. robots_activados tambien excluye vela_medianoche; robots_vela_medianoche solo trae esos
    repoX.robots[(3, "EURUSD", "Scalping 15m")] = {"licencia_id": 3, "cuenta": 333, "activo": True,
                                                    "estrategia": "vela_medianoche", "posicion_abierta": False,
                                                    "posicion_abierta_en": None}
    assert [r["licencia_id"] for r in repoX.robots_activados("EURUSD", "Scalping 15m")] == [1], "vela_medianoche no debe salir aqui"
    assert [r["licencia_id"] for r in repoX.robots_vela_medianoche("EURUSD", "Scalping 15m")] == [3]
    # 13. recibir_tendencia_swing_express: abre en "compra", cierra en "venta", nunca duplica, re-entra tras ciclo completo
    t1 = datetime(2026, 11, 6, 12, 0, tzinfo=timezone.utc)
    repoS = MemRepo()
    repoS.robots[(9, "XAUUSD", "Swing (S)")] = {"licencia_id": 9, "cuenta": 999, "activo": True, "estrategia": "swing_express", "posicion_abierta": False}
    # compra sin posicion abierta -> crea 1 orden
    r1 = recibir_tendencia_swing_express(repoS, "XAUUSD", "Swing (S)", "compra", 2650.0, t1)
    assert r1 == {"aperturas": 1, "cierres": 0, "robots": 1}, r1
    orden = next(o for o in repoS.ordenes.values() if o["licencia_id"] == 9)
    assert orden["estrategia"] == "swing_express" and orden["direccion"] == "long" and orden["entrada"] == orden["stop"] == 2650.0
    # compra otra vez, misma posicion todavia no marcada abierta -> no debe duplicar
    r2 = recibir_tendencia_swing_express(repoS, "XAUUSD", "Swing (S)", "compra", 2651.0, t1 + timedelta(seconds=5))
    assert r2 == {"aperturas": 0, "cierres": 0, "robots": 1}, r2
    # el robot "coloca" la orden (ack) y queda con posicion abierta
    repoS.aplicar_ack(9, {"orden_id": orden["orden_id"], "estado": "colocada", "ticket": 777})
    assert repoS.robots[(9, "XAUUSD", "Swing (S)")]["posicion_abierta"] is True
    # venta con posicion abierta -> ordena cierre, nunca abre
    r3 = recibir_tendencia_swing_express(repoS, "XAUUSD", "Swing (S)", "venta", 2640.0, t1 + timedelta(minutes=10))
    assert r3 == {"aperturas": 0, "cierres": 1, "robots": 1}, r3
    # venta de nuevo, sin posicion -> no-op (CerrarTodoMaster ya cerro, posicion_abierta ya en False tras el ack del cierre)
    repoS.aplicar_ack(9, {"cierre_id": next(iter(repoS.cierres)), "estado": "ejecutado"})
    assert repoS.robots[(9, "XAUUSD", "Swing (S)")]["posicion_abierta"] is False
    r4 = recibir_tendencia_swing_express(repoS, "XAUUSD", "Swing (S)", "venta", 2639.0, t1 + timedelta(minutes=11))
    assert r4 == {"aperturas": 0, "cierres": 0, "robots": 1}, r4
    # re-entrada: compra de nuevo tras el ciclo completo -> SI debe poder abrir otra vez (clave distinta)
    r5 = recibir_tendencia_swing_express(repoS, "XAUUSD", "Swing (S)", "compra", 2655.0, t1 + timedelta(minutes=12))
    assert r5 == {"aperturas": 1, "cierres": 0, "robots": 1}, r5
    # "sin_definir" nunca hace nada
    r6 = recibir_tendencia_swing_express(repoS, "XAUUSD", "Swing (S)", "sin_definir", 2655.0, t1 + timedelta(minutes=13))
    assert r6 == {"aperturas": 0, "cierres": 0, "robots": 1}, r6
    # 7. pulso con estrategia swing_express: lote fijo 0.01, sin pasar por _lotes()
    t7 = datetime(2026, 11, 6, 13, 0, tzinfo=timezone.utc)
    repoP = MemRepo(activados=[(5, "XAUUSD", "Swing (S)", 555)])
    repoP.robots[(5, "XAUUSD", "Swing (S)")]["estrategia"] = "swing_express"
    repoP.crear_orden({"orden_id": "Mswe1", "licencia_id": 5, "cuenta": 555, "simbolo": "XAUUSD", "temporalidad": "Swing (S)",
                       "direccion": "long", "entrada": 2650.0, "stop": 2650.0, "tp": None, "estrategia": "swing_express",
                       "clave": "swing_express|1", "ref_ts": None, "ref_cierre": 2650.0, "expira_en": t7 + timedelta(seconds=300)})
    est7 = {"balance": 10000, "equity": 10000, "pico_equity": 10000, "pnl_hoy": 0, "racha": 0, "riesgo_abierto_pct": 0, "posiciones": 0, "riesgo_pct": 2.0}
    r7 = pulso(repoP, 5, 555, "XAUUSD", "Swing (S)", est7, ahora=t7)
    assert r7["estado"] == "entregada" and r7["orden"]["lotes"] == 0.01, r7
    # con freno duro activo, swing_express SI debe bloquearse (no se salta la compuerta completa)
    repoP2 = MemRepo(activados=[(6, "XAUUSD", "Swing (S)", 666)])
    repoP2.robots[(6, "XAUUSD", "Swing (S)")]["estrategia"] = "swing_express"
    repoP2.crear_orden({"orden_id": "Mswe2", "licencia_id": 6, "cuenta": 666, "simbolo": "XAUUSD", "temporalidad": "Swing (S)",
                        "direccion": "long", "entrada": 2650.0, "stop": 2650.0, "tp": None, "estrategia": "swing_express",
                        "clave": "swing_express|2", "ref_ts": None, "ref_cierre": 2650.0, "expira_en": t7 + timedelta(seconds=300)})
    est_halt = {**est7, "racha": 5}  # 5 perdidas seguidas = freno duro en la compuerta
    r8 = pulso(repoP2, 6, 666, "XAUUSD", "Swing (S)", est_halt, ahora=t7)
    assert r8["estado"] == "bloqueada", r8
    # 8b. pulso reconcilia posicion_abierta a False si el EA ya no reporta posiciones (cierre forzado -3%, manual o
    # expiracion -- no por el Master): sin esto, recibir_tendencia_swing_express nunca volveria a abrir aunque la
    # tendencia siga alcista, porque siempre veria posicion_abierta=True.
    repoR = MemRepo(activados=[(10, "XAUUSD", "Swing (S)", 1010)])
    repoR.robots[(10, "XAUUSD", "Swing (S)")]["estrategia"] = "swing_express"
    repoR.robots[(10, "XAUUSD", "Swing (S)")]["posicion_abierta"] = True
    pulso(repoR, 10, 1010, "XAUUSD", "Swing (S)", {**est7, "posiciones": 0}, ahora=t7)
    assert repoR.robots[(10, "XAUUSD", "Swing (S)")]["posicion_abierta"] is False
    # si el EA todavia reporta una posicion, no se toca
    repoR.robots[(10, "XAUUSD", "Swing (S)")]["posicion_abierta"] = True
    pulso(repoR, 10, 1010, "XAUUSD", "Swing (S)", {**est7, "posiciones": 1}, ahora=t7)
    assert repoR.robots[(10, "XAUUSD", "Swing (S)")]["posicion_abierta"] is True
    # 9. ack de cierre con posiciones -> alimenta master_historial y cierra posicion_abierta
    repoH = MemRepo()
    repoH.robots[(9, "XAUUSD", "Swing (S)")] = {"licencia_id": 9, "cuenta": 999, "activo": True, "estrategia": "swing_express", "posicion_abierta": True}
    repoH.cierres["Chist1"] = {"cierre_id": "Chist1", "licencia_id": 9, "simbolo": "XAUUSD", "temporalidad": "Swing (S)", "motivo": "tendencia cambio", "estado": "pendiente", "expira_en": t0 + timedelta(seconds=300)}
    repoH.aplicar_ack(9, {"cierre_id": "Chist1", "estado": "ejecutado",
                          "posiciones": [{"ticket": 555001, "precio_cierre": 2639.5, "profit_usd": -12.3}]})
    assert repoH.cierres["Chist1"]["estado"] == "ejecutado"
    assert repoH.robots[(9, "XAUUSD", "Swing (S)")]["posicion_abierta"] is False
    fila = repoH.historial[-1]
    assert fila["licencia_id"] == 9 and fila["ticket"] == 555001 and fila["profit_usd"] == -12.3, fila
    # un cierre con 2 posiciones en la misma lista inserta 2 filas
    repoH.cierres["Chist2"] = {"cierre_id": "Chist2", "licencia_id": 9, "simbolo": "XAUUSD", "temporalidad": "Swing (S)", "motivo": "freno", "estado": "pendiente", "expira_en": t0 + timedelta(seconds=300)}
    repoH.robots[(9, "XAUUSD", "Swing (S)")]["posicion_abierta"] = True
    repoH.aplicar_ack(9, {"cierre_id": "Chist2", "estado": "ejecutado",
                          "posiciones": [{"ticket": 1, "precio_cierre": 1.0, "profit_usd": 1.0}, {"ticket": 2, "precio_cierre": 2.0, "profit_usd": 2.0}]})
    assert len(repoH.historial) == 3, repoH.historial
    # 10. cierre ejecutado sin dato de referencia (RepoPg: sin orden 'colocada'; MemRepo: sin robot registrado) ->
    # no revienta, no agrega fila de historial para esa posicion, pero el resto del ack (cierre ejecutado) si aplica
    assert _filas_historial(9, "XAUUSD", "Swing (S)", "m", None, [{"ticket": 1, "precio_cierre": 1.0, "profit_usd": 1.0}]) == []
    assert _filas_historial(9, "XAUUSD", "Swing (S)", "m", ("estructural", "long", 0.5), [{"ticket": 1, "precio_cierre": 1.0, "profit_usd": 1.0}]) \
        == [(9, "XAUUSD", "Swing (S)", "estructural", "long", 0.5, 1, 1.0, 1.0, "m")]
    repoNR = MemRepo()   # licencia 77 nunca tuvo robot registrado (equivalente a "nunca tuvo orden colocada")
    repoNR.cierres["Chist3"] = {"cierre_id": "Chist3", "licencia_id": 77, "simbolo": "XAUUSD", "temporalidad": "Swing (S)",
                                 "motivo": "freno", "estado": "pendiente", "expira_en": t0 + timedelta(seconds=300)}
    repoNR.aplicar_ack(77, {"cierre_id": "Chist3", "estado": "ejecutado",
                            "posiciones": [{"ticket": 999, "precio_cierre": 1.0, "profit_usd": 0.0}]})
    assert repoNR.cierres["Chist3"]["estado"] == "ejecutado"
    assert repoNR.historial == []
    # 11. activar() acepta estrategia -- crea/reactiva un robot swing_express; sin ella, preserva la estrategia actual
    # (no rompe el flujo existente de Estructural/Vela de Medianoche, que nunca manda este parametro)
    repoA = MemRepo()
    repoA.activar(20, "XAUUSD", "Swing (S)", True, "swing_express")
    assert repoA.robots[(20, "XAUUSD", "Swing (S)")]["activo"] is True
    assert repoA.robots[(20, "XAUUSD", "Swing (S)")]["estrategia"] == "swing_express"
    repoA.activar(20, "XAUUSD", "Swing (S)", False)   # desactivar sin mandar estrategia: no la borra
    assert repoA.robots[(20, "XAUUSD", "Swing (S)")]["activo"] is False
    assert repoA.robots[(20, "XAUUSD", "Swing (S)")]["estrategia"] == "swing_express"
    # 12. recibir_candidato_vela_medianoche: 1 orden larga diaria en el PDH, stop 2% debajo; repetir el mismo
    # dia_anterior no duplica (clave = vela_medianoche|dia_anterior)
    tM = datetime(2026, 11, 7, 0, 0, tzinfo=timezone.utc)
    repoVM = MemRepo()
    repoVM.robots[(11, "XAUUSD", "Diario")] = {"licencia_id": 11, "cuenta": 1111, "activo": True,
                                               "estrategia": "vela_medianoche", "posicion_abierta": False,
                                               "posicion_abierta_en": None}
    ventanaM = tM + timedelta(hours=8)   # 09:00 Barcelona (CET) del 7 nov
    rv1 = recibir_candidato_vela_medianoche(repoVM, "XAUUSD", 2650.0, date(2026, 11, 6), ventanaM, tM)
    assert rv1 == {"aperturas": 1, "robots": 1}, rv1
    ordenVM = next(o for o in repoVM.ordenes.values() if o["licencia_id"] == 11)
    assert ordenVM["estrategia"] == "vela_medianoche" and ordenVM["direccion"] == "long", ordenVM
    assert ordenVM["entrada"] == 2650.0 and abs(ordenVM["stop"] - 2650.0 * 0.98) < 1e-9, ordenVM
    assert ordenVM["clave"] == "vela_medianoche|2026-11-06", ordenVM
    assert ordenVM["expira_en"] == ventanaM, ordenVM   # vive toda la ventana de 9 h, no los 5 min de TTL_ORDEN_S
    rv2 = recibir_candidato_vela_medianoche(repoVM, "XAUUSD", 2650.0, date(2026, 11, 6), ventanaM, tM + timedelta(minutes=1))
    assert rv2 == {"aperturas": 0, "robots": 1}, rv2
    # ventana ya cerrada: no crea nada (no gasta la clave del dia en una orden que el broker rechazaria)
    repoVMv = MemRepo()
    repoVMv.robots[(11, "XAUUSD", "Diario")] = dict(repoVM.robots[(11, "XAUUSD", "Diario")])
    assert recibir_candidato_vela_medianoche(repoVMv, "XAUUSD", 2650.0, date(2026, 11, 6), ventanaM, ventanaM) \
        == {"aperturas": 0, "robots": 0} and repoVMv.ordenes == {}
    # 13. cierre a las 7h: un robot vela_medianoche con posicion abierta hace >= 7h se cierra solo -- con o sin
    # cierre_auto: es la regla de salida de la estrategia, no el freno de cuenta (MASTER_CIERRE_AUTO apagado por defecto)
    estVM = {"balance": 10000, "equity": 10000, "pnl_hoy": 0, "racha": 0, "riesgo_abierto_pct": 0, "posiciones": 1, "riesgo_pct": 2.0}
    for auto in (True, False):
        repoVM2 = MemRepo(activados=[(12, "XAUUSD", "Diario", 1212)])
        repoVM2.robots[(12, "XAUUSD", "Diario")]["estrategia"] = "vela_medianoche"
        repoVM2.robots[(12, "XAUUSD", "Diario")]["posicion_abierta"] = True
        repoVM2.robots[(12, "XAUUSD", "Diario")]["posicion_abierta_en"] = tM - timedelta(hours=7, minutes=1)
        r = pulso(repoVM2, 12, 1212, "XAUUSD", "Diario", estVM, ahora=tM, cierre_auto=auto)
        assert r["estado"] == "cierre" and r["cierre"]["motivo"] == "Vela de Medianoche: 7 horas desde la entrada", (auto, r)
    # todavia no llegan 7h -> no cierra por tiempo (ni por freno: no hay halt)
    repoVM3 = MemRepo(activados=[(13, "XAUUSD", "Diario", 1313)])
    repoVM3.robots[(13, "XAUUSD", "Diario")]["estrategia"] = "vela_medianoche"
    repoVM3.robots[(13, "XAUUSD", "Diario")]["posicion_abierta"] = True
    repoVM3.robots[(13, "XAUUSD", "Diario")]["posicion_abierta_en"] = tM - timedelta(hours=6)
    r = pulso(repoVM3, 13, 1313, "XAUUSD", "Diario", estVM, ahora=tM, cierre_auto=True)
    assert r["estado"] == "sin_orden", r
    # 14. aplicar_ack: "colocada" de vela_medianoche NO abre posicion (es solo el BUY STOP pendiente); la marca la pone
    # marcar_posicion_abierta (pulso, al llenarse); el cierre ejecutado limpia ambos campos y alimenta master_historial
    repoVM4 = MemRepo()
    repoVM4.robots[(14, "XAUUSD", "Diario")] = {"licencia_id": 14, "cuenta": 1414, "activo": True,
                                                 "estrategia": "vela_medianoche", "posicion_abierta": False,
                                                 "posicion_abierta_en": None}
    repoVM4.crear_orden({"orden_id": "OVM1", "licencia_id": 14, "cuenta": 1414, "simbolo": "XAUUSD", "temporalidad": "Diario",
                        "direccion": "long", "entrada": 2650.0, "stop": 2597.0, "tp": None, "estrategia": "vela_medianoche",
                        "clave": "vela_medianoche|2026-11-06", "ref_ts": None, "ref_cierre": 2650.0, "expira_en": tM + timedelta(seconds=300)})
    repoVM4.aplicar_ack(14, {"orden_id": "OVM1", "estado": "colocada", "ticket": 888})
    rob14 = repoVM4.robots[(14, "XAUUSD", "Diario")]
    assert rob14["posicion_abierta"] is False and rob14["posicion_abierta_en"] is None, rob14
    assert repoVM4.ordenes["OVM1"]["estado"] == "colocada" and repoVM4.ordenes["OVM1"]["ticket"] == 888
    repoVM4.marcar_posicion_abierta(14, "XAUUSD", "Diario", tM + timedelta(hours=2))
    assert rob14["posicion_abierta"] is True and rob14["posicion_abierta_en"] == tM + timedelta(hours=2), rob14
    # swing_express sigue sin usar posicion_abierta_en (no se le agrega el campo)
    assert "posicion_abierta_en" not in repoS.robots[(9, "XAUUSD", "Swing (S)")] \
        or repoS.robots[(9, "XAUUSD", "Swing (S)")]["posicion_abierta_en"] is None
    repoVM4.cierres["CVM1"] = {"cierre_id": "CVM1", "licencia_id": 14, "simbolo": "XAUUSD", "temporalidad": "Diario",
                               "motivo": "Vela de Medianoche: 7 horas desde la entrada", "estado": "pendiente",
                               "expira_en": tM + timedelta(seconds=300)}
    repoVM4.aplicar_ack(14, {"cierre_id": "CVM1", "estado": "ejecutado",
                             "posiciones": [{"ticket": 888, "precio_cierre": 2660.0, "profit_usd": 10.0}]})
    assert rob14["posicion_abierta"] is False and rob14["posicion_abierta_en"] is None, rob14
    fila14 = repoVM4.historial[-1]
    assert fila14["licencia_id"] == 14 and fila14["ticket"] == 888 and fila14["profit_usd"] == 10.0, fila14

    # 15. punta a punta: activacion sin estrategia explicita (Telegram) -> candidato -> orden -> ack "colocada" con el
    # BUY STOP pendiente -> se llena horas despues -> 7 h despues del llenado, cierre (con cierre_auto apagado)
    t0 = datetime(2026, 12, 8, 23, 5, tzinfo=timezone.utc)   # 00:05 Barcelona del miercoles 9 dic (martes 18:05 en NY: el oro ya reabrio)
    ventana = datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc)
    repoE = MemRepo()
    repoE.activar(21, "XAUUSD", "Diario", True)               # lo que hace procesar_aceptar_post: sin estrategia
    assert repoE.robots[(21, "XAUUSD", "Diario")]["estrategia"] == "vela_medianoche"
    assert recibir_candidato_vela_medianoche(repoE, "XAUUSD", 2650.0, date(2026, 12, 8), ventana, t0) == {"aperturas": 1, "robots": 1}
    estE = {"balance": 10000, "equity": 10000, "pnl_hoy": 0, "racha": 0, "riesgo_abierto_pct": 0, "posiciones": 0, "pendientes": 0,
            "riesgo_pct": 2.0, "tick_size": 0.01, "tick_value": 1.0, "vol_min": 0.01, "vol_max": 100, "vol_step": 0.01}
    # mercado cerrado (oro en su pausa diaria, martes 17:30 NY): no se manda la senal, se avisa y la orden sigue esperando
    r = pulso(repoE, 21, 2121, "XAUUSD", "Diario", estE, ahora=t0 - timedelta(minutes=35))
    assert r["estado"] == "mercado_cerrado" and r["orden"] is None and "XAUUSD" in r["motivos"][0], r
    assert repoE.ordenes[next(iter(repoE.ordenes))]["estado"] != "entregada"
    # cripto nunca cierra: la compuerta no la toca
    assert _abierto("BTCUSD", datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc)) and not _abierto("EURUSD", datetime(2026, 11, 7, 12, 0, tzinfo=timezone.utc))
    assert _abierto("XAUUSD", t0) and _abierto("SIMBOLO_SIN_CALENDARIO", t0)  # abre 18:00 NY en punto; sin calendario no bloquea
    # 20 min despues (mas que TTL_ORDEN_S: el VPS estuvo caido) la orden sigue viva y se entrega
    r = pulso(repoE, 21, 2121, "XAUUSD", "Diario", estE, ahora=t0 + timedelta(minutes=20))
    assert r["estado"] == "entregada" and r["orden"]["estrategia"] == "vela_medianoche" and r["orden"]["lotes"] > 0, r
    assert r["orden"]["tp"] is None, r
    oidE = r["orden"]["orden_id"]
    rob21 = repoE.robots[(21, "XAUUSD", "Diario")]
    # ack "colocada" llega en el mismo pulso en que el EA reporta 0 posiciones y 1 pendiente: NO se marca nada
    r = pulso(repoE, 21, 2121, "XAUUSD", "Diario", {**estE, "pendientes": 1},
              [{"orden_id": oidE, "estado": "colocada", "ticket": 4242}], ahora=t0 + timedelta(minutes=21))
    assert r["estado"] == "sin_orden" and repoE.ordenes[oidE]["estado"] == "colocada", r
    assert not rob21.get("posicion_abierta") and rob21.get("posicion_abierta_en") is None, rob21
    # horas con el BUY STOP esperando: posiciones=0 es lo normal, nada se reconcilia ni se cierra
    r = pulso(repoE, 21, 2121, "XAUUSD", "Diario", {**estE, "pendientes": 1}, ahora=t0 + timedelta(hours=2))
    assert r["estado"] == "sin_orden" and rob21.get("posicion_abierta_en") is None, r
    # se llena: el EA reporta 1 posicion y 0 pendientes -> AHORA arranca el reloj
    tF = t0 + timedelta(hours=3)
    r = pulso(repoE, 21, 2121, "XAUUSD", "Diario", {**estE, "posiciones": 1}, ahora=tF)
    assert r["estado"] == "sin_orden" and rob21["posicion_abierta"] is True and rob21["posicion_abierta_en"] == tF, (r, rob21)
    # pulsos siguientes no reinician el reloj
    pulso(repoE, 21, 2121, "XAUUSD", "Diario", {**estE, "posiciones": 1}, ahora=tF + timedelta(hours=1))
    assert rob21["posicion_abierta_en"] == tF, rob21
    r = pulso(repoE, 21, 2121, "XAUUSD", "Diario", {**estE, "posiciones": 1}, ahora=tF + timedelta(hours=6, minutes=59))
    assert r["estado"] == "sin_orden", r
    r = pulso(repoE, 21, 2121, "XAUUSD", "Diario", {**estE, "posiciones": 1}, ahora=tF + timedelta(hours=7))
    assert r["estado"] == "cierre" and r["cierre"]["motivo"] == "Vela de Medianoche: 7 horas desde la entrada", r
    r = pulso(repoE, 21, 2121, "XAUUSD", "Diario", estE,
              [{"cierre_id": r["cierre"]["cierre_id"], "estado": "ejecutado",
                "posiciones": [{"ticket": 4242, "precio_cierre": 2660.0, "profit_usd": 30.0}]}], ahora=tF + timedelta(hours=7, seconds=5))
    assert r["estado"] == "sin_orden" and not rob21["posicion_abierta"] and rob21["posicion_abierta_en"] is None, (r, rob21)
    assert repoE.historial[-1]["ticket"] == 4242 and repoE.historial[-1]["estrategia"] == "vela_medianoche"
    # 16. reconciliacion: posicion llena que desaparece sin ack de cierre (stop de emergencia, cierre manual) y sin
    # orden pendiente -> se limpian ambas marcas; si aun hubiera pendiente, no se toca
    repoR2 = MemRepo()
    repoR2.activar(22, "XAUUSD", "Diario", True)
    rob22 = repoR2.robots[(22, "XAUUSD", "Diario")]
    repoR2.marcar_posicion_abierta(22, "XAUUSD", "Diario", tF)
    pulso(repoR2, 22, 2222, "XAUUSD", "Diario", {**estE, "posiciones": 0, "pendientes": 1}, ahora=tF + timedelta(hours=1))
    assert rob22["posicion_abierta"] is True and rob22["posicion_abierta_en"] == tF, rob22
    r = pulso(repoR2, 22, 2222, "XAUUSD", "Diario", {**estE, "posiciones": 0, "pendientes": 0}, ahora=tF + timedelta(hours=2))
    assert not rob22["posicion_abierta"] and rob22["posicion_abierta_en"] is None and r["estado"] == "sin_orden", (r, rob22)
    # 17. estrategia derivada de la temporalidad: "Diario" -> vela_medianoche (primer pulso o activacion sin estrategia);
    # el resto sigue igual (estructural por omision, swing_express solo si se manda)
    repoD = MemRepo()
    pulso(repoD, 30, 3030, "EURUSD", "Diario", estE, ahora=t0)
    assert repoD.robots[(30, "EURUSD", "Diario")]["estrategia"] == "vela_medianoche"
    pulso(repoD, 31, 3131, "EURUSD", "Scalping 15m", estE, ahora=t0)
    assert "estrategia" not in repoD.robots[(31, "EURUSD", "Scalping 15m")]
    repoD.activar(31, "EURUSD", "Scalping 15m", True)
    assert "estrategia" not in repoD.robots[(31, "EURUSD", "Scalping 15m")]
    assert [r["licencia_id"] for r in repoD.robots_activados("EURUSD", "Scalping 15m")] == [31]
    repoD.activar(32, "EURUSD", "Swing (S)", True, "swing_express")
    assert repoD.robots[(32, "EURUSD", "Swing (S)")]["estrategia"] == "swing_express"
    assert estrategia_por_defecto("Diario", "swing_express") == "swing_express"   # lo explicito siempre manda
    assert estrategia_por_defecto("Intraday 1H", None) is None
    assert modo_entrada("estructural", "Intraday D") == "mercado" and modo_entrada(None, "Intraday D") == "mercado"
    assert modo_entrada("estructural", "Swing (M)") == "limite" and modo_entrada("swing_express", "Intraday D") == "limite"
    assert modo_entrada("vela_medianoche", "Intraday D") == "limite" and modo_entrada("estructural", "Scalping 15m") == "limite"
    assert _publica({"orden_id": "x", "estrategia": "estructural"}, "Intraday D")["modo_entrada"] == "mercado"
    # 14. Salida universal del Swing estructural (CHoCH inverso): posicion abierta + tendencia "venta" -> cierre ordenado.
    #     Aplica a cualquier robot (propio o de alumno); no toca otras estrategias ni temporalidades, ni sin posicion.
    t14 = datetime(2026, 11, 25, 15, 0, tzinfo=timezone.utc)
    est14 = {"balance": 10000, "equity": 10000, "pnl_hoy": 0, "racha": 0, "riesgo_abierto_pct": 0, "posiciones": 1}

    def _swing(estrategia=None, tf="Swing (M)", tendencia="venta", posiciones=1, lic=40):
        r = MemRepo(activados=[(lic, "XAUUSD", tf, 4040)])
        if estrategia:
            r.robots[(lic, "XAUUSD", tf)]["estrategia"] = estrategia
        r.tendencias = {("XAUUSD", tf): tendencia}
        return r, pulso(r, lic, 4040, "XAUUSD", tf, {**est14, "posiciones": posiciones}, ahora=t14)

    r14, p14 = _swing()
    assert p14["estado"] == "cierre" and "CHoCH inverso" in p14["cierre"]["motivo"], p14
    assert pulso(r14, 40, 4040, "XAUUSD", "Swing (M)", est14, ahora=t14 + timedelta(seconds=5))["cierre"]["cierre_id"] == p14["cierre"]["cierre_id"]  # no duplica
    assert _swing(tendencia="compra")[1]["estado"] != "cierre"            # la tendencia sigue a favor
    assert _swing(posiciones=0)[1]["estado"] != "cierre"                  # sin posicion no hay nada que cerrar
    assert _swing(tf="Swing (S)")[1]["estado"] == "cierre"                # semanal igual
    assert _swing(estrategia="swing_express")[1]["estado"] != "cierre"    # Swing Express tiene su propia regla
    r14b = MemRepo(activados=[(41, "XAUUSD", "Intraday 1H", 4141)]); r14b.tendencias = {("XAUUSD", "Intraday 1H"): "venta"}
    assert pulso(r14b, 41, 4141, "XAUUSD", "Intraday 1H", est14, ahora=t14)["estado"] != "cierre"   # intradia: SL y TP del broker
    print("master.despachador.demo() OK")


if __name__ == "__main__":
    demo()
