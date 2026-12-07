"""Exporta los horarios de negociacion REALES de XM por simbolo (MT5) para verificar master/calendario.py.

Uso (VPS Windows, desde C:\\MTB, con la terminal MT5 de XM abierta):  python exportar_sesiones_xm.py
Escribe sesiones_xm.json: por simbolo y dia de la semana (0=domingo ... 6=sabado), tramos [desde, hasta] en HORA DEL
SERVIDOR de XM (no UTC). Mandarlo para compararlo con el calendario y marcar cada activo como verificado.
"""
import json
import sys

import MetaTrader5 as mt5

from api.catalogo import SIMBOLO_XM


def main() -> int:
    if not mt5.initialize():
        print("no se pudo conectar a MT5:", mt5.last_error())
        return 1
    out = {}
    for simbolo, xm in SIMBOLO_XM.items():
        mt5.symbol_select(xm, True)
        dias = {}
        for dia in range(7):
            tramos = []
            for i in range(10):
                s = mt5.symbol_info_session_trade(xm, dia, i)
                if not s:
                    break
                tramos.append([str(s[0]), str(s[1])])
            dias[dia] = tramos
        out[simbolo] = {"simbolo_xm": xm, "dias": dias}
    mt5.shutdown()
    with open("sesiones_xm.json", "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print(f"listo: {len(out)} simbolos en sesiones_xm.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
