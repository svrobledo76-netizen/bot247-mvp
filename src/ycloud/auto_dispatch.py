from .human_takeover import ia_pausada
import os
from uuid import UUID
from contextlib import closing

from starlette.concurrency import run_in_threadpool

from .config import obtener_configuracion, numero_valido
from .event_repository import conectar
from .circuit_breaker import canal_bloqueado
from .message_service import enviar_registrado

from .auto_reply import (
    automatizacion_activa,
    fecha_activacion
)


def seleccionar_respuesta(cur):

    if not automatizacion_activa():
        return None

    config = obtener_configuracion()

    tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))
    recipient = config["test_recipient"]
    sender = config["number"]

    if not numero_valido(recipient):
        raise ValueError("Destinatario invalido")

    if not numero_valido(sender) or sender == recipient:
        raise ValueError("Emisor invalido")

    if ia_pausada(cur, tenant, sender, recipient):
        return None

    if canal_bloqueado(cur, tenant, sender):
        return None

    cur.execute("""
        SELECT salida.id
        FROM ycloud_test.mensajes AS salida
        JOIN ycloud_test.mensajes AS entrada
          ON entrada.id = salida.respuesta_a
        WHERE salida.tenant_id = %s
          AND entrada.tenant_id = salida.tenant_id
          AND salida.direccion = 'outbound'
          AND salida.estado = 'pending'
          AND salida.purpose = 'conversation'
          AND salida.tipo = 'text'
          AND salida.de = %s
          AND salida.para = %s
          AND entrada.direccion = 'inbound'
          AND entrada.estado = 'received'
          AND entrada.de = salida.para
          AND entrada.para = salida.de
          AND entrada.timestamp >= %s
          AND entrada.timestamp <= NOW()
          AND entrada.timestamp >
              NOW() - INTERVAL '24 hours'
        AND NOT EXISTS (
            SELECT 1
            FROM ycloud_test.generaciones g
            WHERE g.mensaje_entrada_id = entrada.id
        )
        ORDER BY salida.timestamp
        LIMIT 1
    """, (
        tenant,
        sender,
        recipient,
        fecha_activacion()
    ))

    row = cur.fetchone()

    return str(row[0]) if row else None


def buscar_respuesta():

    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            return seleccionar_respuesta(cur)


async def despachar_respuesta():

    if not automatizacion_activa():
        return None

    mid = await run_in_threadpool(buscar_respuesta)

    if mid is None:
        return None

    if not automatizacion_activa():
        return None

    confirmado = await run_in_threadpool(buscar_respuesta)

    if confirmado != mid:
        return None

    try:
        return await enviar_registrado(mid)

    except RuntimeError:
        # No repetir automaticamente un envio ambiguo.
        # El mantenimiento recupera envios interrumpidos.
        raise
