from datetime import datetime

ESTADOS = {
    "accepted": 1,
    "sent": 2,
    "delivered": 3,
    "read": 4
}


def resolver_estado(actual, nuevo):

    if nuevo == "failed":
        if actual in ("delivered", "read"):
            return actual
        return "failed"

    if actual == "failed":
        if nuevo in ("delivered", "read"):
            return nuevo
        return actual

    if ESTADOS.get(nuevo, 0) >= ESTADOS.get(actual, 0):
        return nuevo

    return actual


def procesar_saliente(cur, evento):

    msg = evento.get("whatsappMessage")

    if not isinstance(msg, dict):
        raise ValueError("Mensaje saliente ausente")

    provider_id = msg.get("id")
    wamid = msg.get("wamid")
    nuevo = msg.get("status")

    if not isinstance(provider_id, str) or not provider_id:
        raise ValueError("ID invalido")

    if nuevo not in ESTADOS and nuevo != "failed":
        return "ignored"

    if wamid is not None:
        if not isinstance(wamid, str) or not wamid:
            raise ValueError("WAMID invalido")

    import os
    from uuid import UUID

    multicliente = (
        os.getenv(
            "YCLOUD_TENANT_ROUTING_ENABLED", "false"
        ).lower() == "true"
    )

    if multicliente:

        from .tenant_router import resolver_tenant
        from .config import numero_valido

        sender = msg.get("from")

        if not numero_valido(sender):
            return "ignored"

        negocio = resolver_tenant(cur, sender)

        if negocio is None:
            return "ignored"

        tenant = negocio["tenant_id"]

    else:

        tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))
        sender = os.environ["MY_WHATSAPP_NUMBER"]

        if msg.get("from") and msg["from"] != sender:
            return "ignored"

    cur.execute("""
        SELECT id, estado, wamid
        FROM ycloud_test.mensajes
        WHERE tenant_id = %s
          AND direccion = 'outbound'
          AND de = %s
          AND ycloud_message_id = %s
        FOR UPDATE
    """, (tenant, sender, provider_id))

    row = cur.fetchone()

    if row is None:

        if msg.get("externalId") is not None:
            raise LookupError("Mensaje saliente no registrado")

        from .human_takeover import (
            inbox_autorizado,
            procesar_intervencion_humana
        )

        if inbox_autorizado(msg):

            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM ycloud_test.mensajes
                    WHERE tenant_id = %s
                      AND direccion = 'outbound'
                      AND de = %s
                      AND para = %s
                      AND (
                          estado = 'sending'
                          OR (
                              estado = 'uncertain'
                              AND ycloud_message_id IS NULL
                          )
                      )
                )
            """, (tenant, sender, msg.get("to")))

            if cur.fetchone()[0]:
                raise LookupError("Origen saliente pendiente")

            return procesar_intervencion_humana(
                cur, evento
            )

        raise LookupError("Mensaje saliente no registrado")

    mid, actual, anterior_wamid = row

    if anterior_wamid and wamid and anterior_wamid != wamid:
        raise ValueError("Conflicto de WAMID")

    estado = resolver_estado(actual, nuevo)

    cur.execute("""
        UPDATE ycloud_test.mensajes
        SET estado = %s,
            wamid = COALESCE(wamid, %s),
            fecha_actualizacion = NOW()
        WHERE id = %s
          AND tenant_id = %s
          AND de = %s
          AND direccion = 'outbound'
    """, (estado, wamid, mid, tenant, sender))

    return "processed"
