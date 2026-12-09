BEGIN;

CREATE SCHEMA IF NOT EXISTS ycloud_test;

REVOKE ALL ON SCHEMA ycloud_test FROM PUBLIC, anon, authenticated;

CREATE TABLE IF NOT EXISTS ycloud_test.mensajes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    tenant_id UUID NOT NULL
        REFERENCES public.tenants(id),

    wamid TEXT UNIQUE,
    ycloud_message_id TEXT UNIQUE,

    direccion TEXT NOT NULL
        CHECK (direccion IN ('inbound', 'outbound')),

    de TEXT NOT NULL,
    para TEXT NOT NULL,
    tipo TEXT NOT NULL,

    contenido JSONB,

    estado TEXT NOT NULL,

    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    fecha_actualizacion TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT estado_por_direccion CHECK (
        (direccion = 'inbound' AND estado = 'received')
        OR
        (direccion = 'outbound' AND estado IN (
            'pending', 'sending', 'accepted',
            'sent', 'delivered', 'read',
            'failed', 'uncertain'
        ))
    )
);

CREATE INDEX IF NOT EXISTS idx_ycloud_mensajes_tenant
ON ycloud_test.mensajes (tenant_id, timestamp DESC);

CREATE TABLE IF NOT EXISTS ycloud_test.webhook_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    payload JSONB,
    payload_hash TEXT NOT NULL,

    estado TEXT NOT NULL DEFAULT 'pending'
        CHECK (estado IN (
            'pending', 'processing',
            'processed', 'failed', 'ignored'
        )),

    intentos INTEGER NOT NULL DEFAULT 0
        CHECK (intentos >= 0),

    recibido_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    procesado_en TIMESTAMPTZ,
    proximo_intento TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    bloqueado_en TIMESTAMPTZ,
    ultimo_error TEXT
);

CREATE INDEX IF NOT EXISTS idx_ycloud_eventos_pendientes
ON ycloud_test.webhook_events (estado, proximo_intento);

ALTER TABLE ycloud_test.mensajes
ENABLE ROW LEVEL SECURITY;

ALTER TABLE ycloud_test.webhook_events
ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON ALL TABLES IN SCHEMA ycloud_test
FROM PUBLIC, anon, authenticated;

COMMIT;
