from contextlib import closing
from datetime import datetime

from .event_repository import conectar
from .reminder_consent import recordatorios_activos

from calendar_manager import (
    get_connection,
    get_calendar_service
)

from googleapiclient.errors import HttpError


def consultar_evento(
    tenant_id, appointment_id, event_id
):

    try:

        data = get_connection(tenant_id)

        if not data["active"]:
            return {"status": "unavailable"}

        google = get_calendar_service(tenant_id)

        event = google.events().get(
            calendarId=data["calendar_id"],
            eventId=event_id
        ).execute(num_retries=0)

        if event.get("id") != event_id:
            return {"status": "invalid"}

        if event.get("status") == "cancelled":
            return {"status": "cancelled"}

        private = event.get(
            "extendedProperties", {}
        ).get("private", {})

        if private.get(
            "contesta_appointment_id"
        ) != str(appointment_id):
            return {"status": "invalid"}

        if event.get("status") != "confirmed":
            return {"status": "unavailable"}

        start = datetime.fromisoformat(
            event["start"]["dateTime"].replace(
                "Z", "+00:00"
            )
        )

        end = datetime.fromisoformat(
            event["end"]["dateTime"].replace(
                "Z", "+00:00"
            )
        )

        if (
            start.tzinfo is None
            or end.tzinfo is None
            or end <= start
        ):
            return {"status": "invalid"}

        return {
            "status": "confirmed",
            "start": start,
            "end": end
        }

    except HttpError as exc:

        if exc.resp.status in (404, 410):
            return {"status": "not_found"}

        return {"status": "unavailable"}

    except Exception:
        return {"status": "unavailable"}


def aplicar_cambio(
    cur, tenant_id, appointment_id,
    event_id, old_start, old_end,
    resultado
):

    status = resultado.get("status")

    if status not in (
        "confirmed", "cancelled"
    ):
        return "unchanged"

    if status == "confirmed":

        start = resultado["start"]
        end = resultado["end"]

        if start == old_start and end == old_end:
            return "unchanged"

        cur.execute("""
            UPDATE public.appointments
            SET start_time = %s,
                end_time = %s,
                updated_at = NOW()
            WHERE id = %s
              AND tenant_id = %s
              AND google_event_id = %s
              AND status = 'confirmed'
              AND start_time = %s
              AND end_time = %s
              AND NOT EXISTS (
                  SELECT 1 FROM public.appointment_operations o
                  WHERE o.tenant_id = appointments.tenant_id AND o.appointment_id = appointments.id
                    AND o.status IN ('processing', 'uncertain')
              )
        """, (
            start, end,
            appointment_id, tenant_id,
            event_id, old_start, old_end
        ))

    else:

        cur.execute("""
            UPDATE public.appointments
            SET status = 'cancelled',
                reminders_opt_in = false,
                updated_at = NOW()
            WHERE id = %s
              AND tenant_id = %s
              AND google_event_id = %s
              AND status = 'confirmed'
              AND start_time = %s
              AND end_time = %s
              AND NOT EXISTS (
                  SELECT 1 FROM public.appointment_operations o
                  WHERE o.tenant_id = appointments.tenant_id AND o.appointment_id = appointments.id
                    AND o.status IN ('processing', 'uncertain')
              )
        """, (
            appointment_id, tenant_id,
            event_id, old_start, old_end
        ))

    if cur.rowcount != 1:
        return "unchanged"

    cur.execute("""
        UPDATE ycloud_test.mensajes
        SET estado = 'failed',
            contenido = contenido ||
                '{"invalidated_before_send": true}'::jsonb,
            fecha_actualizacion = NOW()
        WHERE tenant_id = %s
          AND appointment_id = %s
          AND appointment_start = %s
          AND estado = 'pending'
          AND purpose IN (
              'reminder_24h',
              'reminder_1h'
          )
    """, (
        tenant_id,
        appointment_id,
        old_start
    ))

    if status == "cancelled":
        return "cancelled"

    return "rescheduled"


def sincronizar_cita(
    tenant_id, appointment_id,
    event_id, old_start, old_end
):

    if not recordatorios_activos():
        return "disabled"

    resultado = consultar_evento(
        tenant_id,
        appointment_id,
        event_id
    )

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            return aplicar_cambio(
                cur,
                tenant_id,
                appointment_id,
                event_id,
                old_start,
                old_end,
                resultado
            )



SYNC_INTERVAL = 300
SYNC_LIMIT = 5

_ultimo_revisado = None


def buscar_citas_para_sincronizar():

    global _ultimo_revisado

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    a.id,
                    a.tenant_id,
                    a.google_event_id,
                    a.start_time,
                    a.end_time
                FROM public.appointments a
                JOIN public.tenant_settings s
                  ON s.tenant_id = a.tenant_id
                WHERE a.status = 'confirmed'
                  AND NOT EXISTS (
                      SELECT 1 FROM public.appointment_operations o
                      WHERE o.tenant_id = a.tenant_id AND o.appointment_id = a.id
                        AND o.status IN ('processing', 'uncertain')
                  )
                  AND a.google_event_id IS NOT NULL
                  AND a.start_time > NOW()
                  AND a.start_time <=
                      NOW() + INTERVAL '30 days'
                  AND s.active = true
                  AND s.reminders_enabled = true
                ORDER BY
                    CASE
                        WHEN a.id > %s::uuid
                        THEN 0 ELSE 1
                    END,
                    a.id
                LIMIT %s
            """, (
                _ultimo_revisado or
                "00000000-0000-0000-0000-000000000000",
                SYNC_LIMIT
            ))

            filas = cur.fetchall()

            if filas:
                _ultimo_revisado = str(filas[-1][0])

            return filas


def sincronizar_citas_pendientes():

    resumen = {
        "revisadas": 0,
        "reprogramadas": 0,
        "canceladas": 0,
        "errores": 0
    }

    if not recordatorios_activos():
        return resumen

    for fila in buscar_citas_para_sincronizar():

        appointment_id, tenant_id, event_id, start, end = fila

        resumen["revisadas"] += 1

        try:

            resultado = sincronizar_cita(
                str(tenant_id),
                str(appointment_id),
                event_id,
                start,
                end
            )

            if resultado == "rescheduled":
                resumen["reprogramadas"] += 1

            elif resultado == "cancelled":
                resumen["canceladas"] += 1

        except Exception:
            resumen["errores"] += 1

    return resumen
