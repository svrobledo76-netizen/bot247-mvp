
import os
from datetime import datetime
from dotenv import load_dotenv
from cryptography.fernet import Fernet
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from google_auth_httplib2 import AuthorizedHttp
import httplib2
from db import get_conn

load_dotenv()

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events.freebusy",
    "https://www.googleapis.com/auth/calendar.events.owned",
]

TOKEN_URI = "https://oauth2.googleapis.com/token"


def config():
    return {
        "web": {
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": TOKEN_URI,
            "redirect_uris": [
                os.environ["GOOGLE_REDIRECT_URI"]
            ],
        }
    }


def cipher():
    return Fernet(
        os.environ["CALENDAR_TOKEN_KEY"].encode()
    )


def encrypt_token(token):
    return cipher().encrypt(token.encode()).decode()


def decrypt_token(token):
    return cipher().decrypt(token.encode()).decode()


def get_connection(tenant_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                '''
                SELECT calendar_id,
                       refresh_token_encrypted,
                       timezone,
                       active
                FROM calendar_connections
                WHERE tenant_id = %s
                ''',
                (tenant_id,)
            )

            row = cur.fetchone()

            if not row:
                raise ValueError("Calendario no configurado")

            return {
                "calendar_id": row[0],
                "refresh_token_encrypted": row[1],
                "timezone": row[2],
                "active": row[3],
            }

    finally:
        conn.close()


def make_flow(state=None, code_verifier=None):
    return Flow.from_client_config(
        config(),
        scopes=SCOPES,
        state=state,
        redirect_uri=os.environ["GOOGLE_REDIRECT_URI"],
        code_verifier=code_verifier,
        autogenerate_code_verifier=code_verifier is None,
    )


def get_auth_url(tenant_id):
    get_connection(tenant_id)

    flow = make_flow()

    url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
    )

    return url, state, flow.code_verifier


def get_credentials(tenant_id):
    data = get_connection(tenant_id)

    if not data["active"]:
        raise ValueError("Calendario pendiente de autorizacion")

    if not data["refresh_token_encrypted"]:
        raise ValueError("Token no disponible")

    credentials = Credentials(
        token=None,
        refresh_token=decrypt_token(
            data["refresh_token_encrypted"]
        ),
        token_uri=TOKEN_URI,
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        scopes=SCOPES,
    )

    solicitud = Request()

    def solicitud_limitada(*args, **kwargs):
        kwargs["timeout"] = 20
        return solicitud(*args, **kwargs)

    credentials.refresh(solicitud_limitada)

    return credentials


def get_calendar_service(tenant_id):
    return build(
        "calendar",
        "v3",
        http=AuthorizedHttp(
            get_credentials(tenant_id),
            http=httplib2.Http(timeout=20)
        ),
        cache_discovery=False,
    )



from datetime import date, time, timedelta
from zoneinfo import ZoneInfo


def get_availability(tenant_id, date_str):

    data = get_connection(tenant_id)

    if not data["active"]:
        raise ValueError("Calendario no autorizado")

    tz = ZoneInfo(data["timezone"])

    day = date.fromisoformat(date_str)
    now = datetime.now(tz)

    if day < now.date() or day.weekday() >= 5:
        return []

    start = datetime.combine(day, time(9, 0), tzinfo=tz)
    end = datetime.combine(day, time(18, 0), tzinfo=tz)

    service = get_calendar_service(tenant_id)

    response = service.freebusy().query(
        body={
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "timeZone": data["timezone"],
            "items": [{"id": data["calendar_id"]}]
        }
    ).execute(num_retries=0)

    calendar = response["calendars"][data["calendar_id"]]

    if calendar.get("errors") or "busy" not in calendar:
        raise RuntimeError("Disponibilidad no verificable")

    busy = []

    for period in calendar["busy"]:
        busy.append((
            datetime.fromisoformat(
                period["start"].replace("Z", "+00:00")
            ),
            datetime.fromisoformat(
                period["end"].replace("Z", "+00:00")
            )
        ))

    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT lower(slot), upper(slot)
                FROM appointments a
                CROSS JOIN LATERAL unnest(a.occupied_slots) AS slot
                WHERE tenant_id = %s
                  AND status IN (
                      'pending', 'confirmed', 'uncertain'
                  )
                  AND slot && tstzrange(%s, %s, '[)')
                """,
                (tenant_id, start, end)
            )

            busy.extend(cur.fetchall())

    finally:
        conn.close()

    slots = []
    current = start
    duration = timedelta(minutes=30)

    while current + duration <= end:

        finish = current + duration

        overlap = any(
            current < busy_end and finish > busy_start
            for busy_start, busy_end in busy
        )

        if current > now and not overlap:
            slots.append({
                "start": current.isoformat(),
                "end": finish.isoformat()
            })

        current += duration

    return slots



import uuid
from psycopg2.errors import ExclusionViolation, UniqueViolation


def update_appointment(
    appointment_id,
    status,
    google_event_id=None
):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE appointments
                SET status = %s,
                    google_event_id = %s,
                    updated_at = NOW()
                WHERE id = %s
                  AND status = 'pending'
                """,
                (status, google_event_id, appointment_id)
            )

            if cur.rowcount != 1:
                raise RuntimeError("Estado de cita inesperado")

        conn.commit()

    finally:
        conn.close()


def book_appointment(
    tenant_id,
    start_time,
    end_time,
    customer_name,
    service_name,
    source_message_id=None,
    proposal_sid=None,
    proposal_created_at=None,
):

    if source_message_id is not None:
        source_message_id = str(uuid.UUID(str(source_message_id)))

        existing = find_appointment_by_message(
            tenant_id, source_message_id
        )

        if existing:
            return existing

        if not proposal_sid:
            raise ValueError("Propuesta requerida")

    data = get_connection(tenant_id)

    if not data["active"]:
        raise ValueError("Calendario no autorizado")

    tz = ZoneInfo(data["timezone"])

    start = datetime.fromisoformat(start_time)
    end = datetime.fromisoformat(end_time)

    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Zona horaria requerida")

    start = start.astimezone(tz)
    end = end.astimezone(tz)

    if end - start != timedelta(minutes=30):
        raise ValueError("Duracion invalida")

    if not customer_name.strip() or not service_name.strip():
        raise ValueError("Datos incompletos")

    slots = get_availability(
        tenant_id, start.date().isoformat()
    )

    available = any(
        datetime.fromisoformat(slot["start"]) == start
        and datetime.fromisoformat(slot["end"]) == end
        for slot in slots
    )

    if not available:
        return {"status": "unavailable"}

    appointment_id = str(uuid.uuid4())
    event_id = uuid.UUID(appointment_id).hex

    conn = get_conn()

    try:
        with conn.cursor() as cur:

            if proposal_sid is not None:
                from booking_store import session_digest

                cur.execute("""
                    DELETE FROM pending_proposals p
                    USING demo_sessions s
                    WHERE p.session_hash = %s
                      AND p.tenant_id = %s
                      AND p.start_time = %s
                      AND p.end_time = %s
                      AND p.service = %s
                      AND p.customer_name = %s
                      AND p.created_at = %s
                      AND p.expires_at > NOW()
                      AND s.session_hash = p.session_hash
                      AND s.tenant_id = p.tenant_id
                      AND s.expires_at > NOW()
                    RETURNING p.session_hash
                """, (
                    session_digest(proposal_sid),
                    tenant_id,
                    start,
                    end,
                    service_name,
                    customer_name,
                    proposal_created_at
                ))

                if cur.fetchone() is None:
                    conn.rollback()

                    existing = find_appointment_by_message(
                        tenant_id, source_message_id
                    )

                    return existing or {
                        "status": "unavailable"
                    }

            cur.execute(
                """
                INSERT INTO appointments (
                    id,
                    tenant_id,
                    customer_name,
                    service,
                    start_time,
                    end_time,
                    status,
                    google_event_id,
                    source_message_id
                )
                VALUES (
                    %s, %s, %s, %s,
                    %s, %s, 'pending', %s, %s
                )
                """,
                (
                    appointment_id,
                    tenant_id,
                    customer_name,
                    service_name,
                    start,
                    end,
                    event_id,
                    source_message_id
                )
            )

            if source_message_id is not None:

                # Store appointment ownership independently
                # of reminder consent.

                cur.execute("""
                    UPDATE public.appointments a
                    SET whatsapp_customer_number = m.de,
                        whatsapp_business_number = m.para
                    FROM ycloud_test.mensajes m
                    WHERE a.id = %s
                      AND a.tenant_id = %s
                      AND m.id = %s
                      AND m.tenant_id = a.tenant_id
                      AND m.direccion = 'inbound'
                      AND m.estado = 'received'
                      AND m.de IS NOT NULL
                      AND m.para IS NOT NULL
                      AND m.de <> m.para
                    RETURNING a.id
                """, (
                    appointment_id,
                    tenant_id,
                    source_message_id
                ))

                if cur.fetchone() is None:
                    raise ValueError(
                        "Propietario de cita no verificable"
                    )

                from ycloud.reminder_consent import (
                    registrar_consentimiento
                )

                registrar_consentimiento(
                    cur,
                    tenant_id,
                    appointment_id,
                    source_message_id
                )

        conn.commit()

    except (ExclusionViolation, UniqueViolation):
        conn.rollback()

        existing = find_appointment_by_message(
            tenant_id, source_message_id
        )

        if existing:
            return existing

        return {"status": "unavailable"}

    finally:
        conn.close()

    try:
        google = get_calendar_service(tenant_id)

        response = google.freebusy().query(
            body={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "items": [
                    {"id": data["calendar_id"]}
                ]
            }
        ).execute(num_retries=0)

        calendar = response["calendars"][
            data["calendar_id"]
        ]

        if calendar.get("errors") or "busy" not in calendar:
            raise RuntimeError(
                "Disponibilidad no verificable"
            )

    except Exception:
        update_appointment(
            appointment_id, "failed", event_id
        )

        return {
            "status": "failed",
            "appointment_id": appointment_id
        }

    if calendar["busy"]:
        update_appointment(
            appointment_id, "failed", event_id
        )

        return {"status": "unavailable"}

    # Final Human Takeover check before external booking.

    if source_message_id is not None:

        from ycloud.human_takeover import (
            takeover_activo,
            mensaje_intervenido
        )

        if takeover_activo():

            try:
                conn = get_conn()

                try:
                    with conn.cursor() as cur:

                        cur.execute("""
                            SELECT de, para
                            FROM ycloud_test.mensajes
                            WHERE id = %s
                              AND tenant_id = %s
                              AND direccion = 'inbound'
                        """, (
                            source_message_id,
                            tenant_id
                        ))

                        origen = cur.fetchone()

                        bloqueado = (
                            origen is None
                            or mensaje_intervenido(
                                cur,
                                tenant_id,
                                origen[1],
                                origen[0],
                                source_message_id
                            )
                        )

                finally:
                    conn.close()

            except Exception:
                bloqueado = True

            if bloqueado:

                update_appointment(
                    appointment_id,
                    "failed",
                    event_id
                )

                return {
                    "status": "unavailable"
                }

    try:
        event = google.events().insert(
            calendarId=data["calendar_id"],
            body={
                "id": event_id,
                "summary": "Contesta - " + service_name,
                "description": "Paciente: " + customer_name,
                "start": {
                    "dateTime": start.isoformat(),
                    "timeZone": data["timezone"]
                },
                "end": {
                    "dateTime": end.isoformat(),
                    "timeZone": data["timezone"]
                },
                "transparency": "opaque",
                "extendedProperties": {
                    "private": {
                        "contesta_appointment_id":
                            appointment_id
                    }
                }
            },
            sendUpdates="none"
        ).execute(num_retries=0)

        if (
            event.get("id") != event_id
            or event.get("status") != "confirmed"
        ):
            raise RuntimeError(
                "Evento no confirmado"
            )

        update_appointment(
            appointment_id,
            "confirmed",
            event_id
        )

    except Exception:

        try:
            update_appointment(
                appointment_id,
                "uncertain",
                event_id
            )
        except Exception:
            pass

        return {
            "status": "uncertain",
            "appointment_id": appointment_id
        }

    return {
        "status": "confirmed",
        "appointment_id": appointment_id,
        "google_event_id": event_id,
        "start": start.isoformat(),
        "end": end.isoformat()
    }



from googleapiclient.errors import HttpError


def reconcile_appointment(tenant_id, appointment_id):

    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT status, google_event_id,
                       start_time, end_time
                FROM appointments
                WHERE id = %s AND tenant_id = %s
                """,
                (appointment_id, tenant_id)
            )

            row = cur.fetchone()

    finally:
        conn.close()

    if not row:
        return {"status": "not_found"}

    status, event_id, start, end = row

    if status not in {"pending", "uncertain"}:
        return {"status": status}

    if not event_id:
        return {"status": "uncertain"}

    data = get_connection(tenant_id)

    try:
        google = get_calendar_service(tenant_id)

        event = google.events().get(
            calendarId=data["calendar_id"],
            eventId=event_id
        ).execute(num_retries=0)

        valid = (
            event.get("id") == event_id
            and event.get("status") == "confirmed"
            and event.get("extendedProperties", {})
                .get("private", {})
                .get("contesta_appointment_id")
                == str(appointment_id)
            and datetime.fromisoformat(
                event["start"]["dateTime"]
            ) == start
            and datetime.fromisoformat(
                event["end"]["dateTime"]
            ) == end
        )

    except HttpError:
        return {"status": "uncertain"}

    except Exception:
        return {"status": "uncertain"}

    if not valid:
        return {"status": "uncertain"}

    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE appointments
                SET status = 'confirmed',
                    updated_at = NOW()
                WHERE id = %s
                  AND tenant_id = %s
                  AND status IN ('pending', 'uncertain')
                  AND google_event_id = %s
                  AND start_time = %s
                  AND end_time = %s
                """,
                (
                    appointment_id,
                    tenant_id,
                    event_id,
                    start,
                    end
                )
            )

            updated = cur.rowcount

        conn.commit()

    finally:
        conn.close()

    if updated != 1:
        return {"status": "review_required"}

    return {
        "status": "confirmed",
        "appointment_id": str(appointment_id),
        "google_event_id": event_id
    }


def find_appointment_by_message(tenant_id, source_message_id):

    if source_message_id is None:
        return None

    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id,
                       status,
                       google_event_id,
                       start_time,
                       end_time,
                       service
                FROM public.appointments
                WHERE tenant_id = %s
                  AND source_message_id = %s
            """, (
                tenant_id,
                source_message_id
            ))

            row = cur.fetchone()

            if row is None:
                return None

            return {
                "appointment_id": str(row[0]),
                "status": row[1],
                "google_event_id": row[2],
                "start": row[3].isoformat(),
                "end": row[4].isoformat(),
                "service": row[5]
            }

    finally:
        conn.close()
