from .human_takeover import mensaje_intervenido
from .booking_config import mensaje_admitido, reservas_activas
import os

from uuid import UUID
from datetime import datetime

from .config import (
    obtener_configuracion,
    numero_valido
)

from .ai_queue import encolar_generacion
from .tenant_router import resolver_tenant
from .circuit_breaker import canal_bloqueado, entrada_admitida
from .ai_processor import PREGUNTAS_DEMO


TENANT_DEMO = "4899db16-edfa-476b-bf7e-270f58ca4cf9"


TENANT_BOOKING_DEMO = "db35eb18-9644-4377-9f0e-81cd8479ce39"


def inteligencia_activa():

    return (
        os.getenv(
            "YCLOUD_AI_ENABLED", "false"
        ).lower() == "true"
    )


def configuracion_ia():

    if not inteligencia_activa():
        return None

    try:

        config = obtener_configuracion()

        tenant = str(UUID(
            os.environ["YCLOUD_TENANT_ID"]
        ))

        cliente = config["test_recipient"]
        negocio = config["number"]

        desde = datetime.fromisoformat(
            os.environ["YCLOUD_AI_SINCE"]
            .replace("Z", "+00:00")
        )

        if (
            tenant != (
                TENANT_BOOKING_DEMO
                if reservas_activas()
                else TENANT_DEMO
            )
            or not numero_valido(cliente)
            or not numero_valido(negocio)
            or cliente == negocio
            or desde.tzinfo is None
        ):
            return None

        return {
            "tenant_id": tenant,
            "cliente": cliente,
            "negocio": negocio,
            "desde": desde
        }

    except (ValueError, KeyError, TypeError):
        return None


def encolar_inteligente(cur, mensaje_id):

    if os.getenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "false"
    ).lower() == "true":

        cur.execute("""
            SELECT tenant_id, para, de
            FROM ycloud_test.mensajes
            WHERE id = %s
              AND direccion = 'inbound'
              AND estado = 'received'
              AND tipo = 'text'
        """, (mensaje_id,))

        row = cur.fetchone()

        if row is None:
            return None

        config = configuracion_individual(
            cur, row[0], row[1], row[2]
        )

    else:
        config = configuracion_ia()

    if config is None:
        return None

    if os.getenv("YCLOUD_TENANT_ROUTING_ENABLED", "false").lower() == "true":
        negocio = resolver_tenant(cur, config["negocio"])

        if negocio is None:
            return None

        if negocio["tenant_id"] != config["tenant_id"]:
            return None

        if not negocio["ai_enabled"]:
            return None

    if mensaje_intervenido(
        cur,
        config["tenant_id"],
        config["negocio"],
        config["cliente"],
        mensaje_id
    ):
        return None

    if canal_bloqueado(
        cur,
        config["tenant_id"],
        config["negocio"]
    ):
        return None

    if not entrada_admitida(cur, config["tenant_id"], config["negocio"], mensaje_id):
        return None

    mensaje_id = str(UUID(str(mensaje_id)))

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
          AND timestamp <= NOW()
          AND timestamp >
              NOW() - INTERVAL '24 hours'
    """, (
        mensaje_id,
        config["tenant_id"],
        config["cliente"],
        config["negocio"],
        config["desde"]
    ))

    row = cur.fetchone()

    if not row or not isinstance(row[0], str):
        return None

    if not mensaje_admitido(
        row[0], PREGUNTAS_DEMO,
        multicliente=os.getenv(
            "YCLOUD_TENANT_ROUTING_ENABLED", "false"
        ).lower() == "true"
    ):
        return None

    return encolar_generacion(
        cur,
        config["tenant_id"],
        mensaje_id
    )


def configuracion_individual(cur, tenant_id, negocio, cliente):

    if not inteligencia_activa():
        return None

    if os.getenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "false"
    ).lower() != "true":
        return None

    try:
        tenant_id = str(UUID(str(tenant_id)))

        if (
            not numero_valido(cliente)
            or not numero_valido(negocio)
            or cliente == negocio
        ):
            return None

        datos = resolver_tenant(cur, negocio)

        if (
            datos is None
            or datos["tenant_id"] != tenant_id
            or not datos["ai_enabled"]
        ):
            return None

        desde = datetime.fromisoformat(
            os.environ["YCLOUD_AI_SINCE"]
            .replace("Z", "+00:00")
        )

        if desde.tzinfo is None:
            return None

        return {
            "tenant_id": tenant_id,
            "cliente": cliente,
            "negocio": negocio,
            "desde": desde
        }

    except (ValueError, KeyError, TypeError):
        return None
