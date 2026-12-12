import logging
import re

from .conexion import get_conn

_SQL = [
    # ── Bloque 1: señales SMC ─────────────────────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS smc_snapshot (
        simbolo           text        NOT NULL,
        temporalidad      text        NOT NULL,
        ultimo_timestamp  timestamptz,
        estructura_smc    jsonb,
        tendencia_actual  text,
        volumen_promedio  numeric,
        atr               numeric,
        refrescado_en     timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (simbolo, temporalidad)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS historico_tendencias (
        id                bigserial   PRIMARY KEY,
        simbolo           text        NOT NULL,
        temporalidad      text        NOT NULL,
        fecha_cambio      timestamptz NOT NULL DEFAULT now(),
        tendencia_nueva   text,
        tendencia_anterior text
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_hist_tend_simbolo_temp_fecha
        ON historico_tendencias (simbolo, temporalidad, fecha_cambio DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS catalogo_activos (
        simbolo       text    NOT NULL,
        temporalidad  text    NOT NULL,
        fecha_inicio  date    NOT NULL,
        activo        boolean NOT NULL DEFAULT true,
        PRIMARY KEY (simbolo, temporalidad)
    )
    """,

    # ── Bloque 2: configuración de cuentas demo ───────────────────────────
    """
    CREATE TABLE IF NOT EXISTS cuentas_demo (
        login         bigint   PRIMARY KEY,
        server        text     NOT NULL,
        nombre        text     NOT NULL,
        simbolo       text     NOT NULL,
        temporalidad  text     NOT NULL,
        pct_riesgo    numeric  NOT NULL DEFAULT 0.01,
        activa        boolean  NOT NULL DEFAULT true
    )
    """,

    # ── Bloque 3: posiciones activas del coordinador ──────────────────────
    """
    CREATE TABLE IF NOT EXISTS posiciones_abiertas (
        ticket             bigint      PRIMARY KEY,
        login              bigint      NOT NULL REFERENCES cuentas_demo(login),
        simbolo            text        NOT NULL,
        temporalidad       text        NOT NULL,
        direccion          text        NOT NULL,
        lotes              numeric     NOT NULL,
        precio_entrada     numeric     NOT NULL,
        tiene_sl           boolean     NOT NULL DEFAULT false,
        sl_precio          numeric,
        tendencia_apertura text,
        abierta_en         timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_pos_abiertas_login
        ON posiciones_abiertas (login)
    """,

    # ── Bloque 4: historial de trades cerrados ────────────────────────────
    """
    CREATE TABLE IF NOT EXISTS historial_posiciones (
        id             bigserial   PRIMARY KEY,
        ticket         bigint      NOT NULL,
        login          bigint      NOT NULL,
        simbolo        text        NOT NULL,
        temporalidad   text        NOT NULL,
        direccion      text        NOT NULL,
        lotes          numeric     NOT NULL,
        precio_entrada numeric     NOT NULL,
        precio_cierre  numeric     NOT NULL,
        profit_usd     numeric     NOT NULL,
        razon_cierre   text        NOT NULL,
        abierta_en     timestamptz NOT NULL,
        cerrada_en     timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_hist_pos_login_fecha
        ON historial_posiciones (login, cerrada_en DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_hist_pos_simbolo_fecha
        ON historial_posiciones (simbolo, cerrada_en DESC)
    """,

    # ── Bloque 5: auditoría de decisiones del coordinador ─────────────────
    """
    CREATE TABLE IF NOT EXISTS log_coordinador (
        id            bigserial   PRIMARY KEY,
        login         bigint,
        simbolo       text,
        temporalidad  text,
        accion        text        NOT NULL,
        motivo        text,
        lotes         numeric,
        detalle       jsonb,
        registrado_en timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_log_coord_login_fecha
        ON log_coordinador (login, registrado_en DESC)
    """,

    # ── Almacen de velas (conectividad/almacen.py): unica fuente = XM ──────────
    # Velas de XM (historial completo del MT5, conectividad/historial_xm.py). `spread` = puntos.
    """
    CREATE TABLE IF NOT EXISTS velas_xm (
        simbolo text NOT NULL, serie text NOT NULL, ts timestamptz NOT NULL,
        open double precision, high double precision, low double precision,
        close double precision, volume double precision, spread double precision,
        PRIMARY KEY (simbolo, serie, ts)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS velas_carga_xm (
        simbolo text NOT NULL, serie text NOT NULL,
        desde timestamptz, hasta timestamptz,
        completa boolean NOT NULL DEFAULT false,
        actualizado_en timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (simbolo, serie)
    )
    """,

    # -- Backtest largo semanal (backtest_largo.py) --
    """
    CREATE TABLE IF NOT EXISTS backtest_largo (
        simbolo text NOT NULL, temporalidad text NOT NULL,
        calculado_en timestamptz NOT NULL, desde timestamptz, hasta timestamptz,
        velas int, resultado jsonb NOT NULL,
        PRIMARY KEY (simbolo, temporalidad)
    )
    """,

    # Bloque 6 (peticiones_usuario / solicitar.py) retirado 2026-09-26: las
    # operaciones manuales se abren directo en MT5 y el coordinador las adopta.

    # ── Bloque 7: cerebro de licencias (persistencia/licencias.py) ────────
    """
    CREATE TABLE IF NOT EXISTS licencias (
        id               bigserial   PRIMARY KEY,
        token_hash       text        NOT NULL UNIQUE,
        token_prefijo    text        NOT NULL,
        cliente          text        NOT NULL,
        cuenta           bigint      NOT NULL,
        tipo             text        NOT NULL CHECK (tipo IN ('demo', 'real', 'vip')),
        robot            text        NOT NULL,
        expira_en        timestamptz,
        revocada_en      timestamptz,
        creada_en        timestamptz NOT NULL DEFAULT now(),
        ultimo_contacto  timestamptz,
        ultima_ip        text,
        ultimo_resultado text
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_licencias_cuenta ON licencias (cuenta)
    """,
    """
    CREATE TABLE IF NOT EXISTS licencias_eventos (
        id            bigserial   PRIMARY KEY,
        licencia_id   bigint      REFERENCES licencias(id),
        cuenta        bigint,
        resultado     text        NOT NULL,
        motivo        text,
        ip            text,
        detalle       jsonb,
        registrado_en timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_lic_eventos_fecha ON licencias_eventos (registrado_en DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS kill_switch (
        id          boolean     PRIMARY KEY DEFAULT true CHECK (id),
        activo      boolean     NOT NULL DEFAULT false,
        motivo      text,
        cambiado_en timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    INSERT INTO kill_switch (id) VALUES (true) ON CONFLICT DO NOTHING
    """,

    # ── Fase 2: licencias sin amarrar (se amarran al primer uso) ──────────
    """
    ALTER TABLE licencias ALTER COLUMN cuenta DROP NOT NULL
    """,
    # semilla del token derivado (persistencia/licencias.derivar_token): permite recompilar robots
    """
    ALTER TABLE licencias ADD COLUMN IF NOT EXISTS semilla text
    """,
    # licencias de alumnos: dueño por correo; 1 DEMO automática por alumno (persistencia/licencias.asegurar_licencia_demo)
    """
    ALTER TABLE licencias ADD COLUMN IF NOT EXISTS correo text
    """,
    """
    ALTER TABLE licencias ADD COLUMN IF NOT EXISTS origen text NOT NULL DEFAULT 'admin'
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_licencia_demo_alumno ON licencias (correo)
        WHERE tipo = 'demo' AND origen = 'registro'
    """,
    # ficha de descarga: chat de Telegram vinculado al alumno (api/alumnos.procesar_vincular_telegram).
    # IF EXISTS: la tabla alumnos la crea n8n; en una BD sin ella no se rompe el arranque.
    """
    ALTER TABLE IF EXISTS alumnos ADD COLUMN IF NOT EXISTS telegram_chat_id bigint
    """,
    # recuperacion de contrasena (api/auth_alumnos.py): solo se guarda el hash del enlace, vence en 1 h
    """
    ALTER TABLE IF EXISTS alumnos ADD COLUMN IF NOT EXISTS reset_token_hash text
    """,
    """
    ALTER TABLE IF EXISTS alumnos ADD COLUMN IF NOT EXISTS reset_expira timestamptz
    """,
    """
    ALTER TABLE IF EXISTS alumnos ADD COLUMN IF NOT EXISTS reset_pedido_en timestamptz
    """,
    # ── Membresías Hotmart (persistencia/membresias.py, api/hotmart.py) ──
    # una fila por correo: el nivel que pagó y si sigue vigente; las licencias real/vip
    # de la membresía viven en `licencias` con origen 'hotmart'
    """
    CREATE TABLE IF NOT EXISTS membresias (
        correo         text        PRIMARY KEY,
        nivel          text        NOT NULL CHECK (nivel IN ('trader', 'vip')),
        estado         text        NOT NULL CHECK (estado IN ('activa', 'pausada', 'cancelada')),
        vence_en       timestamptz,
        suscriptor     text,
        producto       text,
        ultimo_evento  text,
        actualizada_en timestamptz NOT NULL DEFAULT now()
    )
    """,
    # idempotencia: Hotmart reintenta el mismo evento (mismo id) si no recibe 200
    """
    CREATE TABLE IF NOT EXISTS hotmart_eventos (
        id          text        PRIMARY KEY,
        evento      text        NOT NULL,
        correo      text,
        accion      text,
        payload     jsonb       NOT NULL,
        recibido_en timestamptz NOT NULL DEFAULT now()
    )
    """,
    # descargas de la ficha: los límites por nivel cuentan robots distintos (símbolo + temporalidad)
    """
    CREATE TABLE IF NOT EXISTS descargas (
        correo       text        NOT NULL,
        modo         text        NOT NULL CHECK (modo IN ('demo', 'real')),
        simbolo      text        NOT NULL,
        temporalidad text        NOT NULL,
        creada_en    timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (correo, modo, simbolo, temporalidad)
    )
    """,
    # robots que el admin bajó por licencia (boton Robot): las licencias de admin no tienen correo,
    # asi que no aparecen en descargas. NO cuentan para los limites de alumnos; solo alimentan el
    # "un clic" del modal Robot.
    """
    CREATE TABLE IF NOT EXISTS licencias_robots (
        licencia_id  bigint      NOT NULL REFERENCES licencias(id) ON DELETE CASCADE,
        simbolo      text        NOT NULL,
        temporalidad text        NOT NULL,
        creada_en    timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (licencia_id, simbolo, temporalidad)
    )
    """,
    # ── Master Trader: despachador (master/despachador.py) ───────────────
    # robots que preguntan (visto_en) y si el alumno/admin los activo para el Master (activo)
    """
    CREATE TABLE IF NOT EXISTS master_robots (
        licencia_id  bigint      NOT NULL REFERENCES licencias(id) ON DELETE CASCADE,
        simbolo      text        NOT NULL,
        temporalidad text        NOT NULL,
        cuenta       bigint,
        activo       boolean     NOT NULL DEFAULT false,
        visto_en     timestamptz,
        estado       jsonb,
        PRIMARY KEY (licencia_id, simbolo, temporalidad)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS master_ordenes (
        id           bigserial   PRIMARY KEY,
        orden_id     text        NOT NULL UNIQUE,
        licencia_id  bigint      NOT NULL REFERENCES licencias(id) ON DELETE CASCADE,
        cuenta       bigint,
        simbolo      text        NOT NULL,
        temporalidad text        NOT NULL,
        direccion    text        NOT NULL,
        entrada      double precision NOT NULL,
        stop         double precision NOT NULL,
        tp           double precision,
        clave        text        NOT NULL,
        estado       text        NOT NULL DEFAULT 'pendiente',
        lotes        double precision,
        motivo       text,
        ticket       bigint,
        ref_ts       bigint,
        ref_cierre   double precision,
        creada_en    timestamptz NOT NULL DEFAULT now(),
        entregada_en timestamptz,
        expira_en    timestamptz NOT NULL,
        UNIQUE (licencia_id, clave)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_master_ordenes_pend ON master_ordenes (licencia_id, simbolo, temporalidad, estado)
    """,
    # pico de equity y freno duro por cuenta (solo una persona levanta el halt)
    """
    CREATE TABLE IF NOT EXISTS master_cuentas (
        cuenta         bigint PRIMARY KEY,
        pico_equity    double precision NOT NULL DEFAULT 0,
        halt           text,
        actualizado_en timestamptz NOT NULL DEFAULT now()
    )
    """,
    # cierre ordenado por el Master: el robot lo recibe en su pulso, cierra lo suyo y confirma
    """
    CREATE TABLE IF NOT EXISTS master_cierres (
        id           bigserial   PRIMARY KEY,
        cierre_id    text        NOT NULL UNIQUE,
        licencia_id  bigint      NOT NULL REFERENCES licencias(id) ON DELETE CASCADE,
        simbolo      text        NOT NULL,
        temporalidad text        NOT NULL,
        motivo       text,
        estado       text        NOT NULL DEFAULT 'pendiente',
        creada_en    timestamptz NOT NULL DEFAULT now(),
        expira_en    timestamptz NOT NULL
    )
    """,
    # evidencia de la autorizacion del alumno: cada solicitud enviada y cada respuesta, con la huella del texto mostrado
    """
    CREATE TABLE IF NOT EXISTS master_autorizaciones (
        id           bigserial   PRIMARY KEY,
        licencia_id  bigint      NOT NULL REFERENCES licencias(id) ON DELETE CASCADE,
        simbolo      text        NOT NULL,
        temporalidad text        NOT NULL,
        evento       text        NOT NULL CHECK (evento IN ('solicitada', 'aceptada', 'rechazada')),
        chat_id      bigint,
        texto_huella text,
        ip           text,
        user_agent   text,
        registrada_en timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_master_autorizaciones_lic ON master_autorizaciones (licencia_id, registrada_en DESC)
    """,
    # quien confirmo, congelado al momento (si el alumno cambia de nombre o correo, la evidencia no cambia)
    """
    ALTER TABLE master_autorizaciones ADD COLUMN IF NOT EXISTS correo text,
        ADD COLUMN IF NOT EXISTS alumno text, ADD COLUMN IF NOT EXISTS robot text, ADD COLUMN IF NOT EXISTS cuenta bigint
    """,
    # busqueda por fecha, activo, aceptacion/rechazo y usuario
    """
    CREATE INDEX IF NOT EXISTS idx_master_aut_fecha ON master_autorizaciones (registrada_en DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_master_aut_simbolo ON master_autorizaciones (simbolo, registrada_en DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_master_aut_evento ON master_autorizaciones (evento, registrada_en DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_master_aut_correo ON master_autorizaciones (lower(correo), registrada_en DESC)
    """,
    # ── Swing express: estrategia en Master Trader y tabla master_historial ──
    # estrategia por robot y por orden ('estructural' por defecto para lo ya existente); posicion_abierta la mantiene el Master
    # master_historial: una fila por operacion cerrada del Master (reportes y auditoria)
    """
    ALTER TABLE master_robots ADD COLUMN IF NOT EXISTS estrategia text NOT NULL DEFAULT 'estructural',
        ADD COLUMN IF NOT EXISTS posicion_abierta boolean NOT NULL DEFAULT false
    """,
    """
    ALTER TABLE master_ordenes ADD COLUMN IF NOT EXISTS estrategia text NOT NULL DEFAULT 'estructural'
    """,
    # Cuenta del motor (paper trading): cada setup vigente de Diario/Swing se registra como orden limite en SU entrada, stop y tp
    # (sin forzar nada) y se resuelve con las velas XM. Sirve para medir en vivo si la estrategia gana. Ver cuenta_motor.py
    """
    CREATE TABLE IF NOT EXISTS cuenta_motor (
        id           bigserial   PRIMARY KEY,
        simbolo      text        NOT NULL,
        temporalidad text        NOT NULL,
        direccion    text        NOT NULL,
        entrada      double precision NOT NULL,
        stop         double precision NOT NULL,
        tp           double precision NOT NULL,
        riesgo_pct   double precision NOT NULL,
        clave        text        NOT NULL,
        estado       text        NOT NULL DEFAULT 'pendiente',
        r            double precision,
        creada_en    timestamptz NOT NULL DEFAULT now(),
        llena_en     timestamptz,
        cerrada_en   timestamptz,
        UNIQUE (simbolo, temporalidad, clave)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS master_historial (
        id             bigserial   PRIMARY KEY,
        licencia_id    bigint      NOT NULL REFERENCES licencias(id) ON DELETE CASCADE,
        simbolo        text        NOT NULL,
        temporalidad   text        NOT NULL,
        estrategia     text        NOT NULL,
        direccion      text        NOT NULL,
        lotes          double precision NOT NULL,
        ticket         bigint,
        precio_entrada double precision,
        precio_cierre  double precision,
        profit_usd     double precision,
        razon_cierre   text,
        abierta_en     timestamptz,
        cerrada_en     timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_master_historial_licencia ON master_historial (licencia_id, cerrada_en DESC)
    """,
    # Vela de Medianoche: momento en que el Master abrio la posicion (la lee el despachador para cerrar por tiempo)
    """
    ALTER TABLE master_robots ADD COLUMN IF NOT EXISTS posicion_abierta_en timestamptz
    """,
    # ultimo latido de cada pieza del VPS (latido.py); el vigilante de mtb-api avisa a Slack si una calla
    """
    CREATE TABLE IF NOT EXISTS latidos (
        pieza    text PRIMARY KEY,
        visto_en timestamptz NOT NULL DEFAULT now()
    )
    """,

    # ── Etapa 2: temporalidades canonicas (idempotente: se corre en cada arranque) ──
    # 1) catalogo: 7 canonicas por simbolo con filas viejas, heredando fecha_inicio
    #    (Scalping 30m entra inactiva); sin filas viejas no hace nada.
    """
    INSERT INTO catalogo_activos (simbolo, temporalidad, fecha_inicio, activo)
    WITH m(nuevo, viejo, activo) AS (VALUES
        ('Scalping 15m', 'Scalping',  true),
        ('Scalping 30m', 'Scalping',  false),
        ('Intraday 1H',  'Intraday',  true),
        ('Intraday 4H',  'Swing (H)', true),
        ('Intraday D',   'Intraday',  true),
        ('Swing (S)',    'Swing (S)', true),
        ('Swing (M)',    'Swing (M)', true))
    SELECT s.simbolo, m.nuevo, COALESCE(v.fecha_inicio, s.fecha_min), m.activo AND COALESCE(v.activo, true)
    FROM (SELECT simbolo, MIN(fecha_inicio) AS fecha_min FROM catalogo_activos
          WHERE simbolo IN (SELECT simbolo FROM catalogo_activos
                            WHERE temporalidad IN ('Scalping', 'Intraday', 'Swing (H)'))
          GROUP BY simbolo) s
    CROSS JOIN m
    LEFT JOIN catalogo_activos v ON v.simbolo = s.simbolo AND v.temporalidad = m.viejo
    WHERE true
    ON CONFLICT DO NOTHING
    """,
    """
    DELETE FROM catalogo_activos WHERE temporalidad IN ('Scalping', 'Intraday', 'Swing (H)')
    """,
    # 2) cuentas demo: nombre viejo -> canonico
    """
    UPDATE cuentas_demo SET temporalidad = 'Scalping 15m' WHERE temporalidad = 'Scalping'
    """,
    """
    UPDATE cuentas_demo SET temporalidad = 'Intraday 1H' WHERE temporalidad = 'Intraday'
    """,
    """
    UPDATE cuentas_demo SET temporalidad = 'Intraday 4H' WHERE temporalidad = 'Swing (H)'
    """,
    # 3) snapshots con nombres viejos (se regeneran bajo el canonico en el refresco).
    #    historico_tendencias, posiciones_abiertas, historial_posiciones y log_coordinador NO se tocan.
    """
    DELETE FROM smc_snapshot WHERE temporalidad IN ('Scalping', 'Intraday', 'Swing (H)', 'Swing', '')
    """,
]

# 34 simbolos × 7 temporalidades = 238 pares (Scalping 30m inactiva)
_SIMBOLOS_SEED = [
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
    "XAUUSD", "XAGUSD", "EURGBP", "EURJPY", "GBPJPY", "AUDJPY", "EURAUD",
    "AUDCAD", "NZDJPY", "CADJPY", "US30", "US100", "US500", "GER40", "UK100",
    "JP225", "XPTUSD", "XPDUSD", "WTIUSD", "BRENTUSD", "BTCUSD", "ETHUSD",
    "XRPUSD", "GOOGL", "NVDA", "META", "WMT",
]

# Simbolos retirados del catalogo (idempotente, corre en cada arranque despues de _SQL):
# AMXL y CEMEXCPO (3 oct 2026): XM solo tiene sus ADR en USD, el feed es BMV en MXN -> no operables.
# GOLD: snapshot huerfano de poblar_snapshots.py (el oro del motor es XAUUSD); GOLD en cuentas_demo,
# posiciones e historial es el nombre XM del Master Trader y NO se toca.
_SQL_LIMPIEZA = [
    *[f"DELETE FROM {t} WHERE simbolo IN ('AMXL', 'CEMEXCPO')"
      for t in ("catalogo_activos", "smc_snapshot", "backtest_largo", "historico_tendencias", "velas_xm", "velas_carga_xm")],
    *[f"DELETE FROM {t} WHERE simbolo = 'GOLD'"
      for t in ("catalogo_activos", "smc_snapshot", "backtest_largo", "velas_xm", "velas_carga_xm")],
    # "Diario" es solo del Master (Vela de Medianoche): refresco.pendientes() no la conoce y avisaria 34 veces por
    # ciclo. Corrige las filas ya sembradas activas antes de que estuviera en _TEMPORALIDADES_INACTIVAS.
    "UPDATE catalogo_activos SET activo = false WHERE temporalidad = 'Diario' AND activo",
]
# Mayordomo MTB (libro de creditos y perfil). Lista aparte: demo() usa _SQL[-6:].
_SQL_MAYORDOMO = [
    """CREATE TABLE IF NOT EXISTS mayordomo_creditos (
        id bigserial PRIMARY KEY,
        alumno_id int NOT NULL,
        bolsa text NOT NULL CHECK (bolsa IN ('gratis', 'comprado')),
        delta int NOT NULL,
        motivo text NOT NULL,
        ref text NOT NULL,
        creado_en timestamptz NOT NULL DEFAULT now(),
        UNIQUE (alumno_id, motivo, ref)
    )""",
    """CREATE TABLE IF NOT EXISTS mayordomo_perfiles (
        alumno_id int PRIMARY KEY,
        preferencias jsonb NOT NULL DEFAULT '{}',
        actualizado_en timestamptz NOT NULL DEFAULT now()
    )""",
]
# Mentor / Maestro MTB (agente capacitador): conocimiento por capas, imagenes permitidas, dudas sin respuesta y uso diario.
_SQL_MAESTRO = [
    """CREATE TABLE IF NOT EXISTS maestro_conocimiento (
        id bigserial PRIMARY KEY,
        capa int NOT NULL CHECK (capa BETWEEN 1 AND 6),
        nivel text NOT NULL CHECK (nivel IN ('publico', 'privado')),
        fuente text NOT NULL,
        tema text NOT NULL DEFAULT '',
        titulo text NOT NULL,
        texto text NOT NULL,
        url_origen text NOT NULL DEFAULT '',
        etiquetas text NOT NULL DEFAULT '',
        actualizado_en timestamptz NOT NULL DEFAULT now(),
        UNIQUE (fuente, titulo)
    )""",
    """CREATE INDEX IF NOT EXISTS idx_maestro_conocimiento_fts
        ON maestro_conocimiento USING gin (to_tsvector('spanish', titulo || ' ' || tema || ' ' || texto))""",
    """CREATE TABLE IF NOT EXISTS maestro_imagenes (
        clave text PRIMARY KEY,
        nivel text NOT NULL CHECK (nivel IN ('publico', 'privado')),
        descripcion text NOT NULL,
        mime text NOT NULL,
        datos bytea NOT NULL,
        actualizado_en timestamptz NOT NULL DEFAULT now()
    )""",
    """CREATE TABLE IF NOT EXISTS maestro_dudas (
        id bigserial PRIMARY KEY,
        nivel text NOT NULL,
        consulta text NOT NULL,
        creado_en timestamptz NOT NULL DEFAULT now()
    )""",
    """CREATE TABLE IF NOT EXISTS maestro_uso (
        chat_id bigint NOT NULL,
        dia date NOT NULL,
        n int NOT NULL DEFAULT 0,
        PRIMARY KEY (chat_id, dia)
    )""",
]
_TEMPORALIDADES_SEED = ["Scalping 15m", "Scalping 30m", "Intraday 1H", "Intraday 4H", "Intraday D", "Swing (S)", "Swing (M)", "Diario"]
# Scalping 30m: activar a mano tras medir tiempos en produccion. Diario: nunca la refresca el motor (ver arriba).
_TEMPORALIDADES_INACTIVAS = {"Scalping 30m", "Diario"}
_FECHA_SEED = "2026-09-20"


# Cuentas confirmadas al 2026-09-21 (5 de 5 completas).
# GOLD = símbolo correcto en XMGlobal-MT5 7/9 (no XAUUSD).
# WTIUSD = Petróleo WTI en XM — confirmar nombre exacto del símbolo en MT5 si falla.
_CUENTAS_SEED = [
    # login,      server,              nombre,                   simbolo,   temporalidad,  pct_riesgo
    (318680674, "XMGlobal-MT5 7", "PETROLEO CRUDO SWING",   "WTIUSD",  "Swing (S)",   0.02),
    (318735437, "XMGlobal-MT5 7", "EUR/USD SCALPING",       "EURUSD",  "Scalping 15m", 0.01),
    (336903105, "XMGlobal-MT5 9", "USD/JPY",                "USDJPY",  "Intraday 1H", 0.01),
    (336903102, "XMGlobal-MT5 9", "ORO INTRADAY",           "GOLD",    "Intraday 1H", 0.02),
    (108460538, "XMGlobal-MT5 5", "ORO SWING",              "GOLD",    "Swing (S)",   0.02),
]


def aplicar() -> None:
    with get_conn() as conn:
        # serializa arranques concurrentes (padre + workers): el bloqueo se suelta al commit
        conn.execute("SELECT pg_advisory_xact_lock(7204042901)")
        for sql in _SQL + _SQL_MAYORDOMO + _SQL_LIMPIEZA:
            conn.execute(sql)
        for sql in _SQL_MAESTRO:  # en savepoint: un fallo del Mentor no debe impedir el arranque de la API
            try:
                with conn.transaction():
                    conn.execute(sql)
            except Exception as e:
                logging.getLogger("mtb.maestro").error("migracion del Mentor fallo tipo=%s", type(e).__name__)
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO catalogo_activos (simbolo, temporalidad, fecha_inicio, activo) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                [(s, t, _FECHA_SEED, t not in _TEMPORALIDADES_INACTIVAS) for s in _SIMBOLOS_SEED for t in _TEMPORALIDADES_SEED],
            )
            cur.executemany(
                """INSERT INTO cuentas_demo (login, server, nombre, simbolo, temporalidad, pct_riesgo)
                   VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                _CUENTAS_SEED,
            )


def demo() -> None:
    """Simula las sentencias de la migracion Etapa 2 en sqlite (sin Postgres): 2 corridas, mismo resultado."""
    import sqlite3
    import sys

    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE catalogo_activos (simbolo text, temporalidad text, fecha_inicio text, activo boolean default 1, PRIMARY KEY (simbolo, temporalidad))")
    db.execute("CREATE TABLE cuentas_demo (login int primary key, temporalidad text)")
    db.execute("CREATE TABLE smc_snapshot (simbolo text, temporalidad text)")
    db.execute("CREATE TABLE historico_tendencias (temporalidad text)")
    for i, t in enumerate(["Scalping", "Intraday", "Swing (H)", "Swing (S)", "Swing (M)"]):
        db.execute("INSERT INTO catalogo_activos VALUES ('EURUSD', ?, ?, 1)", (t, f"2026-09-0{i + 1}"))
    db.execute("INSERT INTO catalogo_activos VALUES ('GOLD', 'Swing (S)', '2026-08-01', 1)")  # solo Swing: hereda la minima
    db.execute("INSERT INTO catalogo_activos VALUES ('GOLD', 'Intraday', '2026-08-15', 1)")
    db.executemany("INSERT INTO cuentas_demo VALUES (?, ?)", [(1, "Scalping"), (2, "Intraday"), (3, "Swing (H)"), (4, "Swing (S)")])
    db.executemany("INSERT INTO smc_snapshot VALUES ('EURUSD', ?)", [(t,) for t in ("Scalping", "Swing", "", "Intraday 1H")])
    db.execute("INSERT INTO historico_tendencias VALUES ('Scalping')")
    nuevas = _SQL[-6:]
    assert "INSERT INTO catalogo_activos" in nuevas[0] and "smc_snapshot" in nuevas[-1]
    tablas = {"catalogo_activos", "cuentas_demo", "smc_snapshot"}
    for sql in nuevas:
        assert set(re.findall(r"(?:INTO|FROM|UPDATE|JOIN)\s+(\w+)", sql)) <= tablas | {"m"}, sql
    def estado():
        return [db.execute(q).fetchall() for q in (
            "SELECT * FROM catalogo_activos ORDER BY 1, 2", "SELECT * FROM cuentas_demo ORDER BY 1",
            "SELECT * FROM smc_snapshot ORDER BY 2", "SELECT * FROM historico_tendencias")]
    for _ in range(2):
        ant = estado()
        for sql in nuevas:
            db.execute(sql)
        ult = estado()
    assert ant == ult, "segunda corrida cambio datos"
    cat, cuentas, snap, hist = ult
    canon = ["Intraday 1H", "Intraday 4H", "Intraday D", "Scalping 15m", "Scalping 30m", "Swing (M)", "Swing (S)"]
    for sim in ("EURUSD", "GOLD"):
        filas = [f for f in cat if f[0] == sim]
        assert sorted(f[1] for f in filas) == canon, filas
        assert [f[3] for f in filas if f[1] == "Scalping 30m"] == [0] * 1 or not [f[3] for f in filas if f[1] == "Scalping 30m"][0]
        assert all(f[3] for f in filas if f[1] != "Scalping 30m")
    fi = {(f[0], f[1]): f[2] for f in cat}
    assert fi[("EURUSD", "Scalping 15m")] == fi[("EURUSD", "Scalping 30m")] == "2026-09-01"
    assert fi[("EURUSD", "Intraday 1H")] == fi[("EURUSD", "Intraday D")] == "2026-09-02"
    assert fi[("EURUSD", "Intraday 4H")] == "2026-09-03"
    assert fi[("GOLD", "Scalping 15m")] == "2026-08-01"  # sin equivalente -> minima del simbolo
    assert fi[("GOLD", "Intraday 1H")] == "2026-08-15"
    assert [c[1] for c in cuentas] == ["Scalping 15m", "Intraday 1H", "Intraday 4H", "Swing (S)"]
    assert [s[1] for s in snap] == ["Intraday 1H"] and hist == [("Scalping",)]
    # las semillas ya no reintroducen nombres viejos
    assert not {"Scalping", "Intraday", "Swing (H)"} & (set(_TEMPORALIDADES_SEED) | {c[4] for c in _CUENTAS_SEED})
    from conectividad.historico import TEMPORALIDADES
    # "Diario" es solo del Master (Vela de Medianoche): no existe en el mapa de Estructural (conectividad.historico)
    assert list(TEMPORALIDADES) == [t for t in _TEMPORALIDADES_SEED if t != "Diario"]
    # ...por eso se siembra inactiva: refresco.pendientes() solo recorre filas activas
    assert "Diario" in _TEMPORALIDADES_INACTIVAS and any("temporalidad = 'Diario'" in s for s in _SQL_LIMPIEZA)
    # catalogo de 34: limpieza borra retirados y GOLD huerfano de las tablas de analisis, no de cuentas_demo
    assert len(_SIMBOLOS_SEED) == 34 and not {"AMXL", "CEMEXCPO", "GOLD"} & set(_SIMBOLOS_SEED)
    db.execute("INSERT INTO cuentas_demo VALUES (9, 'Swing (S)')")
    db.executemany("INSERT INTO smc_snapshot VALUES (?, 'Intraday 1H')", [("AMXL",), ("CEMEXCPO",), ("GOLD",)])
    for sql in _SQL_LIMPIEZA:
        if re.search(r"FROM (catalogo_activos|smc_snapshot) ", sql):
            db.execute(sql)
    assert {f[0] for f in db.execute("SELECT simbolo FROM catalogo_activos UNION SELECT simbolo FROM smc_snapshot")} == {"EURUSD"}
    assert all("cuentas_demo" not in sql and "historial" not in sql and "posiciones" not in sql for sql in _SQL_LIMPIEZA)
    print("persistencia.migraciones.demo() OK", file=sys.stdout)
