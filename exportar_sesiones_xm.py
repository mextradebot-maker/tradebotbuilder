"""Deduce los horarios de negociacion REALES de XM por simbolo, a partir de sus velas de 15 min de las ultimas 4 semanas.

El paquete MetaTrader5 de Python no expone los horarios de sesion, asi que se leen de lo que XM de verdad entrego: por
dia de la semana (UTC), los tramos continuos con velas (un hueco de mas de 30 min separa tramos) y cuantas semanas de
las 4 se repitio cada tramo. Sirve para verificar master/calendario.py.

Uso (VPS Windows, desde C:\\MTB, con la terminal MT5 de XM abierta y conectada):  python exportar_sesiones_xm.py
Escribe sesiones_xm.json. Todas las horas en UTC.
"""
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5

from api.catalogo import SIMBOLO_XM
from conectividad.historial_xm import servidor_a_utc

SEMANAS = 4
HUECO = timedelta(minutes=30)
DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]


def tramos(ts) -> list[tuple]:
    """[(inicio, fin_de_la_ultima_vela)] de tramos continuos; fin = apertura de la ultima vela + 15 min."""
    out, ini, prev = [], None, None
    for t in ts:
        if prev is None or t - prev > HUECO:
            if ini is not None:
                out.append((ini, prev + timedelta(minutes=15)))
            ini = t
        prev = t
    if ini is not None:
        out.append((ini, prev + timedelta(minutes=15)))
    return out


def resumen(ts) -> list[dict]:
    """Tramos continuos que mas se repiten: [{"desde": "domingo 22:00", "hasta": "viernes 22:00", "semanas": n}], en UTC."""
    cuenta = Counter()
    for a, b in tramos(ts):
        cuenta[(DIAS[a.weekday()] + " " + a.strftime("%H:%M"), DIAS[(b - timedelta(minutes=1)).weekday()] + " " + b.strftime("%H:%M"))] += 1
    # un tramo suelto (festivo, cierre anticipado, hueco de datos) no cuenta como horario
    return [{"desde": a, "hasta": b, "semanas": n} for (a, b), n in sorted(cuenta.items(), key=lambda x: -x[1]) if n >= 2]


def main() -> int:
    if not mt5.initialize():
        print("no se pudo conectar a MT5:", mt5.last_error())
        return 1
    fin = datetime.now(timezone.utc)
    out = {}
    for simbolo, xm in SIMBOLO_XM.items():
        mt5.symbol_select(xm, True)
        # el servidor de XM no responde por fecha UTC: se piden las ultimas velas por posicion
        rates = mt5.copy_rates_from_pos(xm, mt5.TIMEFRAME_M15, 0, SEMANAS * 7 * 96)
        if rates is None or len(rates) == 0:
            out[simbolo] = {"simbolo_xm": xm, "error": "sin velas"}
            continue
        ts = list(servidor_a_utc([int(r["time"]) for r in rates]))
        out[simbolo] = {"simbolo_xm": xm, "primera_vela": str(ts[0]), "ultima_vela": str(ts[-1]), "horario_utc": resumen(ts)}
    mt5.shutdown()
    with open("sesiones_xm.json", "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print(f"listo: {len(out)} simbolos en sesiones_xm.json ({fin:%Y-%m-%d %H:%M} UTC)")
    return 0


def demo() -> None:
    import pandas as pd
    # dos semanas de un activo que cierra de viernes 22:00 a domingo 22:00 UTC
    ix = pd.date_range("2026-11-15 22:00", "2026-11-27 22:00", freq="15min", tz="UTC", inclusive="left")
    ix = [t for t in ix if not (t.weekday() == 4 and t.hour >= 22) and t.weekday() != 5 and not (t.weekday() == 6 and t.hour < 22)]
    r = resumen(ix)
    assert r == [{"desde": "domingo 22:00", "hasta": "viernes 22:00", "semanas": 2}], r
    print("exportar_sesiones_xm.demo() OK")


if __name__ == "__main__":
    demo() if "--demo" in sys.argv else sys.exit(main())
