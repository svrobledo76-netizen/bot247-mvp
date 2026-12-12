"""Real SQL/migrations, synthetic data, no Google/YCloud requests.

Opt in: pytest --postgres-rescheduling tests/test_rescheduling_postgres.py.
Every query is redirected to a uniquely named test schema, dropped on teardown.
Requires PostgreSQL 14+, btree_gist, and the anon/authenticated roles used by migrations.
"""

import os
import re
import socket
from queue import LifoQueue, Empty, Full
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from unittest.mock import MagicMock

import psycopg2
from psycopg2 import sql
from psycopg2.extras import Json, RealDictCursor
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from ycloud import appointment_rescheduling as reschedule
from ycloud import appointment_operations as cancel
from ycloud import appointment_management as management
from ycloud import reminder_sync, reminder_dispatch, reminder_scheduler, reminder_client
from ycloud import rescheduling_calendar
from postgres_isolation import scoped_sql, migration_sql, validate_schema, validate_cleanup


BASE_SCHEMA = """
CREATE TABLE calendar_connections (
    tenant_id uuid PRIMARY KEY, calendar_id text NOT NULL, active boolean DEFAULT true,
    timezone text DEFAULT 'UTC');
CREATE TABLE appointments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES calendar_connections(tenant_id),
    customer_name text DEFAULT 'Synthetic patient', service text DEFAULT 'Consulta',
    start_time timestamptz NOT NULL, end_time timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'confirmed', google_event_id text,
    whatsapp_business_number text, whatsapp_customer_number text,
    reminders_opt_in boolean DEFAULT true, reminders_consent_at timestamptz DEFAULT NOW(),
    updated_at timestamptz DEFAULT NOW(), CHECK (end_time > start_time),
    CHECK (status IN ('pending', 'confirmed', 'cancelled', 'failed', 'uncertain')),
    CHECK (status <> 'confirmed' OR google_event_id IS NOT NULL),
    UNIQUE (tenant_id, google_event_id),
    CONSTRAINT appointments_no_overlap EXCLUDE USING gist
      (tenant_id WITH =, tstzrange(start_time, end_time, '[)') WITH &&)
      WHERE (status IN ('pending', 'confirmed', 'uncertain')));
CREATE TABLE tenant_settings (
    tenant_id uuid PRIMARY KEY, active boolean DEFAULT true, booking_enabled boolean DEFAULT true,
    human_takeover_enabled boolean DEFAULT true, reminders_enabled boolean DEFAULT true,
    timezone text DEFAULT 'UTC', reminder_template_24h text DEFAULT 'reminder_day',
    reminder_template_1h text DEFAULT 'reminder_hour', reminder_template_language text DEFAULT 'es_MX');
CREATE TABLE whatsapp_channels (
    tenant_id uuid, phone_number text, active boolean DEFAULT true, provider text DEFAULT 'ycloud');
CREATE TABLE mensajes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL, de text, para text,
    direccion text DEFAULT 'inbound', estado text DEFAULT 'received', tipo text DEFAULT 'text',
    contenido jsonb DEFAULT '{}', timestamp timestamptz DEFAULT NOW(),
    fecha_actualizacion timestamptz DEFAULT NOW(), appointment_id uuid,
    appointment_start timestamptz, purpose text, scheduled_at timestamptz, expires_at timestamptz,
    ycloud_message_id text, wamid text);
CREATE UNIQUE INDEX reminder_unique ON mensajes (tenant_id, appointment_id, purpose, appointment_start)
    WHERE purpose IN ('reminder_24h', 'reminder_1h');
CREATE TABLE estado_conversacional (tenant_id uuid, negocio text, cliente text, ai_paused_until timestamptz);
CREATE TABLE channel_blocks (tenant_id uuid, phone_number text, status text);
CREATE TABLE webhook_events (event_type text, estado text, payload jsonb);
"""


@pytest.fixture(scope='module', autouse=True)
def external_services_disabled():
    """libpq handles the approved DB connection; Python network transports fail closed."""
    def forbidden(*args, **kwargs):
        raise AssertionError('Real external connections are forbidden in PostgreSQL tests')

    original_connect = psycopg2.connect
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, 'connect', forbidden)
        patch.setattr(socket.socket, 'connect_ex', forbidden)
        patch.setattr(socket, 'create_connection', forbidden)
        patch.setattr(socket, 'getaddrinfo', forbidden)
        # No application code can bypass the redirected test connection.
        patch.setattr(psycopg2, 'connect', forbidden)
        yield original_connect


@pytest.fixture(scope='module')
def postgres(request, external_services_disabled):
    if not request.config.getoption('--postgres-rescheduling'):
        pytest.skip('Use --postgres-rescheduling for isolated real PostgreSQL tests')
    from dotenv import load_dotenv
    load_dotenv()
    dsn = os.environ.get('TEST_DATABASE_URL') or os.environ['DATABASE_URL']
    schema = 'contesta_test_' + uuid4().hex
    validate_schema(schema)

    class Redirect:
        def execute(self, query, vars=None):
            if isinstance(query, sql.Composable):
                query = query.as_string(self.connection)
            query = scoped_sql(query, schema)
            # Transaction poolers may discard session SET between commits.
            # Pin the schema in the very same transaction as every statement.
            prefix = (
                f'SET LOCAL search_path TO "{schema}", pg_catalog; '
                "SET LOCAL statement_timeout = 15000; "
                "SET LOCAL lock_timeout = 5000; "
            )
            return super().execute(prefix + query, vars)

    class Cursor(Redirect, psycopg2.extensions.cursor):
        pass

    class DictCursor(Redirect, RealDictCursor):
        pass

    class Connection(psycopg2.extensions.connection):
        def cursor(self, *args, **kwargs):
            kwargs['cursor_factory'] = DictCursor if kwargs.get('cursor_factory') == RealDictCursor else Cursor
            return super().cursor(*args, **kwargs)

    pool = LifoQueue(maxsize=4)

    class Borrowed:
        def __init__(self, connection):
            self.connection = connection
            self.released = False

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def __enter__(self):
            self.connection.__enter__()
            return self

        def __exit__(self, *args):
            return self.connection.__exit__(*args)

        def close(self):
            if self.released:
                return
            self.released = True
            try:
                self.connection.rollback()
                pool.put_nowait(self.connection)
            except (psycopg2.Error, Full):
                self.connection.close()

    def connect():
        try:
            return Borrowed(pool.get_nowait())
        except Empty:
            pass
        conn = external_services_disabled(dsn, connection_factory=Connection, connect_timeout=10)
        with conn.cursor() as cur:
            # Missing test objects must error, never fall through to production.
            cur.execute('SELECT 1')
        conn.rollback()
        return Borrowed(conn)

    with closing(connect()) as conn:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'btree_gist')")
            assert cur.fetchone()[0], 'Install btree_gist on the test server first'
            cur.execute('SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname IN (%s, %s)',
                        ('contesta_test', schema))
            if cur.fetchall():
                raise RuntimeError('Test schema already exists; setup refused without changing it')
            cur.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            cur.execute('SELECT oid, nspowner FROM pg_catalog.pg_namespace WHERE nspname = %s', (schema,))
            created_oid, created_owner = cur.fetchone()
            cur.execute(BASE_SCHEMA)
            for filename in ('012_appointment_operations.sql', '013_appointment_rescheduling.sql'):
                migration = (ROOT / 'db' / 'migrations' / filename).read_text(encoding='utf-8')
                cur.execute(migration_sql(migration, schema))
    try:
        yield connect
    finally:
        # The target is an exact generated schema, never public or ycloud_test.
        with closing(connect()) as conn:
            with conn, conn.cursor() as cur:
                cur.execute('SELECT oid, nspowner FROM pg_catalog.pg_namespace WHERE nspname = %s', (schema,))
                validate_cleanup(schema, created_oid, cur.fetchone(), created_owner)
                # Refuse CASCADE if another schema has acquired dependencies on
                # these test objects. Do not delete somebody else's dependents.
                cur.execute('''
                    WITH RECURSIVE dependents(classid, objid) AS (
                        SELECT 'pg_catalog.pg_namespace'::regclass::oid, %s::oid
                        UNION
                        SELECT d.classid, d.objid FROM pg_catalog.pg_depend d
                        JOIN dependents p ON d.refclassid = p.classid AND d.refobjid = p.objid
                    )
                    SELECT i.type, i.schema, i.identity
                    FROM dependents d
                    CROSS JOIN LATERAL pg_catalog.pg_identify_object(d.classid, d.objid, 0) i
                    WHERE i.schema IS NOT NULL AND i.schema <> %s
                      AND NOT (
                          i.schema = 'pg_toast'
                          AND d.classid = 'pg_catalog.pg_class'::regclass
                          AND EXISTS (
                              SELECT 1
                              FROM pg_catalog.pg_class base
                              WHERE base.relnamespace = %s
                                AND base.reltoastrelid <> 0
                                AND (
                                    base.reltoastrelid = d.objid
                                    OR EXISTS (
                                        SELECT 1
                                        FROM pg_catalog.pg_index idx
                                        WHERE idx.indrelid = base.reltoastrelid
                                          AND idx.indexrelid = d.objid
                                    )
                                )
                          )
                      )
                ''', (created_oid, schema, created_oid))
                if cur.fetchall():
                    raise RuntimeError('External dependencies detected; cleanup refused')
                cur.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
                cur.execute('SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = %s)', (schema,))
                assert not cur.fetchone()[0], 'Test schema cleanup was not completed'
        while not pool.empty():
            pool.get_nowait().close()


@pytest.fixture
def db(postgres, monkeypatch):
    monkeypatch.setenv('YCLOUD_HUMAN_TAKEOVER_ENABLED', 'true')
    monkeypatch.setenv('YCLOUD_REMINDERS_ENABLED', 'true')
    monkeypatch.setenv('YCLOUD_APPOINTMENT_OPERATIONS_ENABLED', 'true')
    for module in (reschedule, cancel, management, reminder_sync, reminder_dispatch,
                   reminder_scheduler, reminder_client):
        monkeypatch.setattr(module, 'conectar', postgres)
    tenant, appointment = str(uuid4()), str(uuid4())
    business = '+1' + str(int(uuid4().hex[:12], 16)).zfill(10)[-10:]
    customer = '+12025550102'
    start = datetime.now(timezone.utc).replace(hour=10, minute=0, second=0, microsecond=0) + timedelta(days=20)
    while start.weekday() >= 4:
        start += timedelta(days=1)
    target = start + timedelta(days=1)

    def query(statement, params=(), fetch=False):
        with closing(postgres()) as conn:
            with conn, conn.cursor() as cur:
                cur.execute(statement, params)
                return cur.fetchall() if fetch else None

    query('INSERT INTO calendar_connections (tenant_id, calendar_id) VALUES (%s, %s)', (tenant, 'calendar'))
    query('INSERT INTO tenant_settings (tenant_id) VALUES (%s)', (tenant,))
    query('INSERT INTO whatsapp_channels (tenant_id, phone_number) VALUES (%s, %s)', (tenant, business))
    query('''INSERT INTO appointments (id, tenant_id, start_time, end_time, google_event_id,
          whatsapp_business_number, whatsapp_customer_number) VALUES (%s,%s,%s,%s,%s,%s,%s)''',
          (appointment, tenant, start, start + timedelta(minutes=30), appointment.replace('-', ''), business, customer))

    def message(text, **changes):
        mid = str(uuid4())
        query('''INSERT INTO mensajes (id, tenant_id, de, para, contenido, timestamp)
                 VALUES (%s,%s,%s,%s,%s,COALESCE(%s::timestamptz, clock_timestamp()))''',
              (mid, changes.get('tenant', tenant), changes.get('customer', customer),
               changes.get('business', business), Json({'body': text}),
               changes.get('timestamp')))
        return mid

    def request_change():
        mid = message('REPROGRAMAR CITA ' + management.codigo_cita(appointment))
        result = reschedule.solicitar_reprogramacion(tenant, business, customer, appointment, mid)
        assert result['status'] == 'pending'
        return result['operation_id']

    def select(op):
        code = management.codigo_cita(op)
        text = f'ELEGIR HORARIO {code} {target:%Y-%m-%d %H:%M}'
        mid = message(text)
        return reschedule.seleccionar_horario(tenant, business, customer, mid, code,
                                              f'{target:%Y-%m-%d}', f'{target:%H:%M}')

    def prepare():
        op = request_change()
        assert select(op)['status'] == 'pending'
        return op

    def confirm(op):
        mid = message('CONFIRMAR REPROGRAMACION ' + management.codigo_cita(op))
        return reschedule.confirmar_reprogramacion(tenant, business, customer, mid)

    monkeypatch.setattr(reschedule, 'get_availability', lambda *a: [{
        'start': target.isoformat(), 'end': (target + timedelta(minutes=30)).isoformat()}])

    return dict(connect=postgres, query=query, message=message, request=request_change,
                select=select, prepare=prepare, confirm=confirm, tenant=tenant, business=business,
                customer=customer, appointment=appointment, start=start, target=target)


def insert_booking(db, start, status='pending', tenant=None):
    db['query']('''INSERT INTO appointments (tenant_id, start_time, end_time, status, google_event_id)
                  VALUES (%s,%s,%s,%s,%s)''',
                (tenant or db['tenant'], start, start + timedelta(minutes=30), status, uuid4().hex))


def times(db):
    return db['query']('SELECT start_time, end_time FROM appointments WHERE id=%s',
                       (db['appointment'],), True)[0]


def test_both_intervals_and_original_constraint(db):
    op = db['prepare']()
    result = db['confirm'](op)
    assert result['status'] == 'processing'
    assert times(db)[0] == db['start']
    for start in (db['start'], db['target']):
        with pytest.raises(psycopg2.errors.ExclusionViolation):
            insert_booking(db, start)
    insert_booking(db, db['start'] + timedelta(hours=1))
    insert_booking(db, db['target'] + timedelta(minutes=30))
    constraints = db['query']("SELECT conname FROM pg_constraint WHERE conrelid = 'appointments'::regclass AND contype='x'", fetch=True)
    assert set(c[0] for c in constraints) == {'appointments_no_overlap', 'appointments_occupied_slots_excl'}


@pytest.mark.parametrize('field', ['tenant', 'business', 'customer'])
def test_request_ownership(db, field):
    mid = db['message']('REPROGRAMAR CITA ' + management.codigo_cita(db['appointment']))
    args = {key: db[key] for key in ('tenant', 'business', 'customer')}
    args[field] = str(uuid4()) if field == 'tenant' else '+12025559999'
    assert reschedule.solicitar_reprogramacion(args['tenant'], args['business'], args['customer'],
                                               db['appointment'], mid)['status'] != 'pending'


@pytest.mark.parametrize('field', ['tenant', 'business', 'customer'])
def test_confirmation_ownership(db, field):
    op = db['prepare']()
    changes = {field: str(uuid4()) if field == 'tenant' else '+12025559999'}
    mid = db['message']('CONFIRMAR REPROGRAMACION ' + management.codigo_cita(op), **changes)
    args = {key: changes.get(key, db[key]) for key in ('tenant', 'business', 'customer')}
    assert reschedule.confirmar_reprogramacion(args['tenant'], args['business'], args['customer'], mid)['status'] != 'processing'


def test_completion_atomic_and_idempotent(db):
    op = db['prepare']()
    operation = db['confirm'](op)['operation']
    assert reschedule.autorizar_modificacion(operation, '"v1"')
    assert not reschedule.autorizar_modificacion(operation, '"v1"')
    assert times(db)[0] == db['start']
    assert reschedule.finalizar_reprogramacion(db['tenant'], op, 'rescheduled')['status'] == 'completed'
    assert times(db)[0] == db['target']
    assert db['confirm'](op)['duplicate']
    assert reschedule.finalizar_reprogramacion(db['tenant'], op, 'uncertain')['status'] == 'completed'
    insert_booking(db, db['start'])
    with pytest.raises(psycopg2.errors.ExclusionViolation):
        insert_booking(db, db['target'])


def test_competing_booking_prevents_write(db):
    op = db['prepare']()
    insert_booking(db, db['target'])
    assert db['confirm'](op)['status'] == 'unavailable'
    assert times(db)[0] == db['start']


@pytest.mark.parametrize('result', ['uncertain', 'review_required', 'blocked', 'unavailable'])
def test_attempted_writes_keep_both_locks(db, result):
    op = db['prepare']()
    operation = db['confirm'](op)['operation']
    assert reschedule.autorizar_modificacion(operation, '"v1"')
    assert reschedule.finalizar_reprogramacion(db['tenant'], op, result)['status'] == 'uncertain'
    for start in (db['start'], db['target']):
        with pytest.raises(psycopg2.errors.ExclusionViolation):
            insert_booking(db, start)


@pytest.mark.parametrize('mutation', [
    "status='expired'", "status='failed'", "status='pending'", "target_start_time=target_start_time+interval '1 hour', target_end_time=target_end_time+interval '1 hour'",
    "external_attempted_at=NULL", "original_event_etag='different'"
])
def test_uncertain_cannot_be_discarded(db, mutation):
    op = db['prepare']()
    operation = db['confirm'](op)['operation']
    reschedule.autorizar_modificacion(operation, '"v1"')
    reschedule.finalizar_reprogramacion(db['tenant'], op, 'uncertain')
    with pytest.raises(psycopg2.errors.CheckViolation):
        db['query']('UPDATE appointment_operations SET ' + mutation + ' WHERE id=%s', (op,))


def test_cannot_delete_uncertain(db):
    op = db['prepare']()
    db['confirm'](op)
    with pytest.raises(psycopg2.errors.CheckViolation):
        db['query']('DELETE FROM appointment_operations WHERE id=%s', (op,))


@pytest.mark.parametrize('stage', ['request', 'selection', 'confirmation', 'write'])
def test_human_takeover(db, stage):
    op = None
    if stage != 'request':
        op = db['request']() if stage == 'selection' else db['prepare']()
    operation = db['confirm'](op)['operation'] if stage == 'write' else None
    db['query']('INSERT INTO estado_conversacional VALUES (%s,%s,%s,NOW()+interval \'2 hours\')',
                (db['tenant'], db['business'], db['customer']))
    if stage == 'request':
        mid = db['message']('REPROGRAMAR CITA ' + management.codigo_cita(db['appointment']))
        assert reschedule.solicitar_reprogramacion(db['tenant'], db['business'], db['customer'],
                                                   db['appointment'], mid)['status'] == 'blocked'
    elif stage == 'selection':
        assert db['select'](op)['status'] == 'unavailable'
    elif stage == 'confirmation':
        assert db['confirm'](op)['status'] == 'blocked'
    else:
        assert not reschedule.autorizar_modificacion(operation, '"v1"')


def test_expired_code_never_confirms(db):
    op = db['prepare']()
    db['query']("UPDATE appointment_operations SET created_at=NOW()-interval '10 minutes', expires_at=NOW()-interval '1 minute' WHERE id=%s", (op,))
    assert db['confirm'](op)['status'] == 'expired'
    insert_booking(db, db['target'])


def test_confirmation_requires_target_and_individual_code(db):
    op = db['request']()
    assert db['confirm'](op)['status'] == 'unavailable'
    assert db['select'](op)['status'] == 'pending'
    assert db['confirm'](str(uuid4()))['status'] == 'unavailable'
    mid = db['message']('Si confirmo')
    assert reschedule.confirmar_reprogramacion(db['tenant'], db['business'], db['customer'], mid)['status'] == 'invalid_confirmation'


def test_stale_confirmation_timestamp(db):
    op = db['prepare']()
    mid = db['message']('CONFIRMAR REPROGRAMACION ' + management.codigo_cita(op),
                        timestamp=datetime.now(timezone.utc)-timedelta(minutes=1))
    assert reschedule.confirmar_reprogramacion(db['tenant'], db['business'], db['customer'], mid)['status'] == 'unavailable'


def test_original_snapshot_change_invalidates_request(db):
    op = db['prepare']()
    db['query']("UPDATE appointments SET start_time=start_time+interval '1 hour', end_time=end_time+interval '1 hour' WHERE id=%s", (db['appointment'],))
    assert db['confirm'](op)['status'] == 'unavailable'


def test_sync_cannot_move_or_cancel_active_reschedule(db):
    op = db['prepare']()
    db['confirm'](op)
    with closing(db['connect']()) as conn:
        with conn, conn.cursor() as cur:
            for result in ({'status': 'confirmed', 'start': db['target'], 'end': db['target']+timedelta(minutes=30)},
                           {'status': 'cancelled'}):
                assert reminder_sync.aplicar_cambio(cur, db['tenant'], db['appointment'], db['appointment'].replace('-', ''),
                                                   db['start'], db['start']+timedelta(minutes=30), result) == 'unchanged'
    with pytest.raises(psycopg2.errors.CheckViolation):
        db['query']("UPDATE appointments SET status='cancelled' WHERE id=%s", (db['appointment'],))


def test_recovery_never_releases_for_age_or_original_event(db, monkeypatch):
    op = db['prepare']()
    db['confirm'](op)
    db['query']("UPDATE appointment_operations SET processing_started_at=NOW()-interval '1 day' WHERE id=%s", (op,))
    check = MagicMock(return_value='uncertain')
    monkeypatch.setattr(rescheduling_calendar, 'comprobar_reprogramacion', check)
    reschedule.recuperar_reprogramaciones()
    db['query']("UPDATE appointment_operations SET updated_at=NOW()-interval '1 day' WHERE id=%s", (op,))
    reschedule.recuperar_reprogramaciones()
    assert db['query']('SELECT status FROM appointment_operations WHERE id=%s', (op,), True)[0][0] == 'uncertain'
    with pytest.raises(psycopg2.errors.ExclusionViolation):
        insert_booking(db, db['target'])


def test_recovery_confirms_verified_target(db, monkeypatch):
    op = db['prepare']()
    operation = db['confirm'](op)['operation']
    assert reschedule.autorizar_modificacion(operation, '"v1"')
    reschedule.finalizar_reprogramacion(db['tenant'], op, 'uncertain')
    db['query']("UPDATE appointment_operations SET updated_at=NOW()-interval '1 day' WHERE id=%s", (op,))
    monkeypatch.setattr(rescheduling_calendar, 'comprobar_reprogramacion', lambda row: 'rescheduled' if str(row['id']) == op else 'uncertain')
    assert reschedule.recuperar_reprogramaciones() >= 1
    assert times(db)[0] == db['target']


def test_cancellation_still_works(db):
    mid = db['message']('CANCELAR CITA ' + management.codigo_cita(db['appointment']))
    request = cancel.solicitar_cancelacion(db['tenant'], db['business'], db['customer'], db['appointment'], mid)
    assert request['status'] == 'pending'
    mid = db['message']('CONFIRMAR CANCELACION ' + management.codigo_cita(request['operation_id']))
    assert cancel.confirmar_cancelacion(db['tenant'], db['business'], db['customer'], mid)['status'] == 'processing'
    assert cancel.finalizar_cancelacion(db['tenant'], request['operation_id'], 'cancelled')['status'] == 'completed'
    insert_booking(db, db['start'])


def test_concurrent_confirmations_only_one_can_write(db):
    op = db['prepare']()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: db['confirm'](op), range(2)))
    assert sum(r.get('duplicate') is False for r in results) == 1
    assert sum(r.get('duplicate') is True for r in results) == 1


def test_concurrent_booking_and_reschedule(db):
    op = db['prepare']()
    def booking():
        try:
            insert_booking(db, db['target'])
            return 'booked'
        except psycopg2.errors.ExclusionViolation:
            return 'unavailable'
    with ThreadPoolExecutor(max_workers=2) as executor:
        a = executor.submit(db['confirm'], op)
        b = executor.submit(booking)
        result, booked = a.result(), b.result()
    assert (result['status'] == 'processing') != (booked == 'booked')


def test_target_selection_does_not_extend_code_twice(db):
    op = db['prepare']()
    expiry = db['query']('SELECT expires_at FROM appointment_operations WHERE id=%s', (op,), True)
    assert db['select'](op)['status'] == 'target_already_selected'
    assert db['query']('SELECT expires_at FROM appointment_operations WHERE id=%s', (op,), True) == expiry


def test_reminder_in_flight_prevents_confirmation(db):
    op = db['prepare']()
    db['query']("INSERT INTO mensajes (tenant_id, appointment_id, purpose, estado) VALUES (%s,%s,'reminder_1h','sending')", (db['tenant'], db['appointment']))
    assert db['confirm'](op)['status'] == 'unavailable'


@pytest.mark.parametrize('timeout', [False, True])
def test_complete_orchestrator_with_mock_calendar(db, monkeypatch, timeout):
    op = db['prepare']()
    google = MagicMock()
    api = google.events.return_value
    event = {'id': db['appointment'].replace('-', ''), 'status': 'confirmed', 'etag': '"original"',
             'start': {'dateTime': db['start'].isoformat()},
             'end': {'dateTime': (db['start']+timedelta(minutes=30)).isoformat()},
             'extendedProperties': {'private': {'contesta_appointment_id': db['appointment']}}}
    api.get.return_value.execute.side_effect = lambda **kwargs: event
    api.patch.return_value.headers = {}

    def patch_event(**kwargs):
        event.update(api.patch.call_args.kwargs['body'])
        if timeout:
            raise TimeoutError('Response lost after server applied the change')
        return event

    api.patch.return_value.execute.side_effect = patch_event
    google.freebusy.return_value.query.return_value.execute.return_value = {'calendars': {'calendar': {'busy': []}}}
    monkeypatch.setattr(rescheduling_calendar, 'get_connection', lambda *a: {'active': True, 'calendar_id': 'calendar'})
    monkeypatch.setattr(rescheduling_calendar, 'get_calendar_service', lambda *a: google)
    mid = db['message']('CONFIRMAR REPROGRAMACION ' + management.codigo_cita(op))
    result = reschedule.ejecutar_reprogramacion(db['tenant'], db['business'], db['customer'], mid)
    assert result['status'] == ('uncertain' if timeout else 'completed')
    if timeout:
        assert times(db)[0] == db['start']
        db['query']("UPDATE appointment_operations SET updated_at=NOW()-interval '1 day' WHERE id=%s", (op,))
        reschedule.recuperar_reprogramaciones()
    assert times(db)[0] == db['target']
    assert reschedule.ejecutar_reprogramacion(db['tenant'], db['business'], db['customer'], mid)['status'] == 'completed'
    api.patch.return_value.execute.assert_called_once_with(num_retries=0)
    assert api.patch.return_value.headers['If-Match'] == '"original"'
    api.insert.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize('state', ['processing', 'uncertain'])
def test_reminders_suppressed_at_all_stages(db, state):
    op = db['prepare']()
    operation = db['confirm'](op)['operation']
    if state == 'uncertain':
        reschedule.finalizar_reprogramacion(db['tenant'], op, 'uncertain')
    mid = str(uuid4())
    db['query']('''INSERT INTO mensajes (id,tenant_id,de,para,direccion,estado,tipo,purpose,
                  appointment_id,appointment_start,scheduled_at,expires_at,contenido)
                  VALUES (%s,%s,%s,%s,'outbound','pending','template','reminder_1h',%s,%s,
                          NOW()-interval '1 minute',NOW()+interval '9 minutes',%s)''',
                (mid, db['tenant'], db['business'], db['customer'], db['appointment'], db['start'],
                 Json({'template_name': 'reminder_hour', 'language': 'es_MX'})))
    with closing(db['connect']()) as conn:
        with conn, conn.cursor() as cur:
            reminder_scheduler.programar_recordatorios(cur)
    assert db['query']('SELECT count(*) FROM mensajes WHERE appointment_id=%s AND purpose IS NOT NULL',
                       (db['appointment'],), True)[0][0] == 1
    assert not any(str(row[0]) == mid for row in reminder_dispatch.buscar_recordatorios())
    assert not reminder_dispatch.reservar_envio(mid, db['tenant'], db['business'], db['appointment'],
                                                operation['original_google_event_id'], db['start'],
                                                db['start']+timedelta(minutes=30))
    db['query']("UPDATE mensajes SET estado='sending' WHERE id=%s", (mid,))
    assert not reminder_client.envio_autorizado(mid, db['tenant'], db['business'], db['customer'],
                                               'reminder_hour', 'es_MX')


def test_availability_reads_postgres_multirange(db, monkeypatch):
    import calendar_manager as cm
    op = db['prepare']()
    db['confirm'](op)
    monkeypatch.setattr(cm, 'get_conn', db['connect'])
    monkeypatch.setattr(cm, 'get_connection', lambda *a: {'active': True, 'calendar_id': 'calendar', 'timezone': 'UTC'})
    google = MagicMock()
    google.freebusy.return_value.query.return_value.execute.return_value = {'calendars': {'calendar': {'busy': []}}}
    monkeypatch.setattr(cm, 'get_calendar_service', lambda *a: google)
    for blocked in (db['start'], db['target']):
        slots = cm.get_availability(db['tenant'], blocked.date().isoformat())
        assert slots
        assert not any(datetime.fromisoformat(s['start']) == blocked for s in slots)


def test_uncertain_appointment_cannot_change_its_protection(db):
    op = db['prepare']()
    db['confirm'](op)
    db['query']("UPDATE appointments SET occupied_slots='{}' WHERE id=%s", (db['appointment'],))
    with pytest.raises(psycopg2.errors.ExclusionViolation):
        insert_booking(db, db['target'])
    with pytest.raises(psycopg2.errors.CheckViolation):
        db['query']("UPDATE appointment_operations SET id=gen_random_uuid() WHERE id=%s", (op,))
