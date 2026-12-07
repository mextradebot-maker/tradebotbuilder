import pandas as pd, numpy as np, sys
d=pd.read_csv('xau_h1.csv',index_col=0,parse_dates=True)
d.index=d.index.tz_convert('Europe/Madrid')
d['day']=d.index.normalize().tz_localize(None) if d.index.tz is None else d.index.tz_convert('Europe/Madrid').date
d['h']=d.index.hour
days={k:g for k,g in d.groupby('day')}
keys=sorted(days)
def run(spread,use_sl,min_prev=12,win=9,hold=7):
    tr=[]
    for i,k in enumerate(keys):
        prev=pd.Timestamp(k)-pd.Timedelta(days=1); prev=prev.date()
        if prev not in days or len(days[prev])<min_prev: continue
        p=days[prev]; pdh=p.high.max(); sl=p.loc[p.high.idxmax(),'low']  # primera vela con el max
        g=days[k]
        if g.index[0].hour!=0: continue
        if g.open.iloc[0]+spread>=pdh: continue
        entry=None
        for ts,r in g.iterrows():
            if r.h>=win: break
            ask_hi=r.high+spread
            if ask_hi>=pdh:
                entry=(ts, max(pdh, r.open+spread)); break
        if entry is None: continue
        ts0,ep=entry
        # salida
        full=d.loc[ts0:ts0+pd.Timedelta(hours=hold)+pd.Timedelta(hours=1)]
        exit_p=None
        for ts,r in full.iterrows():
            if ts>=ts0+pd.Timedelta(hours=hold):
                exit_p=r.open; break
            if use_sl and r.low<=sl:
                exit_p=min(sl,r.open) if ts>ts0 else sl; break
        if exit_p is None: exit_p=full.close.iloc[-1]
        R=ep-sl
        tr.append((ts0,ep,exit_p,exit_p-ep,R))
    t=pd.DataFrame(tr,columns=['ts','ep','xp','pnl','risk']); return t
def stats(t,name):
    if len(t)==0: print(name,'sin operaciones'); return
    w=t.pnl[t.pnl>0].sum(); l=-t.pnl[t.pnl<0].sum()
    eq=t.pnl.cumsum(); dd=(eq.cummax()-eq).max()
    print(f"{name}: n={len(t)} win={100*(t.pnl>0).mean():.1f}% total={t.pnl.sum():.0f} prom={t.pnl.mean():.2f} PF={w/l if l else np.inf:.2f} DDmax={dd:.0f} riesgo_med={t.risk.median():.1f} R_prom={(t.pnl/t.risk).mean():.2f}")
for use_sl in (True,False):
    for sp in (0.0,0.3,0.5):
        t=run(sp,use_sl); mid=pd.Timestamp('2018-06-01',tz='Europe/Madrid')
        print('=== SL' if use_sl else '=== SIN SL','spread',sp)
        stats(t,'todo'); stats(t[t.ts<mid],'2010-18'); stats(t[t.ts>=mid],'2018-26')
        if sp==0.3 and use_sl:
            t['y']=t.ts.dt.year; print(t.groupby('y').pnl.agg(['count','sum']).T.to_string())
            t.to_csv('trades_sl.csv',index=False)
