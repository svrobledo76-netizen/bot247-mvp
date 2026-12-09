BEGIN;

ALTER TABLE ycloud_test.mensajes
ADD COLUMN IF NOT EXISTS respuesta_a UUID
REFERENCES ycloud_test.mensajes(id);

CREATE UNIQUE INDEX IF NOT EXISTS
idx_ycloud_respuesta_unica
ON ycloud_test.mensajes (respuesta_a)
WHERE respuesta_a IS NOT NULL;

COMMIT;
