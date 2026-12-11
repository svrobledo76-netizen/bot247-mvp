ALTER TABLE public.appointments
ADD COLUMN IF NOT EXISTS source_message_id UUID;

CREATE UNIQUE INDEX IF NOT EXISTS appointments_source_message_unique
ON public.appointments (tenant_id, source_message_id)
WHERE source_message_id IS NOT NULL;
