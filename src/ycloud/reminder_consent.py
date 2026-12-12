import os
import unicodedata

from .config import numero_valido


def recordatorios_activos():
    return os.getenv(
        "YCLOUD_REMINDERS_ENABLED", "false"
    ).lower() == "true"


def registrar_consentimiento(
    cur, tenant_id, appointment_id, source_message_id
):

    if not recordatorios_activos():
        return False

    if source_message_id is None:
        return False

    cur.execute("""
        SELECT m.de, m.para, m.contenido->>'body'
        FROM ycloud_test.mensajes m
        JOIN public.tenant_settings s
          ON s.tenant_id = m.tenant_id
        JOIN public.whatsapp_channels c
          ON c.tenant_id = m.tenant_id
         AND c.phone_number = m.para
        WHERE m.id = %s
          AND m.tenant_id = %s
          AND m.direccion = 'inbound'
          AND m.estado = 'received'
          AND s.active = true
          AND s.reminders_enabled = true
          AND c.active = true
          AND c.provider = 'ycloud'
          AND NOT EXISTS (
              SELECT 1
              FROM ycloud_test.mensajes baja
              WHERE baja.tenant_id = m.tenant_id
                AND baja.direccion = 'inbound'
                AND baja.de = m.de
                AND baja.para = m.para
                AND baja.timestamp >= m.timestamp
                AND baja.id <> m.id
                AND regexp_replace(
                    lower(btrim(
                        baja.contenido->>'body'
                    )),
                    '[[:space:]]+',
                    ' ',
                    'g'
                ) = 'baja recordatorios'
          )
    """, (source_message_id, tenant_id))

    row = cur.fetchone()

    if row is None:
        return False

    cliente, negocio, texto = row

    if not isinstance(texto, str):
        return False

    texto = unicodedata.normalize("NFKD", texto.lower())
    texto = "".join(
        c for c in texto
        if not unicodedata.combining(c)
    )
    texto = " ".join(texto.strip().split())

    if texto != "si con recordatorios":
        return False

    if (
        not numero_valido(cliente)
        or not numero_valido(negocio)
        or cliente == negocio
    ):
        return False

    cur.execute("""
        UPDATE public.appointments
        SET whatsapp_customer_number = %s,
            whatsapp_business_number = %s,
            reminders_opt_in = true,
            reminders_consent_at = NOW()
        WHERE id = %s
          AND tenant_id = %s
          AND source_message_id = %s
          AND status IN ('pending', 'confirmed')
          AND reminders_consent_at IS NULL
    """, (
        cliente,
        negocio,
        appointment_id,
        tenant_id,
        source_message_id
    ))

    return cur.rowcount == 1



def revocar_consentimiento(
    cur, tenant_id, negocio, cliente, body
):

    if not isinstance(body, str):
        return False

    texto = unicodedata.normalize(
        "NFKD", body.lower()
    )

    texto = "".join(
        c for c in texto
        if not unicodedata.combining(c)
    )

    texto = " ".join(texto.strip().split())

    if texto != "baja recordatorios":
        return False

    if not numero_valido(negocio):
        return False

    if not numero_valido(cliente):
        return False

    cur.execute("""
        UPDATE public.appointments
        SET reminders_opt_in = false,
            updated_at = NOW()
        WHERE tenant_id = %s
          AND whatsapp_business_number = %s
          AND whatsapp_customer_number = %s
          AND reminders_opt_in = true
    """, (tenant_id, negocio, cliente))

    cur.execute("""
        UPDATE ycloud_test.mensajes
        SET estado = 'failed',
            fecha_actualizacion = NOW()
        WHERE tenant_id = %s
          AND de = %s
          AND para = %s
          AND estado = 'pending'
          AND purpose IN (
              'reminder_24h',
              'reminder_1h'
          )
    """, (tenant_id, negocio, cliente))

    return True



def oferta_recordatorios_disponible(tenant_id):

    if not recordatorios_activos():
        return False

    from contextlib import closing
    from .event_repository import conectar

    try:

        with closing(conectar()) as conn:
            with conn.cursor() as cur:

                cur.execute("""
                    SELECT EXISTS (
                        SELECT 1
                        FROM public.tenant_settings
                        WHERE tenant_id = %s
                          AND active = true
                          AND reminders_enabled = true
                          AND booking_enabled = true
                          AND NULLIF(
                              btrim(reminder_template_24h), ''
                          ) IS NOT NULL
                          AND NULLIF(
                              btrim(reminder_template_1h), ''
                          ) IS NOT NULL
                    )
                """, (tenant_id,))

                return bool(cur.fetchone()[0])

    except Exception:
        return False
