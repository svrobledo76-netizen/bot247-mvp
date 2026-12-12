import os
import logging
from uuid import UUID
from datetime import datetime
from contextlib import closing

from psycopg2.extras import Json

from .config import numero_valido
from .tenant_router import resolver_tenant
from .event_repository import conectar
from .auto_reply import encolar_respuesta
from .ai_activation import encolar_inteligente
from .message_status import procesar_saliente
from .human_takeover import procesar_intervencion_humana
from .reminder_consent import revocar_consentimiento
from .ai_queue import completar_respuesta_fija


logger = logging.getLogger("conecta.ycloud")


def obtener_fecha(valor):
    if not isinstance(valor, str):
        raise ValueError("Fecha ausente")

    fecha = datetime.fromisoformat(
        valor.replace("Z", "+00:00")
    )

    if fecha.tzinfo is None:
        raise ValueError("Fecha sin zona horaria")

    return fecha


def procesar_entrante(cur, evento):

    msg = evento.get("whatsappInboundMessage")

    if not isinstance(msg, dict):
        raise ValueError("Mensaje ausente")

    if msg.get("groupId"):
        return "ignored"

    if msg.get("type") != "text":
        return "ignored"

    sender = msg.get("from")
    recipient = msg.get("to")
    provider_id = msg.get("id")
    wamid = msg.get("wamid")

    multicliente = (
        os.getenv(
            "YCLOUD_TENANT_ROUTING_ENABLED", "false"
        ).lower() == "true"
    )

    if multicliente:

        configuracion = resolver_tenant(cur, recipient)

        if configuracion is None:
            return "ignored"

        tenant = configuracion["tenant_id"]

    else:

        numero_propio = os.environ["MY_WHATSAPP_NUMBER"]
        tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))

        if recipient != numero_propio:
            return "ignored"

    if not numero_valido(sender):
        return "ignored"

    if sender == recipient:
        return "ignored"

    if not isinstance(provider_id, str) or not provider_id.strip():
        raise ValueError("ID de proveedor invalido")

    if wamid is not None:
        if not isinstance(wamid, str) or not wamid.strip():
            raise ValueError("WAMID invalido")

    texto = msg.get("text")

    if not isinstance(texto, dict):
        raise ValueError("Texto ausente")

    body = texto.get("body")

    if not isinstance(body, str) or not body.strip():
        raise ValueError("Contenido invalido")

    fecha = obtener_fecha(
        msg.get("sendTime") or evento.get("createTime")
    )

    cur.execute("""
        INSERT INTO ycloud_test.mensajes (
            tenant_id, wamid, ycloud_message_id,
            direccion, de, para, tipo,
            contenido, estado, timestamp
        )
        VALUES (
            %s, %s, %s,
            'inbound', %s, %s, 'text',
            %s, 'received', %s
        )
        ON CONFLICT DO NOTHING
        RETURNING id
    """, (
        tenant,
        wamid,
        provider_id,
        sender,
        recipient,
        Json({"body": body}),
        fecha
    ))

    row = cur.fetchone()

    if row is not None:
        mensaje_id = str(row[0])

        if revocar_consentimiento(
            cur, tenant, recipient, sender, body
        ):
            cur.execute("SAVEPOINT confirmar_baja")

            try:
                completar_respuesta_fija(
                    cur,
                    tenant,
                    mensaje_id,
                    "Hemos desactivado tus recordatorios "
                    "autom\u00e1ticos. Tus citas programadas "
                    "permanecen vigentes."
                )

            except Exception as exc:
                cur.execute(
                    "ROLLBACK TO SAVEPOINT confirmar_baja"
                )

                logger.warning(
                    "Confirmacion de baja no encolada: %s",
                    type(exc).__name__
                )

            finally:
                cur.execute(
                    "RELEASE SAVEPOINT confirmar_baja"
                )

            return "processed"

        respuesta_fija = None

        if not multicliente:
            respuesta_fija = encolar_respuesta(
                cur, mensaje_id
            )

        if respuesta_fija is None:
            encolar_inteligente(
                cur, mensaje_id
            )

    return "processed"


def procesar_siguiente(event_id=None):

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                SELECT event_id, event_type, payload
                FROM ycloud_test.webhook_events
                WHERE estado = 'pending'
                  AND proximo_intento <= NOW()
                  AND intentos < 3
                  AND (%s::text IS NULL OR event_id = %s)
                ORDER BY recibido_en
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            """, (event_id, event_id))

            row = cur.fetchone()

            if row is None:
                return None

            eid, tipo, payload = row

            cur.execute("SAVEPOINT procesar_evento")

            try:
                if tipo == "whatsapp.inbound_message.received":
                    estado = procesar_entrante(cur, payload)

                elif tipo == "whatsapp.smb.message.echoes":
                    estado = procesar_intervencion_humana(
                        cur, payload
                    )

                elif tipo == "whatsapp.message.updated":
                    estado = procesar_saliente(cur, payload)

                else:
                    estado = "ignored" 

                cur.execute("""
                    UPDATE ycloud_test.webhook_events
                    SET estado = %s,
                        intentos = intentos + 1,
                        procesado_en = NOW(),
                        ultimo_error = NULL
                    WHERE event_id = %s
                """, (estado, eid))

                cur.execute("RELEASE SAVEPOINT procesar_evento")

                return estado

            except Exception as exc:

                cur.execute(
                    "ROLLBACK TO SAVEPOINT procesar_evento"
                )

                cur.execute("""
                    UPDATE ycloud_test.webhook_events
                    SET intentos = intentos + 1,
                        estado = CASE
                            WHEN intentos + 1 >= 3
                                THEN 'failed'
                            ELSE 'pending'
                        END,
                        ultimo_error = %s,
                        proximo_intento = NOW()
                            + INTERVAL '15 seconds'
                    WHERE event_id = %s
                """, (type(exc).__name__, eid))

                logger.warning(
                    "Error procesando evento: %s",
                    type(exc).__name__
                )

                return "error"
