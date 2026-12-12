BEGIN;

ALTER TABLE public.tenant_settings
    ADD COLUMN IF NOT EXISTS human_takeover_enabled
        BOOLEAN NOT NULL DEFAULT false,

    ADD COLUMN IF NOT EXISTS takeover_pause_minutes
        INTEGER NOT NULL DEFAULT 120
        CHECK (takeover_pause_minutes BETWEEN 1 AND 1440);

ALTER TABLE ycloud_test.estado_conversacional
    ADD COLUMN IF NOT EXISTS ai_paused_until
        TIMESTAMPTZ,

    ADD COLUMN IF NOT EXISTS last_human_message_at
        TIMESTAMPTZ;

ALTER TABLE ycloud_test.estado_conversacional
    ALTER COLUMN ultimo_mensaje DROP NOT NULL;

COMMIT;
