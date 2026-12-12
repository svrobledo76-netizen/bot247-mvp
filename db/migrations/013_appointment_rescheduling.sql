BEGIN;

ALTER TABLE public.appointment_operations
ADD COLUMN target_start_time TIMESTAMPTZ,
ADD COLUMN target_end_time TIMESTAMPTZ,
ADD COLUMN target_message_id UUID,
ADD COLUMN original_calendar_id TEXT,
ADD COLUMN original_event_etag TEXT,
ADD COLUMN external_attempted_at TIMESTAMPTZ;

ALTER TABLE public.appointment_operations
ADD CONSTRAINT appointment_operations_reschedule_attempt_valid
CHECK (
    (external_attempted_at IS NULL AND original_event_etag IS NULL)
    OR (operation = 'reschedule' AND external_attempted_at IS NOT NULL
        AND original_event_etag IS NOT NULL AND btrim(original_event_etag) <> '')
),
ADD CONSTRAINT appointment_operations_reschedule_completed_attempt
CHECK (operation <> 'reschedule' OR status <> 'completed'
       OR external_attempted_at IS NOT NULL);

ALTER TABLE public.appointment_operations
ADD CONSTRAINT appointment_operations_target_valid
CHECK (
    (
        target_start_time IS NULL
        AND target_end_time IS NULL
    )
    OR (
        operation = 'reschedule'
        AND target_start_time IS NOT NULL
        AND target_end_time IS NOT NULL
        AND target_end_time > target_start_time
        AND target_start_time <> original_start_time
        AND target_end_time - target_start_time =
            original_end_time - original_start_time
    )
);

ALTER TABLE public.appointment_operations
ADD CONSTRAINT appointment_operations_reschedule_ready
CHECK (
    operation <> 'reschedule'
    OR status NOT IN (
        'processing',
        'uncertain',
        'completed'
    )
    OR (
        target_start_time IS NOT NULL
        AND target_end_time IS NOT NULL
        AND target_message_id IS NOT NULL
        AND confirmation_message_id IS NOT NULL
        AND original_calendar_id IS NOT NULL
    )
);

CREATE UNIQUE INDEX appointment_operations_target_message
ON public.appointment_operations (
    tenant_id,
    target_message_id
)
WHERE target_message_id IS NOT NULL;

CREATE INDEX appointment_operations_target_active
ON public.appointment_operations (
    tenant_id,
    target_start_time,
    target_end_time
)
WHERE operation = 'reschedule'
AND status IN (
    'processing',
    'uncertain'
);

-- Keep the existing single-range exclusion constraint unchanged. All writers,
-- including ordinary bookings, participate in this additional exclusion.
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE public.appointments
ADD COLUMN occupied_slots TSTZMULTIRANGE NOT NULL DEFAULT '{}';

CREATE FUNCTION public.appointment_occupied_slots()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
    op public.appointment_operations%ROWTYPE;
BEGIN
    SELECT * INTO op FROM public.appointment_operations
    WHERE tenant_id = NEW.tenant_id AND appointment_id = NEW.id
      AND operation = 'reschedule' AND status IN ('processing', 'uncertain');

    IF FOUND THEN
        IF NEW.status <> 'confirmed'
           OR NEW.start_time IS DISTINCT FROM op.original_start_time
           OR NEW.end_time IS DISTINCT FROM op.original_end_time
           OR NEW.google_event_id IS DISTINCT FROM op.original_google_event_id
           OR NEW.whatsapp_business_number IS DISTINCT FROM op.business_number
           OR NEW.whatsapp_customer_number IS DISTINCT FROM op.customer_number THEN
            RAISE EXCEPTION 'Appointment has an unresolved reschedule' USING ERRCODE = '23514';
        END IF;
        NEW.occupied_slots := tstzmultirange(
            tstzrange(op.original_start_time, op.original_end_time, '[)'),
            tstzrange(op.target_start_time, op.target_end_time, '[)'));
    ELSIF NEW.status IN ('pending', 'confirmed', 'uncertain') THEN
        NEW.occupied_slots := tstzmultirange(tstzrange(NEW.start_time, NEW.end_time, '[)'));
    ELSE
        NEW.occupied_slots := '{}'::tstzmultirange;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER appointments_occupied_slots
BEFORE INSERT OR UPDATE ON public.appointments
FOR EACH ROW EXECUTE FUNCTION public.appointment_occupied_slots();

UPDATE public.appointments SET occupied_slots = '{}';

ALTER TABLE public.appointments
ADD CONSTRAINT appointments_occupied_slots_excl
EXCLUDE USING gist (tenant_id WITH =, occupied_slots WITH &&);

CREATE FUNCTION public.guard_rescheduling_operation()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.operation = 'reschedule' AND OLD.status IN ('processing', 'uncertain') THEN
            RAISE EXCEPTION 'Cannot delete unresolved reschedule' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.operation = 'reschedule' AND OLD.status IN ('processing', 'uncertain') THEN
        IF (NEW.id, NEW.tenant_id, NEW.appointment_id, NEW.business_number, NEW.customer_number,
            NEW.operation, NEW.original_start_time, NEW.original_end_time,
            NEW.original_google_event_id, NEW.original_calendar_id,
            NEW.target_start_time, NEW.target_end_time, NEW.target_message_id,
            NEW.request_message_id, NEW.confirmation_message_id)
           IS DISTINCT FROM
           (OLD.id, OLD.tenant_id, OLD.appointment_id, OLD.business_number, OLD.customer_number,
            OLD.operation, OLD.original_start_time, OLD.original_end_time,
            OLD.original_google_event_id, OLD.original_calendar_id,
            OLD.target_start_time, OLD.target_end_time, OLD.target_message_id,
            OLD.request_message_id, OLD.confirmation_message_id)
           OR NEW.status IN ('pending', 'expired')
           OR (NEW.status = 'failed' AND
               (OLD.status = 'uncertain' OR OLD.external_attempted_at IS NOT NULL))
           OR (OLD.external_attempted_at IS NOT NULL AND
               (NEW.external_attempted_at, NEW.original_event_etag) IS DISTINCT FROM
               (OLD.external_attempted_at, OLD.original_event_etag)) THEN
            RAISE EXCEPTION 'Cannot discard unresolved reschedule' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER appointment_operations_guard_rescheduling
BEFORE UPDATE OR DELETE ON public.appointment_operations
FOR EACH ROW EXECUTE FUNCTION public.guard_rescheduling_operation();

CREATE FUNCTION public.refresh_rescheduling_slots()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NEW.operation = 'reschedule' THEN
        -- Locks the same appointment row used by every appointment writer.
        -- The exclusion check and the operation transition commit atomically.
        UPDATE public.appointments SET occupied_slots = occupied_slots
        WHERE id = NEW.appointment_id AND tenant_id = NEW.tenant_id;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER appointment_operations_refresh_slots
AFTER INSERT OR UPDATE ON public.appointment_operations
FOR EACH ROW EXECUTE FUNCTION public.refresh_rescheduling_slots();

COMMIT;
