# Contesta: informe técnico de reprogramación por WhatsApp

Fecha: 12 de diciembre de 2026. Rama de trabajo: `feature/whatsapp-booking`.
Base: `f3ae1f2d454482153d243ac2939a8bda4157663f`.

## Alcance

Implementación local del flujo de reprogramación, migración 013, disponibilidad,
recuperación y protección de recordatorios. Se conserva la arquitectura de
`appointment_operations`, el enrutamiento por negocio y los controles existentes
de Human Takeover. No se ha aplicado la migración 013 en producción, desplegado,
realizado commit/push ni modificado `.env`.

La referencia inicial se comprobó ejecutando las 255 pruebas automatizadas
existentes. Las 24 comprobaciones históricas de cancelación mencionadas en el
encargo no estaban disponibles como una suite separada reproducible; se conserva
la suite existente y se añade una comprobación de cancelación contra PostgreSQL.

## Flujo de WhatsApp

1. `REPROGRAMAR CITA`: muestra solamente las citas futuras confirmadas del cliente
   dentro del negocio y tenant actuales.
2. `REPROGRAMAR CITA <codigo_cita>`: guarda la solicitud y una instantánea de la cita
   original, incluido el identificador de calendario.
3. `HORARIOS REPROGRAMACION <codigo_operacion> AAAA-MM-DD`: consulta opciones en la
   zona horaria del calendario, manteniendo las reglas de disponibilidad existentes.
4. `ELEGIR HORARIO <codigo_operacion> AAAA-MM-DD HH:MM`: fija el destino y abre una
   ventana de confirmación de cinco minutos. No permite sustituir el destino de la
   misma solicitud ni extender reiteradamente su caducidad.
5. `CONFIRMAR REPROGRAMACION <codigo_operacion>`: verifica nuevamente origen,
   propiedad, vigencia, instantánea y Human Takeover; adquiere ambos intervalos en
   una transacción antes de cualquier modificación externa.
6. Solo después de verificar el evento modificado se actualizan los horarios de la
   cita y se informa del éxito. Una respuesta ambigua solicita revisión de recepción.

El código utiliza 12 caracteres hexadecimales del UUID individual de la operación.
Un “sí” o “confirmo” genérico no autoriza la modificación. La selección del destino
no lo reserva: el mensaje advierte que se vuelve a comprobar al confirmar.

## Datos e integridad

`013_appointment_rescheduling.sql` completa las columnas del destino y añade
`original_event_etag` y `external_attempted_at`. Las restricciones validan duración,
destino distinto, mensajes de selección/confirmación, calendario original y evidencia
de intento antes de permitir una operación completada.

`appointments.occupied_slots` es un `tstzmultirange` mantenido por triggers. Para una
cita normal contiene su intervalo; durante `processing` o `uncertain` contiene la
unión del intervalo original y el destino. Los extremos son `[inicio, fin)`, por lo
que dos citas contiguas no se bloquean mutuamente y el espacio entre intervalos
separados continúa disponible.

La nueva exclusión `appointments_occupied_slots_excl`, usando GiST por tenant y
multirrango, participa también en las inserciones de nuevas reservas. La exclusión
original `appointments_no_overlap` se conserva íntegra. No se reemplaza ni elimina.

Los triggers impiden modificar la identidad o el destino de una operación en curso,
descartar una incertidumbre por caducidad, borrar una operación sin resolver y
alterar la cita original mientras está protegida. Una escritura directa a
`occupied_slots` vuelve a calcular el valor protegido.

| Estado de la operación | Cita local | Bloqueos | Acción externa permitida |
|---|---|---|---|
| `pending` | Horario original | Original | Lecturas de disponibilidad |
| `expired` | Horario original | Original | Ninguna modificación |
| `processing` | Horario original | Original y destino | Un único PATCH autorizado |
| `uncertain` | Horario original | Original y destino | Solo GET de recuperación |
| `completed` | Nuevo horario | Destino | Ninguna repetición |
| `failed` antes de intentar PATCH | Horario original | Original | Ninguna repetición de esa operación |

La actualización local definitiva y la finalización de la operación se confirman
en una sola transacción. Si falla, se revierten ambas y los bloqueos permanecen.

## Google Calendar y recuperación

`rescheduling_calendar.py` obtiene el evento original, valida su ID, estado, vínculo
con la cita y horarios, y exige un ETag. Rechaza eventos recurrentes y cambios
externos incompatibles para revisión. Consulta FreeBusy antes de modificar.

El único cambio externo es `events.patch` sobre el mismo `eventId`, con `If-Match`
y `num_retries=0`. Modifica inicio, fin y una propiedad privada que identifica la
operación. Conserva las demás propiedades privadas y no envía cambios de descripción,
asistentes, título o ubicación. No usa `insert` ni `delete` para reprogramar.

Antes del PATCH se guarda el ETag y se consume persistentemente el único intento.
Tras el PATCH se realiza un GET adicional. La confirmación requiere el evento
correcto, estado confirmado, propietario, ambos horarios de destino y marcador
de la misma operación. Un HTTP 412, timeout, respuesta perdida, evento ausente o
resultado distinto no provoca un segundo PATCH.

El worker convierte operaciones interrumpidas durante más de diez minutos en
`uncertain`. Revisa lotes de cinco, con separación mínima de cinco minutos,
`FOR UPDATE SKIP LOCKED` y registro del intento de revisión para distribuir el
trabajo entre workers. La recuperación usa exclusivamente consultas GET a Calendar.

Un GET que todavía muestra el horario original no demuestra que un PATCH incierto
no vaya a completarse. Por ello no libera los bloqueos. Tampoco lo hacen el paso del
tiempo, un 404/410, un calendario desconectado o la ausencia del marcador. Estos
casos requieren resolución operativa; no hay una ruta automática que borre la
incertidumbre o repita la modificación.

La recuperación de cancelaciones y la de reprogramaciones manejan sus errores por
separado para que un fallo de una no impida ejecutar la otra.

## Propiedad, Human Takeover y recordatorios

Cada transición valida `tenant_id`, número comercial y número del cliente. También
verifica el mensaje entrante almacenado, su dirección, estado, tipo y fecha. Los
mensajes antiguos, códigos de otro cliente y confirmaciones previas a la selección
del destino no autorizan cambios. Se comprueban tenant, canal y calendario activos.

Human Takeover se consulta al solicitar, consultar/seleccionar el destino, confirmar
y autorizar el PATCH. Se revisan los mensajes que originaron todas las etapas,
utilizando el mismo bloqueo de conversación que el mecanismo existente. La
recuperación puede reconciliar la base de datos durante una intervención humana,
pero no realiza modificaciones externas ni envía mensajes por su cuenta.

Se excluyen operaciones `processing` y `uncertain` de la programación, búsqueda,
reserva de envío y autorización final de recordatorios. La confirmación comparte
el bloqueo de envío y no inicia si hay un recordatorio `sending`. La sincronización
de Calendar tampoco altera la cita protegida. Al completar el cambio se invalidan
los recordatorios pendientes del horario anterior y se conserva el consentimiento
para que el programador existente genere los correspondientes al horario nuevo.

## Archivos principales

| Archivo | Responsabilidad |
|---|---|
| `db/migrations/013_appointment_rescheduling.sql` | Campos, multirrango, exclusión adicional y triggers |
| `src/ycloud/appointment_rescheduling.py` | Transiciones, autorización, idempotencia y recuperación |
| `src/ycloud/rescheduling_calendar.py` | PATCH condicional y verificación GET |
| `src/ycloud/appointment_management.py` | Intenciones y diálogo determinista |
| `src/ycloud/booking_adapter.py` | Integración en la ruta WhatsApp existente |
| `src/calendar_manager.py` | Disponibilidad basada en todos los intervalos protegidos |
| `src/ycloud/reminder_*.py` | Supresión, sincronización e invalidación de recordatorios |
| `src/ycloud/worker.py` | Recuperación periódica y aislamiento de fallos |

## Verificación e aislamiento de pruebas

Las pruebas SQL ejecutan las migraciones 012 y 013 sobre tablas sintéticas en un
esquema nuevo `contesta_test_<uuid>`. Antes de crearlo se verifica que no exista el
nombre exacto ni `contesta_test`; `CREATE SCHEMA` no usa `IF NOT EXISTS`.

El adaptador redirige las referencias `public`/`ycloud_test` al esquema temporal y
establece `SET LOCAL search_path` en la misma transacción de cada sentencia. No
incluye `public` como alternativa. Rechaza operaciones globales, referencias de
escritura a otros esquemas y cambios de `search_path` fuera del aislamiento. Exige
que `btree_gist` ya exista y no ejecuta `CREATE EXTENSION` durante las pruebas.

Los transportes de red de Python y las conexiones PostgreSQL de la aplicación
están bloqueados. Solamente la fábrica de conexiones aisladas conserva acceso a
libpq. Calendar y YCloud no reciben llamadas reales.

La limpieza comprueba nombre exacto, OID y propietario registrados al crear el
esquema. Comprueba además que no haya dependencias de otros esquemas; solo entonces
elimina ese esquema concreto. Si la identidad cambia o aparecen dependencias
externas, rechaza la eliminación. Comprueba después que el esquema ya no existe.

`tests/check_rescheduling_database.py` hace una inspección separada con una
transacción explícita de solo lectura y compara las nueve definiciones originales
de restricciones de `public.appointments`. Comprueba también que la columna de la
migración 013 no exista en producción.

Comandos reproducibles desde la raíz, sin modificar `.env`:

```powershell
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
.\venv\Scripts\python.exe -m pytest tests/test_rescheduling_postgres.py --postgres-rescheduling -q -p no:cacheprovider
.\venv\Scripts\python.exe tests/check_rescheduling_database.py
```

La suite SQL es optativa y usa `TEST_DATABASE_URL`, si está definido, o la conexión
existente de `DATABASE_URL`. Sin `--postgres-rescheduling`, esos casos se omiten y
las pruebas locales no crean esquemas.

## Activación futura y límites

La migración 013 debe preceder a cualquier despliegue de este código: la consulta
de disponibilidad utiliza `occupied_slots`. Su aplicación necesita autorización
separada. La funcionalidad usa `YCLOUD_APPOINTMENT_RESCHEDULING_ENABLED`, además de
los controles existentes de reservas, enrutamiento, tenant/canal y Human Takeover.
No se han cambiado esos valores ni activado la función en producción.

Se conservan las reglas actuales de la agenda: lunes a viernes, de 09:00 a 18:00,
intervalos de 30 minutos. No se implementa un nuevo motor de horarios comerciales
ni reprogramación de series recurrentes. Los servicios mantienen la duración
original y no se introduce un cambio de servicio, paciente o calendario.

La validación cubre PostgreSQL real y Calendar/YCloud simulados; no sustituye una
prueba de aceptación con WhatsApp y Google reales después de un despliegue
autorizado. FreeBusy y PATCH no forman una transacción global: una alta externa de
otro evento entre esas dos llamadas no puede bloquearse mediante GiST ni el ETag
del evento que se está modificando. El ETag sí evita sobrescribir ediciones
concurrentes del mismo evento.
