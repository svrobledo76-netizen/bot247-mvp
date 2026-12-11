BEGIN;

CREATE TABLE IF NOT EXISTS public.tenant_settings (
    tenant_id UUID PRIMARY KEY
        REFERENCES public.tenants(id),

    business_type TEXT NOT NULL DEFAULT 'general',
    system_prompt TEXT NOT NULL DEFAULT '',
    timezone TEXT NOT NULL DEFAULT 'America/Mexico_City',

    ai_enabled BOOLEAN NOT NULL DEFAULT false,
    booking_enabled BOOLEAN NOT NULL DEFAULT false,
    active BOOLEAN NOT NULL DEFAULT false,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.tenant_settings
ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.tenant_settings
FROM anon, authenticated;

ALTER TABLE public.whatsapp_channels
ADD COLUMN IF NOT EXISTS provider TEXT
NOT NULL DEFAULT 'meta';

ALTER TABLE public.whatsapp_channels
ADD COLUMN IF NOT EXISTS phone_number TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS
whatsapp_channels_provider_phone_unique
ON public.whatsapp_channels (provider, phone_number)
WHERE phone_number IS NOT NULL;

COMMIT;
