BEGIN;

ALTER TABLE public.tenant_settings
    ADD COLUMN IF NOT EXISTS reminders_enabled
        BOOLEAN NOT NULL DEFAULT false,

    ADD COLUMN IF NOT EXISTS reminder_template_24h
        TEXT,

    ADD COLUMN IF NOT EXISTS reminder_template_1h
        TEXT,

    ADD COLUMN IF NOT EXISTS reminder_template_language
        TEXT NOT NULL DEFAULT 'es_MX';

ALTER TABLE public.appointments
    ADD COLUMN IF NOT EXISTS whatsapp_customer_number
        TEXT,

    ADD COLUMN IF NOT EXISTS whatsapp_business_number
        TEXT,

    ADD COLUMN IF NOT EXISTS reminders_opt_in
        BOOLEAN NOT NULL DEFAULT false,

    ADD COLUMN IF NOT EXISTS reminders_consent_at
        TIMESTAMPTZ;

ALTER TABLE ycloud_test.mensajes
    ADD COLUMN IF NOT EXISTS purpose
        TEXT NOT NULL DEFAULT 'conversation',

    ADD COLUMN IF NOT EXISTS appointment_id
        UUID,

    ADD COLUMN IF NOT EXISTS scheduled_at
        TIMESTAMPTZ,

    ADD COLUMN IF NOT EXISTS expires_at
        TIMESTAMPTZ,

    ADD COLUMN IF NOT EXISTS appointment_start
        TIMESTAMPTZ;

CREATE UNIQUE INDEX IF NOT EXISTS
    appointments_tenant_id_unique
ON public.appointments (tenant_id, id);

ALTER TABLE ycloud_test.mensajes
    ADD CONSTRAINT reminder_appointment_tenant_fk
    FOREIGN KEY (tenant_id, appointment_id)
    REFERENCES public.appointments (tenant_id, id);

ALTER TABLE public.appointments
    ADD CONSTRAINT reminder_consent_valid
    CHECK (
        NOT reminders_opt_in
        OR (
            reminders_consent_at IS NOT NULL
            AND whatsapp_customer_number IS NOT NULL
            AND whatsapp_business_number IS NOT NULL
        )
    );

ALTER TABLE ycloud_test.mensajes
    ADD CONSTRAINT message_purpose_valid
    CHECK (
        purpose IN (
            'conversation',
            'reminder_24h',
            'reminder_1h'
        )
    );

ALTER TABLE ycloud_test.mensajes
    ADD CONSTRAINT reminder_fields_valid
    CHECK (
        purpose = 'conversation'
        OR (
            direccion = 'outbound'
            AND tipo = 'template'
            AND appointment_id IS NOT NULL
            AND appointment_start IS NOT NULL
            AND scheduled_at IS NOT NULL
            AND expires_at IS NOT NULL
            AND respuesta_a IS NULL
            AND scheduled_at < expires_at
            AND expires_at < appointment_start
        )
    );

CREATE UNIQUE INDEX IF NOT EXISTS
    unique_appointment_reminder
ON ycloud_test.mensajes (
    tenant_id,
    appointment_id,
    purpose,
    appointment_start
)
WHERE purpose IN (
    'reminder_24h',
    'reminder_1h'
);

CREATE INDEX IF NOT EXISTS
    pending_reminders_idx
ON ycloud_test.mensajes (
    scheduled_at,
    tenant_id
)
WHERE estado = 'pending'
AND purpose IN (
    'reminder_24h',
    'reminder_1h'
);

COMMIT;
