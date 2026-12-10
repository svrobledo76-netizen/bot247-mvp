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


def reactivar_canal(
    cur,
    tenant_id,
    phone_number
):

    tenant_id, phone_number = validar_canal(
        tenant_id, phone_number
    )

    cur.execute("""
        UPDATE ycloud_test.channel_blocks
        SET status = 'CLOSED',
            reopened_at = NOW(),
            updated_at = NOW()
        WHERE tenant_id = %s
          AND phone_number = %s
          AND status = 'OPEN'
    """, (tenant_id, phone_number))

    return cur.rowcount == 1
