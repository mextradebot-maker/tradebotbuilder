"""Guia del diario de trading en Notion para el Mayordomo (herramienta `guia_diario`, solo lectura).

El Mayordomo no puede armar el diario en la cuenta de Notion del alumno (no tiene sus credenciales ni acceso),
asi que lo explica paso a paso. Fuente: Diario de Trading MexTradeBot (Notion, 9 dic 2026). Mismo contenido que
el tema 22 del Maestro. Texto sin acentos, como el resto de las reglas del Mayordomo.
"""

PARTES = {
    "resumen": """DIARIO DE TRADING - IDEA Y RUTINA
Idea central: relacionar todo. Cada operacion se vincula con su cuenta, su dia, su semana, su mes y su setup. Asi el saldo, el porcentaje de aciertos y la ganancia se calculan solos y se ven patrones propios (que setup rinde, en que animo se opera peor, que error se repite). El diario mide el PROCESO (enfoque, ejecucion, disciplina), no solo el resultado. No recomienda que operar ni garantiza que mejore los resultados.
Cada dia: (1) antes de operar, una fila en Analisis diario: sesgo, noticias, checklist previo, si dormi bien, animo; (2) al operar, un registro en Trades con la plantilla, vinculado a su cuenta, dia, semana, mes y setup; (3) al cerrar, marcar Enfoque, Ejecucion y Disciplina (1 punto cada una), si el sesgo acerto y escribir la leccion del dia en una frase.
Cada domingo: Revision semanal en 3 fases: cerrar pendientes, que aprendi, plan de la siguiente semana. El puntaje semanal suma los puntos de los dias; con 5 dias de mercado el maximo es 15.
Cada mes: Revision mensual: meta, que hice bien, que hice mal, plan.
Siempre a la mano: Notas importantes (vista "Releer antes de operar"), Setups y Playbook y Horario semanal.""",

    "paso_a_paso": """COMO ARMARLO EN NOTION, PASO A PASO (para un principiante)
Paso 0. En Notion crea una pagina llamada "Diario de Trading". Dentro de ella vas a crear 8 bases de datos (en Notion: "/tabla" o "/base de datos de pagina completa"). Nombres: Cuentas, Trades, Analisis diario, Revision semanal, Revision mensual, Setups y Playbook, Horario semanal, Notas importantes.
Paso 1. Crea las 8 bases con sus propiedades simples (texto, numero, fecha, seleccion, casilla) segun la parte "bases". Todavia SIN relaciones, rollups ni formulas.
Paso 2. Crea las relaciones, siempre en modo "relacion bidireccional" (Notion crea la propiedad en las dos bases): Trades<->Cuentas (en Trades se llama Cuenta, en Cuentas se llama Trades); Trades<->Analisis diario (Dia del diario / Trades del dia); Trades<->Revision semanal (Semana / Trades); Trades<->Revision mensual (Mes de revision / Trades del mes); Trades<->Setups y Playbook (Setup / Trades); Analisis diario<->Revision semanal (Semana / Dias); Revision semanal<->Revision mensual (Mes / Semanas).
Paso 3. En la base Trades crea SOLO las formulas que dependen de propiedades de la misma fila: Es cerrado, Es ganador, PnL neto, Resultado (ver parte "formulas").
Paso 4. En Analisis diario crea las formulas por fila (P enfoque, P ejecucion, P disciplina, Puntos del dia, Acierto sesgo, Dia operado).
Paso 5. Crea los ROLLUPS (campo "Resumen" o "Rollup" de Notion) en Cuentas, Revision semanal, Revision mensual y Setups, sumando las formulas de los pasos 3 y 4 a traves de las relaciones del paso 2. Hazlo antes que las formulas finales.
Paso 6. Hasta el final crea las formulas que usan rollups: Saldo actual y Win rate (en Cuentas), Puntaje total y Win rate semana (en Revision semanal), Win rate (en Setups y Playbook), Avance de meta (en Cuentas).
Paso 7. Crea la plantilla de Trades (boton "Nuevo" > "Nueva plantilla") con las secciones: 1. Antes de entrar (motivo de entrada, checklist), 2. Captura de la entrada, 3. Captura de la salida, 4. Revision de errores.
Paso 8. Crea las vistas: en Notas importantes una vista de galeria o lista con el filtro Importante = verdadero y nombrala "Releer antes de operar"; en Horario semanal una vista de tablero agrupada por Dia y ordenada por Hora inicio; en Trades una vista de tabla por Cuenta.
Paso 9. Empieza simple: si es mucho, usa solo Cuentas, Trades y Analisis diario por dos semanas y agrega el resto despues. Crea una fila de Revision semanal y una de Revision mensual para el periodo actual.
Paso 10. Uso diario: cada operacion nueva se vincula A MANO a su cuenta, dia, semana, mes y setup; el diario no lo hace solo.""",

    "bases": """LAS 8 BASES Y SUS PROPIEDADES
1) Cuentas (Real, demo y backtest). Nombre (titulo); Tipo (seleccion: Real, Demo, Backtest); Estado (Activa, Pausada, Cerrada); Numero de cuenta (texto); Saldo inicial (numero, dolar); Meta de saldo (numero, dolar); Trades (relacion); rollups: PnL total, Trades cerrados, Trades ganadores; formulas: Saldo actual, Win rate, Avance de meta. Las cuentas de backtest van aparte para no mezclar pruebas historicas con dinero real.
2) Trades (una fila por operacion). Operacion (titulo); Estado (Planeado, Abierto, Cerrado, No tomado); Apertura y Cierre (fechas); Instrumento (seleccion: GOLD, EURUSD, etc.); Direccion (Largo, Corto); Estrategia (SMC, Swing, Oro a medianoche, Otra); Sesion (Asia, Londres, Nueva York, Medianoche); Confluencias (seleccion multiple: Order block, FVG, Liquidez barrida, Soporte/resistencia, Tendencia mayor, Noticia, RSI, MACD); Checklist de zona (casilla); Riesgo % (numero, porcentaje); Relacion R (numero); Ganancia bruta y Comision (numero, dolar); Ejecucion (Segun plan, Imprudencia, Ajuste de stop correcto, Debi ajustar el stop); Emocion (seleccion multiple: Calma, Ansiedad, Miedo, Euforia, Duda, Enojo, Cansancio); Error principal (texto); relaciones: Cuenta, Dia del diario, Semana, Mes de revision, Setup; formulas: Es cerrado, Es ganador, PnL neto, Resultado, Dia, Mes.
3) Analisis diario (una fila por dia). Dia (titulo); Fecha; Sesgo (Alcista, Bajista, Neutral); Noticias del dia (texto); Checklist previo completo, Dormi bien, Opere hoy, Enfoque, Ejecucion, Disciplina, Sesgo acerto (casillas); Animo (Calmado, Enfocado, Ansioso, Distraido, Triste, Enojado, Cansado); Leccion del dia (texto); relaciones: Semana, Trades del dia; formulas: P enfoque, P ejecucion, P disciplina, Puntos del dia, Acierto sesgo, Dia operado.
4) Revision semanal. Semana (titulo); Fechas; Estado (En curso, Revisada); Objetivo de la semana, Victorias, Retos, Fase 1 - Cerrar pendientes, Fase 2 - Que aprendi, Fase 3 - Plan de la siguiente semana (texto); relaciones: Dias, Trades, Mes; rollups: Puntos enfoque, Puntos ejecucion, Puntos disciplina, Dias operados, Sesgos acertados, PnL de la semana, Trades cerrados, Trades ganadores; formulas: Puntaje total (max 15), Win rate semana.
5) Revision mensual. Mes (titulo); Estado (En curso, Cerrado); Meta de PnL (numero); Que hice bien, Que hice mal, Plan del siguiente mes (texto); relaciones: Semanas, Trades del mes; rollups: PnL del mes, Puntaje del mes, Trades cerrados del mes, Trades ganadores del mes. El mes suma las operaciones directamente (relacion Trades del mes) porque Notion no permite un rollup de otro rollup.
6) Setups y Playbook. Setup (titulo); Clase (Pan y mantequilla = uso regular, En prueba, Descartado); Estrategia; Reglas de entrada, Reglas de salida, Invalidacion (texto); Trades (relacion); rollups: Trades cerrados, Trades ganadores, PnL acumulado; formula: Win rate. Se llena con las reglas propias del alumno.
7) Horario semanal. Bloque (titulo); Dia (Lunes a Domingo); Hora inicio (seleccion 05:00 a 22:00); Categoria (Analisis previo, Sesion de trading, Cierre y diario, Revision semanal, Aprendizaje, Personal); Detalle (texto). Vista de tablero con una columna por dia; las tarjetas que se repiten se duplican.
8) Notas importantes (segundo cerebro). Nota (titulo); Tipo (Regla, Error recurrente, Leccion, Idea de mejora, Noticia, Psicologia, Recurso); Etiquetas (seleccion multiple libre); Fecha; Fuente (url); Importante (casilla). Lo marcado Importante se relee antes de operar.""",

    "formulas": """FORMULAS Y ROLLUPS (sintaxis de formulas de Notion; ajusta los nombres si cambias las propiedades)
En Trades:
- Es cerrado: if(prop("Estado") == "Cerrado", 1, 0)
- PnL neto = ganancia bruta menos comision: prop("Ganancia bruta") - prop("Comision")
- Es ganador (cerrada con ganancia neta mayor que 0): if(prop("Estado") == "Cerrado" and prop("PnL neto") > 0, 1, 0)
- Resultado (etiqueta de texto): if(prop("Estado") != "Cerrado", "Abierta o sin cerrar", if(prop("PnL neto") > 0, "Ganadora", "Perdedora"))
En Analisis diario (cada casilla se vuelve 1 o 0 para poder sumarla):
- P enfoque: if(prop("Enfoque"), 1, 0); P ejecucion y P disciplina igual con sus casillas.
- Puntos del dia: prop("P enfoque") + prop("P ejecucion") + prop("P disciplina") (maximo 3).
- Acierto sesgo: if(prop("Sesgo acerto"), 1, 0). Dia operado: if(prop("Opere hoy"), 1, 0).
Rollups (propiedad Rollup/Resumen, relacion y funcion Suma):
- Cuentas: PnL total = suma de PnL neto de Trades; Trades cerrados = suma de Es cerrado; Trades ganadores = suma de Es ganador.
- Revision semanal: Puntos enfoque/ejecucion/disciplina = suma de P enfoque/P ejecucion/P disciplina de los Dias; Dias operados = suma de Dia operado; Sesgos acertados = suma de Acierto sesgo; PnL de la semana, Trades cerrados y Trades ganadores = sumas sobre Trades.
- Revision mensual: PnL del mes, Trades cerrados del mes, Trades ganadores del mes = sumas sobre Trades del mes; Puntaje del mes = suma del Puntaje total de las Semanas.
- Setups: PnL acumulado, Trades cerrados, Trades ganadores = sumas sobre Trades.
Formulas finales (usan rollups, se crean despues):
- Saldo actual: prop("Saldo inicial") + prop("PnL total")
- Win rate (Cuentas, Setups, y Win rate semana en Revision semanal): if(prop("Trades cerrados") > 0, prop("Trades ganadores") / prop("Trades cerrados"), 0), con formato de porcentaje.
- Puntaje total (max 15): prop("Puntos enfoque") + prop("Puntos ejecucion") + prop("Puntos disciplina").
- Avance de meta: if(prop("Meta de saldo") > prop("Saldo inicial"), (prop("Saldo actual") - prop("Saldo inicial")) / (prop("Meta de saldo") - prop("Saldo inicial")), 0).
Aviso: son ejemplos de formulas sencillas; si Notion marca error, revisa que el nombre de la propiedad coincida exactamente.""",

    "errores": """ERRORES COMUNES AL ARMARLO EN NOTION
- Una formula que usa un rollup recien creado marca error: crea primero los rollups y despues las formulas, en pasos separados.
- No se puede hacer un rollup de otro rollup: por eso la revision mensual suma las operaciones directamente con la relacion Trades del mes.
- Para sumar casillas de verificacion, usa una formula que de 1 o 0 y suma esa formula con un rollup.
- En una vista, el filtro de una casilla es Casilla = verdadero (marcada), no el texto de la marca.
- Un rollup suma 0 si la operacion no esta vinculada: casi siempre es que falta vincular la operacion a su cuenta, dia, semana, mes o setup.
- Las formulas distinguen nombres exactos (con o sin acento, mayusculas): copia el nombre de la propiedad tal cual.
- El puntaje semanal puede pasar de 15 si registras mas de 5 dias de mercado; es normal, o limitalo con min(total, 15).""",
}

INDICE = "resumen, paso_a_paso, bases, formulas, errores"


def guia(args: dict, alumno: dict) -> dict:
    parte = str(args.get("parte") or "resumen").strip().lower()
    if parte == "todo":
        return {"partes": {k: v for k, v in PARTES.items()}}
    if parte not in PARTES:
        return {"error": "parte desconocida", "partes_disponibles": INDICE + ", todo"}
    return {"parte": parte, "texto": PARTES[parte], "otras_partes": INDICE}


def demo() -> None:
    assert set(PARTES) == {"resumen", "paso_a_paso", "bases", "formulas", "errores"}
    assert guia({}, {})["parte"] == "resumen"
    assert "relaciones" in guia({"parte": "paso_a_paso"}, {})["texto"]
    assert guia({"parte": "x"}, {})["error"] == "parte desconocida"
    assert set(guia({"parte": "todo"}, {})["partes"]) == set(PARTES)
    for k, v in PARTES.items():
        assert "Cuentas" in v or k in ("errores", "resumen"), k
    print("api.mayordomo_guia_diario.demo() OK")


if __name__ == "__main__":
    demo()
