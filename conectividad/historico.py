"""Velas históricas — única fuente: las velas de XM guardadas en el almacén (conectividad/almacen.py).

El colector del VPS (colector_velas.py) y el cargador de historial (cargar_historial_xm.py) las mantienen al día; aquí
solo se leen. No se descarga nada de ninguna otra parte: si el almacén no tiene las velas, se avisa con un error claro.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

# Catálogo de 34 símbolos: los que tienen historial en XM y son operables en el broker que usan los alumnos.
# (Cobre y TRXUSD quedaron fuera: TRX no existe en XM y el cobre solo existe como futuro con vencimiento.
# Acciones MX retiradas el 3 oct 2026: XM solo tiene sus ADR en USD.) El orden no importa; solo se usan los nombres.
SIMBOLOS = (
    # Forex majors
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
    # Metales (XM: XAUUSD="GOLD", XAGUSD="SILVER")
    "XAUUSD", "XAGUSD",
    # Forex cruces
    "EURGBP", "EURJPY", "GBPJPY", "AUDJPY", "EURAUD", "AUDCAD", "NZDJPY", "CADJPY",
    # Índices (XM: sufijo "Cash", ej. "US30Cash")
    "US30", "US100", "US500", "GER40", "UK100", "JP225",
    # Metales/energía (XM: WTI="OILCash", Brent="BRENTCash")
    "XPTUSD", "XPDUSD", "WTIUSD", "BRENTUSD",
    # Cripto
    "BTCUSD", "ETHUSD", "XRPUSD",
    # Acciones US (XM llama a Meta "Facebook")
    "GOOGL", "NVDA", "META", "WMT",
)

# FUENTE UNICA de las 7 temporalidades (Etapa 2, decision de Ricardo 29 sep 2026): el
# nombre incluye la vela. Cada temporalidad tiene su PROPIA tendencia (XAUUSD daba venta
# rentable en H4 pero no en H1), asi que no se comparan contra una direccion compartida.
# dias / swing_length: barrido 27 sep 2026 (spec 2026-09-27-calibracion-swing-length-design.md).
# diaria = se recalcula una vez al dia (08:00 Mexico); las demas al cierre de su vela.
# solo_compras = regla de negocio "solo se entrega si la tendencia real es alcista".
# "intervalo" = nombre de la vela pedida al almacen (hoy igual a "vela"; se conserva porque muchos modulos lo leen).
def _t(vela, mayor, dias, swing, diaria=False, swing_perfil=False):
    return {"vela": vela, "vela_mayor": mayor, "intervalo": vela, "dias": dias, "swing_length": swing,
            "diaria": diaria, "solo_compras": swing_perfil, "es_swing": swing_perfil}


TEMPORALIDADES = {
    "Scalping 15m": _t("15m", "1H", 60, 8),
    "Scalping 30m": _t("30m", "1H", 120, 8),
    "Intraday 1H": _t("1H", "D", 365, 10),
    "Intraday 4H": _t("4H", "D", 365, 10),
    "Intraday D": _t("D", "S", 1095, 10, diaria=True),
    "Swing (S)": _t("S", "M", 1095, 5, diaria=True, swing_perfil=True),
    "Swing (M)": _t("M", "M", 2555, 5, diaria=True, swing_perfil=True),
}

# Nombres viejos: solo se aceptan de entrada (Telegram callback_data ya entregados, EA viejo,
# n8n); nunca se guardan ni se devuelven.
ALIAS_TEMPORALIDAD = {
    "Scalping": "Scalping 15m",
    "Intraday": "Intraday 1H",
    "Swing (H)": "Intraday 4H",
    "Swing": "Intraday 4H",
}


def resolver_temporalidad(nombre: str) -> str:
    """Nombre canonico de `nombre` (canonico o alias); ValueError si no existe."""
    if nombre in TEMPORALIDADES:
        return nombre
    if nombre in ALIAS_TEMPORALIDAD:
        return ALIAS_TEMPORALIDAD[nombre]
    raise ValueError(f"temporalidad desconocida: {nombre!r} (validas: {list(TEMPORALIDADES) + list(ALIAS_TEMPORALIDAD)})")


# Compatibilidad: canonicos + alias -> vela pedida al almacen.
TEMPORALIDAD_A_INTERVALO = {**{n: t["intervalo"] for n, t in TEMPORALIDADES.items()},
                            **{a: TEMPORALIDADES[c]["intervalo"] for a, c in ALIAS_TEMPORALIDAD.items()}}

# Tipos de robot con la regla "solo se entrega si la tendencia real es alcista" (decision de
# Ricardo, ver motor_smc/tendencia.py). Quien orqueste la entrega debe revisar
# `tipoRobot in TIPOS_SOLO_ALCISTA`.
TIPOS_SOLO_ALCISTA = {n for n, t in TEMPORALIDADES.items() if t["solo_compras"]}

# vela pedida -> (serie base guardada, serie derivada o None). Solo se guardan 15m, 1H y D.
_ALMACEN = {"15m": ("15m", None), "30m": ("15m", "30m"), "1H": ("1H", None), "4H": ("1H", "4H"),
            "D": ("D", None), "S": ("D", "S"), "M": ("D", "M")}
# Bordes: 15m/30m/4H devuelven la vela que CONTIENE `inicio`; 1H y D empiezan en la primera vela >= `inicio`;
# todas terminan en la última vela <= `fin`.
_VELA_QUE_CONTIENE = {"15m": "15min", "30m": "30min", "4H": "4h"}
# 30m/4H traen la vela completa aunque pase de `fin`: se leen las velas base de ese bloque.
_EXTRA_FIN = {"30m": timedelta(minutes=15), "4H": timedelta(hours=3)}


def obtener_velas(simbolo: str, inicio: datetime, fin: datetime, intervalo: str = "1H",
                  exigir_cobertura: bool = False):
    """Velas de XM del almacén (open/high/low/close/volume float64, índice DatetimeIndex UTC).

    `simbolo` debe ser uno de SIMBOLOS; `intervalo` una vela de TEMPORALIDADES ("15m", "30m", "1H", "4H", "D", "S", "M").
    `exigir_cobertura=True` (backtest largo): además exige que la carga registrada cubra `inicio`.
    Sin base de datos, con símbolo/vela desconocidos o si el almacén falla, lanza RuntimeError (nunca devuelve
    datos de otra fuente)."""
    if simbolo not in SIMBOLOS or intervalo not in _ALMACEN or not os.environ.get("DATABASE_URL"):
        raise RuntimeError(f"velas de XM no disponibles para {simbolo} {intervalo}: solo salen del almacen")
    try:
        return _velas_almacen(simbolo, inicio, fin, intervalo, exigir_cobertura)
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"el almacen fallo para {simbolo} {intervalo}: {e}") from e


def _velas_almacen(simbolo, inicio, fin, intervalo, exigir_cobertura=False):
    from conectividad import almacen
    import pandas as pd

    serie, derivada = _ALMACEN[intervalo]
    # .timestamp(): una fecha naive es hora local de la máquina, como siempre
    ini = pd.Timestamp(datetime.fromtimestamp(inicio.timestamp(), timezone.utc))
    f = pd.Timestamp(datetime.fromtimestamp(fin.timestamp(), timezone.utc))
    lo = ini.floor(_VELA_QUE_CONTIENE[intervalo]) if intervalo in _VELA_QUE_CONTIENE else ini
    if exigir_cobertura:
        c = almacen.carga(simbolo, serie)
        if c is None or c[0] > lo:
            raise RuntimeError(f"almacen no cubre {simbolo} {serie} desde {lo}")
    base = almacen.leer(simbolo, serie, lo, f + _EXTRA_FIN.get(intervalo, timedelta(0)))
    if derivada is None:
        return base
    out = almacen.agregar(base, derivada)
    return out[out.index <= f]


def _demo_temporalidades() -> None:
    """Sin red: mapa unico de las 7 temporalidades y sus alias."""
    assert list(TEMPORALIDADES) == ["Scalping 15m", "Scalping 30m", "Intraday 1H", "Intraday 4H", "Intraday D",
                                    "Swing (S)", "Swing (M)"]
    for n in TEMPORALIDADES:
        assert resolver_temporalidad(n) == n
    assert [resolver_temporalidad(a) for a in ("Scalping", "Intraday", "Swing (H)", "Swing")] == \
        ["Scalping 15m", "Intraday 1H", "Intraday 4H", "Intraday 4H"]
    try:
        resolver_temporalidad("Nope")
        raise AssertionError("debio fallar")
    except ValueError:
        pass
    assert TIPOS_SOLO_ALCISTA == {"Swing (S)", "Swing (M)"}
    assert TEMPORALIDAD_A_INTERVALO["Swing"] == TEMPORALIDAD_A_INTERVALO["Intraday 4H"]
    assert [t["dias"] for t in TEMPORALIDADES.values()] == [60, 120, 365, 365, 1095, 1095, 2555]
    assert len(SIMBOLOS) == 34 and len(set(SIMBOLOS)) == 34
    assert all(t["intervalo"] in _ALMACEN for t in TEMPORALIDADES.values())
    print("conectividad.historico._demo_temporalidades() OK")


def _demo_almacen_simulado() -> None:
    """Sin red ni BD: obtener_velas solo lee del almacen (simulado) y agrega 4H / S; nunca busca otra fuente."""
    import numpy as np
    import pandas as pd
    from conectividad import almacen

    ix = pd.date_range("2026-01-05", periods=24 * 10, freq="1h", tz="UTC", name="timestamp", unit="ms")
    c = 100 + np.arange(len(ix), dtype=float)
    base = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c + .5, "volume": 1.0}, index=ix)
    pedidos = []

    def leer(sim, serie, a, b):
        pedidos.append((sim, serie, a, b))
        return base[(base.index >= a) & (base.index <= b)]

    orig_leer, orig_carga, url = almacen.leer, almacen.carga, os.environ.get("DATABASE_URL")
    almacen.leer, os.environ["DATABASE_URL"] = leer, "postgresql://simulado"
    try:
        ini, fin = datetime(2026, 1, 6, tzinfo=timezone.utc), datetime(2026, 1, 8, 12, tzinfo=timezone.utc)
        h1 = obtener_velas("XAUUSD", ini, fin, "1H")
        assert pedidos[-1][1] == "1H" and h1.index[0] == pd.Timestamp(ini) and h1.index[-1] == pd.Timestamp(fin)
        h4 = obtener_velas("XAUUSD", ini, fin, "4H")
        assert pedidos[-1][1] == "1H" and h4.index[0] == pd.Timestamp("2026-01-06 00:00", tz="UTC")
        assert h4.index[-1] <= pd.Timestamp(fin) and (h4.index.hour % 4 == 0).all()
        # simbolo o vela desconocidos, o sin BD: error claro, nunca otra fuente
        for args in (("NOEXISTE", ini, fin, "1H"), ("XAUUSD", ini, fin, "2H")):
            try:
                obtener_velas(*args)
                raise AssertionError("debio fallar")
            except RuntimeError:
                pass
        # exigir_cobertura: sin cobertura registrada falla; con ella pasa
        almacen.carga = lambda s, se: None
        try:
            obtener_velas("XAUUSD", ini, fin, "1H", exigir_cobertura=True)
            raise AssertionError("debio fallar sin cobertura")
        except RuntimeError:
            pass
        almacen.carga = lambda s, se: (pd.Timestamp("2025-01-01", tz="UTC"), pd.Timestamp(fin), None)
        assert len(obtener_velas("XAUUSD", ini, fin, "1H", exigir_cobertura=True)) == len(h1)
        del os.environ["DATABASE_URL"]
        try:
            obtener_velas("XAUUSD", ini, fin, "1H")
            raise AssertionError("debio fallar sin BD")
        except RuntimeError:
            pass
    finally:
        almacen.leer, almacen.carga = orig_leer, orig_carga
        if url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = url
    print("conectividad.historico._demo_almacen_simulado() OK")


def demo() -> None:
    _demo_temporalidades()
    _demo_almacen_simulado()


if __name__ == "__main__":
    demo()
