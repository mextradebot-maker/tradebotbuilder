"""Almacen de velas en Postgres: series base 15m / 1H / D; 30m, 4H, S y M se derivan.

`leer` devuelve lo mismo que `obtener_velas` (open/high/low/close/volume float64,
indice DatetimeIndex UTC) para poder sustituirlo de forma transparente.
"""
import logging
import os
import threading
from contextlib import contextmanager

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)
# maximo de conexiones Postgres simultaneas del almacen por proceso (hilos HTTP + refresco + carga)
_CONEXIONES = threading.BoundedSemaphore(4)


@contextmanager
def get_conn():
    # import perezoso: importar persistencia corre las migraciones y exige DATABASE_URL
    from persistencia.conexion import get_conn as _g
    with _CONEXIONES, _g() as conn:
        yield conn


# Unica fuente: las velas de XM (historial del MT5 de XM + colector del VPS, conectividad/historial_xm.py).
T_VELAS, T_CARGA = "velas_xm", "velas_carga_xm"
COLS = ["open", "high", "low", "close", "volume"]
# serie derivada -> (serie base, regla de resample). 4H alinea a 00/04/.. UTC (origen = medianoche).
DERIVADAS = {"30m": ("15m", "30min"), "4H": ("1H", "4h"), "S": ("D", "W-MON"), "M": ("D", "MS")}
_AGG = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}


def agregar(df_base: pd.DataFrame, serie_destino: str) -> pd.DataFrame:
    # ponytail: incluye el bloque en curso/parcial igual que obtener_velas con S/M; no exige bloques
    # completos porque los cierres de mercado dejan bloques legitimos con menos velas base.
    regla = DERIVADAS[serie_destino][1]
    if df_base.empty:
        return df_base
    return (df_base.resample(regla, label="left", closed="left").agg(_AGG).dropna(subset=["open"]))


def guardar(simbolo: str, serie: str, df: pd.DataFrame, lote: int = 5000) -> int:
    """Upsert por lotes; la ultima vela puede corregirse. Devuelve filas escritas."""
    if df.empty:
        return 0
    idx = df.index.tz_localize("UTC") if df.index.tz is None else df.index.tz_convert("UTC")
    filas = [(simbolo, serie, ts.to_pydatetime(), *r)
             for ts, r in zip(idx, df[COLS].astype(float).itertuples(index=False, name=None))]
    sql = f"""INSERT INTO {T_VELAS} (simbolo, serie, ts, open, high, low, close, volume)
             VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
             ON CONFLICT (simbolo, serie, ts) DO UPDATE SET
               open = EXCLUDED.open, high = EXCLUDED.high, low = EXCLUDED.low,
               close = EXCLUDED.close, volume = EXCLUDED.volume"""
    with get_conn() as conn, conn.cursor() as cur:
        for i in range(0, len(filas), lote):
            cur.executemany(sql, filas[i:i + lote])
    return len(filas)


def leer(simbolo: str, serie: str, inicio, fin) -> pd.DataFrame:
    """Velas con inicio <= ts <= fin (naive = UTC)."""
    with get_conn() as conn:
        filas = conn.execute(
            f"SELECT ts, open, high, low, close, volume FROM {T_VELAS} "
            "WHERE simbolo = %s AND serie = %s AND ts >= %s AND ts <= %s ORDER BY ts",
            (simbolo, serie, _utc(inicio), _utc(fin))).fetchall()
    df = pd.DataFrame(filas, columns=["ts", *COLS])
    # resolucion ms
    df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("ts"), utc=True), name="timestamp").as_unit("ms")
    return df.astype("float64")


def rango(simbolo: str, serie: str):
    """(vela mas antigua, vela mas reciente) guardadas, o None si no hay."""
    with get_conn() as conn:
        d, h = conn.execute(f"SELECT min(ts), max(ts) FROM {T_VELAS} WHERE simbolo = %s AND serie = %s",
                            (simbolo, serie)).fetchone()
    return None if d is None else (pd.Timestamp(d), pd.Timestamp(h))


def carga(simbolo: str, serie: str):
    """(desde, hasta, sincronizado) de la cobertura contigua registrada en velas_carga, o None.
    desde = inicio pedido de la descarga (no la primera vela: un fin de semana no rompe la cobertura);
    hasta = ultima vela guardada; sincronizado (columna actualizado_en) = ultima vez que una descarga llego
    hasta el cierre mas reciente de la serie."""
    with get_conn() as conn:
        f = conn.execute(f"SELECT desde, hasta, actualizado_en FROM {T_CARGA} WHERE simbolo = %s AND serie = %s",
                         (simbolo, serie)).fetchone()
    return None if f is None or f[0] is None else tuple(_utc(x) for x in f)


def registrar_carga(simbolo: str, serie: str, desde, hasta, sincronizado=None) -> None:
    """Amplia la cobertura con [desde, hasta] solo si se traslapa (no salta huecos); nunca la achica ni
    atrasa `sincronizado`, aunque escriban varios hilos/procesos a la vez (LEAST/GREATEST en una sola
    sentencia). `sincronizado=None` (descarga que no llego al cierre actual) no lo toca. No toca `completa`."""
    with get_conn() as conn:
        conn.execute(
            f"""INSERT INTO {T_CARGA} (simbolo, serie, desde, hasta, actualizado_en)
               VALUES (%s, %s, %s, %s, COALESCE(%s, 'epoch'::timestamptz))
               ON CONFLICT (simbolo, serie) DO UPDATE SET
                 desde = LEAST({T_CARGA}.desde, EXCLUDED.desde),
                 hasta = GREATEST({T_CARGA}.hasta, EXCLUDED.hasta),
                 actualizado_en = GREATEST({T_CARGA}.actualizado_en, EXCLUDED.actualizado_en)
               WHERE {T_CARGA}.hasta IS NULL
                  OR (EXCLUDED.desde <= {T_CARGA}.hasta AND EXCLUDED.hasta >= {T_CARGA}.desde)""",
            (simbolo, serie, _utc(desde), _utc(hasta), None if sincronizado is None else _utc(sincronizado)))


def sincronizadas(series=("15m", "1H")) -> dict:
    """{(simbolo, serie): ultima sincronizacion} de las series base dadas, en una sola consulta (la usa el
    refresco para saltarse la espera de publicacion cuando el almacen ya trae la vela recien cerrada)."""
    with get_conn() as conn:
        filas = conn.execute(f"SELECT simbolo, serie, actualizado_en FROM {T_CARGA} WHERE serie = ANY(%s)",
                             (list(series),)).fetchall()
    return {(s, se): _utc(t) for s, se, t in filas if t is not None}


def completas() -> set:
    """{(simbolo, serie)} con la carga historica terminada."""
    with get_conn() as conn:
        return set(conn.execute(f"SELECT simbolo, serie FROM {T_CARGA} WHERE completa").fetchall())


# = refresco.MARGEN_DATOS: margen tras el cierre de una vela antes de considerar fresca una sincronizacion
# (la vela recien cerrada pudo faltar o venir parcial).
MARGEN_PUBLICACION = pd.Timedelta(minutes=2)


def _utc(t):
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tz is None else t.tz_convert("UTC")


def demo() -> None:
    import sys

    # --- agregacion offline (sin BD) ---
    ix = pd.date_range("2026-01-05 00:00", periods=96, freq="15min", tz="UTC", unit="ms")  # lunes, 1 dia
    rng = np.random.default_rng(1)
    c = 100 + rng.normal(size=96).cumsum()
    base = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c + .1, "volume": rng.uniform(1, 5, 96)}, index=ix)
    a = agregar(base, "30m")
    assert len(a) == 48 and a.iloc[0].open == base.iloc[0].open and a.iloc[0].close == base.iloc[1].close
    assert a.iloc[0].high == base.iloc[:2].high.max() and a.iloc[0].volume == base.iloc[:2].volume.sum()
    h = agregar(base, "4H")
    assert len(h) == 6 and h.index[1] == pd.Timestamp("2026-01-05 04:00", tz="UTC")
    s = agregar(base, "S")
    assert len(s) == 1 and s.index[0] == pd.Timestamp("2026-01-05", tz="UTC")
    assert agregar(base.iloc[0:0], "4H").empty
    print("conectividad.almacen.demo(): agregacion OK")

    if not os.environ.get("DATABASE_URL"):
        print("conectividad.almacen.demo(): DATABASE_URL sin definir -> se omiten las pruebas de Postgres", file=sys.stdout)
        return
    import persistencia  # noqa: F401  (corre migraciones)
    sim = "_TEST_ALM"
    with get_conn() as conn:
        conn.execute(f"DELETE FROM {T_VELAS} WHERE simbolo = %s", (sim,))
    assert rango(sim, "15m") is None and leer(sim, "15m", ix[0], ix[-1]).empty
    assert guardar(sim, "15m", base) == 96
    got = leer(sim, "15m", ix[0], ix[-1])
    pd.testing.assert_frame_equal(got, base.astype("float64"), check_freq=False, check_names=False)
    assert got.index.tz is not None and str(got.index.tz) == "UTC" and (got.dtypes == "float64").all()
    assert rango(sim, "15m") == (ix[0], ix[-1])
    assert len(leer(sim, "15m", ix[10].tz_localize(None), ix[20].tz_localize(None))) == 11  # naive = UTC, inclusivo
    # upsert: corrige la ultima vela, sin duplicar
    corr = base.iloc[-1:].copy()
    corr["close"] = 999.0
    guardar(sim, "15m", corr)
    got = leer(sim, "15m", ix[0], ix[-1])
    assert len(got) == 96 and got.iloc[-1].close == 999.0
    with get_conn() as conn:
        conn.execute(f"DELETE FROM {T_VELAS} WHERE simbolo = %s", (sim,))
    print("conectividad.almacen.demo(): Postgres OK")


if __name__ == "__main__":
    demo()
