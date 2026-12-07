"""Backtest del robot OroMedianoche con velas H1 de XM (GOLD) y spread real por vela.
Uso: python oro_medianoche_bt_xm.py <gold_h1_xm.csv> [xau_h1_dukascopy.csv]
- La hora de XM (servidor) = GMT+2 en invierno y GMT+3 con horario de verano de EE. UU. -> se pasa a UTC y a Barcelona.
- Antes de ~mediados de 2013 XM solo tiene 1 barra por dia en 'H1': se descarta (se usa desde la primera vela con 24 barras/dia).
- Spread por vela en puntos (1 punto = 0.01); en las velas con spread 0 (antes de mediados de 2014) se usa SPREAD_RELLENO.
- Entrada al ask = bid + spread de la vela; salidas al bid. Sin comision (supuesto)."""
import sys
import numpy as np
import pandas as pd

SPREAD_RELLENO = 0.30   # USD por oz donde XM no guardo spread
EMERG = 2.0             # % bajo la entrada
mid = pd.Timestamp('2020-06-01', tz='Europe/Madrid')


def domingo(y, m, n):
    d = pd.Timestamp(y, m, 1)
    return d + pd.Timedelta(days=(6 - d.weekday()) % 7 + 7 * (n - 1))


def servidor_a_utc(w: pd.Series) -> pd.DatetimeIndex:
    """w: hora de pared del servidor XM (naive). DST de EE. UU.: 2.o dom de marzo 07:00 UTC -> 1.er dom de nov 06:00 UTC."""
    tent = w - pd.Timedelta(hours=2)
    dst = pd.Series(False, index=w.index)
    for y in range(w.dt.year.min(), w.dt.year.max() + 1):
        ini = domingo(y, 3, 2) + pd.Timedelta(hours=7); fin = domingo(y, 11, 1) + pd.Timedelta(hours=6)
        dst |= (tent >= ini) & (tent < fin)
    return pd.DatetimeIndex(w - pd.to_timedelta(np.where(dst, 3, 2), unit='h')).tz_localize('UTC')


def cargar_xm(ruta):
    d = pd.read_csv(ruta)
    d['w'] = pd.to_datetime(d.time, unit='s')
    d.index = servidor_a_utc(d.w).tz_convert('Europe/Madrid')
    d = d[~d.index.duplicated()].sort_index()
    d['sp'] = np.where(d.spread > 0, d.spread * 0.01, SPREAD_RELLENO)
    cnt = d.groupby(d.index.date).size()
    primero = cnt[cnt >= 20].index[0]                       # primera fecha con velas por hora
    d = d[d.index.date >= primero]
    return d[['open', 'high', 'low', 'close', 'sp']]


def cargar_duka(ruta, desde):
    d = pd.read_csv(ruta, index_col=0, parse_dates=True)
    d.index = d.index.tz_convert('Europe/Madrid')
    d['sp'] = 0.30
    return d[d.index >= desde][['open', 'high', 'low', 'close', 'sp']]


def run(d, emerg=EMERG, win=9, hold=7, min_prev=12, sp_fijo=None):
    d = d.copy(); d['day'] = d.index.date
    days = {k: g for k, g in d.groupby('day')}
    tr = []
    for k in sorted(days):
        prev = (pd.Timestamp(k) - pd.Timedelta(days=1)).date()
        if prev not in days or len(days[prev]) < min_prev: continue
        pdh = days[prev].high.max(); g = days[k]
        sp0 = sp_fijo if sp_fijo is not None else g.sp.iloc[0]
        if g.index[0].hour != 0 or g.open.iloc[0] + sp0 >= pdh: continue
        ent = None
        for ts, r in g.iterrows():
            if ts.hour >= win: break
            s = sp_fijo if sp_fijo is not None else r.sp
            if r.high + s >= pdh: ent = (ts, max(pdh, r.open + s)); break
        if ent is None: continue
        t0, ep = ent
        stop = ep * (1 - emerg / 100) if emerg > 0 else -1e9
        w = d.loc[t0:t0 + pd.Timedelta(hours=hold)]
        xp = None
        for ts, r in w.iterrows():
            if ts >= t0 + pd.Timedelta(hours=hold) and ts > t0: xp = r.open; break
            if r.low <= stop: xp = min(stop, r.open) if ts > t0 else stop; break
        if xp is None: xp = w.close.iloc[-1]
        tr.append((t0, ep, xp, xp - ep))
    return pd.DataFrame(tr, columns=['ts', 'ep', 'xp', 'pnl'])


def stats(t, nombre):
    if len(t) == 0: return f"{nombre}: sin operaciones"
    w = t.pnl[t.pnl > 0].sum(); l = -t.pnl[t.pnl < 0].sum(); eq = t.pnl.cumsum()
    return (f"{nombre}: n={len(t)} win={100*(t.pnl>0).mean():.0f}% total={t.pnl.sum():.0f} prom={t.pnl.mean():.2f} "
            f"PF={w/l if l else np.inf:.2f} DD={(eq.cummax()-eq).max():.0f} peor={t.pnl.min():.0f}")


def informe(t, titulo):
    print(f"== {titulo}")
    print(' ', stats(t, 'todo'))
    print(' ', stats(t[t.ts < mid], 'primera mitad'))
    print(' ', stats(t[t.ts >= mid], 'segunda mitad'))
    t = t.assign(y=t.ts.dt.year); print(t.groupby('y').pnl.agg(['count', 'sum']).round(0).T.to_string())


if __name__ == '__main__':
    xm = cargar_xm(sys.argv[1])
    print(f"XM: {len(xm)} velas, {xm.index[0]} -> {xm.index[-1]}")
    informe(run(xm), 'XM, spread real por vela, emergencia 2 %')
    informe(run(xm, sp_fijo=0.30), 'XM, spread fijo 0.30, emergencia 2 %')
    if len(sys.argv) > 2:
        du = cargar_duka(sys.argv[2], xm.index[0])
        informe(run(du), 'Dukascopy, mismo periodo, spread 0.30, emergencia 2 %')
