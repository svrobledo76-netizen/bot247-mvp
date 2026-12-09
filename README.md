# Conecta / Contesta

Backend de atencion automatizada mediante WhatsApp.

## Infraestructura

- Python y FastAPI
- PostgreSQL y Supabase
- YCloud WhatsApp API
- Render
- Gemini y Google Calendar

## Integracion YCloud

Webhook: POST /webhooks/ycloud
Estado: GET /health/ycloud

Modo inicial: mock.
Webhook y worker desactivados por defecto.

Las credenciales se configuran mediante variables
de entorno. Nunca deben incluirse en Git.

Migracion:
db/migrations/001_ycloud_direct.sql

## Ejecutar localmente

python -m uvicorn demo_web:app --app-dir src --port 8000

## Pruebas

python -m unittest discover -s tests -v

## Limitaciones

- Firma real de YCloud pendiente de validacion.
- Envio real pendiente de prueba.
- Respuestas automaticas pendientes.
- Integracion conversacional con Gemini pendiente.
- Render Free puede suspenderse por inactividad.
