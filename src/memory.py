
from contextlib import closing
from db import get_conn


def get_tenant_by_channel(phone_number_id: str):
    with closing(get_conn()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT tenant_id
                FROM public.whatsapp_channels
                WHERE phone_number_id = %s
                  AND active = TRUE
                """,
                (phone_number_id,)
            )
            row = cur.fetchone()
            return str(row[0]) if row else None


def get_or_create_conversation(tenant_id: str, customer_phone: str):
    with closing(get_conn()) as conn:
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.conversations
                    (tenant_id, customer_phone)
                VALUES (%s, %s)
                ON CONFLICT (tenant_id, customer_phone)
                DO UPDATE SET updated_at = NOW()
                RETURNING id
                """,
                (tenant_id, customer_phone)
            )
            return str(cur.fetchone()[0])


def save_message(
    conversation_id: str,
    role: str,
    content: str,
    whatsapp_message_id=None
):
    if role not in ("user", "model"):
        raise ValueError("Rol de mensaje invalido")

    if not content.strip():
        raise ValueError("Mensaje vacio")

    with closing(get_conn()) as conn:
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.messages
                    (conversation_id, role, content,
                     whatsapp_message_id)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (whatsapp_message_id)
                DO NOTHING
                RETURNING id
                """,
                (
                    conversation_id,
                    role,
                    content,
                    whatsapp_message_id
                )
            )

            row = cur.fetchone()

            if row:
                cur.execute(
                    """
                    UPDATE public.conversations
                    SET updated_at = NOW()
                    WHERE id = %s
                    """,
                    (conversation_id,)
                )

            return row[0] if row else None


def get_history(conversation_id: str, limit: int = 10):
    limit = max(1, min(int(limit), 50))

    with closing(get_conn()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT role, content
                FROM public.messages
                WHERE conversation_id = %s
                ORDER BY id DESC
                LIMIT %s
                """,
                (conversation_id, limit)
            )

            rows = cur.fetchall()

    return [
        {
            "role": role,
            "parts": [{"text": content}]
        }
        for role, content in reversed(rows)
    ]
