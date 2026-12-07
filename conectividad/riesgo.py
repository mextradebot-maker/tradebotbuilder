"""Regla ÚNICA de volumen (lotes) de MexTradeBot.

Toda pieza que abra posiciones (coordinador, peticiones manuales, bots futuros)
calcula lotes aquí — no existe otra copia de esta regla.

Swing (H/S/M) — sin SL en MT5, salida por CHoCH inverso (coordinador):
    lotes = (capital × pct) / margen_de_1_lote          pct default 2%, máximo 2%

Scalping / Intraday — SL en la estructura:
    lotes = (capital × pct) / pérdida_de_1_lote_en_el_SL          pct default 2%, máximo 2%
    (regla de Ricardo 29 sep 2026: si el SL cuesta más del 2%, NO se abre)
    pérdida_de_1_lote = (|entrada − sl| / tick_size) × tick_value

`tick_size` / `tick_value` / margen salen del broker (mt5.symbol_info /
order_calc_margin), así la misma fórmula sirve para forex, pares JPY, metales,
índices y cripto sin tablas de tamaño de contrato escritas a mano.

Los lotes se redondean HACIA ABAJO al step del broker: nunca se arriesga más
que el % pedido. Si el lote mínimo no cabe en el riesgo pedido, se sube a ese lote
solo mientras el riesgo no pase del TOPE (ver tope_riesgo: 2 %/3 % de la regla, 10 % máximo
absoluto, y bajo $300 de capital el tope sube al máximo para poder operar desde $50);
más allá la operación NO es viable y se devuelve el capital mínimo.
"""

import math
from dataclasses import dataclass

TEMPORALIDADES_SWING = {"Swing (S)", "Swing (M)"}
PCT_RIESGO_SWING = 0.01  # por defecto en Swing: el mismo 1 % del robot (InpRiskPercentSwing) y de la ficha
PCT_RIESGO_DEFAULT = 0.02
PCT_MAX_SL = 0.02  # tope de pérdida en el SL para scalping/intraday
PCT_CIERRE_FORZADO = 0.03  # NOMBRE HISTORICO: en realidad es el TOPE de riesgo de Swing al adaptar el lote minimo. OJO: desde el EA v1.25 Swing (SMC) YA NO tiene cierre forzado en -3 %;
# queda como referencia de tamano (provisional), no como cota de perdida

# Capital ajustable (5 dic 2026, pedido de Ricardo): ningun bot exige un capital fijo. Se opera desde $50; $300 es lo RECOMENDADO
# (aguanta un drawdown), no un requisito. Con poco capital el lote minimo del broker arriesga mas que el 2 %/3 % habitual, asi que
# bajo $300 el tope sube al techo absoluto; el alumno lo ajusta con su riesgo (InpRiskPercent) o con `riesgo_max_pct` (tope exacto).
CAPITAL_MIN_OPERAR = 50.0
CAPITAL_RECOMENDADO = 300.0
PCT_ABS_MAX = 0.10  # techo absoluto por operacion (10 %) con capital < CAPITAL_RECOMENDADO
# Decision de Ricardo (6 dic 2026): con capital >= CAPITAL_RECOMENDADO ($300) NO hay tope de riesgo por operacion (ni stop loss: ver el robot v1.28).
# Los frenos de la CUENTA siguen (master/riesgo.py: perdida del dia, caida desde el pico, posiciones, racha).
PCT_SIN_TOPE = 1.0


def techo_pct(capital: float | None) -> float:
    """Riesgo maximo por operacion que se acepta: sin tope (100 %) con capital >= $300; 10 % por debajo."""
    return PCT_SIN_TOPE if capital is not None and capital >= CAPITAL_RECOMENDADO else PCT_ABS_MAX


def tope_riesgo(temporalidad: str, capital: float | None = None, pct: float | None = None, riesgo_max: float | None = None) -> float:
    """Riesgo máximo por operación (fracción del capital) que se acepta al dimensionar.

    riesgo_max: tope exacto que fijó el alumno (manda, dentro de 0..PCT_ABS_MAX). Si no, el de la regla (2 % con SL, 3 % swing),
    que sube al techo con capital < CAPITAL_RECOMENDADO y a lo que el alumno pidió como riesgo (`pct`) si es mayor."""
    if capital is not None and capital >= CAPITAL_RECOMENDADO:
        return PCT_SIN_TOPE  # >= $300: sin tope de riesgo (decision 6 dic 2026)
    if riesgo_max is not None:
        return min(max(riesgo_max, 0.0), PCT_ABS_MAX)
    tope = PCT_CIERRE_FORZADO if es_swing(temporalidad) else PCT_MAX_SL
    if capital is not None and capital < CAPITAL_RECOMENDADO:
        tope = PCT_ABS_MAX
    if pct:
        tope = max(tope, min(pct, PCT_ABS_MAX))
    return tope


@dataclass(frozen=True)
class Lotaje:
    lotes: float          # 0.0 si no es viable
    viable: bool
    motivo: str
    capital_minimo: float  # capital con el que el lote mínimo cabe en el riesgo
    riesgo_efectivo: float = 0.0  # fracción del capital que arriesga el lote devuelto (puede superar `pct` si se adaptó)


def es_swing(temporalidad: str) -> bool:
    from conectividad.historico import ALIAS_TEMPORALIDAD  # import tardío: evita cargar el catálogo al importar riesgo
    return ALIAS_TEMPORALIDAD.get(temporalidad, temporalidad) in TEMPORALIDADES_SWING


def perdida_por_lote(precio_entrada: float, sl_precio: float, tick_size: float, tick_value: float) -> float:
    """USD que pierde 1 lote si toca el SL."""
    return abs(precio_entrada - sl_precio) / tick_size * tick_value


def dimensionar(capital: float, pct: float, costo_1_lote: float,
                vol_min: float, vol_max: float, vol_step: float, pct_tope: float | None = None) -> Lotaje:
    """Núcleo puro de la regla: presupuesto de riesgo / costo por lote, al step, hacia abajo.

    Adaptable al capital: todo sale de `capital`, `pct` y el costo del lote en el broker, no de montos fijos. Si el
    presupuesto `pct` no alcanza ni para el lote mínimo y se da `pct_tope`, se sube el riesgo AL LOTE MÍNIMO mientras
    no pase ese tope (es lo máximo que la regla permite perder); más allá, no es viable y se informa el capital mínimo."""
    if capital <= 0 or pct <= 0 or costo_1_lote <= 0:
        return Lotaje(0.0, False, "capital, % de riesgo o costo por lote inválido", 0.0)

    if capital < CAPITAL_MIN_OPERAR:
        return Lotaje(0.0, False, f"Capital insuficiente (${capital:,.2f}): el mínimo para operar es ${CAPITAL_MIN_OPERAR:,.0f} "
                                  f"(recomendado ${CAPITAL_RECOMENDADO:,.0f} para aguantar un drawdown)", CAPITAL_MIN_OPERAR)
    if pct_tope is not None:
        pct = min(pct, pct_tope)  # el riesgo pedido nunca pasa del tope (p. ej. alumno que fijo un tope menor)
    capital_minimo = vol_min * costo_1_lote / pct
    pasos = math.floor(capital * pct / costo_1_lote / vol_step + 1e-9)
    lotes = round(min(pasos * vol_step, vol_max), 8)
    if lotes < vol_min - 1e-9:
        riesgo_min = vol_min * costo_1_lote / capital
        if pct_tope is not None and riesgo_min <= pct_tope + 1e-9:
            return Lotaje(vol_min, True, f"lote mínimo: el riesgo sube de {pct:.1%} a {riesgo_min:.2%} (tope {pct_tope:.0%})",
                          capital_minimo, riesgo_min)
        return Lotaje(0.0, False,
                      f"Capital insuficiente (${capital:,.2f}): el lote mínimo {vol_min} "
                      f"requiere ${capital_minimo:,.2f} con {pct:.1%} de riesgo"
                      + (f" y ${vol_min * costo_1_lote / pct_tope:,.2f} con el tope de {pct_tope:.0%}" if pct_tope else ""), capital_minimo)
    return Lotaje(lotes, True, "ok", capital_minimo, lotes * costo_1_lote / capital)


def calcular_lotes(simbolo: str, capital: float, temporalidad: str, precio_entrada: float,
                   sl_precio: float | None = None, pct_riesgo: float | None = None) -> Lotaje:
    """Lotes para una operación en MT5 (requiere terminal conectada).

    Lanza ValueError por errores de configuración (símbolo inexistente, SL
    faltante en scalping/intraday, % swing > 2%); devuelve viable=False cuando
    el problema es el capital.
    """
    import MetaTrader5 as mt5  # ponytail: import tardío — el núcleo puro se prueba sin MT5

    info = mt5.symbol_info(simbolo)
    if info is None:
        raise ValueError(f"Símbolo no encontrado en MT5: {simbolo}")

    if es_swing(temporalidad):
        pct = PCT_RIESGO_SWING if pct_riesgo is None else pct_riesgo
        if pct > techo_pct(capital):
            raise ValueError(f"El riesgo máximo por operación es {techo_pct(capital):.0%}, se pidió {pct:.1%}")
        # ponytail: margen calculado como BUY; en XM el margen de SELL es el mismo
        costo = mt5.order_calc_margin(mt5.ORDER_TYPE_BUY, simbolo, 1.0, precio_entrada)
        if not costo or costo <= 0:
            raise ValueError(f"order_calc_margin devolvió {costo} para {simbolo}")
    else:
        if sl_precio is None:
            raise ValueError("sl_precio requerido para scalping/intraday")
        pct = min(PCT_RIESGO_DEFAULT if pct_riesgo is None else pct_riesgo, techo_pct(capital))
        costo = perdida_por_lote(precio_entrada, sl_precio, info.trade_tick_size, info.trade_tick_value)

    return dimensionar(capital, pct, costo, info.volume_min, info.volume_max, info.volume_step,
                       pct_tope=tope_riesgo(temporalidad, capital, pct))


def demo() -> None:
    """Self-check del núcleo con valores reales de XM (sin MT5 en vivo)."""
    assert es_swing("Swing (S)") and es_swing("Swing (M)")
    assert not es_swing("Swing (H)") and not es_swing("Swing") and not es_swing("Intraday 4H") and not es_swing("Scalping")
    mn, mx, st = 0.01, 100.0, 0.01

    # EURUSD scalping: tick 0.00001 = $1/lote. $300, 1%, SL 30 pips → $3 / $300 = 0.01
    r = dimensionar(300, 0.01, perdida_por_lote(1.1050, 1.1020, 0.00001, 1.0), mn, mx, st)
    assert r.viable and r.lotes == 0.01, r

    # EURUSD intraday: $300, 1%, SL 120 pips → no viable, requiere $1,200
    r = dimensionar(300, 0.01, perdida_por_lote(1.1050, 1.0930, 0.00001, 1.0), mn, mx, st)
    assert not r.viable and abs(r.capital_minimo - 1200) < 1e-6, r

    # Capital grande: $10,000, 1%, 50 pips → $100 / $500 = 0.20 (sin error de flotante)
    r = dimensionar(10_000, 0.01, perdida_por_lote(1.1050, 1.1000, 0.00001, 1.0), mn, mx, st)
    assert r.lotes == 0.20, r

    # USDJPY: tick 0.001 ≈ $0.667/lote (USDJPY 150). $10,000, 1%, SL 30 pips (0.30 yen)
    # → pérdida/lote = 300 × 0.667 = $200 → 0.50 lotes. (La tabla de contratos anterior
    # daba "capital insuficiente" aquí porque medía la pérdida en yenes.)
    r = dimensionar(10_000, 0.01, perdida_por_lote(150.00, 149.70, 0.001, 0.667), mn, mx, st)
    assert r.viable and r.lotes == 0.49, r  # 0.4998 → hacia abajo, nunca excede el 1%

    # GOLD: tick 0.01 = $1/lote (100 oz). $10,000, 1%, SL $10 → $1,000/lote → 0.10
    r = dimensionar(10_000, 0.01, perdida_por_lote(2650.0, 2640.0, 0.01, 1.0), mn, mx, st)
    assert r.lotes == 0.10, r

    # Swing EURUSD con $300: margen 1 lote ≈ $3,683 (1:30) → 2% = $6 → no viable.
    # Coincide con la regla confirmada: con $300 solo es viable Scalping/Intraday.
    r = dimensionar(300, 0.02, 3683.0, mn, mx, st)
    assert not r.viable, r

    # Adaptable al capital (cuenta 3, 30 oct 2026): oro swing mensual, stop del motor $154.5 -> $15,446 por lote de 100 oz.
    # Con $10,224.94 y 1 % el lote minimo no cabe (queria $15,446); el tope de swing es 3 % -> abre 0.01 con 1.51 % de riesgo.
    r = dimensionar(10_224.94, 0.01, 15_446.0, mn, mx, st)
    assert not r.viable and abs(r.capital_minimo - 15_446) < 2, r
    r = dimensionar(10_224.94, 0.01, 15_446.0, mn, mx, st, pct_tope=tope_riesgo("Swing (M)"))
    assert r.viable and r.lotes == 0.01 and abs(r.riesgo_efectivo - 0.0151) < 1e-4, r
    # el tope manda: con $3,000 el mismo lote arriesgaria 5.1 % -> sigue sin abrir (y avisa cuanto capital hace falta)
    r = dimensionar(3_000, 0.01, 15_446.0, mn, mx, st, pct_tope=tope_riesgo("Swing (M)"))
    assert not r.viable and "5,148.67" in r.motivo, r
    # scalping/intraday: el tope es 2 % (regla 29 sep); con $300 y SL de 30 pips ($300 por lote) el minimo arriesga 1 %
    r = dimensionar(300, 0.01, perdida_por_lote(1.1050, 1.1020, 0.00001, 1.0), mn, mx, st, pct_tope=tope_riesgo("Scalping 15m"))
    assert r.viable and r.lotes == 0.01, r
    # si el SL cuesta mas del 2 % con el lote minimo, NO se abre
    r = dimensionar(300, 0.01, 1000.0, mn, mx, st, pct_tope=tope_riesgo("Scalping 15m"))   # 0.01 lote perderia $10 = 3.3 %
    assert not r.viable, r
    # con capital grande el riesgo efectivo es el pedido, no el tope
    r = dimensionar(10_000, 0.01, 1_000.0, mn, mx, st, pct_tope=0.02)
    assert r.lotes == 0.10 and abs(r.riesgo_efectivo - 0.01) < 1e-9, r

    # Capital ajustable (5 dic 2026): se opera desde $50. EURUSD, SL 30 pips = $300 por lote -> 0.01 lote pierde $3 = 6 % de $50.
    costo30 = perdida_por_lote(1.1050, 1.1020, 0.00001, 1.0)
    r = dimensionar(50, 0.02, costo30, mn, mx, st, pct_tope=tope_riesgo("Scalping 15m", 50, 0.02))
    assert r.viable and r.lotes == 0.01 and abs(r.riesgo_efectivo - 0.06) < 1e-9, r
    # con $300 o mas NO hay tope de riesgo (decision 6 dic 2026): un lote minimo que arriesga 3.3 % SI abre
    assert tope_riesgo("Scalping 15m", 300, 0.02) == PCT_SIN_TOPE and tope_riesgo("Swing (M)", 10_000) == PCT_SIN_TOPE
    assert tope_riesgo("Swing (M)") == 0.03 and tope_riesgo("Scalping 15m") == 0.02  # sin capital conocido rige la regla anterior
    assert dimensionar(300, 0.02, 1000.0, mn, mx, st, pct_tope=tope_riesgo("Scalping 15m", 300, 0.02)).viable
    assert techo_pct(299.99) == PCT_ABS_MAX and techo_pct(300) == PCT_SIN_TOPE and techo_pct(None) == PCT_ABS_MAX
    # el techo absoluto manda: con $50 y SL de $1,000/lote el minimo arriesgaria 20 % -> no abre y dice que hacen falta $100 (10 %)
    r = dimensionar(50, 0.02, 1000.0, mn, mx, st, pct_tope=tope_riesgo("Scalping 15m", 50, 0.02))
    assert not r.viable and "100.00" in r.motivo, r
    # el alumno fija su tope exacto: con 3 % el minimo de $50 (6 %) ya no cabe aunque el capital sea bajo
    r = dimensionar(50, 0.02, costo30, mn, mx, st, pct_tope=tope_riesgo("Scalping 15m", 50, 0.02, riesgo_max=0.03))
    assert not r.viable, r
    # y con tope de 6 % si cabe; un tope mayor al techo se recorta al 10 %
    assert dimensionar(50, 0.02, costo30, mn, mx, st, pct_tope=tope_riesgo("Scalping 15m", 50, 0.02, riesgo_max=0.06)).viable
    assert tope_riesgo("Scalping 15m", 50, riesgo_max=0.5) == PCT_ABS_MAX
    # el alumno pide 5 % de riesgo con capital grande: lo respeta (2 % era el tope fijo antes), nunca mas del techo
    r = dimensionar(10_000, 0.05, 500.0, mn, mx, st, pct_tope=tope_riesgo("Intraday 1H", 10_000, 0.05))
    assert r.lotes == 1.0 and abs(r.riesgo_efectivo - 0.05) < 1e-9, r
    assert tope_riesgo("Intraday 1H", 10_000, 0.9) == PCT_SIN_TOPE  # con >= $300 el riesgo pedido no se recorta
    assert tope_riesgo("Intraday 1H", 299, 0.9) == PCT_ABS_MAX       # con < $300 el techo sigue en 10 %
    # un tope menor al riesgo pedido recorta el riesgo pedido: nunca se arriesga mas que el tope del alumno
    r = dimensionar(10_000, 0.02, 500.0, mn, mx, st, pct_tope=0.01)
    assert r.lotes == 0.2 and abs(r.riesgo_efectivo - 0.01) < 1e-9, r

    # el piso es $50: debajo no se opera aunque el lote minimo cupiera
    r = dimensionar(49.99, 0.02, 10.0, mn, mx, st, pct_tope=PCT_ABS_MAX)
    assert not r.viable and "$50" in r.motivo and r.capital_minimo == CAPITAL_MIN_OPERAR, r
    assert dimensionar(50, 0.02, 10.0, mn, mx, st, pct_tope=PCT_ABS_MAX).viable

    # Tope del broker
    r = dimensionar(10_000_000, 0.01, 10.0, mn, mx, st)
    assert r.lotes == 100.0, r

    assert dimensionar(0, 0.01, 10.0, mn, mx, st).viable is False
    print("riesgo.demo() OK")


if __name__ == "__main__":
    demo()
