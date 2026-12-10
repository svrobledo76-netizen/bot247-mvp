CREATE TABLE IF NOT EXISTS ycloud_test.estado_conversacional (
    tenant_id UUID NOT NULL REFERENCES public.tenants(id),
    negocio TEXT NOT NULL CHECK (negocio ~ '^\+[1-9][0-9]{6,14}$'),
    cliente TEXT NOT NULL CHECK (cliente ~ '^\+[1-9][0-9]{6,14}$'),
    servicio TEXT,
    ultimo_mensaje UUID NOT NULL,
    actualizado_en TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, negocio, cliente),
    CHECK (negocio <> cliente)
);
ALTER TABLE ycloud_test.estado_conversacional ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON ycloud_test.estado_conversacional FROM PUBLIC, anon, authenticated;
