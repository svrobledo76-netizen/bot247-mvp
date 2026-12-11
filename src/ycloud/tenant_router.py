
from contextlib import closing
from .event_repository import conectar
from .config import numero_valido


def resolver_tenant(cur, numero):
    if not numero_valido(numero):
        return None

    cur.execute("""
        SELECT
            c.tenant_id,
            t.name,
            c.phone_number,
            s.business_type,
            s.system_prompt,
            s.timezone,
            s.ai_enabled,
            s.booking_enabled
        FROM public.whatsapp_channels c
        JOIN public.tenants t
            ON t.id = c.tenant_id
        JOIN public.tenant_settings s
            ON s.tenant_id = c.tenant_id
        WHERE c.provider = 'ycloud'
          AND c.phone_number = %s
          AND c.active = true
          AND s.active = true
    """, (numero,))

    row = cur.fetchone()

    if row is None:
        return None

    return {
        "tenant_id": str(row[0]),
        "business_name": row[1],
        "number": row[2],
        "business_type": row[3],
        "system_prompt": row[4],
        "timezone": row[5],
        "ai_enabled": row[6],
        "booking_enabled": row[7]
    }


def obtener_tenant(numero):
    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            return resolver_tenant(cur, numero)
