from .human_takeover import ia_pausada
import os
from .booking_config import mensaje_admitido
from contextlib import closing

from starlette.concurrency import run_in_threadpool

from .event_repository import conectar
from .tenant_router import resolver_tenant
from .circuit_breaker import canal_bloqueado
from .ai_activation import (
    configuracion_ia,
    configuracion_individual
)
from .ai_processor import PREGUNTAS_DEMO
from .message_service import enviar_registrado


def seleccionar_respuesta_ia(
    cur, config, mensaje_id=None
):

    if os.getenv("YCLOUD_TENANT_ROUTING_ENABLED", "false").lower() == "true":
        negocio = resolver_tenant(cur, config["negocio"])

        if negocio is None:
            return None

        if negocio["tenant_id"] != config["tenant_id"]:
            return None

        if not negocio["ai_enabled"]:
            return None

    if ia_pausada(
        cur, config["tenant_id"],
        config["negocio"], config["cliente"]
    ):
        return None

    if canal_bloqueado(
        cur,
        config["tenant_id"],
        config["negocio"]
    ):
        return None

    cur.execute("""
        SELECT s.id, m.contenido->>'body'
        FROM ycloud_test.generaciones g
        JOIN ycloud_test.mensajes m
          ON m.id = g.mensaje_entrada_id
         AND m.tenant_id = g.tenant_id
        JOIN ycloud_test.mensajes s
          ON s.respuesta_a = m.id
         AND s.tenant_id = m.tenant_id
        WHERE g.tenant_id = %s
          AND g.estado = 'completed'
          AND m.direccion = 'inbound'
          AND m.estado = 'received'
          AND m.tipo = 'text'
          AND m.de = %s
          AND m.para = %s
          AND m.timestamp >= %s
          AND m.timestamp <= NOW()
          AND m.timestamp >
              NOW() - INTERVAL '24 hours'
          AND s.direccion = 'outbound'
          AND s.estado = 'pending'
          AND s.purpose = 'conversation'
          AND s.tipo = 'text'
          AND s.de = m.para
          AND s.para = m.de
          AND (
              %s::uuid IS NULL
              OR m.id = %s::uuid
          )
        ORDER BY m.timestamp, m.id
    """, (
        config["tenant_id"],
        config["cliente"],
        config["negocio"],
        config["desde"],
        mensaje_id,
        mensaje_id
    ))

    for salida_id, pregunta in cur.fetchall():

        if (
            isinstance(pregunta, str)
            and mensaje_admitido(
                pregunta, PREGUNTAS_DEMO,
                multicliente=os.getenv(
                    "YCLOUD_TENANT_ROUTING_ENABLED", "false"
                ).lower() == "true"
            )
        ):
            return str(salida_id)

    return None


def buscar_respuesta_ia(config, mensaje_id=None):

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            return seleccionar_respuesta_ia(
                cur, config, mensaje_id
            )


async def despachar_respuesta_ia(
    mensaje_id=None, *, config_individual=None
):

    config = (
        configuracion_ia()
        if config_individual is None
        else config_individual
    )

    if config is None:
        return None

    salida_id = await run_in_threadpool(
        buscar_respuesta_ia,
        config,
        mensaje_id
    )

    if salida_id is None:
        return None

    if config_individual is not None:
        if not await run_in_threadpool(
            validar_configuracion, config
        ):
            return None

    elif configuracion_ia() != config:
        return None

    confirmado = await run_in_threadpool(
        buscar_respuesta_ia,
        config,
        mensaje_id
    )

    if confirmado != salida_id:
        return None

    if config_individual is not None:
        if not await run_in_threadpool(
            validar_configuracion, config
        ):
            return None

    elif configuracion_ia() != config:
        return None

    if config_individual is not None:
        return await enviar_registrado(
            salida_id,
            tenant_id=config["tenant_id"],
            sender=config["negocio"]
        )

    return await enviar_registrado(salida_id)


def validar_configuracion(config):

    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            return configuracion_individual(
                cur,
                config["tenant_id"],
                config["negocio"],
                config["cliente"]
            ) == config
