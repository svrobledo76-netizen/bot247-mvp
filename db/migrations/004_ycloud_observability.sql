BEGIN;

ALTER TABLE ycloud_test.mensajes
    ADD COLUMN IF NOT EXISTS provider_error_code TEXT,
    ADD COLUMN IF NOT EXISTS provider_request_id TEXT,
    ADD COLUMN IF NOT EXISTS provider_http_status INTEGER,
    ADD COLUMN IF NOT EXISTS provider_fbtrace_id TEXT,
    ADD COLUMN IF NOT EXISTS provider_api_code TEXT;

CREATE TABLE ycloud_test.channel_blocks (
    tenant_id UUID NOT NULL
        REFERENCES public.tenants(id),

    phone_number TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'OPEN'
        CHECK (status IN ('OPEN', 'CLOSED')),

    reason_code TEXT NOT NULL,

    provider_request_id TEXT,

    blocked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    reopened_at TIMESTAMPTZ,

    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (tenant_id, phone_number),

    CHECK (
        phone_number ~ '^\+[1-9][0-9]{6,14}$'
    )
);

ALTER TABLE ycloud_test.channel_blocks
    ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON ycloud_test.channel_blocks
    FROM PUBLIC, anon, authenticated;

COMMIT;
