import asyncio
import os

from contextlib import closing
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

from .event_repository import conectar
from .reminder_consent import recordatorios_activos
from .reminder_calendar import verificar_cita
from .reminder_client import enviar_recordatorio
from .circuit_breaker import canal_bloqueado
from .ycloud_client import YCloudError

from .message_service import (
    finalizar_salida,
    finalizar_error_proveedor
)


def buscar_recordatorios():

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    m.id,
                    m.tenant_id,
                    m.de,
                    m.para,
                    m.appointment_id,
                    a.google_event_id,
                    a.start_time,
                    a.end_time,
                    m.contenido,
                    s.timezone
                FROM ycloud_test.mensajes m
                JOIN public.appointments a
                  ON a.id = m.appointment_id
                 AND a.tenant_id = m.tenant_id
                JOIN public.tenant_settings s
                  ON s.tenant_id = m.tenant_id
                WHERE m.estado = 'pending'
                  AND m.direccion = 'outbound'
                  AND m.tipo = 'template'
                  AND m.purpose IN (
                      'reminder_24h',
                      'reminder_1h'
                  )
                  AND m.scheduled_at <= NOW()
                  AND m.expires_at > NOW()
                  AND a.status = 'confirmed'
                  AND NOT EXISTS (
                      SELECT 1 FROM public.appointment_operations o
                      WHERE o.tenant_id = a.tenant_id AND o.appointment_id = a.id
                        AND o.status IN ('processing', 'uncertain')
                  )
                  AND a.reminders_opt_in = true
                  AND a.start_time = m.appointment_start
                  AND a.start_time > NOW()
                  AND s.active = true
                  AND s.reminders_enabled = true
                  AND NOT EXISTS (
                      SELECT 1
                      FROM ycloud_test.channel_blocks b
                      WHERE b.tenant_id = m.tenant_id
                        AND b.phone_number = m.de
                        AND b.status = 'OPEN'
                  )
                ORDER BY m.scheduled_at, m.id
                LIMIT 5
            """)

            return cur.fetchall()


def invalidar(
    mid, tenant_id, recuperable=False
):

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                UPDATE ycloud_test.mensajes
                SET estado = 'failed',
                    contenido = contenido ||
                        jsonb_build_object(
                            'invalidated_before_send',
                            %s::boolean
                        ),
                    fecha_actualizacion = NOW()
                WHERE id = %s
                  AND tenant_id = %s
                  AND estado = 'pending'
                  AND purpose IN (
                      'reminder_24h',
                      'reminder_1h'
                  )
            """, (
                recuperable, mid, tenant_id
            ))

            return cur.rowcount == 1


def reservar_envio(
    mid, tenant_id, sender,
    appointment_id, event_id, start, end
):

    if not recordatorios_activos():
        return False

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                SELECT pg_try_advisory_xact_lock(
                    hashtextextended(%s, 0)
                )
            """, (
                "ycloud:send:" +
                str(tenant_id) + ":" + sender,
            ))

            if not cur.fetchone()[0]:
                return False

            if canal_bloqueado(
                cur, tenant_id, sender
            ):
                return False

            cur.execute("""
                UPDATE ycloud_test.mensajes m
                SET estado = 'sending',
                    fecha_actualizacion = NOW()
                FROM public.appointments a,
                     public.tenant_settings s
                WHERE m.id = %s
                  AND m.tenant_id = %s
                  AND m.de = %s
                  AND m.estado = 'pending'
                  AND m.direccion = 'outbound'
                  AND m.tipo = 'template'
                  AND m.purpose IN (
                      'reminder_24h',
                      'reminder_1h'
                  )
                  AND m.appointment_id = %s
                  AND m.scheduled_at <= NOW()
                  AND m.expires_at > NOW()
                  AND a.id = m.appointment_id
                  AND a.tenant_id = m.tenant_id
                  AND a.status = 'confirmed'
                  AND NOT EXISTS (
                      SELECT 1 FROM public.appointment_operations o
                      WHERE o.tenant_id = a.tenant_id AND o.appointment_id = a.id
                        AND o.status IN ('processing', 'uncertain')
                  )
                  AND a.reminders_opt_in = true
                  AND a.reminders_consent_at IS NOT NULL
                  AND a.google_event_id = %s
                  AND a.start_time = %s
                  AND a.end_time = %s
                  AND a.start_time = m.appointment_start
                  AND a.start_time > NOW()
                  AND a.whatsapp_customer_number = m.para
                  AND a.whatsapp_business_number = m.de
                  AND s.tenant_id = m.tenant_id
                  AND s.active = true
                  AND s.reminders_enabled = true
                  AND NOT EXISTS (
                      SELECT 1
                      FROM ycloud_test.mensajes x
                      WHERE x.tenant_id = m.tenant_id
                        AND x.de = m.de
                        AND x.direccion = 'outbound'
                        AND x.estado = 'sending'
                  )
                RETURNING m.id
            """, (
                mid, tenant_id, sender,
                appointment_id, event_id, start, end
            ))

            return cur.fetchone() is not None


async def despachar_recordatorio():

    if not recordatorios_activos():
        return None

    if os.getenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "false"
    ).lower() != "true":
        return None

    filas = await run_in_threadpool(
        buscar_recordatorios
    )

    for fila in filas:

        (
            mid, tenant, sender, cliente,
            appointment_id, event_id,
            start, end, contenido, timezone
        ) = fila

        mid = str(mid)
        tenant = str(tenant)
        appointment_id = str(appointment_id)

        estado_cita = await run_in_threadpool(
            verificar_cita,
            tenant, appointment_id,
            event_id, start, end
        )

        if estado_cita == "unavailable":
            continue

        if estado_cita != "confirmed":

            await run_in_threadpool(
                invalidar, mid, tenant,
                estado_cita == "rescheduled"
            )

            continue

        local = start.astimezone(
            ZoneInfo(timezone)
        )

        reservado = await run_in_threadpool(
            reservar_envio,
            mid, tenant, sender,
            appointment_id, event_id, start, end
        )

        if not reservado:
            continue

        opciones = {
            "tenant_id": tenant,
            "sender": sender
        }

        try:

            result = await asyncio.wait_for(
                enviar_recordatorio(
                    mid,
                    tenant,
                    sender,
                    cliente,
                    contenido["template_name"],
                    contenido["language"],
                    local.strftime("%d/%m/%Y"),
                    local.strftime("%H:%M")
                ),
                timeout=60
            )

        except YCloudError as exc:

            estado = await run_in_threadpool(
                finalizar_error_proveedor,
                mid, exc, **opciones
            )

            return {"id": mid, "estado": estado}

        except ValueError:

            await run_in_threadpool(
                finalizar_salida,
                mid, "failed", **opciones
            )

            return {"id": mid, "estado": "failed"}

        except Exception:

            await run_in_threadpool(
                finalizar_salida,
                mid, "uncertain", **opciones
            )

            return {"id": mid, "estado": "uncertain"}

        estado = result.get("status")
        provider_id = result.get("id")
        wamid = result.get("wamid")

        if estado not in (
            "accepted", "sent", "delivered",
            "read", "failed"
        ):
            estado = "uncertain"

        if not isinstance(provider_id, str) or not provider_id:
            provider_id = None
            estado = "uncertain"

        if wamid is not None and (
            not isinstance(wamid, str) or not wamid
        ):
            wamid = None
            estado = "uncertain"

        await run_in_threadpool(
            finalizar_salida,
            mid,
            estado,
            provider_id,
            wamid,
            **opciones
        )

        return {
            "id": mid,
            "estado": estado,
            "simulated": result.get(
                "simulated", False
            )
        }

    return None
