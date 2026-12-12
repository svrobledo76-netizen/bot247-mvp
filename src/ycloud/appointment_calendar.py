from datetime import datetime
from googleapiclient.errors import HttpError

from calendar_manager import (
    get_connection,
    get_calendar_service
)


def verificar_evento(
    evento, appointment_id, event_id, inicio, fin
):

    try:

        return (
            evento.get("id") == event_id
            and evento.get("status") == "confirmed"
            and evento.get("extendedProperties", {})
                .get("private", {})
                .get("contesta_appointment_id")
                == str(appointment_id)
            and datetime.fromisoformat(
                evento["start"]["dateTime"]
            ) == inicio
            and datetime.fromisoformat(
                evento["end"]["dateTime"]
            ) == fin
        )

    except (KeyError, ValueError, TypeError):
        return False


def cancelar_evento(
    tenant_id, appointment_id,
    event_id, inicio, fin,
    autorizado
):

    try:
        conexion = get_connection(tenant_id)

        if not conexion["active"]:
            return "unavailable"

        google = get_calendar_service(tenant_id)
        calendar_id = conexion["calendar_id"]

        evento = google.events().get(
            calendarId=calendar_id,
            eventId=event_id
        ).execute(num_retries=0)

    except Exception:
        return "unavailable"

    if not verificar_evento(
        evento, appointment_id,
        event_id, inicio, fin
    ):
        return "review_required"

    etag = evento.get("etag")

    if not isinstance(etag, str) or not etag:
        return "review_required"

    try:
        if not autorizado():
            return "blocked"

    except Exception:
        return "blocked"

    try:
        solicitud = google.events().delete(
            calendarId=calendar_id,
            eventId=event_id,
            sendUpdates="none"
        )

        solicitud.headers["If-Match"] = etag

        solicitud.execute(num_retries=0)

    except HttpError as exc:

        if exc.resp.status == 412:
            return "review_required"

        return "uncertain"

    except Exception:
        return "uncertain"

    try:

        resultado = google.events().get(
            calendarId=calendar_id,
            eventId=event_id
        ).execute(num_retries=0)

        if resultado.get("status") == "cancelled":
            return "cancelled"

        return "uncertain"

    except HttpError as exc:

        if exc.resp.status in (404, 410):
            return "uncertain"

        return "uncertain"

    except Exception:
        return "uncertain"


def comprobar_cancelacion(
    tenant_id, appointment_id,
    event_id, inicio, fin
):

    try:

        conexion = get_connection(tenant_id)

        if not conexion["active"]:
            return "unavailable"

        google = get_calendar_service(tenant_id)

        evento = google.events().get(
            calendarId=conexion["calendar_id"],
            eventId=event_id
        ).execute(num_retries=0)

        if evento.get("id") != event_id:
            return "review_required"

        if evento.get("status") == "cancelled":
            return "cancelled"

        if verificar_evento(
            evento, appointment_id,
            event_id, inicio, fin
        ):
            return "still_confirmed"

        return "review_required"

    except HttpError as exc:

        if exc.resp.status in (404, 410):
            return "not_found"

        return "unavailable"

    except Exception:
        return "unavailable"
