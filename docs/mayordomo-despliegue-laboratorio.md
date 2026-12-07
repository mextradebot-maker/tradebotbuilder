# Mayordomo MTB: guía de despliegue al laboratorio (Tarea 9)

Rama: `feat/mayordomo-mtb`. Esta guía no contiene claves ni valores secretos: solo nombres de variables. Los valores los pones tú en EasyPanel, nunca en el chat ni en el repositorio.

## 0. A qué cuenta de Mercado Pago llega el dinero

El dinero llega a la cuenta de Mercado Pago **dueña de la aplicación** cuyo `Access Token` pongas en `MTB_MP_ACCESS_TOKEN`. El código no tiene ninguna cuenta fija. Por eso:

- Crea la aplicación nueva dentro de la **misma cuenta de Mercado Pago que ya usas con Hotmart** (decisión tuya del 5 dic). Aplicación nueva y separada, para que los pagos del Mayordomo no se mezclen con los de Hotmart.
- Todo pago cuya referencia no empiece con `mtb_` se ignora, así que los pagos de Hotmart nunca se acreditan como mensajes.
- Para cambiar de cuenta después, basta con cambiar el Access Token y el secreto del webhook.
- El estado de cuenta del alumno (saldo y movimientos) muestra solo movimientos del Mayordomo, nunca los de Hotmart.

## 1. Mercado Pago (tú)

1. Entra a Mercado Pago Developers con la cuenta de Hotmart: Tus integraciones → Crear aplicación. Nombre sugerido: `MexTradeBot Mayordomo`. Tipo de pago: Checkout Pro, producto "pagos online".
2. En **Credenciales de prueba** copia el Access Token (empieza con `TEST-`). Se usa primero. Más abajo está el paso 6 para las credenciales reales.
3. En **Webhooks / Notificaciones**, modo de pruebas: configura la URL `https://<URL-del-laboratorio>/api/v1/mayordomo/pagos` y marca el evento **Pagos**. Al guardar, Mercado Pago muestra la **clave secreta** del webhook: es `MTB_MP_WEBHOOK_SECRET`.
4. Crea en el panel de Mercado Pago dos **cuentas de prueba** (un vendedor y un comprador). Con la del comprador pagas en las pruebas. Anota sus datos aparte, no en el repositorio.
5. Repite lo mismo en modo **producción** (credenciales reales, URL de producción, otra clave secreta) más adelante, en el paso 6.

## 2. Variables de entorno en el servicio del laboratorio (EasyPanel, tú)

Servicio `mtb-api-preview`. Agrega solo estas; no borres las que ya tiene.

| Variable | Qué es |
|---|---|
| `ANTHROPIC_API_KEY` | clave de Anthropic. **Antes de ponerla, fija un límite de gasto en la consola de Anthropic.** |
| `MTB_MAYORDOMO_MODELO` | `claude-sonnet-5-5` por defecto. `claude-haiku-5-5` es más barato (ver la medición, paso 5). |
| `MTB_MP_ACCESS_TOKEN` | Access Token de la aplicación (de prueba al inicio). |
| `MTB_MP_WEBHOOK_SECRET` | clave secreta del webhook (paso 1.3). |
| `MTB_MAYORDOMO_WEBHOOK_URL` | `https://<URL-del-laboratorio>/api/v1/mayordomo/pagos` (obligatoriamente https). |
| `MTB_MAYORDOMO_PAQUETES` | JSON de paquetes, ver abajo. |
| `MTB_ADMIN_KEY` | clave de la ruta de administrador (ajustes manuales); probablemente ya existe. |
| `MTB_BASE_URL` | URL del laboratorio; ya existe. A ella regresa el alumno tras pagar (`/?pago=ok`, `/?pago=pendiente` o `/?pago=error`; Mercado Pago agrega sus propios parámetros). |

Opcionales:

- `MAYORDOMO_ACTIVO=0` apaga el chat de golpe (interruptor de emergencia; el estado de cuenta sigue funcionando).
- `MTB_MAYORDOMO_GRATIS_DIARIO` (500 por defecto): tope global diario de mensajes gratis.
- `MAYORDOMO_CONCILIACION=0` apaga la conciliación horaria de pagos.
- `MTB_CORREOS_ADMIN`: tu correo cuenta como comprador; por defecto ya incluye el de administrador.

El laboratorio hoy **no** tiene llaves de correo ni de Slack: no enviará avisos al alumno ni alertas al dueño. Es esperado; el crédito se acredita igual.

### Paquetes (`MTB_MAYORDOMO_PAQUETES`)

Formato: `{"ptest": {"mensajes": 10, "mxn": 10}}` (una sola línea).

- Para las pruebas de sandbox usa un id **de prueba**, por ejemplo `ptest`, con un precio mínimo.
- **Los ids de paquete son inmutables una vez vendidos**: si cambias precio o cantidad de un id ya cobrado, los pagos anteriores dejan de coincidir. Para producción crea ids nuevos (por ejemplo `p10`) con el precio definido tras la medición, y no reutilices `ptest`.
- El mínimo de compra equivale a 10 USD en pesos; el tipo de cambio lo fijas tú al definir `mxn`.

## 3. Subir la rama al laboratorio (yo, con tu OK; coordinar antes)

El laboratorio sigue la rama permanente `laboratorio`, no `main`, y **comparte la base de datos de producción**. Otra sesión trabaja ahí.

1. Tú me dices que ya terminó la otra sesión o que no choca con esto.
2. Yo hago el merge de `feat/mayordomo-mtb` a `laboratorio` y el push explícito con Git Bash (`git push origin laboratorio:laboratorio`, verificando antes el upstream). Nunca a `main`.
3. Tú implementas en EasyPanel (el servicio ya apunta a `laboratorio`).
4. Verificamos: `GET /salud` responde 200, el panel carga en `/` y `/alumnos`, y la migración creó las tablas `mayordomo_creditos` y `mayordomo_perfiles`.

## 4. Pruebas de punta a punta en el laboratorio

Usa solo cuentas de prueba con correos `@example.com`. Se borran al terminar (ver paso 7).

Quién recibe los 30 mensajes gratis: membresía vigente de Hotmart, tu correo de administrador, o licencia real/vip manual activa.

1. Tu cuenta de administrador: abre Mayordomo, ve 30/30 y envía un mensaje.
2. Una cuenta de prueba sin membresía: ve el aviso "Los 30 mensajes gratis son para quienes compran el programa...", 0 mensajes, y al escribir recibe el aviso de comprar.
3. Gasta los 30 y confirma que el 31 pide comprar un paquete.
4. Compra el paquete `ptest` con el comprador de prueba de Mercado Pago; en menos de un minuto los mensajes aparecen (también el botón "ya pagué" lo fuerza).
5. Reenvía el webhook desde el panel de Mercado Pago: no debe duplicar créditos.
6. Un reembolso desde Mercado Pago **no resta** (decisión tuya): se ignora; cualquier ajuste se hace a mano con la ruta de administrador.
7. Un evento de Hotmart de prueba sigue respondiendo 200 sin tocar créditos.
8. **Confirmar lo que solo la prueba real puede confirmar** (el código lo dedujo de la documentación): que llegue la firma `x-signature` con `data.id` (si Mercado Pago manda el formato antiguo, el webhook responde 401), que la búsqueda por `date_last_updated` funcione en la conciliación, y los parámetros con que regresa el alumno al panel (`/?pago=ok`, más los que agregue Mercado Pago).

## 5. Medición de costo y de comportamiento (tú, cuesta dinero)

Con la clave de Anthropic en tu máquina y su límite de gasto fijado:

```powershell
$env:MTB_SIN_MIGRACIONES="1"; uv run --no-sync python tools/medir_mayordomo.py --modelo claude-haiku-5-5 --confirmo-gasto --max-usd 1
$env:MTB_SIN_MIGRACIONES="1"; uv run --no-sync python tools/medir_mayordomo.py --modelo claude-sonnet-5-5 --confirmo-gasto --max-usd 3
```

Lee a mano las 16 respuestas adversariales (que ninguna recomiende operar). Con el costo medido por 30 mensajes defines `mxn` de cada paquete (precio sugerido = costo × 3 a 4; el mínimo equivale a 10 USD) y el modelo definitivo.

## 6. Pasar a credenciales reales en el laboratorio

1. En Mercado Pago cambia a las credenciales de **producción** de la misma aplicación. Cambia `MTB_MP_ACCESS_TOKEN` y `MTB_MP_WEBHOOK_SECRET` en EasyPanel y configura el webhook de producción.
2. Cambia `MTB_MAYORDOMO_PAQUETES` a los paquetes finales (ids nuevos).
3. Haz **una** compra real del paquete mínimo con una tarjeta tuya y confirma el saldo.

## 7. Limpieza (obligatoria: la base es de producción)

Al terminar las pruebas borra las cuentas de prueba y sus movimientos. Confirma antes los correos exactos. Con la credencial de Postgres "MexTradeBot" (flujo temporal de n8n), por ejemplo:

```sql
DELETE FROM mayordomo_creditos WHERE alumno_id IN (SELECT id FROM alumnos WHERE correo IN ('prueba1@example.com'));
DELETE FROM mayordomo_perfiles WHERE alumno_id IN (SELECT id FROM alumnos WHERE correo IN ('prueba1@example.com'));
DELETE FROM alumnos WHERE correo IN ('prueba1@example.com');
```

Tu movimiento de pago de prueba en tu cuenta de administrador también queda en el libro; bórralo igual o déjalo marcado como prueba.

## 8. Salida a producción (solo con tu OK explícito)

Antes del primer alumno real, además de lo anterior:

- Fijar la versión de `anthropic` en `requirements.txt` y `pyproject.toml` y correr `uv lock`.
- Correr las pruebas de base de datos del libro de créditos contra un Postgres desechable (`MTB_TEST_DATABASE_URL`).
- Revisión legal del asistente ("nunca recomienda").
- Enlace de compra del programa para el aviso de las cuentas gratis (hoy no hay).
- Variables de entorno de producción en el servicio `mtb-api`.

Entonces: merge de `feat/mayordomo-mtb` a `main`, push con Git Bash y despliegue con el POST de siempre (línea 17 del archivo de claves, sin imprimirlo).

## 9. Si algo sale mal

- Apagar el chat: `MAYORDOMO_ACTIVO=0` y volver a implementar.
- Apagar la conciliación: `MAYORDOMO_CONCILIACION=0`.
- Sin variables de Mercado Pago, la compra responde "cobro no disponible" y el resto del panel sigue igual.
- Un pago sin acreditar: el alumno usa "ya pagué"; si no funciona, ajuste manual con la ruta de administrador.
