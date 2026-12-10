CREATE TABLE IF NOT EXISTS ycloud_test.generaciones (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    tenant_id UUID NOT NULL
        REFERENCES public.tenants(id),

    mensaje_entrada_id UUID NOT NULL UNIQUE
        REFERENCES ycloud_test.mensajes(id),

    estado TEXT NOT NULL DEFAULT 'pending'
        CHECK (
            estado IN (
                'pending',
                'processing',
                'completed',
                'failed',
                'expired'
            )
        ),

    intentos INTEGER NOT NULL DEFAULT 0
        CHECK (intentos >= 0),

    creado_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    proximo_intento TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    bloqueado_en TIMESTAMPTZ,

    token_procesamiento UUID,

    ultimo_error TEXT
);

CREATE INDEX IF NOT EXISTS idx_ycloud_generaciones_pendientes
    ON ycloud_test.generaciones (
        tenant_id,
        proximo_intento,
        creado_en
    )
    WHERE estado = 'pending';

ALTER TABLE ycloud_test.generaciones
    ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE ycloud_test.generaciones
    FROM PUBLIC, anon, authenticated;
