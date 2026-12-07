"""Baja el historial de velas de XM (MT5), H1 y M15, de TODOS los activos del catalogo, con el spread por vela.
Solo lectura: no opera ni toca cuentas. Va al servidor-hora de XM sin convertir.
Uso (VPS, desde C:\\MTB):  python descargar_velas_xm.py            # los 34 activos
                           python descargar_velas_xm.py GOLD       # solo uno (nombre XM)
Salida: carpeta xm_velas\\<SIMBOLO_XM>_H1.csv / _M15.csv, resumen_xm_velas.csv y xm_velas.zip (para pasarlo de una vez)."""
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5
import pandas as pd

from api.catalogo import SIMBOLO_XM

RUTA = os.environ.get("COLECTOR_MT5_PATH", r"C:\MT5\cuenta1\terminal64.exe")
SIMBOLOS = sys.argv[1:] or sorted(set(SIMBOLO_XM.values()))
SALIDA = "xm_velas"

if not mt5.initialize(path=RUTA):
    sys.exit(f"No conecta al MT5 ({RUTA}): {mt5.last_error()}")
os.makedirs(SALIDA, exist_ok=True)
fin = datetime.now(timezone.utc) + timedelta(days=1)
resumen = []

for sim in SIMBOLOS:
    mt5.symbol_select(sim, True)
    for nombre, tf in (("H1", mt5.TIMEFRAME_H1), ("M15", mt5.TIMEFRAME_M15)):
        partes = []
        for anio in range(2005, fin.year + 1):  # por anios: un rango enorme de golpe a veces devuelve None
            r = mt5.copy_rates_range(sim, tf, datetime(anio, 1, 1), min(datetime(anio + 1, 1, 1), fin))
            if r is not None and len(r):
                partes.append(pd.DataFrame(r))
        if not partes:
            print(f"{sim} {nombre}: sin datos ({mt5.last_error()})")
            resumen.append({"simbolo": sim, "tf": nombre, "velas": 0})
            continue
        df = pd.concat(partes).drop_duplicates("time").sort_values("time")
        df["time"] = pd.to_datetime(df["time"], unit="s")
        df.to_csv(os.path.join(SALIDA, f"{sim}_{nombre}.csv"), index=False)
        resumen.append({"simbolo": sim, "tf": nombre, "velas": len(df), "desde": df.time.iloc[0], "hasta": df.time.iloc[-1],
                        "spread_mediano_pts": df.spread.median()})
        print(f"{sim} {nombre}: {len(df)} velas, {df.time.iloc[0]:%Y-%m-%d} -> {df.time.iloc[-1]:%Y-%m-%d}, spread mediano {df.spread.median():.0f}")

mt5.shutdown()
pd.DataFrame(resumen).to_csv(os.path.join(SALIDA, "resumen_xm_velas.csv"), index=False)
shutil.make_archive("xm_velas", "zip", SALIDA)
print("Listo: xm_velas.zip")
