import pandas as pd, dukascopy_python as dp
from dukascopy_python import instruments as inst
from datetime import datetime
out=[]
for y in range(2010,2027):
    a=datetime(y,1,1); b=datetime(y+1,1,1) if y<2026 else datetime(2026,10,31)
    for t in range(3):
        try:
            df=dp.fetch(inst.INSTRUMENT_FX_METALS_XAU_USD, dp.INTERVAL_HOUR_1, dp.OFFER_SIDE_BID, a, b)
            break
        except Exception as e:
            print(y,'err',e); df=None
    print(y, None if df is None else len(df), flush=True)
    if df is not None and len(df): out.append(df)
d=pd.concat(out); d=d[~d.index.duplicated()].sort_index()
d.to_csv('xau_h1.csv'); print(d.index.min(), d.index.max(), len(d)); print(d.index.tz)
