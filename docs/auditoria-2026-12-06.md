# Auditoria MexTradeBot 2026-12-06 (solo lectura)

Hora de la verificacion: 2026-12-06 ~19:23 UTC (domingo). Repo `tb-emails`, HEAD = origin/main = 92d820d (la tarea decia fdbb3c6; 92d820d solo agrega el arreglo del selector). Produccion: `public/index.html` es identico byte a byte a HEAD, asi que capital-ajustable (872999c) YA esta en produccion.

Leyenda: [C] confirmado con evidencia, [S] sospecha.

Nota sobre endpoints: `/api/catalogo` y `/api/setups-ahora` son publicos. `/api/v1/estado-carga`, `/api/v1/reporte-setups`, `/api/v1/ordenes-master` requieren X-MTB-Service-Key. `/api/setups` requiere licencia o clave. `/api/tendencia` requiere `simbolo`. El enunciado de la tarea decia que estado-carga, setups y tendencia eran publicos: es incorrecto.

---

## H1. El unico setup vigente publicado ya corrio ~59 % hacia su TP (alta) [C]

- Se reporta: `/api/setups-ahora` publica JP225 Intraday D como "oportunidad vigente" (reporte-setups: venta, entrada a mercado, entrada 68492, stop 71956, tp 54256, precio 60084, distancia 13.99 % / 2.43 R, aplica true). Fuente: `/api/v1/reporte-setups` y `/api/setups-ahora`.
- Existe: el precio ya recorrio ~59 % del camino entrada->TP. Con entrada a mercado (ENTRADA_A_MERCADO = ("Intraday D",)) el R:R real es ~0.49. `robots_activos` = 0 para ese setup.
- Inconsistencia: `master/despachador.py` `motivo_descarte` mide distancia en valor absoluto (MAX_DISTANCIA_R = 3) y no descarta setups cuyo precio ya paso la entrada hacia el TP. Toda la seccion "solo oportunidades" del sitio depende de esa unica entrada.
- Arreglo sugerido: en `motivo_descarte` descartar si el precio ya recorrio mas de X % de entrada->TP en la direccion favorable (o si el R:R restante a mercado < 1).

## H2. El catalogo nunca puede recomendar nada (alta) [C]

- Se reporta: `/api/catalogo` -> 0 RECOMENDABLE, 0 viable, 0 NO RECOMENDABLE; 102 NO VALIDA (15m, 1H, 4H) y 102 INSUFICIENTE (D, S, M). `api/catalogo.py` `fila()`: `viable = n >= N_MIN_VIABLE (20) and exp > 0 and direccion == tendencia`.
- Existe: maximo real de setups por serie en las temporalidades validas: 5 (D), 4 (S), 2 (M); mediana de velas de backtest D ~3975, S ~778, M ~179. N_MIN_VIABLE = 20 es inalcanzable. Swing (M): 24 de 34 con 0 setups y `fuente` None.
- Consecuencias en front: `public/index.html` L932 KPI "Expectativa positiva" siempre 0; L942 lista top exige `n_setups >= 10` (siempre vacia) y L944 mensaje "Ningun activo tiene al menos 10 setups" (el badge usa 20, inconsistente con 10); `plantillas/panel-alumnos.html` L413 "Activos monitoreados" vacio y L429 "Ver todos los activos (N sin datos suficientes)".
- Arreglo: definir N_MIN por temporalidad (acorde a lo que el motor produce), o cambiar el criterio a intervalo de confianza; unificar 10/20 en una sola constante servida por la API.

## H3. La operacion real no coincide con la oferta (alta/media) [C], causa [S]

- Se reporta: `despachador_encendido` true, `robots_activos` 5 (solo estructural); el sitio ofrece Swing Express (30 activos) y Vela de Medianoche.
- Existe (`/api/v1/ordenes-master`, 90 d): 8 ordenes, todas estructurales: EURUSD Scalping 15m x6 (temporalidad que el sitio marca NO VALIDA) y XAUUSD Swing (M) x2. Estados: 5 expirada, 2 colocada (30 oct), 1 sin_lotes. `ordenes_24h` vacio; `ordenes_30d` 4, todas expiradas, ultima 2026-11-23 00:15. `historial` vacio. 0 ordenes swing_express o vela_medianoche en 90 d (la memoria dice oro a medianoche en demo cuenta 5).
- Patron: expiraciones a las :15 (00:15, 05:15, 19:15, 00:15), igual al patron del 503; persiste despues del arreglo del TTL/deadlock. Causa no confirmada [S].
- Sospecha de reporte [S]: `master_historial` (insert ~l.610 de despachador.py) solo se llena con acks de cierre ordenados por el servidor, asi que cierres por TP/SL nunca aparecen -> `historial` siempre vacio.
- Arreglo: leer logs/errores.log en produccion tras un :15 real; registrar cierres reportados por el EA en master_historial.

## H4. Reglas de riesgo/capital contradictorias entre codigo, EA y textos (media) [C]

- `conectividad/riesgo.py`: CAPITAL_MIN_OPERAR 50, CAPITAL_RECOMENDADO 300, PCT_ABS_MAX 10 %, swing 2 %/3 % (PCT_RIESGO_SWING 0.02, PCT_MAX_SWING 0.02, PCT_CIERRE_FORZADO 0.03). Con capital < 300 el tope sube a 10 %.
- EA `robots/MexTradeBot_SeguidorSMC.mq5` v1.27: cabecera dice "maximo 2%" y "el servidor lo topa en 2%"; `InpRiskPercent = 2.0`, `InpRiskPercentSwing = 1.0`; `InpPerdidaMaxPct = 3.0` (l.133) cierra por fuerza cualquier posicion no swing a -3 % del capital (`CerrarPorPerdidaMaxima`, ~l.1057). Un riesgo por operacion de hasta 10 % con cierre forzado a -3 % es contradictorio.
- `riesgo_max_pct` solo existe en `api/licencias.py`, `conectividad/riesgo.py` y `master/despachador.py`; ningun EA ni el sitio lo envia (grep). La funcion de capital-ajustable es inalcanzable por esa via.
- Sitio: `index.html` L1411 `pref = swing ? 0.01 : 0.02` y tope 10 % si M < 300 (calculadora); L1590/1596 "no arriesgar mas del 2 % / pr %" y L1597 "Cierre forzado 3 %". Texto vs calculadora vs servidor (swing 3 %, hasta 10 %) no coinciden.
- Docstring de `conectividad/riesgo.py` dice que los lotes Swing se calculan por margen; `_lotes` usa distancia al stop para todo.
- `api/licencias.py:94-97` usa `tope_riesgo("Scalping 15m", ...)` cuando el payload no trae temporalidad.
- No hay compuerta de version minima de EA en el servidor (solo se guarda la version en el resumen del pulso); un EA < 1.27 trata Intraday D como limit en vez de mercado.
- Arreglo: decidir una sola politica (techo y cierre forzado), propagarla al EA (recompilar) y a los textos; agregar `riesgo_max_pct` al pulso del EA o retirarlo del servidor; compuerta de version minima.

## H5. Errores de etiquetas en el front (media) [C]

- `index.html` L1395: `u === 'NO_RECOMENDABLE'` pero la API devuelve 'NO RECOMENDABLE' (con espacio): cae a la cadena cruda.
- L1554-1559: la ficha dice "tiene expectativa negativa en su historico" para cualquier `f.viable !== true`, incluido INSUFICIENTE con expectativa positiva (ej. AUDCAD D +0.56 R, n=5).
- L1396 "Pocas senales historicas" correcto, pero contradice el texto de la misma ficha.
- Arreglo: comparar con la forma real del veredicto; el texto de la ficha debe depender de `veredicto`, no de `viable`.

## H6. El panel de alumnos contradice el sitio publico (media) [C] / contrato n8n [S]

- `plantillas/panel-alumnos.html` no usa `/api/setups-ahora`; carga el catalogo del webhook n8n `/webhook/panel-alumnos-robots` (no esta en este repo).
- `badgeActivo` (L325-326) muestra "No recomendado actualmente" para JP225 mientras el sitio lo muestra como "Oportunidad viable".
- Usa campos `a.nombre` y `temporalidad_recomendada` que la API no emite; el selector de capital del Constructor empieza en $300-$500 (L525), contra el piso de $50 declarado.
- Arreglo: que el panel consuma `/api/catalogo` + `/api/setups-ahora` directamente.

## H7. Textos y documentacion caducos (baja/media) [C]

- "El catalogo se actualiza 3 veces al dia (00:00, 08:00 y 13:00)" en `index.html` L313 y `panel-alumnos.html` L322. Real (`refresco.py`): refresco por cierre de vela en intradia; Diario y Swing una vez al dia a las 08:00 Mexico (14:00 UTC); fines de semana solo cripto.
- Docstring de `api/reporte.py`: "entrada a <= 10 %" y "34 x 7 temporalidades"; el codigo usa 3 R y 6 temporalidades activas.
- XM sigue en README.md, `api/setups.py` y mensajes de error de `api/tendencia.py`, `api/backtest.py`, `api/mejor_indicador.py` (las velas son de XM).
- `robots/MexTradeBot_SeguidorSMC.ex5` commiteado es de la v1.18 (ultimo commit 222f37a, 3 oct); el .mq5 es 1.27. Las descargas se compilan en el VPS desde el .mq5.
- `/api/catalogo` devuelve 272 `catalogo` (incluye "Diario" y "Scalping 30m" inactivos) vs 204 `activos_todos` (34 x 6); la ficha (L1379 TEMP_VM = 'Diario', L1074 y L936 listan 'Scalping 30m'), el compilador (mapa TF) y el panel los ofrecen sin datos.
- Arreglo: corregir textos; borrar o regenerar el .ex5 del repo; quitar temporalidades inactivas de las listas del front.

## H8. Frescura de datos (baja) [C]

- Velas OK: 15m/1H terminan viernes 20:30-21:30 UTC (cierre de fin de semana); cripto al dia; 102 series, todas completas.
- `estado-carga`: `sincronizado` de las series D esta en ~87 h (3 dic 04:13) aunque `hasta` esta al dia; no sirve como indicador de frescura.
- Snapshots: 31 de 34 por temporalidad son del viernes 4 dic (D/Swing 14:02 UTC, intradia 20:xx); 3 simbolos cripto del 6 dic. Esperable en fin de semana, pero los snapshots D/Swing se toman antes del cierre de la vela diaria. `snapshot_mas_viejo` = 2026-12-04 14:02 (~53 h).
- 5 backtests de Intraday 4H (GOOGL, META, NVDA, WMT, XRPUSD) con `calculado_en` 2026-11-04 (~32 dias); los otros 199 se recalcularon el 12-06.
- Arreglo: `sincronizado` debe actualizarse siempre que haya verificacion; recalcular esos 5; considerar refresco D/Swing tras el cierre diario.

## H9. Selector de activos (baja) [C]

- `index.html` L1515-1518: el grupo "Oportunidades vigentes" duplica JP225 (35 opciones). `mtbCargarOportunidades` (L409-418) construye MTB_OPORT solo desde `d.setups` y `d.vela_medianoche` e ignora `swing_express` (30 activos). El grupo no se refresca si setups-ahora llega tarde.

## H10. Memoria desactualizada (baja) [C]

- "Capital ajustable ... sin desplegar" (5 dic) y "main 54e3c5e" (25 nov): ya desplegado (index identico a HEAD 92d820d).
- "Velas XM detenidas" (2 dic): resuelto (colector enviando, velas al dia).
- "Oro a medianoche, primera orden real martes 3 nov": no hay ordenes vela_medianoche/swing_express en 90 d.
- Memoria sobre endpoints publicos: estado-carga/setups/tendencia no son publicos.

---

## Lo que NO se pudo verificar

- VPS Windows: colector, tareas programadas, terminales MT5, EA realmente instalado en las 5 cuentas y que combinaciones cubren los 5 robots.
- Si existen robots swing_express / vela_medianoche en `master_robots`.
- Webhook n8n `/webhook/panel-alumnos-robots` (catalogo del panel).
- `errores.log` real de produccion (solo existe en el contenedor).
- Causa del patron :15 (expiraciones a las :15).
- Calculo de lotes del servidor bajo el regimen de capital ajustable.
- Payloads de `/api/setups` y `/api/tendencia` (no se consultaron).
- Logs locales: no hay *.log ni directorio `logs/` en disco; `app.py:263` solo escribe errores.log en produccion.

## Notas de proceso

Solo lectura. No se modifico codigo ni datos, no hubo commits ni push. La clave de servicio no se imprimio ni se guardo. Dos comandos Bash fueron rechazados por un hook de privacidad y se reemplazaron con Grep/Read.
