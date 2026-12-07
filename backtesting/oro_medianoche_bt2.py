"""Backtest del robot MexTradeBot_OroMedianoche: sin stop normal, stop de emergencia y breakeven.
Lee xau_h1.csv (Dukascopy bid H1, UTC) del directorio actual. Entrada = bid + spread (ask).
Orden dentro de una vela desconocido -> supuesto conservador (la perdida/stop ocurre primero)."""
import pandas as pd, numpy as np
d = pd.read_csv('xau_h1.csv', index_col=0, parse_dates=True)
d.index = d.index.tz_convert('Europe/Madrid')
d['day'] = d.index.date
days = {k: g for k, g in d.groupby('day')}
keys = sorted(days)
mid = pd.Timestamp('2018-06-01', tz='Europe/Madrid')

def run(spread, emerg, be, win=9, hold=7, min_prev=12):
    tr = []
    for k in keys:
        prev = (pd.Timestamp(k) - pd.Timedelta(days=1)).date()
        if prev not in days or len(days[prev]) < min_prev: continue
        pdh = days[prev].high.max(); g = days[k]
        if g.index[0].hour != 0 or g.open.iloc[0] + spread >= pdh: continue
        ent = None
        for ts, r in g.iterrows():
            if ts.hour >= win: break
            if r.high + spread >= pdh: ent = (ts, max(pdh, r.open + spread)); break
        if ent is None: continue
        t0, ep = ent
        sl_em = ep * (1 - emerg / 100) if emerg > 0 else -1e9
        trig = ep * (1 + be / 100) if be > 0 else 1e9
        w = d.loc[t0:t0 + pd.Timedelta(hours=hold)]
        xp = None; stop = sl_em; armed = False
        for ts, r in w.iterrows():
            if ts >= t0 + pd.Timedelta(hours=hold) and ts > t0: xp = r.open; break
            if r.low <= stop: xp = min(stop, r.open) if ts > t0 else stop; break
            if not armed and ts > t0 and r.high >= trig:      # breakeven: desde la vela siguiente a la entrada
                armed = True; stop = max(stop, ep)
                if r.low <= stop: xp = ep; break               # conservador: toca el stop en la misma vela
        if xp is None: xp = w.close.iloc[-1]
        tr.append((ts if False else t0, ep, xp, xp - ep))
    return pd.DataFrame(tr, columns=['ts', 'ep', 'xp', 'pnl'])

def stats(t, name):
    if len(t) == 0: return f"{name}: sin operaciones"
    w = t.pnl[t.pnl > 0].sum(); l = -t.pnl[t.pnl < 0].sum(); eq = t.pnl.cumsum()
    return (f"{name}: n={len(t)} win={100*(t.pnl>0).mean():.0f}% cero={100*(t.pnl.abs()<0.005).mean():.0f}% "
            f"total={t.pnl.sum():.0f} prom={t.pnl.mean():.2f} PF={w/l if l else np.inf:.2f} "
            f"DD={(eq.cummax()-eq).max():.0f} peor={t.pnl.min():.0f}")

if __name__ == '__main__':
    for sp in (0.3, 0.5):
        for be in (0, 0.2, 0.3, 0.5, 0.75):
            t = run(sp, 2.0, be)
            print(f"== spread {sp} | emergencia 2% | breakeven {be or 'no'}")
            print(' ', stats(t, 'todo')); print(' ', stats(t[t.ts < mid], '2010-18')); print(' ', stats(t[t.ts >= mid], '2018-26'))
