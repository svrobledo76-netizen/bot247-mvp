import os
from .booking_config import mensaje_admitido
from contextlib import closing

from .event_repository import conectar
from .ai_activation import (
    configuracion_ia,
    configuracion_individual
)
from .ai_processor import (
    procesar_generacion,
    PREGUNTAS_DEMO
)
from .ai_queue import MAX_INTENTOS


def buscar_generacion_pendiente(cur, config, mensaje_id=None):

    cur.execute("""
        SELECT m.id, m.contenido->>'body'
        FROM ycloud_test.generaciones g
        JOIN ycloud_test.mensajes m
          ON m.id = g.mensaje_entrada_id
         AND m.tenant_id = g.tenant_id
        WHERE g.tenant_id = %s
          AND g.estado = 'pending'
          AND g.intentos < %s
          AND g.proximo_intento <= NOW()
          AND m.direccion = 'inbound'
          AND m.estado = 'received'
          AND m.tipo = 'text'
          AND m.de = %s
          AND m.para = %s
          AND m.timestamp >= %s
          AND m.timestamp <= NOW()
          AND m.timestamp >
              NOW() - INTERVAL '24 hours'
          AND (
              %s::uuid IS NULL
              OR m.id = %s::uuid
          )
          AND NOT EXISTS (
              SELECT 1
              FROM ycloud_test.generaciones anterior
              JOIN ycloud_test.mensajes entrada
                ON entrada.id =
                   anterior.mensaje_entrada_id
               AND entrada.tenant_id =
                   anterior.tenant_id
              WHERE anterior.tenant_id = g.tenant_id
                AND anterior.id <> g.id
                AND anterior.estado IN (
                    'pending', 'processing'
                )
                AND entrada.de = m.de
                AND entrada.para = m.para
                AND entrada.timestamp >= %s
                AND entrada.timestamp >
                    NOW() - INTERVAL '24 hours'
                AND (entrada.timestamp, entrada.id)
                    < (m.timestamp, m.id)
          )
        ORDER BY m.timestamp, m.id
    """, (
        config["tenant_id"],
        MAX_INTENTOS,
        config["cliente"],
        config["negocio"],
        config["desde"],
        mensaje_id,
        mensaje_id,
        config["desde"]
    ))

    for mid, body in cur.fetchall():

        if (
            isinstance(body, str)
            and mensaje_admitido(
                body, PREGUNTAS_DEMO,
                multicliente=os.getenv(
                    "YCLOUD_TENANT_ROUTING_ENABLED", "false"
                ).lower() == "true"
            )
        ):
            return str(mid)

    return None


def procesar_siguiente_ia(
    mensaje_id=None,
    responder=None,
    *,
    config_individual=None
):

    config = (
        configuracion_ia()
        if config_individual is None
        else config_individual
    )

    if config is None:
        return None

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            mid = buscar_generacion_pendiente(
                cur, config, mensaje_id
            )

    if mid is None:
        return None

    if config_individual is not None:
        if not validar_configuracion(config):
            return None

    elif configuracion_ia() != config:
        return None

    return procesar_generacion(
        config["tenant_id"],
        mid,
        config["cliente"],
        config["negocio"],
        responder=responder
    )


def validar_configuracion(config):

    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            return configuracion_individual(
                cur,
                config["tenant_id"],
                config["negocio"],
                config["cliente"]
            ) == config
