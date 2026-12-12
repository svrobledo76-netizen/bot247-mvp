from contextlib import closing

from .event_repository import conectar
from .reminder_consent import recordatorios_activos


def programar_recordatorios(cur):

    if not recordatorios_activos():
        return 0

    cur.execute("""
        INSERT INTO ycloud_test.mensajes (
            tenant_id,
            direccion,
            de,
            para,
            tipo,
            contenido,
            estado,
            purpose,
            appointment_id,
            scheduled_at,
            expires_at,
            appointment_start
        )
        SELECT
            a.tenant_id,
            'outbound',
            a.whatsapp_business_number,
            a.whatsapp_customer_number,
            'template',
            jsonb_build_object(
                'template_name', r.template_name,
                'language', s.reminder_template_language
            ),
            'pending',
            r.purpose,
            a.id,
            a.start_time - r.anticipacion,
            a.start_time - r.anticipacion + r.tolerancia,
            a.start_time
        FROM public.appointments a
        JOIN public.tenant_settings s
          ON s.tenant_id = a.tenant_id
        JOIN public.whatsapp_channels c
          ON c.tenant_id = a.tenant_id
         AND c.phone_number = a.whatsapp_business_number
        CROSS JOIN LATERAL (
            VALUES
                (
                    'reminder_24h',
                    INTERVAL '24 hours',
                    INTERVAL '30 minutes',
                    s.reminder_template_24h
                ),
                (
                    'reminder_1h',
                    INTERVAL '1 hour',
                    INTERVAL '10 minutes',
                    s.reminder_template_1h
                )
        ) AS r(
            purpose,
            anticipacion,
            tolerancia,
            template_name
        )
        WHERE a.status = 'confirmed'
          AND NOT EXISTS (
              SELECT 1 FROM public.appointment_operations o
              WHERE o.tenant_id = a.tenant_id AND o.appointment_id = a.id
                AND o.status IN ('processing', 'uncertain')
          )
          AND a.reminders_opt_in = true
          AND a.reminders_consent_at IS NOT NULL
          AND a.google_event_id IS NOT NULL
          AND a.start_time > NOW()
          AND a.start_time <= NOW() + INTERVAL '30 days'
          AND a.start_time - r.anticipacion
              >= a.reminders_consent_at
          AND a.start_time - r.anticipacion
              + r.tolerancia > NOW()
          AND s.active = true
          AND s.reminders_enabled = true
          AND c.active = true
          AND c.provider = 'ycloud'
          AND r.template_name IS NOT NULL
          AND btrim(r.template_name) <> ''
        ON CONFLICT (
            tenant_id,
            appointment_id,
            purpose,
            appointment_start
        )
        WHERE purpose IN (
            'reminder_24h',
            'reminder_1h'
        )
        DO UPDATE SET
            estado = 'pending',
            contenido = EXCLUDED.contenido,
            scheduled_at = EXCLUDED.scheduled_at,
            expires_at = EXCLUDED.expires_at,
            fecha_actualizacion = NOW()
        WHERE ycloud_test.mensajes.estado = 'failed'
          AND ycloud_test.mensajes.contenido
              ->>'invalidated_before_send' = 'true'
          AND ycloud_test.mensajes.ycloud_message_id IS NULL
          AND ycloud_test.mensajes.wamid IS NULL
          AND EXCLUDED.expires_at > NOW()
    """)

    return cur.rowcount


def invalidar_recordatorios(cur):

    cur.execute("""
        UPDATE ycloud_test.mensajes m
        SET estado = 'failed',
            contenido = contenido ||
                '{"invalidated_before_send": true}'::jsonb,
            fecha_actualizacion = NOW()
        WHERE m.estado = 'pending'
          AND m.purpose IN (
              'reminder_24h',
              'reminder_1h'
          )
          AND (
              m.expires_at <= NOW()
              OR NOT EXISTS (
                  SELECT 1
                  FROM public.appointments a
                  JOIN public.tenant_settings s
                    ON s.tenant_id = a.tenant_id
                  JOIN public.whatsapp_channels c
                    ON c.tenant_id = a.tenant_id
                   AND c.phone_number = m.de
                  WHERE a.id = m.appointment_id
                    AND a.tenant_id = m.tenant_id
                    AND a.status = 'confirmed'
                    AND a.google_event_id IS NOT NULL
                    AND a.reminders_opt_in = true
                    AND a.start_time = m.appointment_start
                    AND a.start_time > NOW()
                    AND a.whatsapp_customer_number = m.para
                    AND a.whatsapp_business_number = m.de
                    AND s.active = true
                    AND s.reminders_enabled = true
                    AND c.active = true
                    AND c.provider = 'ycloud'
              )
          )
    """)

    return cur.rowcount


def mantenimiento_recordatorios():

    resumen = {
        "programados": 0,
        "invalidados": 0
    }

    if not recordatorios_activos():
        return resumen

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            resumen["invalidados"] = (
                invalidar_recordatorios(cur)
            )

            resumen["programados"] = (
                programar_recordatorios(cur)
            )

    return resumen
