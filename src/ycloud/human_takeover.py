import os
from datetime import datetime, timezone, timedelta

from .config import numero_valido
from .tenant_router import resolver_tenant


EVENTO_HUMANO = "whatsapp.smb.message.echoes"


def takeover_activo():
    return os.getenv(
        "YCLOUD_HUMAN_TAKEOVER_ENABLED", "false"
    ).lower() == "true"


def ia_pausada(cur, tenant, negocio, cliente):

    if not takeover_activo():
        return False

    cur.execute("""
        SELECT EXISTS (
            SELECT 1
            FROM ycloud_test.estado_conversacional e
            JOIN public.tenant_settings s
              ON s.tenant_id = e.tenant_id
            WHERE e.tenant_id = %s
              AND e.negocio = %s
              AND e.cliente = %s
              AND s.human_takeover_enabled = true
              AND e.ai_paused_until > NOW()
        )
    """, (tenant, negocio, cliente))

    return bool(cur.fetchone()[0])


def inbox_autorizado(msg):

    if not takeover_activo():
        return False

    if os.getenv(
        "YCLOUD_INBOX_TAKEOVER_ENABLED", "false"
    ).lower() != "true":
        return False

    if msg.get("from") != os.getenv(
        "YCLOUD_INBOX_TAKEOVER_NUMBER"
    ):
        return False

    if msg.get("externalId") is not None:
        return False

    if msg.get("status") not in (
        "sent", "delivered", "read"
    ):
        return False

    if not msg.get("sendTime"):
        return False

    try:
        inicio = datetime.fromisoformat(
            os.environ["YCLOUD_INBOX_TAKEOVER_SINCE"]
            .replace("Z", "+00:00")
        )

        fecha = datetime.fromisoformat(
            msg["sendTime"].replace("Z", "+00:00")
        )

        if inicio.tzinfo is None or fecha.tzinfo is None:
            return False

        return fecha >= inicio

    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def procesar_intervencion_humana(cur, evento):

    if not takeover_activo():
        return "ignored"

    msg = evento.get("whatsappMessage")

    if not isinstance(msg, dict):
        return "ignored"

    tipo = evento.get("type")

    if tipo == "whatsapp.message.updated":
        if not inbox_autorizado(msg):
            return "ignored"

    elif tipo != EVENTO_HUMANO:
        return "ignored"

    if msg.get("externalId") is not None:
        return "ignored"

    if msg.get("groupId"):
        return "ignored"

    negocio = msg.get("from")
    cliente = msg.get("to")

    if (
        not numero_valido(negocio)
        or not numero_valido(cliente)
        or negocio == cliente
    ):
        return "ignored"

    config = resolver_tenant(cur, negocio)

    if config is None:
        return "ignored"

    tenant = config["tenant_id"]

    provider_id = msg.get("id")
    wamid = msg.get("wamid")

    if not isinstance(provider_id, str) or not provider_id:
        return "ignored"

    if wamid is not None and (
        not isinstance(wamid, str) or not wamid
    ):
        return "ignored"

    # Proteccion adicional contra auto-pausado.

    cur.execute("""
        SELECT EXISTS (
            SELECT 1
            FROM ycloud_test.mensajes
            WHERE tenant_id = %s
              AND direccion = 'outbound'
              AND de = %s
              AND (
                  ycloud_message_id = %s
                  OR wamid = %s
              )
        )
    """, (tenant, negocio, provider_id, wamid))

    if cur.fetchone()[0]:
        return "ignored"

    cur.execute("""
        SELECT takeover_pause_minutes
        FROM public.tenant_settings
        WHERE tenant_id = %s
          AND active = true
          AND human_takeover_enabled = true
    """, (tenant,))

    row = cur.fetchone()

    if row is None:
        return "ignored"

    minutos = row[0]

    valor = msg.get("sendTime") or msg.get("createTime")

    if not isinstance(valor, str):
        return "ignored"

    try:
        fecha = datetime.fromisoformat(
            valor.replace("Z", "+00:00")
        )
    except ValueError:
        return "ignored"

    if fecha.tzinfo is None:
        return "ignored"

    ahora = datetime.now(timezone.utc)

    if fecha > ahora + timedelta(minutes=1):
        return "ignored"

    pausa = fecha + timedelta(minutes=minutos)

    if pausa <= ahora:
        return "ignored"

    # Serializar intervenciones sobre la misma conversacion.

    cur.execute("""
        SELECT pg_advisory_xact_lock(
            hashtextextended(%s, 0)
        )
    """, (
        f"takeover:{tenant}:{negocio}:{cliente}",
    ))

    cur.execute("""
        INSERT INTO ycloud_test.estado_conversacional AS e (
            tenant_id, negocio, cliente,
            ultimo_mensaje, actualizado_en,
            ai_paused_until, last_human_message_at
        )
        VALUES (%s, %s, %s, NULL, NOW(), %s, %s)
        ON CONFLICT (tenant_id, negocio, cliente)
        DO UPDATE SET
            ai_paused_until = GREATEST(
                e.ai_paused_until,
                EXCLUDED.ai_paused_until
            ),
            last_human_message_at =
                EXCLUDED.last_human_message_at,
            servicio = NULL
        WHERE e.last_human_message_at IS NULL
           OR e.last_human_message_at <
              EXCLUDED.last_human_message_at
        RETURNING tenant_id
    """, (
        tenant, negocio, cliente, pausa, fecha
    ))

    if cur.fetchone() is None:
        return "ignored"

    # Invalidar generaciones pendientes y en proceso.
    # Los tokens anteriores dejan de ser validos.

    cur.execute("""
        UPDATE ycloud_test.generaciones g
        SET estado = 'failed',
            ultimo_error = 'human_takeover',
            actualizado_en = NOW(),
            bloqueado_en = NULL,
            token_procesamiento = NULL
        FROM ycloud_test.mensajes m
        WHERE g.tenant_id = %s
          AND m.tenant_id = g.tenant_id
          AND m.id = g.mensaje_entrada_id
          AND m.direccion = 'inbound'
          AND m.para = %s
          AND m.de = %s
          AND g.estado IN ('pending', 'processing')
    """, (tenant, negocio, cliente))

    # Invalidar respuestas automaticas aun no enviadas.

    cur.execute("""
        UPDATE ycloud_test.mensajes
        SET estado = 'failed',
            fecha_actualizacion = NOW()
        WHERE tenant_id = %s
          AND direccion = 'outbound'
          AND de = %s
          AND para = %s
          AND estado = 'pending'
          AND respuesta_a IS NOT NULL
    """, (tenant, negocio, cliente))

    from booking_store import session_digest

    sid = f"whatsapp:{tenant}:{negocio}:{cliente}"

    cur.execute("""
        DELETE FROM public.pending_proposals
        WHERE tenant_id = %s
          AND session_hash = %s
    """, (tenant, session_digest(sid)))

    cur.execute("""
        UPDATE public.appointment_operations
        SET status = 'expired',
            last_error = 'human_takeover',
            updated_at = NOW()
        WHERE tenant_id = %s
          AND business_number = %s
          AND customer_number = %s
          AND status = 'pending'
    """, (tenant, negocio, cliente))

    return "processed"


def mensaje_intervenido(
    cur, tenant, negocio, cliente, mensaje_id
):

    if not takeover_activo():
        return False

    cur.execute("""
        SELECT EXISTS (
            SELECT 1
            FROM ycloud_test.estado_conversacional e
            JOIN public.tenant_settings s
              ON s.tenant_id = e.tenant_id
            JOIN ycloud_test.mensajes m
              ON m.tenant_id = e.tenant_id
             AND m.id = %s
             AND m.direccion = 'inbound'
             AND m.de = e.cliente
             AND m.para = e.negocio
            WHERE e.tenant_id = %s
              AND e.negocio = %s
              AND e.cliente = %s
              AND s.human_takeover_enabled = true
              AND (
                  e.ai_paused_until > NOW()
                  OR m.timestamp <= e.ai_paused_until
              )
        )
    """, (mensaje_id, tenant, negocio, cliente))

    return bool(cur.fetchone()[0])


def intervencion_vigente(
    tenant, negocio, cliente, mensaje_id
):

    if not takeover_activo():
        return False

    from contextlib import closing
    from .event_repository import conectar

    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            return mensaje_intervenido(
                cur, tenant, negocio,
                cliente, mensaje_id
            )
