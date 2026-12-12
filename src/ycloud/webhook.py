import os
import json
import logging

from fastapi import APIRouter, Request, HTTPException
from starlette.concurrency import run_in_threadpool

from .config import obtener_configuracion
from .signature import verificar_firma
from .event_repository import encolar_evento

router = APIRouter()
logger = logging.getLogger("conecta.ycloud")

EVENTOS = {
    "whatsapp.inbound_message.received",
    "whatsapp.message.updated",
    "whatsapp.smb.message.echoes"
}

MAX_BYTES = 262144


@router.post("/webhooks/ycloud")
async def recibir_webhook(request: Request):

    if os.getenv("YCLOUD_ENABLED", "false").lower() != "true":
        raise HTTPException(503, "YCloud desactivado")

    config = obtener_configuracion()

    if not config["secret"]:
        raise HTTPException(503, "Webhook sin configurar")

    buffer = bytearray()

    async for chunk in request.stream():
        if len(buffer) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Peticion demasiado grande")

        buffer.extend(chunk)

    raw = bytes(buffer)

    firma = request.headers.get("YCloud-Signature", "")

    if not verificar_firma(raw, firma, config["secret"]):
        raise HTTPException(401, "Firma invalida")

    try:
        evento = json.loads(raw)

        if not isinstance(evento, dict):
            raise ValueError()

        event_id = evento.get("id")
        event_type = evento.get("type")

        if (
            not isinstance(event_id, str)
            or not event_id.strip()
            or len(event_id) > 256
        ):
            raise ValueError()

        if (
            not isinstance(event_type, str)
            or not event_type.strip()
            or len(event_type) > 128
        ):
            raise ValueError()

    except (ValueError, TypeError, RecursionError):
        raise HTTPException(400, "Evento invalido")

    if event_type not in EVENTOS:
        return {"status": "ignored"}

    try:
        nuevo = await run_in_threadpool(
            encolar_evento, evento, raw
        )

    except Exception as exc:
        logger.error(
            "Error de persistencia: %s",
            type(exc).__name__
        )

        raise HTTPException(503, "Persistencia no disponible")

    # No registrar datos privados en logs.
    logger.info(
        "Evento YCloud: %s",
        "queued" if nuevo else "duplicate"
    )

    return {
        "status": "queued" if nuevo else "duplicate"
    }
