from datetime import datetime

from googleapiclient.errors import HttpError

from calendar_manager import (
    get_connection,
    get_calendar_service
)


def verificar_cita(
    tenant_id,
    appointment_id,
    event_id,
    start,
    end
):

    if not event_id:
        return "invalid"

    try:

        data = get_connection(tenant_id)

        if not data["active"]:
            return "unavailable"

        google = get_calendar_service(tenant_id)

        event = google.events().get(
            calendarId=data["calendar_id"],
            eventId=event_id
        ).execute(num_retries=0)

        if event.get("status") == "cancelled":
            return "cancelled"

        if event.get("id") != event_id:
            return "invalid"

        if event.get("status") != "confirmed":
            return "unavailable"

        private = event.get(
            "extendedProperties", {}
        ).get("private", {})

        if private.get(
            "contesta_appointment_id"
        ) != str(appointment_id):
            return "invalid"

        actual_start = datetime.fromisoformat(
            event["start"]["dateTime"].replace(
                "Z", "+00:00"
            )
        )

        actual_end = datetime.fromisoformat(
            event["end"]["dateTime"].replace(
                "Z", "+00:00"
            )
        )

        if (
            actual_start.tzinfo is None
            or actual_end.tzinfo is None
        ):
            return "invalid"

        if actual_start != start or actual_end != end:
            return "rescheduled"

        return "confirmed"

    except HttpError as exc:

        if exc.resp.status in (404, 410):
            return "not_found"

        return "unavailable"

    except Exception:
        return "unavailable"
