"""Conditional PATCH of the existing event and read-only reconciliation."""

from calendar_manager import get_connection, get_calendar_service
from .appointment_calendar import verificar_evento


def _verified(event, op):
    return (verificar_evento(event, op['appointment_id'], op['original_google_event_id'],
                            op['target_start_time'], op['target_end_time'])
            and event.get('extendedProperties', {}).get('private', {}).get(
                'contesta_reschedule_operation_id') == str(op['id']))


def _get(api, op):
    return api.get(calendarId=op['original_calendar_id'],
                   eventId=op['original_google_event_id']).execute(num_retries=0)


def reprogramar_evento(op, autorizado):
    try:
        connection = get_connection(str(op['tenant_id']))
        if not connection['active'] or connection['calendar_id'] != op['original_calendar_id']:
            return 'unavailable'
        google = get_calendar_service(str(op['tenant_id']))
        api = google.events()
        event = _get(api, op)
        if not verificar_evento(event, op['appointment_id'], op['original_google_event_id'],
                                op['original_start_time'], op['original_end_time']):
            return 'review_required'
        etag = event.get('etag')
        if not isinstance(etag, str) or not etag or event.get('recurrence') or event.get('recurringEventId'):
            return 'review_required'
        busy = google.freebusy().query(body={
            'timeMin': op['target_start_time'].isoformat(),
            'timeMax': op['target_end_time'].isoformat(),
            'items': [{'id': op['original_calendar_id']}]
        }).execute(num_retries=0)['calendars'][op['original_calendar_id']]
        if busy.get('errors') or 'busy' not in busy or busy['busy']:
            return 'unavailable'
    except Exception:
        return 'unavailable'

    # Store an immutable operation marker alongside the new times so recovery can
    # distinguish our write from a coincidentally matching external edit.
    private = dict(event.get('extendedProperties', {}).get('private', {}))
    private['contesta_reschedule_operation_id'] = str(op['id'])
    try:
        if not autorizado(etag):
            return 'blocked'
        request = api.patch(
            calendarId=op['original_calendar_id'], eventId=op['original_google_event_id'],
            body={
                'start': {'dateTime': op['target_start_time'].isoformat()},
                'end': {'dateTime': op['target_end_time'].isoformat()},
                'extendedProperties': {'private': private}
            }, sendUpdates='none')
        request.headers['If-Match'] = etag
        request.execute(num_retries=0)
        return 'rescheduled' if _verified(_get(api, op), op) else 'uncertain'
    except Exception:
        # Includes 412: an external change requires review, never an automatic retry.
        return 'uncertain'


def comprobar_reprogramacion(op):
    try:
        connection = get_connection(str(op['tenant_id']))
        if not connection['active'] or connection['calendar_id'] != op['original_calendar_id']:
            return 'uncertain'
        api = get_calendar_service(str(op['tenant_id'])).events()
        return 'rescheduled' if _verified(_get(api, op), op) else 'uncertain'
    except Exception:
        return 'uncertain'
