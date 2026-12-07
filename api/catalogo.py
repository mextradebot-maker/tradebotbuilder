"""GET /api/catalogo — simbolos del catalogo (fecha_inicio) + `activos_todos`: una fila por
(simbolo, temporalidad) con el backtest REAL del motor v2 en la direccion que operaria el robot.

Fuente: backtest_largo si existe (muestra grande), si no el backtest del snapshot de /api/setups.
Sin datos = campos en None y veredicto INSUFICIENTE; nunca se inventan cifras.
"""

# Muestra minima por activo y temporalidad para juzgarlo SOLO (decision de Ricardo, 6 dic 2026: 20 -> 10). Diario y
# Swing generan muy pocas senales por activo (hoy ninguno llega a 10), asi que ademas se mide el CONJUNTO de los 34
# activos por temporalidad: si el conjunto reune N_MIN_CONJUNTO setups con expectativa positiva, la temporalidad es
# valida y un activo con muestra propia chica (< N_MIN_VIABLE) hereda ese veredicto. Un activo con muestra propia
# suficiente (>= N_MIN_VIABLE) siempre se juzga por lo suyo.
N_MIN_VIABLE = 10
N_MIN_CONJUNTO = 30
SWING = {"Swing (S)", "Swing (M)"}  # swing solo opera compras
# Validacion nov 2026 con velas XM (1,089 setups, backtesting/validar_laboratorio.py): el intradia pierde con cualquier tipo de entrada
# (R neto -0.1 a -0.3 por operacion); solo Diario y Swing muestran ventaja. 30m no esta en el catalogo: se trata igual que el resto del intradia.
SIN_VENTAJA = {"Scalping 15m", "Scalping 30m", "Intraday 1H", "Intraday 4H"}
AVISO_SIN_VENTAJA = "Estrategia no valida para esta temporalidad (SMC / Estructural): en las pruebas con velas de XM no mostro ventaja en 15 min, 30 min, 1 h ni 4 h (resultado negativo despues de costos). Lo medido solo respalda Diario y Swing. Resultados pasados no garantizan resultados futuros."

# Nombre del simbolo en el MT5 de XM. SOLO valores verificados; el resto None hasta exportar
# la lista de simbolos del MT5 del VPS (pendiente de Ricardo).
_FOREX = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "EURGBP",
          "EURJPY", "GBPJPY", "AUDJPY", "EURAUD", "AUDCAD", "NZDJPY", "CADJPY")
# Verificados 3 oct 2026 con exportar_simbolos_xm.py en el VPS (1639 simbolos de XM).
# Los 34 del catalogo tienen nombre XM (AMXL y CEMEXCPO se retiraron el 3 oct 2026: XM solo tiene sus ADR en USD).
SIMBOLO_XM = {
    **{s: s for s in _FOREX},
    "XAUUSD": "GOLD", "XAGUSD": "SILVER", "XPTUSD": "XPTUSD", "XPDUSD": "XPDUSD",
    "US30": "US30Cash", "US100": "US100Cash", "US500": "US500Cash", "GER40": "GER40Cash", "UK100": "UK100Cash", "JP225": "JP225Cash",
    "WTIUSD": "OILCash", "BRENTUSD": "BRENTCash",
    "BTCUSD": "BTCUSD", "ETHUSD": "ETHUSD", "XRPUSD": "XRPUSD",
    "GOOGL": "Google", "NVDA": "Nvidia", "META": "Facebook", "WMT": "WalMart",
}

# Nombre legible, copia del catalogo de public/index.html (demo() verifica que sigan iguales).
NOMBRE_ACTIVO = {
    "EURUSD": "Euro / Dólar", "GBPUSD": "Libra / Dólar", "USDJPY": "Dólar / Yen", "AUDUSD": "Dólar australiano / Dólar",
    "USDCAD": "Dólar / Dólar canadiense", "USDCHF": "Dólar / Franco suizo", "NZDUSD": "Dólar neozelandés / Dólar",
    "EURGBP": "Euro / Libra", "EURJPY": "Euro / Yen", "GBPJPY": "Libra / Yen", "AUDJPY": "Dólar australiano / Yen",
    "EURAUD": "Euro / Dólar australiano", "AUDCAD": "Dólar australiano / Dólar canadiense",
    "NZDJPY": "Dólar neozelandés / Yen", "CADJPY": "Dólar canadiense / Yen",
    "XAUUSD": "Oro", "XAGUSD": "Plata", "XPTUSD": "Platino", "XPDUSD": "Paladio",
    "US30": "Dow Jones 30", "US100": "Nasdaq 100", "US500": "S&P 500", "GER40": "DAX 40", "UK100": "FTSE 100",
    "JP225": "Nikkei 225", "WTIUSD": "Petróleo WTI", "BRENTUSD": "Petróleo Brent",
    "BTCUSD": "Bitcoin", "ETHUSD": "Ethereum", "XRPUSD": "XRP",
    "GOOGL": "Alphabet / Google", "NVDA": "NVIDIA", "META": "Meta Platforms", "WMT": "Walmart",
}


def robot_legible(simbolo: str, temporalidad: str) -> dict:
    """{simbolo, temporalidad, nombre, etiqueta: "Oro (XAUUSD) · Swing (S)", simbolo_xm} para botones de descarga."""
    nombre = NOMBRE_ACTIVO.get(simbolo) or simbolo
    return {"simbolo": simbolo, "temporalidad": temporalidad, "nombre": nombre,
            "etiqueta": f"{nombre} ({simbolo}) · {temporalidad}" if nombre != simbolo else f"{simbolo} · {temporalidad}",
            "simbolo_xm": SIMBOLO_XM.get(simbolo) or ""}


def _iso(t):
    return t.isoformat() if hasattr(t, "isoformat") else t


def fila(simbolo, temporalidad, tendencia, refrescado_en, bt_snapshot, bt_largo, largo_en) -> dict:
    direccion = "compra" if temporalidad in SWING else tendencia
    largo = (bt_largo or {}).get(direccion) or {}
    usar_largo = bool(largo.get("n_setups"))
    rep = largo if usar_largo else ((bt_snapshot or {}).get(direccion) or {})
    n = rep.get("n_setups") or 0
    exp = rep.get("expectativa_r") if n else None
    viable = n >= N_MIN_VIABLE and exp is not None and exp > 0 and direccion == tendencia
    if n < N_MIN_VIABLE:
        veredicto = "INSUFICIENTE"
    else:
        veredicto = "RECOMENDABLE" if viable else "NO RECOMENDABLE"
    fuente = "backtest largo" if usar_largo else "backtest reciente"
    if n:
        desc = (f"Motor SMC v2, {fuente}: {n} setups en {direccion}, acierto {round((rep.get('winrate') or 0) * 100)}%, "
                f"expectativa {exp:+.2f}R.")
    else:
        desc = "Sin setups suficientes en el historico para medir este activo en esta temporalidad."
    aplica = temporalidad not in SIN_VENTAJA
    if not aplica:  # nunca "RECOMENDABLE": una cifra buena en una combinacion suelta es azar entre 204 combinaciones
        viable, veredicto = False, "NO VALIDA"
    return {
        "aplica": aplica, "aviso": None if aplica else AVISO_SIN_VENTAJA,
        "simbolo": simbolo, "nombre": NOMBRE_ACTIVO.get(simbolo) or simbolo, "simbolo_xm": SIMBOLO_XM.get(simbolo), "temporalidad": temporalidad,
        "tendencia": tendencia, "direccion": direccion,
        "winrate": rep.get("winrate") if n else None, "expectativa_r": exp,
        "r_total": rep.get("r_total") if n else None, "n_setups": n,
        "viable": viable, "veredicto": veredicto, "descripcion_larga": desc,
        "fuente": fuente if n else None,
        # actualizado_en = último análisis en vivo (smc_snapshot); el backtest largo va aparte
        "actualizado_en": _iso(refrescado_en), "backtest_en": _iso(largo_en if usar_largo else refrescado_en),
    }


def _vela_medianoche_todos() -> list[dict]:
    """Una fila por candidato de Vela de Medianoche (mismo criterio de nombres que robot_legible), sin
    winrate/expectativa_r: esta estrategia no los tiene. Sin almacen/datos -> [] (no tumba /api/catalogo)."""
    try:
        from motor_smc.vela_medianoche import candidatos as _candidatos
        cands = _candidatos()
    except Exception:
        return []
    return [{
        "simbolo": c["simbolo"], "simbolo_xm": SIMBOLO_XM.get(c["simbolo"]) or "",
        "nombre": NOMBRE_ACTIVO.get(c["simbolo"]) or c["simbolo"],
        "pdh": c["pdh"], "dia_anterior": _iso(c["dia_anterior"]), "ventana_hasta": _iso(c["ventana_hasta"]),
    } for c in cands]


def resumen_conjunto(filas) -> list[dict]:
    """Una fila por temporalidad con ventaja (Diario, Swing S/M): setups, acierto y expectativa de los activos JUNTOS."""
    grupos = {}
    for f in filas:
        if not f["aplica"]:
            continue
        g = grupos.setdefault(f["temporalidad"], {"temporalidad": f["temporalidad"], "activos": 0, "n_setups": 0,
                                                   "_r": 0.0, "_w": 0.0})
        g["activos"] += 1
        n = f["n_setups"]
        g["n_setups"] += n
        g["_r"] += (f["r_total"] or 0.0) if n else 0.0
        g["_w"] += (f["winrate"] or 0.0) * n
    for g in grupos.values():
        n, r, w = g["n_setups"], g.pop("_r"), g.pop("_w")
        g["expectativa_r"] = round(r / n, 4) if n else None
        g["winrate"] = round(w / n, 4) if n else None
        g["valida"] = bool(n >= N_MIN_CONJUNTO and r > 0)
    return list(grupos.values())


def _heredar_conjunto(f: dict, g: dict) -> None:
    """Activo con muestra propia chica en una temporalidad valida en conjunto: hereda el veredicto del conjunto."""
    f["viable"] = f["direccion"] is not None and f["direccion"] == f["tendencia"]
    f["veredicto"] = "RECOMENDABLE" if f["viable"] else "NO RECOMENDABLE"
    f["fuente"] = "conjunto de activos"
    f["descripcion_larga"] = (
        f"Respaldado por el conjunto de {g['activos']} activos en {f['temporalidad']}: {g['n_setups']} setups juntos, "
        f"acierto {round((g['winrate'] or 0) * 100)}%, expectativa {g['expectativa_r']:+.2f}R antes de costos. Este activo por separado "
        f"tiene {f['n_setups']} setups (menos de {N_MIN_VIABLE}), pocos para medirlo solo. Resultados pasados no garantizan "
        "resultados futuros.")


def armar(filas_db) -> list[dict]:
    filas = [fila(*f) for f in filas_db]
    grupos = {g["temporalidad"]: g for g in resumen_conjunto(filas)}
    for f in filas:
        g = grupos.get(f["temporalidad"])
        if g and g["valida"] and f["n_setups"] < N_MIN_VIABLE:
            _heredar_conjunto(f, g)
            f["expectativa_rank"] = g["expectativa_r"]
    for i, f in enumerate(sorted((f for f in filas if f["viable"]),
                                 key=lambda f: -(f.get("expectativa_rank", f["expectativa_r"]))), 1):
        f["rank"] = i
    return sorted(filas, key=lambda f: (f.get("rank") or 10**6, f["simbolo"], f["temporalidad"]))


def procesar(_payload: dict) -> tuple[int, dict]:
    try:
        import persistencia as _p
    except Exception:
        return 503, {"error": "base de datos no disponible"}
    try:
        entradas = _p.listar_catalogo()
        activos = armar(_p.filas_catalogo())
    except Exception as e:
        return 500, {"error": str(e)}
    return 200, {"catalogo": entradas, "total": len(entradas), "activos_todos": activos, "robots": [],
                 "conjunto_por_temporalidad": resumen_conjunto(activos),
                 "vela_medianoche_todos": _vela_medianoche_todos()}


def demo() -> None:
    bt = lambda n, wr, exp: {"n_setups": n, "winrate": wr, "expectativa_r": exp, "r_total": n * exp}
    filas = armar([
        ("EURUSD", "Intraday D", "venta", "t1", {"venta": bt(2, 0.0, -1.0)}, None, None),
        ("XAUUSD", "Intraday D", "compra", "t2", {"compra": bt(5, 0.6, 0.4)}, {"compra": bt(40, 0.55, 0.3)}, "t3"),
        ("EURGBP", "Scalping 15m", "venta", "t7", None, {"venta": bt(41, 0.34, 0.78)}, "t8"),
        ("GBPUSD", "Swing (S)", "venta", "t4", {"compra": bt(30, 0.6, 0.5)}, None, None),
        ("USDJPY", "Intraday D", None, "t5", {"compra": bt(50, 0.6, 0.5)}, None, None),
        ("NZDUSD", "Intraday D", "compra", "t6", None, None, None),
    ])
    f = {x["simbolo"]: x for x in filas}
    # Intraday D: XAUUSD (40, +0.3R) + EURUSD (2, -1R) juntos = 42 setups, +0.238R -> temporalidad valida en conjunto:
    # EURUSD (muestra propia chica, 2 < 10) hereda el veredicto del conjunto; USDJPY/NZDUSD sin tendencia/datos no
    assert f["EURUSD"]["veredicto"] == "RECOMENDABLE" and f["EURUSD"]["viable"] and f["EURUSD"]["fuente"] == "conjunto de activos"
    assert "Respaldado por el conjunto" in f["EURUSD"]["descripcion_larga"] and "rank" in f["EURUSD"]
    assert f["XAUUSD"]["viable"] and f["XAUUSD"]["n_setups"] == 40 and f["XAUUSD"]["actualizado_en"] == "t2" and f["XAUUSD"]["backtest_en"] == "t3"
    assert f["XAUUSD"]["rank"] == 1 and filas[0]["simbolo"] == "XAUUSD"
    assert f["EURGBP"]["viable"] is False and f["EURGBP"]["veredicto"] == "NO VALIDA" and f["EURGBP"]["aplica"] is False  # +0.78R en 15m: no se recomienda
    assert f["EURGBP"]["aviso"] == AVISO_SIN_VENTAJA and f["XAUUSD"]["aplica"] is True and f["XAUUSD"]["aviso"] is None
    assert "rank" not in f["EURGBP"] and f["EURGBP"]["n_setups"] == 41  # las cifras se muestran, solo no se recomienda
    assert f["GBPUSD"]["direccion"] == "compra" and not f["GBPUSD"]["viable"]  # swing bajista: no se recomienda
    assert f["GBPUSD"]["veredicto"] == "NO RECOMENDABLE"
    assert f["USDJPY"]["n_setups"] == 0 and f["USDJPY"]["winrate"] is None  # sin tendencia: sin cifras
    assert f["USDJPY"]["viable"] is False and f["USDJPY"]["veredicto"] == "NO RECOMENDABLE"  # el conjunto es valido pero sin tendencia no hay direccion
    assert f["NZDUSD"]["expectativa_r"] is None and f["NZDUSD"]["viable"] is True  # sin datos propios: hereda el conjunto
    # conjunto: solo temporalidades con ventaja; Scalping 15m no aparece
    c = {g["temporalidad"]: g for g in resumen_conjunto(filas)}
    assert set(c) == {"Intraday D", "Swing (S)"} and c["Intraday D"]["n_setups"] == 42 and c["Intraday D"]["valida"]
    assert c["Intraday D"]["expectativa_r"] == round((40 * 0.3 - 2) / 42, 4) and c["Swing (S)"]["activos"] == 1
    # conjunto con pocos setups o expectativa negativa: nadie hereda; muestra propia suficiente se juzga sola
    g2 = {g["temporalidad"]: g for g in resumen_conjunto(armar([
        ("AAA", "Swing (M)", "compra", "t", {"compra": bt(8, 0.5, 0.4)}, None, None),
        ("BBB", "Swing (M)", "compra", "t", {"compra": bt(15, 0.3, -0.2)}, None, None)]))}
    assert g2["Swing (M)"]["n_setups"] == 23 and g2["Swing (M)"]["valida"] is False
    f2 = {x["simbolo"]: x for x in armar([
        ("AAA", "Intraday D", "compra", "t", {"compra": bt(8, 0.5, 0.4)}, None, None),
        ("BBB", "Intraday D", "compra", "t", {"compra": bt(15, 0.3, -0.2)}, None, None),
        ("CCC", "Intraday D", "compra", "t", {"compra": bt(40, 0.5, 0.5)}, None, None)])}
    assert f2["AAA"]["viable"] and f2["AAA"]["fuente"] == "conjunto de activos"  # 63 setups juntos, +0.28R
    assert f2["BBB"]["veredicto"] == "NO RECOMENDABLE" and f2["BBB"]["fuente"] == "backtest reciente"  # 15 propios y negativos
    assert f2["CCC"]["veredicto"] == "RECOMENDABLE" and f2["CCC"]["fuente"] == "backtest reciente"
    f3 = armar([("AAA", "Swing (M)", "compra", "t", {"compra": bt(8, 0.5, 0.4)}, None, None)])
    assert f3[0]["veredicto"] == "INSUFICIENTE" and not f3[0]["viable"]  # conjunto de 8 setups: no alcanza
    assert f["XAUUSD"]["simbolo_xm"] == "GOLD" and f["EURUSD"]["simbolo_xm"] == "EURUSD"
    assert len(SIMBOLO_XM) == 34 and SIMBOLO_XM["US500"] == "US500Cash" and SIMBOLO_XM.get("AMXL") is None
    from pathlib import Path

    from compilador import SIMBOLOS

    assert set(NOMBRE_ACTIVO) == set(SIMBOLOS), set(NOMBRE_ACTIVO) ^ set(SIMBOLOS)
    index = (Path(__file__).resolve().parent.parent / "public" / "index.html").read_text(encoding="utf-8")
    for simbolo, nombre in NOMBRE_ACTIVO.items():  # mismo nombre que el catalogo de la web
        assert f"['{simbolo}','{nombre}']" in index, (simbolo, nombre)
    assert robot_legible("XAUUSD", "Swing (S)") == {"simbolo": "XAUUSD", "temporalidad": "Swing (S)", "nombre": "Oro",
                                                    "etiqueta": "Oro (XAUUSD) · Swing (S)", "simbolo_xm": "GOLD"}
    assert robot_legible("ZZZ", "Intraday 1H")["etiqueta"] == "ZZZ · Intraday 1H"

    # vela_medianoche_todos: una fila por candidato, formato robot_legible-style, sin winrate/expectativa_r
    import datetime as _dt
    import sys as _sys

    from motor_smc import vela_medianoche as _vm
    _orig_candidatos = _vm.candidatos
    try:
        _vm.candidatos = lambda: [{"simbolo": "XAUUSD", "pdh": 2100.5, "dia_anterior": _dt.date(2026, 11, 6),
                                    "ventana_hasta": _dt.datetime(2026, 11, 7, 7, 0, tzinfo=_dt.timezone.utc)}]
        filas_vm = _vela_medianoche_todos()
        assert filas_vm == [{"simbolo": "XAUUSD", "simbolo_xm": "GOLD", "nombre": "Oro", "pdh": 2100.5,
                             "dia_anterior": "2026-11-06", "ventana_hasta": "2026-11-07T07:00:00+00:00"}], filas_vm
        assert "winrate" not in filas_vm[0] and "expectativa_r" not in filas_vm[0]
        # candidatos() lanza -> [] sin tumbar nada
        _vm.candidatos = lambda: (_ for _ in ()).throw(RuntimeError("almacen sin datos"))
        assert _vela_medianoche_todos() == []
    finally:
        _vm.candidatos = _orig_candidatos

    # procesar() incluye vela_medianoche_todos en la respuesta sin tumbar el resto si candidatos() falla
    falso_p = type(_sys)("persistencia")
    falso_p.listar_catalogo = lambda: []
    falso_p.filas_catalogo = lambda: []
    _previo_p = _sys.modules.get("persistencia")
    _sys.modules["persistencia"] = falso_p
    try:
        _vm.candidatos = lambda: (_ for _ in ()).throw(RuntimeError("almacen sin datos"))
        status, body = procesar({})
        assert status == 200 and body["vela_medianoche_todos"] == [], body
    finally:
        _vm.candidatos = _orig_candidatos
        if _previo_p is None:
            del _sys.modules["persistencia"]
        else:
            _sys.modules["persistencia"] = _previo_p
    print("api/catalogo demo OK")


if __name__ == "__main__":
    demo()
