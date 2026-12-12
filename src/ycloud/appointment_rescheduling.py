"""Durable rescheduling. Only the first confirmed delivery may write to Calendar."""

from contextlib import closing
from datetime import datetime, date, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg2.errors import ExclusionViolation
from psycopg2.extras import RealDictCursor

from .config import numero_valido
from .event_repository import conectar
from .human_takeover import mensaje_intervenido
from .appointment_management import normalizar, codigo_cita
from calendar_manager import get_availability


def _scope(tenant, negocio, cliente, mensaje_id):
    if not numero_valido(negocio) or not numero_valido(cliente) or negocio == cliente:
        raise ValueError("Numeros invalidos")
    return dict(tenant=str(UUID(str(tenant))), negocio=negocio, cliente=cliente,
                mensaje=str(UUID(str(mensaje_id))))


def _message(cur, p):
    cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"takeover:{p['tenant']}:{p['negocio']}:{p['cliente']}",))
    if _intervened(cur, p['tenant'], p['negocio'], p['cliente'], p['mensaje']):
        return None
    cur.execute("""
        SELECT contenido->>'body' AS body, timestamp
        FROM ycloud_test.mensajes
        WHERE id = %(mensaje)s AND tenant_id = %(tenant)s
          AND de = %(cliente)s AND para = %(negocio)s
          AND direccion = 'inbound' AND estado = 'received' AND tipo = 'text'
          AND timestamp <= NOW()
    """, p)
    row = cur.fetchone()
    return row if row and isinstance(row['body'], str) else None


def _intervened(cur, tenant, negocio, cliente, mensaje):
    # Human Takeover uses a positional cursor; share this transaction and its lock.
    with cur.connection.cursor() as guard:
        return mensaje_intervenido(guard, tenant, negocio, cliente, mensaje)


def _expire(cur, p):
    cur.execute("""
        UPDATE public.appointment_operations SET status = 'expired', updated_at = NOW()
        WHERE tenant_id = %(tenant)s AND business_number = %(negocio)s
          AND customer_number = %(cliente)s AND status = 'pending' AND expires_at <= NOW()
    """, p)


def _operation(cur, p, lock=False):
    cur.execute("""
        SELECT * FROM public.appointment_operations
        WHERE tenant_id = %(tenant)s AND business_number = %(negocio)s
          AND customer_number = %(cliente)s AND operation = 'reschedule'
          AND LEFT(REPLACE(id::text, '-', ''), 12) = %(codigo)s
    """ + (" FOR UPDATE" if lock else ""), p)
    rows = cur.fetchall()
    return rows[0] if len(rows) == 1 else None


def _owned(cur, op):
    cur.execute("""
        SELECT a.id, cc.timezone
        FROM public.appointments a
        JOIN public.tenant_settings s ON s.tenant_id = a.tenant_id
        JOIN public.whatsapp_channels c ON c.tenant_id = a.tenant_id
          AND c.phone_number = a.whatsapp_business_number
        JOIN public.calendar_connections cc ON cc.tenant_id = a.tenant_id
        WHERE a.id = %(appointment_id)s AND a.tenant_id = %(tenant_id)s
          AND a.whatsapp_business_number = %(business_number)s
          AND a.whatsapp_customer_number = %(customer_number)s
          AND a.start_time = %(original_start_time)s AND a.end_time = %(original_end_time)s
          AND a.google_event_id = %(original_google_event_id)s
          AND a.status = 'confirmed' AND a.start_time > NOW()
          AND s.active AND s.booking_enabled AND c.active AND c.provider = 'ycloud'
          AND cc.active AND cc.calendar_id = %(original_calendar_id)s
        FOR UPDATE OF a
    """, op)
    return cur.fetchone()


def _unintervened(cur, op):
    return all(not _intervened(
        cur, op['tenant_id'], op['business_number'], op['customer_number'], mid
    ) for mid in (op['request_message_id'], op['target_message_id'],
                  op['confirmation_message_id']) if mid is not None)


def solicitar_reprogramacion(tenant, negocio, cliente, appointment_id, mensaje_id):
    p = _scope(tenant, negocio, cliente, mensaje_id)
    p['cita'] = str(UUID(str(appointment_id)))
    with closing(conectar()) as conn:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            msg = _message(cur, p)
            if not msg or normalizar(msg['body']) != f"reprogramar cita {codigo_cita(p['cita'])}":
                return {'status': 'blocked'}
            _expire(cur, p)
            cur.execute("""
                SELECT id, status FROM public.appointment_operations
                WHERE tenant_id = %(tenant)s AND business_number = %(negocio)s
                  AND customer_number = %(cliente)s AND request_message_id = %(mensaje)s
                  AND operation = 'reschedule'
            """, p)
            old = cur.fetchone()
            if old:
                return {'status': old['status'], 'operation_id': str(old['id'])}
            cur.execute("""
                INSERT INTO public.appointment_operations (
                    tenant_id, appointment_id, business_number, customer_number,
                    operation, request_message_id, original_start_time,
                    original_end_time, original_google_event_id, original_calendar_id)
                SELECT a.tenant_id, a.id, a.whatsapp_business_number,
                    a.whatsapp_customer_number, 'reschedule', %(mensaje)s,
                    a.start_time, a.end_time, a.google_event_id, cc.calendar_id
                FROM public.appointments a
                JOIN public.tenant_settings s ON s.tenant_id = a.tenant_id
                JOIN public.whatsapp_channels c ON c.tenant_id = a.tenant_id
                  AND c.phone_number = a.whatsapp_business_number
                JOIN public.calendar_connections cc ON cc.tenant_id = a.tenant_id
                WHERE a.id = %(cita)s AND a.tenant_id = %(tenant)s
                  AND a.whatsapp_business_number = %(negocio)s
                  AND a.whatsapp_customer_number = %(cliente)s
                  AND a.status = 'confirmed' AND a.start_time > NOW()
                  AND a.google_event_id IS NOT NULL AND cc.active
                  AND s.active AND s.booking_enabled AND c.active AND c.provider = 'ycloud'
                ON CONFLICT DO NOTHING RETURNING id
            """, p)
            row = cur.fetchone()
            return ({'status': 'pending', 'operation_id': str(row['id'])}
                    if row else {'status': 'unavailable'})


def consultar_operacion(tenant, negocio, cliente, mensaje_id, codigo):
    p = _scope(tenant, negocio, cliente, mensaje_id)
    p['codigo'] = codigo
    with closing(conectar()) as conn:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            if not _message(cur, p):
                return None
            _expire(cur, p)
            op = _operation(cur, p)
            if not op or op['status'] != 'pending' or not _unintervened(cur, op):
                return None
            owned = _owned(cur, op)
            return dict(op, timezone=owned['timezone']) if owned else None


def horarios_reprogramacion(op, fecha):
    zone = ZoneInfo(op['timezone'])
    today = datetime.now(zone).date()
    day = date.fromisoformat(fecha)

    if day < today or day > today + timedelta(days=30):
        return []

    if day.weekday() >= 5:
        return []

    duration = op['original_end_time'] - op['original_start_time']
    return [s for s in get_availability(str(op['tenant_id']), fecha)
            if datetime.fromisoformat(s['end']) - datetime.fromisoformat(s['start']) == duration
            and datetime.fromisoformat(s['start']) != op['original_start_time']]


def seleccionar_horario(tenant, negocio, cliente, mensaje_id, codigo, fecha, hora):
    op = consultar_operacion(tenant, negocio, cliente, mensaje_id, codigo)
    if not op:
        return {'status': 'unavailable'}
    slots = horarios_reprogramacion(op, fecha)
    matches = [s for s in slots if datetime.fromisoformat(s['start']).astimezone(
        ZoneInfo(op['timezone'])).strftime('%Y-%m-%d %H:%M') == f'{fecha} {hora}']
    if len(matches) != 1:
        return {'status': 'unavailable'}
    p = _scope(tenant, negocio, cliente, mensaje_id)
    p.update(codigo=codigo, inicio=matches[0]['start'], fin=matches[0]['end'])
    with closing(conectar()) as conn:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            msg = _message(cur, p)
            if not msg or msg['body'].strip().upper() != f"ELEGIR HORARIO {codigo.upper()} {fecha} {hora}":
                return {'status': 'blocked'}
            _expire(cur, p)
            op = _operation(cur, p, lock=True)
            if not op or op['status'] != 'pending' or not _unintervened(cur, op) or not _owned(cur, op):
                return {'status': 'unavailable'}
            if op['target_message_id'] is not None:
                if str(op['target_message_id']) == p['mensaje']:
                    return {'status': 'pending', 'operation_id': str(op['id'])}
                return {'status': 'target_already_selected'}
            cur.execute("""
                UPDATE public.appointment_operations
                SET target_start_time = %(inicio)s, target_end_time = %(fin)s,
                    target_message_id = %(mensaje)s, expires_at = NOW() + INTERVAL '5 minutes',
                    updated_at = NOW()
                WHERE id = %(id)s AND status = 'pending' AND expires_at > NOW()
                  AND %(timestamp)s >= created_at
                RETURNING id
            """, dict(p, id=op['id'], timestamp=msg['timestamp']))
            row = cur.fetchone()
            return ({'status': 'pending', 'operation_id': str(row['id'])}
                    if row else {'status': 'unavailable'})


def confirmar_reprogramacion(tenant, negocio, cliente, mensaje_id):
    p = _scope(tenant, negocio, cliente, mensaje_id)
    try:
        with closing(conectar()) as conn:
            with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                msg = _message(cur, p)
                if not msg:
                    return {'status': 'blocked'}
                parts = normalizar(msg['body']).split()
                if (len(parts) != 3 or parts[:2] != ['confirmar', 'reprogramacion']
                        or len(parts[2]) != 12 or any(c not in '0123456789abcdef' for c in parts[2])):
                    return {'status': 'invalid_confirmation'}
                p['codigo'] = parts[2]
                _expire(cur, p)
                op = _operation(cur, p, lock=True)
                if not op:
                    return {'status': 'unavailable'}
                if op['status'] != 'pending':
                    return {'status': op['status'], 'duplicate': True}
                if not op['target_message_id'] or not _unintervened(cur, op) or not _owned(cur, op):
                    return {'status': 'unavailable'}
                # Same lock as the reminder sender: no modification starts while
                # a reminder is in flight (including a stalled sending record).
                cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                            (f"ycloud:send:{p['tenant']}:{negocio}",))
                cur.execute("""
                    UPDATE public.appointment_operations o
                    SET status = 'processing', confirmation_message_id = %(mensaje)s,
                        processing_started_at = NOW(), updated_at = NOW()
                    WHERE o.id = %(id)s AND o.status = 'pending' AND o.expires_at > NOW()
                      AND o.target_start_time > NOW()
                      AND %(timestamp)s >= o.updated_at AND %(timestamp)s <= o.expires_at
                      AND NOT EXISTS (
                          SELECT 1 FROM ycloud_test.mensajes m
                          WHERE m.tenant_id = o.tenant_id AND m.appointment_id = o.appointment_id
                            AND m.purpose IN ('reminder_24h', 'reminder_1h') AND m.estado = 'sending')
                    RETURNING o.*
                """, dict(p, id=op['id'], timestamp=msg['timestamp']))
                row = cur.fetchone()
                return ({'status': 'processing', 'operation': dict(row), 'duplicate': False}
                        if row else {'status': 'unavailable'})
    except ExclusionViolation:
        return {'status': 'unavailable'}


def autorizar_modificacion(op, etag):
    """Persist the one write attempt before issuing it. Never reclaim this token."""
    if not isinstance(etag, str) or not etag.strip():
        return False
    p = _scope(op['tenant_id'], op['business_number'], op['customer_number'],
               op['confirmation_message_id'])
    p['codigo'] = codigo_cita(op['id'])
    with closing(conectar()) as conn:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            if not _message(cur, p):
                return False
            current = _operation(cur, p, lock=True)
            if (not current or current['status'] != 'processing'
                    or current['external_attempted_at'] is not None
                    or not _unintervened(cur, current) or not _owned(cur, current)):
                return False
            cur.execute("""
                UPDATE public.appointment_operations
                SET external_attempted_at = NOW(), original_event_etag = %s, updated_at = NOW()
                WHERE id = %s AND tenant_id = %s AND status = 'processing'
                  AND external_attempted_at IS NULL RETURNING id
            """, (etag, op['id'], op['tenant_id']))
            return cur.fetchone() is not None


def finalizar_reprogramacion(tenant, operation_id, resultado):
    if resultado not in {'rescheduled', 'uncertain', 'review_required', 'blocked', 'unavailable'}:
        raise ValueError('Resultado invalido')
    with closing(conectar()) as conn:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT * FROM public.appointment_operations
                WHERE tenant_id = %s AND id = %s AND operation = 'reschedule'
                FOR UPDATE
            """, (str(tenant), str(operation_id)))
            op = cur.fetchone()
            if not op or op['status'] not in ('processing', 'uncertain'):
                return {'status': op['status'] if op else 'unavailable'}
            state = 'uncertain'
            if resultado == 'rescheduled':
                # Lock and check the immutable original before releasing either interval.
                cur.execute("""
                    SELECT id FROM public.appointments
                    WHERE id = %(appointment_id)s AND tenant_id = %(tenant_id)s
                      AND whatsapp_business_number = %(business_number)s
                      AND whatsapp_customer_number = %(customer_number)s
                      AND start_time = %(original_start_time)s AND end_time = %(original_end_time)s
                      AND google_event_id = %(original_google_event_id)s AND status = 'confirmed'
                    FOR UPDATE
                """, op)
                if cur.fetchone() and op['external_attempted_at'] is not None:
                    state = 'completed'
            elif (resultado in ('blocked', 'unavailable') and op['status'] == 'processing'
                  and op['external_attempted_at'] is None):
                state = 'failed'
            cur.execute("""
                UPDATE public.appointment_operations
                SET status = %s, last_error = %s, updated_at = NOW()
                WHERE tenant_id = %s AND id = %s
            """, (state, None if state == 'completed' else resultado, str(tenant), str(operation_id)))
            if state == 'completed':
                cur.execute("""
                    UPDATE public.appointments SET start_time = %(target_start_time)s,
                        end_time = %(target_end_time)s, updated_at = NOW()
                    WHERE id = %(appointment_id)s AND tenant_id = %(tenant_id)s
                """, op)
                cur.execute("""
                    UPDATE ycloud_test.mensajes SET estado = 'failed',
                        contenido = contenido || '{"invalidated_before_send": true}'::jsonb,
                        fecha_actualizacion = NOW()
                    WHERE tenant_id = %(tenant_id)s AND appointment_id = %(appointment_id)s
                      AND estado = 'pending' AND direccion = 'outbound'
                      AND purpose IN ('reminder_24h', 'reminder_1h')
                """, op)
            return {'status': state, 'operation_id': str(operation_id)}


def ejecutar_reprogramacion(tenant, negocio, cliente, mensaje_id):
    from .rescheduling_calendar import reprogramar_evento
    confirmation = confirmar_reprogramacion(tenant, negocio, cliente, mensaje_id)
    if confirmation['status'] != 'processing' or confirmation.get('duplicate'):
        return confirmation
    op = confirmation['operation']
    try:
        result = reprogramar_evento(op, lambda etag: autorizar_modificacion(op, etag))
    except Exception:
        result = 'uncertain'
    return finalizar_reprogramacion(tenant, op['id'], result)


def recuperar_reprogramaciones():
    from .rescheduling_calendar import comprobar_reprogramacion
    with closing(conectar()) as conn:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                UPDATE public.appointment_operations
                SET status = 'uncertain', last_error = 'processing_interrupted', updated_at = NOW()
                WHERE operation = 'reschedule' AND status = 'processing'
                  AND processing_started_at < NOW() - INTERVAL '10 minutes'
            """)
            cur.execute("""
                UPDATE public.appointment_operations SET status = 'expired', updated_at = NOW()
                WHERE operation = 'reschedule' AND status = 'pending' AND expires_at <= NOW()
            """)
            cur.execute("""
                WITH selected AS (
                    SELECT id FROM public.appointment_operations
                    WHERE operation = 'reschedule' AND status = 'uncertain'
                      AND updated_at < NOW() - INTERVAL '5 minutes'
                    ORDER BY updated_at, id LIMIT 5 FOR UPDATE SKIP LOCKED
                )
                UPDATE public.appointment_operations o SET updated_at = NOW()
                FROM selected WHERE o.id = selected.id
                RETURNING o.*
            """)
            operations = cur.fetchall()
    recovered = 0
    for op in operations:
        try:
            result = comprobar_reprogramacion(op)
            final = finalizar_reprogramacion(op['tenant_id'], op['id'], result)
            recovered += final['status'] == 'completed'
        except Exception:
            # One unavailable tenant must not prevent the other operations being checked.
            import logging
            logging.getLogger('conecta.ycloud').warning('Reschedule recovery failed: %s', op['id'])
    return recovered
