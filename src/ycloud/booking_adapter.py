from .human_takeover import intervencion_vigente
import os
from uuid import UUID
from .tenant_router import obtener_tenant

from .ai_memory import obtener_historial
from .config import numero_valido


def responder_reserva(
    tenant_id,
    mensaje_id,
    cliente,
    negocio,
    mensaje
):
    from booking_chat import handle_booking
    from booking_store import ensure_session

    tenant_id = str(UUID(str(tenant_id)))

    if (
        not numero_valido(cliente)
        or not numero_valido(negocio)
        or cliente == negocio
    ):
        raise ValueError("Numeros invalidos")

    if os.getenv("YCLOUD_TENANT_ROUTING_ENABLED", "false").lower() == "true":
        configuracion = obtener_tenant(negocio)

        if configuracion is None:
            return None

        if configuracion["tenant_id"] != tenant_id:
            return None

        if not configuracion["ai_enabled"]:
            return None

        if not configuracion["booking_enabled"]:
            return None

    sid = f"whatsapp:{tenant_id}:{negocio}:{cliente}"

    ensure_session(sid, tenant_id)

    historial = obtener_historial(
        tenant_id,
        mensaje_id,
        cliente,
        negocio
    )

    history = [
        {
            "role": item["role"],
            "parts": [{"text": item["content"]}]
        }
        for item in historial
    ]

    history.append({
        "role": "user",
        "parts": [{"text": mensaje}]
    })

    if intervencion_vigente(
        tenant_id, negocio, cliente, mensaje_id
    ):
        return None

    from .appointment_management import (
        responder_consulta,
        responder_cancelacion,
        responder_reprogramacion
    )

    reprogramacion = responder_reprogramacion(
        tenant_id, negocio, cliente, mensaje_id, mensaje
    )
    if reprogramacion is not None:
        return {"answer": reprogramacion, "sources": ["booking:rescheduling"]}

    cancelacion = responder_cancelacion(
        tenant_id,
        negocio,
        cliente,
        mensaje_id,
        mensaje
    )

    if cancelacion is not None:
        return {
            "answer": cancelacion,
            "sources": ["booking:cancellation"]
        }

    consulta = responder_consulta(
        tenant_id, negocio, cliente, mensaje
    )

    if consulta is not None:
        return {
            "answer": consulta,
            "sources": ["booking:management"]
        }

    respuesta = handle_booking(
        mensaje,
        history,
        {},
        sid,
        tenant_id=tenant_id,
        source_message_id=mensaje_id
    )

    if respuesta is None:
        return None

    return {
        "answer": respuesta,
        "sources": ["booking:engine"]
    }
