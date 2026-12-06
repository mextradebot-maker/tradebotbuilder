# Mayordomo MTB — asistente personal para alumnos (diseño)

Fecha: 2026-12-01 · Estado: **borrador para aprobación de Ricardo** · Nombre: provisional ("Mayordomo MTB"; alternativas: Copiloto MTB, Bitácora MTB)

## 1. Intención y porqué

Ricardo usa "Jarvis", un asistente personal que corre en su máquina con su sesión de Claude (bridge Node + `@anthropic-ai/claude-agent-sdk`). Quiere ofrecer el equivalente a los alumnos de MexTradeBot **dentro del sistema**, como producto con créditos de mensajes.

Jarvis no se puede compartir tal cual: usa la sesión y los permisos de Ricardo. Hay que construir un servicio propio, con su propio acceso de pago a un modelo, que vea **solo los datos de cada alumno** y respete las reglas de cumplimiento del sistema.

Por qué importa: es un producto de valor para los alumnos y una fuente de ingreso recurrente (paquetes de mensajes) alineada con la meta de independencia de Ricardo.

## 2. Metas, no-metas, anti-metas

**Metas**
- Chat dentro del panel de alumnos, personalizable por alumno (tono, nivel, activos/robots que sigue, reportes y canal, idioma).
- Responde con los datos reales del alumno: sus robots, posiciones, historial, setups SMC, operación en vivo.
- Créditos por mensajes; compra con Mercado Pago; acreditación automática y exacta tras el pago.
- Opcional: bitácora del alumno en su propio Notion.

**No-metas (v1)**
- App descargable / PWA instalable (queda para después; el servicio web ya es responsivo).
- Ejecutar operaciones o modificar robots desde el chat (v1 es solo lectura y explicación).
- Suscripción recurrente (v1 son paquetes prepago).
- Notion como requisito o como sistema de identidad.

**Anti-metas (si pasa esto, falló aunque "funcione")**
- Que el asistente **recomiende** operar, comprar o vender, o prometa resultados. Ricardo fijó: el respeto por no recomendar se queda.
- Que un alumno vea datos de otro.
- Acreditar créditos sin pago aprobado, o acreditar dos veces.
- Que el costo por mensaje supere lo cobrado.

## 3. Restricciones

- Stack existente: `mtb-api` (Python, EasyPanel), Postgres, panel de alumnos con cookie `mtb_token`, tabla `alumnos` (`id`, `nombre_completo`, `correo`, sesión), bot de Telegram, n8n para correo (`MTB Relay Correo`).
- Reglas de cumplimiento fijas **del lado del servidor**, no editables por el alumno ni por el prompt de usuario: sin recomendaciones de inversión; reglas de riesgo del sistema (máx. 2 % por operación, cierre forzado −3 %, swing S/M sin SL).
- Secretos (Access Token y clave de webhook de Mercado Pago, claves del modelo) solo en variables de entorno de `mtb-api`; nunca en el repositorio ni en el chat. Decisión previa de Ricardo (26 nov): no rotar claves filtradas por ahora; recordarlo cuando ya haya operaciones.
- Revisión de cumplimiento/legal del asistente antes de abrirlo a alumnos reales (pendiente de Ricardo).

## 4. Enfoques considerados

| | Qué es | Pros | Contras |
|---|---|---|---|
| **A. Servicio web en el panel (elegido)** | Chat en el panel, modelo con acceso propio, créditos por mensaje | Reglas y datos controlados por el servidor; un solo lugar para cobrar, medir y apagar; funciona en cualquier dispositivo | Costo variable de modelo a cargo del sistema (se cubre con créditos) |
| B. Descargable por alumno | Programa que corre en la máquina del alumno | Parece "propio" | Cada alumno necesitaría su acceso al modelo; no se pueden imponer reglas ni cobrar por uso; soporte de instalación; fuga de reglas |
| C. Jarvis compartido | Dar acceso a la instancia de Ricardo | Cero desarrollo | Usa su sesión y datos personales; inseguro e inviable |

Ricardo prefería un descargable pero aceptó el servicio en el panel si no era viable. **Elegido: A.**

## 5. Diseño

### 5.1 Identidad
- El identificador es el **`alumnos.id` de la cuenta del panel** (ya verificada por correo). Nombre y correo salen de ahí; el alumno los confirma una vez en la pantalla de perfil.
- Botón "Mayordomo MTB" en el panel → pantalla de perfil/preferencias (tono, nivel, activos, reportes y canal, idioma).
- Confirmaciones y avisos (créditos acreditados, saldo bajo, recibo) por **correo** (relay n8n existente), **Telegram** (si el alumno vincula su chat) y en el panel.

### 5.2 Notion (opcional)
- Segundo botón "Conectar mi Notion": OAuth por alumno; crea/usa **una sola página** elegida por el alumno donde el Mayordomo escribe su bitácora.
- Token cifrado en reposo; revocable desde el panel. Nada del núcleo depende de esto.
- Ricardo propuso Notion como identidad; se cambió a opcional porque obliga a tener Notion, no prueba que el titular sea el alumno que pagó, y suma un token sensible por alumno.

### 5.3 Créditos
- Unidad: **mensaje**, no token. Se descuenta **antes** de responder; con saldo 0 no se responde.
- Decisión de Ricardo (5 dic): **30 mensajes gratis, una sola vez por alumno** (no se renuevan cada mes, por ahora). Al agotarse, el alumno **paga desde 10 USD** para tener más mensajes.
- Cuántos mensajes trae la compra mínima de 10 USD se fija al medir: precio = costo medido × 3–4. Orden de magnitud: con costo tipo Sonnet 5.5 (~$0.03/mensaje) salen ~100 mensajes por 10 USD; con Haiku 5.5 saldrían muchos más. No fijar la cifra hasta medir 50–100 mensajes de prueba con el modelo más barato que respete las reglas.
- Todo movimiento (compra, uso, reembolso, ajuste manual) es una fila en un **libro de créditos** con una columna `bolsa` (`gratis` o `comprado`); el saldo de cada bolsa es la suma de sus filas.
- **Dos bolsas, orden de consumo fijo:**
  1. **Gratis de bienvenida:** 30 mensajes, una sola vez (valor configurable). No se renueva. No vence (decisión mía).
  2. **Comprados:** los paquetes (mínimo 10 USD). No vencen (decisión mía, ver §7).
  - Cada mensaje consume primero de la bolsa gratis. **Cuando la gratis llega a 0, el siguiente mensaje exige un paquete comprado.** Con ambas en 0 el Mayordomo se pausa y el panel ofrece comprar.
- La bienvenida se registra al activar el Mayordomo por primera vez (`bolsa=gratis`, `motivo=bienvenida`, `ref=alumno_id`, único por alumno), sin tarea programada. Una renovación mensual queda como opción futura, no incluida en la v1.

#### Estado de cuenta (en el perfil de cada alumno)
Pantalla sencilla, solo de lectura, **solo del Mayordomo** (nada de membresías ni pagos de Hotmart, para que no se confundan):

```
Mayordomo MTB — Estado de cuenta

Gratis de bienvenida  30 incluidos (una sola vez) · 18 usados · 12 restantes
Mensajes comprados   40
Disponible hoy       52 mensajes

Cuando se acaben los 12 gratis, empiezan a usarse tus 40 comprados.
Sin saldo, el Mayordomo se pausa hasta que compres un paquete (desde 10 USD).   [Comprar mensajes]

Movimientos recientes
 01 dic  Gratis de bienvenida .. +30
 03 dic  Uso .................... −1  (gratis)
 28 nov  Compra paquete 100 .... +100 (comprados)   ref. de pago MP-…
```

- Avisos automáticos (correo/Telegram/panel): al llegar a 20 % de la bolsa gratis, al pasar a usar comprados, y cuando el saldo total llega a 0 o a ≤ 10 mensajes.
- Cada compra muestra su referencia de pago de Mercado Pago, que es la única forma de pago que aparece aquí.

### 5.4 Cobro con Mercado Pago (API de preferencias, un link por alumno)
1. El alumno pulsa "Comprar mensajes" y elige un paquete (el más pequeño es de 10 USD).
2. `mtb-api` crea una **preferencia** (Checkout Pro) con precio y paquete definidos **en el servidor**, `external_reference = mtb:{alumno_id}:{paquete}`, `notification_url` al webhook y `back_urls` al panel. Devuelve el `init_point` y redirige.
3. Mercado Pago notifica al webhook. `mtb-api`: verifica la firma (`x-signature` con la clave del webhook), **consulta el pago** a la API de Mercado Pago, exige estado aprobado y un `external_reference` con prefijo `mtb:` de un paquete válido, y acredita.
4. **Idempotencia**: tabla de eventos con el id del pago como clave (mismo patrón que `hotmart_eventos`). Un aviso repetido no acredita dos veces.
5. **Conciliación**: tarea cada hora que busca pagos aprobados con referencia `mtb:` sin acreditar. Botón "ya pagué, verificar" en el panel que dispara la misma consulta.
6. Reembolsos y contracargos restan créditos (el saldo puede quedar negativo; con saldo negativo no se responde).
7. Botón manual de Ricardo (admin) para acreditar/descontar con motivo.

Credenciales: **crear una aplicación nueva** en Mercado Pago Developers (misma cuenta que Hotmart, credenciales y webhook propios) para no tocar Hotmart. Los pagos de Hotmart no deben activar esta lógica; además se ignora todo pago sin referencia `mtb:`.

### 5.5 Respuesta del asistente
- Servidor arma el prompt de sistema: reglas de cumplimiento fijas + preferencias del alumno + herramientas de **solo lectura** acotadas a su `alumno_id` (posiciones, historial, setups, operación en vivo).
- Las herramientas reciben el `alumno_id` de la **sesión**, nunca del texto del chat.
- Lo que el alumno escriba no puede cambiar las reglas fijas.

### 5.6 Datos nuevos (esquema propuesto, el constructor ajusta)
- `mayordomo_perfiles(alumno_id PK, preferencias jsonb, telegram_chat_id, creado_en, actualizado_en)`
- `mayordomo_creditos(id, alumno_id, bolsa text CHECK (bolsa IN ('gratis','comprado')), delta int, motivo text, ref text, creado_en)` — libro de movimientos; `UNIQUE(alumno_id, motivo, ref)` donde `ref` es el id de pago (o `alumno_id` para la bienvenida) para impedir doble acreditación. El estado de cuenta es una consulta sobre esta tabla, sin tabla propia.
- `mayordomo_pagos_eventos(id_pago PK, estado, alumno_id, paquete, payload jsonb, recibido_en)`
- `mayordomo_notion(alumno_id PK, token_cifrado, pagina_id, conectado_en)` — solo si se activa Notion.

## 6. Lo que queda para el constructor

- Elegir el modelo más barato que respete las reglas y medir el costo real por mensaje (insumo del precio).
- Nombres exactos de campos y forma de la firma del webhook de Mercado Pago: **confirmar contra su documentación al implementar** (aquí se describen de memoria).
- Comprobar si los pagos de Hotmart disparan el webhook de la aplicación nueva (se espera que no; el filtro por `mtb:` lo cubre igual).
- Límite de velocidad por alumno y tope de longitud de entrada (control de abuso y de costo).
- Retención y borrado de las conversaciones (política de privacidad).
- Pantallas del panel (perfil, compra, saldo, historial de créditos) siguiendo el estilo existente de `plantillas/panel-alumnos.html`.

## 7. Decisiones de este documento (marcadas como mías, para que Ricardo las revise)

- Identidad = cuenta del panel; Notion opcional (cambio sobre la propuesta de Ricardo, con razones arriba).
- Un link de Mercado Pago **por alumno vía API**, no links manuales iguales para todos.
- Aplicación nueva en Mercado Pago, separada de Hotmart.
- v1 solo lectura, sin ejecución de operaciones.
- Cifras de mensajes incluidos y paquetes son punto de partida, no definitivas.
- Estado de cuenta por alumno con dos bolsas: gratis de bienvenida (30, una sola vez, sin renovación mensual por ahora) y comprados (no vencen). Se gasta primero la gratis. Que ninguna bolsa venza es decisión mía; si Ricardo prefiere vigencia (p. ej. 12 meses), se agrega una fecha por compra.
- Precio: Mercado Pago México cobra en pesos. La compra mínima de "10 USD" se fija como un precio en pesos equivalente (a confirmar con Ricardo si se actualiza con el tipo de cambio o se deja fijo).
- El estado de cuenta muestra solo movimientos del Mayordomo; Hotmart queda fuera de esa pantalla y del libro.
- Nombre final pendiente.

## 8. Pendientes fuera del alcance de este diseño

- Revisión legal/cumplimiento del asistente.
- Recordatorio de rotar claves cuando ya haya operaciones (decisión del 26 nov).
- Sincronización n8n → Notion de Ricardo (estructura del trader, aparte).
