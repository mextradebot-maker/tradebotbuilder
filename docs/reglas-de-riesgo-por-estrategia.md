# Reglas de riesgo por estrategia (revisión 6 dic 2026)

Fuentes leídas: `conectividad/riesgo.py` (lotes y topes), `master/despachador.py` y `master/riesgo.py` (compuerta), `robots/MexTradeBot_SeguidorSMC.mq5` v1.27 (robot) y la ficha de descarga de `public/index.html`.
Estado: **OK** = servidor, robot y ficha dicen lo mismo · **CRUCE** = se contradicen · **DECIDIR** = hace falta una decisión tuya.

## 1. Reglas comunes (todas las estrategias, en el servidor)

| Regla | Valor | Fuente | Estado |
|---|---|---|---|
| Capital mínimo para operar | $50 (recomendado $300) | `conectividad/riesgo.py` CAPITAL_MIN_OPERAR / CAPITAL_RECOMENDADO | OK (sitio y compilador alineados) |
| Techo absoluto de riesgo por operación | 10 % | `PCT_ABS_MAX` | OK en servidor. El robot y su comentario dicen "máximo 2 %" (ver CRUCE 1) |
| Pérdida máxima del día | 3 % del balance, cierra la puerta hasta mañana | `master/riesgo.py` CFG | OK |
| Riesgo abierto máximo (suma) | 4 %, o 2 × el tope de la operación si es mayor | CFG + `despachador.py` (pulso) | OK |
| Posiciones abiertas máximas | 5 | CFG | OK |
| Racha perdedora | 3 pérdidas seguidas → mitad de riesgo; 5 → freno duro (lo levanta una persona) | CFG | OK |
| Caída desde el pico de equity | 15 % → freno duro | CFG | OK |
| Un setup "corrido" no se despacha | el precio ya recorrió ≥ 50 % de entrada→objetivo | `despachador.py` MAX_AVANCE_TP (nuevo, 6 dic) | OK |

## 2. Por estrategia

### 2.1 Estructural SMC · Scalping 15m/30m, Intraday 1H/4H (todas marcadas "no válida" por el histórico)
| Regla | Valor | Fuente | Estado |
|---|---|---|---|
| Riesgo por defecto | 2 % | EA `InpRiskPercent=2.0`; servidor `PCT_RIESGO_DEFAULT` | OK |
| Tope del servidor | 2 % con capital ≥ $300; hasta 10 % con menos | `tope_riesgo()` | **CRUCE 1**: el EA (línea 129) dice "máximo 2 %" |
| Stop loss | el del motor | EA | OK |
| Take profit | el del motor (respaldo 2R) | EA `InpTakeProfitR` | OK |
| Cierre forzado | −3 % del capital por posición | EA `InpPerdidaMaxPct=3.0` | OK |
| Breakeven / trailing | 1R→entrada, 1.5R→+0.5R, 2R→+1R; trailing por estructura desde 2R | EA v1.13/v1.15 | OK (el backtest no lo simula) |
| Entrada | orden límite, expira a las 20 velas | EA `InpVelasExpiracion` | OK |

### 2.2 Estructural SMC · Diario (Intraday D)
Igual que 2.1, con estas diferencias:
| Regla | Valor | Estado |
|---|---|---|
| Entrada | **a mercado** (v1.27), con los lotes reducidos si el precio ya se alejó de la entrada | OK |
| Setup corrido | se descarta si el precio ya recorrió ≥ 50 % hacia el objetivo | OK (arreglado hoy) |

### 2.3 Estructural SMC · Swing (S) y Swing (M)
| Regla | Valor | Fuente | Estado |
|---|---|---|---|
| Solo compras | sí | `despachador.motivo_descarte` | OK |
| Riesgo por defecto | **1 %** (EA y ficha) | EA `InpRiskPercentSwing=1.0` | **CRUCE 2**: el servidor tiene `PCT_RIESGO_SWING = 2 %` y `PCT_MAX_SWING = 2 %`; el que manda en la práctica es el 1 % que envía el robot |
| Tope del servidor | 3 % (10 % con < $300) | `PCT_CIERRE_FORZADO` usado como tope | **CRUCE 3**: se llama "cierre forzado" pero desde el EA v1.25 Swing ya no tiene cierre forzado |
| Stop loss | ninguno | EA v1.22 | OK |
| Cierre forzado −3 % | **ninguno** desde v1.25 | EA v1.25 | OK en EA y ficha. **DECIDIR** (D1): sin stop ni cierre forzado, la única cota es la liquidación del broker |
| Breakeven / trailing | ninguno | EA v1.22 | OK |
| Entrada | límite (Diario consulta cada vela D1) | EA v1.19 | OK |

### 2.4 Swing Express
| Regla | Valor | Fuente | Estado |
|---|---|---|---|
| Entrada | a mercado, solo con tendencia de compra; sale al pasar a venta | `recibir_tendencia_swing_express` | OK |
| Lote | **fijo 0.01**, sin cálculo de riesgo | `despachador.py` ("lote fijo para swing_express") | **DECIDIR** (D2): con $50 de capital un lote de 0.01 puede superar el tope de 10 % y nadie lo comprueba |
| Stop / TP | ninguno (entrada = stop a propósito) | EA v1.23 | OK |
| Cierre forzado | −3 % (comentario "-SE"); es su única protección | EA v1.25 | OK |
| Compuerta de riesgo | recibe riesgo 0, así que se salta el chequeo de riesgo abierto; sí aplica pérdida del día, posiciones, racha y drawdown | `despachador.py` | **DECIDIR** (D2) |

### 2.5 Vela de Medianoche
| Regla | Valor | Fuente | Estado |
|---|---|---|---|
| Entrada | BUY STOP en el máximo del día anterior, colocada a las 00:00 de Barcelona; expira a las 09:00 | EA v1.24 | OK |
| Stop loss | de emergencia, 2 % bajo la entrada | EA v1.24 | OK |
| Take profit | ninguno; se cierra 7 h después de entrar | EA / Master | OK |
| Breakeven / trailing | ninguno | EA | OK |
| Riesgo y lotaje | 2 % por defecto; mismo tope que el resto (2 %, 10 % con < $300) | servidor | **CRUCE 4**: la ficha decía "no arriesgar más del 2 %" siempre (corregido hoy) |
| Cierre forzado −3 % | aplica también (el robot lo aplica a todo menos Swing SMC); queda por encima del stop de 2 % | EA | OK |
| Respaldo histórico | ninguno (disparador mecánico, sin backtest) | ficha | OK, la ficha ya lo avisa |

## 3. Cruces encontrados y qué se hizo

| # | Cruce | Estado |
|---|---|---|
| 1 | El EA dice "máximo 2 %" y el servidor permite hasta 10 % | **Pendiente**: es un comentario del EA (línea 129); cambiarlo obliga a recompilar y subir versión. No cambia el comportamiento (el servidor es quien manda) |
| 2 | Servidor 2 % vs EA/ficha 1 % por defecto en Swing | **Pendiente**: sin efecto práctico mientras el robot mande su 1 %; conviene igualar la constante |
| 3 | `PCT_CIERRE_FORZADO` se usa como tope de Swing aunque Swing ya no cierra a la fuerza | **Pendiente**: solo el nombre y el comentario confunden |
| 4 | La ficha afirmaba topes fijos (1 % o 2 %) que el servidor no cumple | **Corregido hoy** en `public/index.html`: la ficha ahora dice el tope real (2 %, 3 % en Swing, 10 % con menos de $300) y que el riesgo por defecto se puede ajustar |

## 4. Decisiones que necesito de ti

- **D1 · Swing sin stop ni cierre forzado.** Es decisión tuya del 25 nov. Solo lo dejo a la vista: es la regla con más riesgo del sistema.
- **D2 · Swing Express con lote fijo 0.01.** Propuesta: calcular el costo de 1 lote y no abrir si supera el tope del capital, igual que Swing SMC. Hoy no hay ninguna comprobación.
- **D3 · Descarga de temporalidades "no válidas".** La ficha deja descargar 15m, 30m, 1H y 4H con solo marcar "Entiendo el riesgo". Las 8 órdenes de los últimos 90 días fueron en EURUSD 15m (no válida) y XAUUSD Swing M. Propuesta: no ofrecer esas temporalidades al descargar, o dejarlas solo con aviso rojo como hoy.
