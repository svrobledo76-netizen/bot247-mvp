from uuid import UUID
from .config import numero_valido


BLOCK_ERROR_CODES = frozenset({"131037"})


def validar_canal(tenant_id, phone_number):

    tenant_id = str(UUID(str(tenant_id)))

    if not numero_valido(phone_number):
        raise ValueError("Numero de canal invalido")

    return tenant_id, phone_number


def canal_bloqueado(cur, tenant_id, phone_number):

    tenant_id, phone_number = validar_canal(
        tenant_id, phone_number
    )

    cur.execute("""
        SELECT EXISTS (
            SELECT 1
            FROM ycloud_test.channel_blocks
            WHERE tenant_id = %s
              AND phone_number = %s
              AND status = 'OPEN'
        )
    """, (tenant_id, phone_number))

    return bool(cur.fetchone()[0])


def registrar_bloqueo(
    cur,
    tenant_id,
    phone_number,
    error_code,
    request_id=None
):

    if str(error_code) not in BLOCK_ERROR_CODES:
        return False

    tenant_id, phone_number = validar_canal(
        tenant_id, phone_number
    )

    cur.execute("""
        INSERT INTO ycloud_test.channel_blocks (
            tenant_id,
            phone_number,
            status,
            reason_code,
            provider_request_id
        )
        VALUES (
            %s, %s, 'OPEN', %s, %s
        )
        ON CONFLICT (tenant_id, phone_number)
        DO UPDATE SET
            status = 'OPEN',
            reason_code = EXCLUDED.reason_code,
            provider_request_id =
                EXCLUDED.provider_request_id,
            blocked_at = CASE
                WHEN channel_blocks.status = 'OPEN'
                THEN channel_blocks.blocked_at
                ELSE NOW()
            END,
            reopened_at = NULL,
            updated_at = NOW()
    """, (
        tenant_id,
        phone_number,
        str(error_code),
        request_id
    ))

    return True


def entrada_admitida(cur, tenant_id, phone_number, mensaje_id):
    tenant_id, phone_number = validar_canal(tenant_id, phone_number)
    mensaje_id = str(UUID(str(mensaje_id)))
    cur.execute("""
        SELECT EXISTS (
            SELECT 1 FROM ycloud_test.mensajes m
            WHERE m.id = %s AND m.tenant_id = %s
              AND m.direccion = 'inbound' AND m.para = %s
              AND NOT EXISTS (
                  SELECT 1 FROM ycloud_test.channel_blocks b
                  WHERE b.tenant_id = m.tenant_id
                    AND b.phone_number = m.para
                    AND (b.status = 'OPEN'
                         OR m.timestamp <= b.reopened_at)
              )
        )
    """, (mensaje_id, tenant_id, phone_number))
    return bool(cur.fetchone()[0])


def reactivar_canal(cur, tenant_id, phone_number):

    tenant_id, phone_number = validar_canal(tenant_id, phone_number)

    # Serialize manual reactivation of the same channel.
    cur.execute("""
        SELECT status FROM ycloud_test.channel_blocks
        WHERE tenant_id = %s AND phone_number = %s
        FOR UPDATE
    """, (tenant_id, phone_number))
    row = cur.fetchone()
    if row is None or row[0] != 'OPEN':
        return False

    # Never retry pending work accumulated before manual reactivation.
    # Invalidate leases so an old in-flight generation cannot complete later.
    cur.execute("""
        UPDATE ycloud_test.generaciones g
        SET estado = 'failed', ultimo_error = 'channel_reactivated',
            actualizado_en = NOW(), bloqueado_en = NULL,
            token_procesamiento = NULL
        FROM ycloud_test.mensajes m
        WHERE g.tenant_id = %s AND m.tenant_id = g.tenant_id
          AND m.id = g.mensaje_entrada_id
          AND m.direccion = 'inbound' AND m.para = %s
          AND g.estado IN ('pending', 'processing')
    """, (tenant_id, phone_number))

    cur.execute("""
        UPDATE ycloud_test.mensajes
        SET estado = 'failed', fecha_actualizacion = NOW()
        WHERE tenant_id = %s AND de = %s
          AND direccion = 'outbound' AND estado = 'pending'
    """, (tenant_id, phone_number))

    cur.execute("""
        UPDATE ycloud_test.channel_blocks
        SET status = 'CLOSED', reopened_at = clock_timestamp(),
            updated_at = clock_timestamp()
        WHERE tenant_id = %s AND phone_number = %s
          AND status = 'OPEN'
    """, (tenant_id, phone_number))
    return cur.rowcount == 1
