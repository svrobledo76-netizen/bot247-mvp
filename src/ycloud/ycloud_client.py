import uuid
import httpx

from .config import (
    BASE_URL,
    obtener_configuracion,
    numero_valido
)


class YCloudError(Exception):

    def __init__(self, estado, http_status=None):
        self.estado = estado
        self.http_status = http_status
        super().__init__(estado)


async def enviar_mensaje_whatsapp(to, body):
    config = obtener_configuracion()

    if not numero_valido(to):
        raise ValueError("Destinatario invalido")

    if not isinstance(body, str):
        raise ValueError("Mensaje invalido")

    if not body.strip() or len(body) > 4096:
        raise ValueError("Longitud de mensaje invalida")

    sender = config["number"]

    if not numero_valido(sender):
        raise ValueError("Numero emisor invalido")

    if sender == to:
        raise ValueError("Emisor y destinatario iguales")

    payload = {
        "from": sender,
        "to": to,
        "type": "text",
        "text": {"body": body}
    }

    # Simulacion sin llamadas externas.
    if config["mode"] == "mock":
        return {
            "id": "mock-" + uuid.uuid4().hex,
            "status": "accepted",
            "simulated": True
        }

    # Durante las pruebas reales solo se permite
    # un destinatario previamente autorizado.
    if to != config["test_recipient"]:
        raise ValueError("Destinatario no autorizado")

    if not config["api_key"]:
        raise ValueError("API Key no configurada")

    headers = {
        "X-API-Key": config["api_key"],
        "Accept": "application/json"
    }

    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            follow_redirects=False
        ) as client:

            response = await client.post(
                BASE_URL + "/whatsapp/messages/sendDirectly",
                headers=headers,
                json=payload
            )

    except httpx.RequestError:
        # No reenviar automaticamente: el resultado
        # del envio podria ser desconocido.
        raise YCloudError("uncertain") from None

    if not 200 <= response.status_code < 300:
        estado = (
            "uncertain"
            if response.status_code >= 500
            or response.status_code < 400
            else "rejected"
        )

        raise YCloudError(
            estado, response.status_code
        )

    try:
        result = response.json()

        if not isinstance(result, dict) or not result.get("id"):
            raise ValueError("Respuesta incompleta")

        return result

    except ValueError:
        raise YCloudError("uncertain") from None
