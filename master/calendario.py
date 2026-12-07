"""Calendario de mercado y sesiones por activo, para que el Master Trader sepa cuando opera cada cosa.

El colector de velas NO depende de esto: sigue preguntando a MT5 como siempre. Este modulo solo responde "esta abierto
este activo ahora?", "cuando abre / cierra?" y "de que sesion es?". Todo en UTC; las reglas usan la hora local de cada
plaza (zoneinfo), asi el horario de verano se ajusta solo.

Semana de forex/metales: abre domingo 17:00 Nueva York (primera vela de la semana: sesion de Australia) y cierra viernes
17:00 Nueva York (ultima vela de la sesion de Nueva York). Cripto: 24/7.

OJO: las reglas de forex, metales y cripto son las convenciones estandar; las de indices, energia y acciones son
PROVISIONALES (`verificado: False`) hasta compararlas con los horarios reales de XM (exportar_sesiones_xm.py en el VPS).
Los festivos de la bolsa de EE. UU. solo cubren acciones; los cierres anticipados no se modelan.
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

NY, LON, BER, TOK, SYD = (ZoneInfo(z) for z in ("America/New_York", "Europe/London", "Europe/Berlin", "Asia/Tokyo", "Australia/Sydney"))
UTC = timezone.utc

# Sesiones con nombre (hora local de la plaza). Informativas: no cierran ni abren ningun activo por si solas.
SESIONES = {"Australia": (SYD, time(8), time(17)), "Asia": (TOK, time(9), time(18)), "Londres": (LON, time(8), time(17)), "Nueva York": (NY, time(8), time(17))}

# Festivos de la bolsa de EE. UU. (solo acciones).
FESTIVOS_EEUU = {date(*d) for d in (
    (2026, 1, 1), (2026, 1, 19), (2026, 2, 16), (2026, 4, 3), (2026, 5, 25), (2026, 6, 19), (2026, 7, 3), (2026, 9, 7),
    (2026, 11, 26), (2026, 12, 25), (2027, 1, 1), (2027, 1, 18), (2027, 2, 15), (2027, 3, 26), (2027, 5, 31),
    (2027, 6, 18), (2027, 7, 5), (2027, 9, 6), (2027, 11, 25), (2027, 12, 24))}

FOREX = ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "EURGBP", "EURJPY", "GBPJPY", "AUDJPY",
         "EURAUD", "AUDCAD", "NZDJPY", "CADJPY")
METALES = ("XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD")
CRIPTO = ("BTCUSD", "ETHUSD", "XRPUSD")
ENERGIA = ("WTIUSD", "BRENTUSD")
INDICES_US = ("US30", "US100", "US500")
ACCIONES = ("GOOGL", "NVDA", "META", "WMT")

# sesion(es) donde ese activo es protagonista (para filtrar "los de Nueva York", "los de Asia"...)
SESION_DE = {
    **{s: ["Nueva York"] for s in INDICES_US + ACCIONES + ENERGIA},
    "GER40": ["Londres"], "UK100": ["Londres"], "EURGBP": ["Londres"], "JP225": ["Asia"],
    "AUDJPY": ["Australia", "Asia"], "NZDJPY": ["Australia", "Asia"], "AUDUSD": ["Australia", "Asia"], "NZDUSD": ["Australia", "Asia"], "EURJPY": ["Asia", "Londres"],
    "GBPJPY": ["Asia", "Londres"], "CADJPY": ["Asia", "Nueva York"], "USDJPY": ["Asia", "Nueva York"],
    "EURUSD": ["Londres", "Nueva York"], "GBPUSD": ["Londres", "Nueva York"], "USDCHF": ["Londres", "Nueva York"],
    "USDCAD": ["Nueva York"], "EURAUD": ["Australia", "Londres"], "AUDCAD": ["Australia", "Nueva York"],
    **{s: ["Londres", "Nueva York"] for s in METALES},
    **{s: ["24/7"] for s in CRIPTO},
}


def _local(t: datetime, tz) -> datetime:
    return t.astimezone(tz)


def _semana_forex(t: datetime, abre: time = time(17), cierra: time = time(17)) -> bool:
    """Domingo 17:00 NY -> viernes 17:00 NY."""
    n = _local(t, NY)
    d, h = n.weekday(), n.time()  # lunes=0 ... domingo=6
    if d == 5:
        return False
    if d == 4:
        return h < cierra
    if d == 6:
        return h >= abre
    return True


def _pausa_diaria_ny(t: datetime) -> bool:
    return time(17) <= _local(t, NY).time() < time(18)


def _entre(t: datetime, tz, a: time, b: time, festivos=frozenset()) -> bool:
    n = _local(t, tz)
    return n.weekday() < 5 and n.date() not in festivos and a <= n.time() < b


def abierto(simbolo: str, t: datetime) -> bool:
    """True si el mercado del activo esta abierto en el instante `t` (con zona horaria)."""
    if simbolo in CRIPTO:
        return True
    if simbolo in FOREX or simbolo in METALES:
        return _semana_forex(t)
    if simbolo in ENERGIA or simbolo in INDICES_US:  # futuros: domingo 18:00 NY -> viernes 17:00 NY, pausa diaria 17-18
        n = _local(t, NY)
        if n.weekday() == 6:
            return n.time() >= time(18)
        return _semana_forex(t) and not _pausa_diaria_ny(t)
    if simbolo in ACCIONES:
        return _entre(t, NY, time(9, 30), time(16), FESTIVOS_EEUU)
    if simbolo == "GER40":
        return _entre(t, BER, time(8), time(22))
    if simbolo == "UK100":
        return _entre(t, LON, time(1), time(22))
    if simbolo == "JP225":  # futuros del Nikkei: casi continuo de lunes a viernes
        return _entre(t, TOK, time(8), time(23, 59)) or _entre(t, TOK, time(0), time(6))
    raise ValueError(f"simbolo sin calendario: {simbolo!r}")


VERIFICADO = {s: True for s in FOREX + METALES + CRIPTO}


def verificado(simbolo: str) -> bool:
    return VERIFICADO.get(simbolo, False)


def proximo_cambio(simbolo: str, t: datetime, dias: int = 9):
    """(evento, instante UTC) del proximo cambio de estado: ("cierra"|"abre", t). None si no cambia en `dias` (cripto)."""
    t = t.astimezone(UTC).replace(second=0, microsecond=0)
    t -= timedelta(minutes=t.minute % 15)
    est = abierto(simbolo, t)
    for i in range(1, dias * 96 + 1):
        x = t + timedelta(minutes=15 * i)
        if abierto(simbolo, x) != est:
            return ("cierra" if est else "abre"), x
    return None


def sesiones_abiertas(t: datetime) -> list[str]:
    out = []
    for nombre, (tz, a, b) in SESIONES.items():
        n = _local(t, tz)
        if n.weekday() < 5 and a <= n.time() < b:
            out.append(nombre)
    return out


def estado(simbolo: str, t: datetime | None = None) -> dict:
    t = (t or datetime.now(UTC)).astimezone(UTC)
    cambio = proximo_cambio(simbolo, t)
    return {"simbolo": simbolo, "abierto": abierto(simbolo, t), "sesiones": SESION_DE.get(simbolo, []),
            "proximo_cambio": None if cambio is None else {"evento": cambio[0], "en": cambio[1].isoformat()},
            "verificado": verificado(simbolo)}


def todos() -> tuple[str, ...]:
    return FOREX + METALES + ENERGIA + INDICES_US + ("GER40", "UK100", "JP225") + CRIPTO + ACCIONES


def calendario(t: datetime | None = None) -> dict:
    """Lo que consume el Master Trader y el sitio: sesiones abiertas ahora, semana de forex y estado por activo."""
    t = (t or datetime.now(UTC)).astimezone(UTC)
    return {
        "generado_en": t.isoformat(),
        "sesiones_abiertas": sesiones_abiertas(t),
        "sesiones": {n: {"zona": str(tz), "abre": a.strftime("%H:%M"), "cierra": b.strftime("%H:%M")} for n, (tz, a, b) in SESIONES.items()},
        "semana_forex": {"abre": "domingo 17:00 Nueva York (primera vela: sesion de Australia)", "cierra": "viernes 17:00 Nueva York (ultima vela de Nueva York)"},
        "activos": [estado(s, t) for s in todos()],
        "aviso": "Indices, energia y acciones tienen horarios provisionales (verificado=false) hasta compararlos con los de XM.",
    }


def demo() -> None:
    u = lambda *a: datetime(*a, tzinfo=UTC)
    # viernes 4 dic 2026 (invierno, NY = UTC-5): cierra 22:00 UTC; domingo 6 dic abre 22:00 UTC
    assert abierto("EURUSD", u(2026, 12, 4, 21, 59)) and not abierto("EURUSD", u(2026, 12, 4, 22, 0))
    assert not abierto("EURUSD", u(2026, 12, 5, 12)) and not abierto("XAUUSD", u(2026, 12, 6, 21, 59))
    assert abierto("EURUSD", u(2026, 12, 6, 22, 0)) and abierto("EURUSD", u(2026, 12, 7, 0, 30))
    # verano (NY = UTC-4): cierra 21:00 UTC
    assert abierto("EURUSD", u(2026, 7, 3, 20, 59)) and not abierto("EURUSD", u(2026, 7, 3, 21, 0))
    assert all(abierto(s, u(2026, 12, 5, 3)) for s in CRIPTO)
    # acciones: 9:30-16:00 NY lun-vie y sin festivos
    assert abierto("NVDA", u(2026, 12, 7, 14, 30)) and not abierto("NVDA", u(2026, 12, 7, 14, 29)) and not abierto("NVDA", u(2026, 12, 7, 21, 0))
    assert abierto("NVDA", u(2026, 7, 6, 13, 30)) and not abierto("NVDA", u(2026, 11, 26, 16, 0))
    # futuros: pausa diaria 17-18 NY y apertura del domingo 18:00 NY
    assert not abierto("US30", u(2026, 12, 7, 22, 30)) and abierto("US30", u(2026, 12, 7, 23, 0)) and not abierto("WTIUSD", u(2026, 12, 6, 22, 30))
    assert abierto("WTIUSD", u(2026, 12, 6, 23, 0))
    # proximos cambios
    assert proximo_cambio("EURUSD", u(2026, 12, 4, 20, 10)) == ("cierra", u(2026, 12, 4, 22, 0))
    assert proximo_cambio("EURUSD", u(2026, 12, 5, 10)) == ("abre", u(2026, 12, 6, 22, 0))
    assert proximo_cambio("BTCUSD", u(2026, 12, 5, 10)) is None
    assert sesiones_abiertas(u(2026, 12, 7, 15)) == ["Londres", "Nueva York"] and sesiones_abiertas(u(2026, 12, 7, 1)) == ["Australia", "Asia"] and sesiones_abiertas(u(2026, 12, 6, 22, 5)) == ["Australia"]
    assert sesiones_abiertas(u(2026, 12, 5, 15)) == []
    c = calendario(u(2026, 12, 7, 0, 30))
    assert len(c["activos"]) == 34 and set(todos()) == set(SESION_DE) | set(FOREX) | set(ENERGIA) | set(INDICES_US) | set(ACCIONES) | {"GER40", "UK100", "JP225"} | set(METALES) | set(CRIPTO)
    e = {a["simbolo"]: a for a in c["activos"]}
    assert e["EURUSD"]["abierto"] and not e["NVDA"]["abierto"] and e["NVDA"]["sesiones"] == ["Nueva York"] and e["EURUSD"]["verificado"] and not e["NVDA"]["verificado"]
    print("master.calendario.demo() OK")


if __name__ == "__main__":
    demo()
