BEGIN;

ALTER TABLE public.appointments
ADD CONSTRAINT appointments_tenant_id_id_unique
UNIQUE (tenant_id, id);

CREATE TABLE public.appointment_operations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    tenant_id UUID NOT NULL,
    appointment_id UUID NOT NULL,

    business_number TEXT NOT NULL,
    customer_number TEXT NOT NULL,

    operation TEXT NOT NULL
        CHECK (operation IN ('cancel', 'reschedule')),

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (
            status IN (
                'pending',
                'processing',
                'completed',
                'expired',
                'failed',
                'uncertain'
            )
        ),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    expires_at TIMESTAMPTZ NOT NULL
        DEFAULT (NOW() + INTERVAL '5 minutes'),

    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    request_message_id UUID NOT NULL,
    confirmation_message_id UUID,

    original_start_time TIMESTAMPTZ NOT NULL,
    original_end_time TIMESTAMPTZ NOT NULL,
    original_google_event_id TEXT NOT NULL,

    processing_started_at TIMESTAMPTZ,
    last_error TEXT,

    CHECK (original_end_time > original_start_time),

    CONSTRAINT appointment_operations_tenant_fk
        FOREIGN KEY (tenant_id, appointment_id)
        REFERENCES public.appointments(tenant_id, id),

    CHECK (business_number <> customer_number),
    CHECK (expires_at > created_at)
);

CREATE UNIQUE INDEX appointment_operations_active
ON public.appointment_operations (
    tenant_id, appointment_id
)
WHERE status IN (
    'pending', 'processing', 'uncertain'
);

CREATE UNIQUE INDEX appointment_operations_confirmation
ON public.appointment_operations (
    tenant_id, confirmation_message_id
)
WHERE confirmation_message_id IS NOT NULL;

CREATE INDEX appointment_operations_conversation
ON public.appointment_operations (
    tenant_id,
    business_number,
    customer_number,
    status
);

CREATE UNIQUE INDEX appointment_operations_request
ON public.appointment_operations (
    tenant_id, request_message_id
);

CREATE UNIQUE INDEX appointment_operations_pending_conversation
ON public.appointment_operations (
    tenant_id, business_number, customer_number
)
WHERE status IN ('pending', 'processing', 'uncertain');

ALTER TABLE public.appointment_operations
ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.appointment_operations
FROM anon, authenticated;

COMMIT;
