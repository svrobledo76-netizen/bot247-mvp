CREATE TABLE ycloud_test.servicios (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id),
    nombre TEXT NOT NULL CHECK (length(btrim(nombre)) > 0),
    nombre_normalizado TEXT NOT NULL CHECK (length(btrim(nombre_normalizado)) > 0),
    precio NUMERIC(12,2) NOT NULL CHECK (precio >= 0 AND precio <> 'NaN'::numeric),
    duracion_min INTEGER CHECK (duracion_min > 0),
    activo BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (tenant_id, nombre_normalizado)
);
ALTER TABLE ycloud_test.servicios ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON ycloud_test.servicios FROM PUBLIC, anon, authenticated;
