import os
from uuid import UUID
from datetime import datetime, timezone

from psycopg2.extras import Json
from .circuit_breaker import canal_bloqueado, entrada_admitida
from .config import obtener_configuracion, numero_valido


RESPUESTA = (
    "\u00a1Hola! Soy Contesta, tu asistente virtual. "
    "Estoy disponible para atender tus consultas "
    "y ayudarte a reservar una cita. "
    "\u00bfEn qu\u00e9 puedo ayudarte?"
)


def automatizacion_activa():
    return (
        os.getenv("YCLOUD_AUTO_REPLY_ENABLED", "false")
        .lower() == "true"
    )


def fecha_activacion():

    value = os.getenv("YCLOUD_AUTO_REPLY_SINCE", "")

    if not value:
        raise ValueError("Fecha de activacion ausente")

    fecha = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )

    if fecha.tzinfo is None:
        raise ValueError("Fecha sin zona horaria")

    return fecha


def generar_respuesta(body):

    if not isinstance(body, str):
        return None

    if body.strip().casefold() != "hola contesta":
        return None

    return RESPUESTA


def encolar_respuesta(cur, inbound_id):

    if not automatizacion_activa():
        return None

    config = obtener_configuracion()

    recipient = config["test_recipient"]
    sender = config["number"]
    tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))

    if not numero_valido(recipient):
        raise ValueError("Destinatario no configurado")

    if not numero_valido(sender) or sender == recipient:
        raise ValueError("Emisor invalido")

    if canal_bloqueado(cur, tenant, sender):
        return None

    if not entrada_admitida(cur, tenant, sender, inbound_id):
        return None

    desde = fecha_activacion()

    cur.execute("""
        SELECT contenido->>'body'
        FROM ycloud_test.mensajes
        WHERE id = %s
          AND tenant_id = %s
          AND direccion = 'inbound'
          AND estado = 'received'
          AND tipo = 'text'
          AND de = %s
          AND para = %s
          AND timestamp >= %s
          AND timestamp > NOW() - INTERVAL '24 hours'
          AND timestamp <= NOW()
    """, (
        inbound_id,
        tenant,
        recipient,
        sender,
        desde
    ))

    row = cur.fetchone()

    if row is None:
        return None

    respuesta = generar_respuesta(row[0])

    if respuesta is None:
        return None

    cur.execute("""
        INSERT INTO ycloud_test.mensajes (
            tenant_id, direccion,
            de, para, tipo,
            contenido, estado, respuesta_a
        )
        VALUES (
            %s, 'outbound',
            %s, %s, 'text',
            %s, 'pending', %s
        )
        ON CONFLICT (respuesta_a)
        WHERE respuesta_a IS NOT NULL
        DO NOTHING
        RETURNING id
    """, (
        tenant,
        sender,
        recipient,
        Json({"body": respuesta}),
        inbound_id
    ))

    result = cur.fetchone()

    return str(result[0]) if result else None
