import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from googleapiclient.errors import HttpError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ycloud import appointment_management as management
from ycloud import appointment_rescheduling as operations
from ycloud import rescheduling_calendar as calendar


@pytest.fixture
def operation():
    start = datetime(2030, 1, 7, 16, tzinfo=timezone.utc)
    return dict(id='11111111-1111-4111-8111-111111111111', tenant_id='tenant',
                appointment_id='appointment', original_google_event_id='event',
                original_calendar_id='calendar', original_start_time=start,
                original_end_time=start + timedelta(minutes=30),
                target_start_time=start + timedelta(days=1),
                target_end_time=start + timedelta(days=1, minutes=30))


def event_for(op, moved=False):
    return dict(id=op['original_google_event_id'], status='confirmed', etag='"version1"',
                start={'dateTime': op['target_start_time' if moved else 'original_start_time'].isoformat()},
                end={'dateTime': op['target_end_time' if moved else 'original_end_time'].isoformat()},
                extendedProperties={'private': {
                    'contesta_appointment_id': str(op['appointment_id']), 'other': 'preserved',
                    **({'contesta_reschedule_operation_id': str(op['id'])} if moved else {})}})


def http_error(code):
    response = MagicMock(status=code, reason='test')
    return HttpError(response, b'{}')


@pytest.fixture
def google(monkeypatch):
    google = MagicMock()
    monkeypatch.setattr(calendar, 'get_calendar_service', lambda tenant: google)
    monkeypatch.setattr(calendar, 'get_connection', lambda tenant: {'active': True, 'calendar_id': 'calendar'})
    google.freebusy.return_value.query.return_value.execute.return_value = {'calendars': {'calendar': {'busy': []}}}
    google.events.return_value.patch.return_value.headers = {}
    return google


@pytest.mark.parametrize('scenario,expected,writes', [
    ('success', 'rescheduled', 1), ('blocked', 'blocked', 0),
    ('authorization_error', 'uncertain', 0), ('etag_missing', 'review_required', 0),
    ('wrong_owner', 'review_required', 0), ('wrong_time', 'review_required', 0),
    ('recurring', 'review_required', 0), ('busy', 'unavailable', 0),
    ('busy_error', 'unavailable', 0), ('busy_missing', 'unavailable', 0),
    ('read_timeout', 'unavailable', 0), ('patch_timeout', 'uncertain', 1),
    ('412', 'uncertain', 1), ('500', 'uncertain', 1), ('403', 'uncertain', 1),
    ('post_timeout', 'uncertain', 1), ('post_404', 'uncertain', 1),
    ('post_old', 'uncertain', 1), ('post_no_marker', 'uncertain', 1),
    ('post_wrong_id', 'uncertain', 1), ('post_wrong_owner', 'uncertain', 1),
])
def test_conditional_patch(operation, google, scenario, expected, writes):
    before, after = event_for(operation), event_for(operation, True)
    auth = MagicMock(return_value=scenario != 'blocked')
    if scenario == 'authorization_error':
        auth.side_effect = TimeoutError()
    if scenario == 'etag_missing':
        before.pop('etag')
    if scenario == 'wrong_owner':
        before['extendedProperties']['private']['contesta_appointment_id'] = 'other'
    if scenario == 'wrong_time':
        before['start'] = after['start']
    if scenario == 'recurring':
        before['recurringEventId'] = 'series'
    if scenario == 'read_timeout':
        before = TimeoutError()
    if scenario.startswith('busy'):
        busy = {'busy': [{'start': 'occupied'}]} if scenario == 'busy' else (
            {'errors': [{}]} if scenario == 'busy_error' else {})
        google.freebusy.return_value.query.return_value.execute.return_value = {'calendars': {'calendar': busy}}
    api = google.events.return_value
    if scenario == 'patch_timeout':
        api.patch.return_value.execute.side_effect = TimeoutError()
    if scenario in ('412', '500', '403'):
        api.patch.return_value.execute.side_effect = http_error(int(scenario))
    if scenario == 'post_timeout':
        after = TimeoutError()
    if scenario == 'post_404':
        after = http_error(404)
    if scenario == 'post_old':
        after = before
    if scenario == 'post_no_marker':
        after['extendedProperties']['private'].pop('contesta_reschedule_operation_id')
    if scenario == 'post_wrong_id':
        after['id'] = 'other'
    if scenario == 'post_wrong_owner':
        after['extendedProperties']['private']['contesta_appointment_id'] = 'other'
    api.get.return_value.execute.side_effect = [before, after]
    assert calendar.reprogramar_evento(operation, auth) == expected
    assert api.patch.call_count == writes
    api.delete.assert_not_called()
    api.insert.assert_not_called()
    if writes:
        api.patch.return_value.execute.assert_called_once_with(num_retries=0)
        assert api.patch.return_value.headers == {'If-Match': '"version1"'}
        body = api.patch.call_args.kwargs['body']
        assert set(body) == {'start', 'end', 'extendedProperties'}
        assert body['extendedProperties']['private']['other'] == 'preserved'
        assert body['extendedProperties']['private']['contesta_reschedule_operation_id'] == operation['id']


@pytest.mark.parametrize('scenario', ['target', 'old', 'no_marker', 'other_operation', '404', '410', 'timeout', 'cancelled'])
def test_recovery_is_read_only(operation, google, scenario):
    event = event_for(operation, moved=scenario != 'old')
    if scenario == 'no_marker':
        event['extendedProperties']['private'].pop('contesta_reschedule_operation_id')
    if scenario == 'other_operation':
        event['extendedProperties']['private']['contesta_reschedule_operation_id'] = 'other'
    if scenario == 'cancelled':
        event['status'] = 'cancelled'
    read = google.events.return_value.get.return_value.execute
    if scenario in ('404', '410', 'timeout'):
        read.side_effect = TimeoutError() if scenario == 'timeout' else http_error(int(scenario))
    else:
        read.return_value = event
    assert calendar.comprobar_reprogramacion(operation) == ('rescheduled' if scenario == 'target' else 'uncertain')
    google.events.return_value.patch.assert_not_called()
    google.events.return_value.update.assert_not_called()
    google.events.return_value.delete.assert_not_called()
    google.events.return_value.insert.assert_not_called()
    google.freebusy.assert_not_called()


def test_calendar_replaced(operation, google, monkeypatch):
    monkeypatch.setattr(calendar, 'get_connection', lambda tenant: {'active': True, 'calendar_id': 'new'})
    assert calendar.reprogramar_evento(operation, MagicMock()) == 'unavailable'
    assert calendar.comprobar_reprogramacion(operation) == 'uncertain'
    google.events.assert_not_called()


@pytest.mark.parametrize('message', [
    'Quiero reprogramar mi cita', 'Cambiar mi cita', 'REPROGRAMAR CITA aabbccddeeff',
    'HORARIOS REPROGRAMACION aabbccddeeff 2030-01-08',
    'ELEGIR HORARIO aabbccddeeff 2030-01-08 10:00',
    'CONFIRMAR REPROGRAMACIÓN aabbccddeeff'
])
def test_routing(message):
    assert management.solicita_gestion(message)
    assert management.solicita_reprogramacion(message)
    assert not management.solicita_cancelacion(message)


@pytest.mark.parametrize('message', ['Si', 'Confirmo', 'Mis citas', 'Cancelar cita', 'Quiero agendar una cita'])
def test_no_generic_confirmation(message):
    assert not management.solicita_reprogramacion(message)


def test_disabled(monkeypatch):
    monkeypatch.setenv('YCLOUD_APPOINTMENT_OPERATIONS_ENABLED', 'true')
    monkeypatch.setenv('YCLOUD_APPOINTMENT_RESCHEDULING_ENABLED', 'false')
    request = MagicMock()
    monkeypatch.setattr(operations, 'solicitar_reprogramacion', request)
    assert 'recepcion' in management.responder_reprogramacion('t', 'n', 'c', 'm', 'reprogramar cita')
    request.assert_not_called()


@pytest.mark.parametrize('state', ['processing', 'uncertain', 'completed', 'expired', 'blocked'])
def test_duplicate_delivery_never_writes(monkeypatch, state):
    monkeypatch.setattr(operations, 'confirmar_reprogramacion', lambda *a: {'status': state, 'duplicate': True})
    patch = MagicMock()
    monkeypatch.setattr(calendar, 'reprogramar_evento', patch)
    assert operations.ejecutar_reprogramacion('t', 'n', 'c', 'm')['status'] == state
    patch.assert_not_called()


def test_failure_after_external_write_leaves_durable_recovery(monkeypatch, operation):
    monkeypatch.setattr(operations, 'confirmar_reprogramacion', lambda *a: {
        'status': 'processing', 'operation': operation, 'duplicate': False})
    patch = MagicMock(return_value='rescheduled')
    monkeypatch.setattr(calendar, 'reprogramar_evento', patch)
    finalize = MagicMock(side_effect=TimeoutError())
    monkeypatch.setattr(operations, 'finalizar_reprogramacion', finalize)
    with pytest.raises(TimeoutError):
        operations.ejecutar_reprogramacion('t', 'n', 'c', 'm')
    patch.assert_called_once()
    finalize.assert_called_once_with('t', operation['id'], 'rescheduled')


def test_whatsapp_dialog(monkeypatch, operation):
    monkeypatch.setenv('YCLOUD_APPOINTMENT_RESCHEDULING_ENABLED', 'true')
    appointment = '22222222-2222-4222-8222-222222222222'
    cita = (appointment, 'Consulta', operation['original_start_time'], operation['original_end_time'], 'UTC')
    monkeypatch.setattr(management, 'consultar_citas', lambda *a: [cita])
    monkeypatch.setattr(operations, 'solicitar_reprogramacion', lambda *a: {'status': 'pending', 'operation_id': operation['id']})
    monkeypatch.setattr(operations, 'consultar_operacion', lambda *a: dict(operation, timezone='UTC'))
    monkeypatch.setattr(operations, 'horarios_reprogramacion', lambda *a: [{
        'start': operation['target_start_time'].isoformat(), 'end': operation['target_end_time'].isoformat()}])
    monkeypatch.setattr(operations, 'seleccionar_horario', lambda *a: {'status': 'pending', 'operation_id': operation['id']})
    monkeypatch.setattr(operations, 'ejecutar_reprogramacion', lambda *a: {'status': 'completed'})
    def respond(text):
        return management.responder_reprogramacion('t', 'n', 'c', 'm', text)
    assert 'REPROGRAMAR CITA 222222222222' in respond('Reprogramar cita')
    assert 'HORARIOS REPROGRAMACION 111111111111' in respond('REPROGRAMAR CITA 222222222222')
    assert 'ELEGIR HORARIO 111111111111 2030-01-08 16:00' in respond('HORARIOS REPROGRAMACION 111111111111 2030-01-08')
    assert 'cinco minutos' in respond('ELEGIR HORARIO 111111111111 2030-01-08 16:00')
    assert 'correctamente' in respond('CONFIRMAR REPROGRAMACION 111111111111')


def test_availability_includes_both_slots(monkeypatch):
    import calendar_manager as cm
    start = datetime(2030, 1, 8, 9, tzinfo=timezone.utc)
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = [(start, start + timedelta(minutes=30)),
                                (start + timedelta(hours=1), start + timedelta(hours=1, minutes=30))]
    monkeypatch.setattr(cm, 'get_conn', lambda: conn)
    monkeypatch.setattr(cm, 'get_connection', lambda *a: {'active': True, 'timezone': 'UTC', 'calendar_id': 'c'})
    google = MagicMock()
    google.freebusy.return_value.query.return_value.execute.return_value = {'calendars': {'c': {'busy': []}}}
    monkeypatch.setattr(cm, 'get_calendar_service', lambda *a: google)
    slots = cm.get_availability('tenant', '2030-01-08')
    assert not any(s['start'] in (start.isoformat(), (start + timedelta(hours=1)).isoformat()) for s in slots)
    assert any(s['start'] == (start + timedelta(minutes=30)).isoformat() for s in slots)


@pytest.mark.parametrize('failed', [0, 1])
def test_operation_recovery_workers_fail_independently(monkeypatch, failed):
    import asyncio
    from unittest.mock import AsyncMock
    from ycloud import worker

    monkeypatch.setenv('YCLOUD_APPOINTMENT_OPERATIONS_ENABLED', 'true')
    monkeypatch.setattr(worker, 'recuperacion_activa', lambda: False)
    outcomes = [0, 0]
    outcomes[failed] = RuntimeError('one recovery path failed')
    run = AsyncMock(side_effect=outcomes)
    monkeypatch.setattr(worker, 'run_in_threadpool', run)
    monkeypatch.setattr(worker.asyncio, 'sleep', AsyncMock(side_effect=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker.trabajador_recuperacion_citas())
    assert [call.args[0] for call in run.await_args_list] == [
        worker.recuperar_cancelaciones, worker.recuperar_reprogramaciones]


@pytest.mark.parametrize("offset", [-1, 31, 365])
def test_rescheduling_rejects_dates_outside_horizon(
    monkeypatch, offset
):
    now = datetime.now(timezone.utc)
    op = {
        "timezone": "UTC",
        "tenant_id": "tenant",
        "original_start_time": now,
        "original_end_time": now + timedelta(minutes=30)
    }
    provider = MagicMock()
    monkeypatch.setattr(
        operations, "get_availability", provider
    )
    day = (now.date() + timedelta(days=offset)).isoformat()
    assert operations.horarios_reprogramacion(op, day) == []
    provider.assert_not_called()
