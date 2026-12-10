import uuid
import re
import httpx

from .config import (
    BASE_URL,
    obtener_configuracion,
    numero_valido
)


class YCloudError(Exception):

    def __init__(
        self,
        estado,
        http_status=None,
        provider_error_code=None,
        provider_request_id=None,
        provider_fbtrace_id=None,
        provider_api_code=None
    ):
        self.estado = estado
        self.http_status = http_status
        self.provider_error_code = provider_error_code
        self.provider_request_id = provider_request_id
        self.provider_fbtrace_id = provider_fbtrace_id
        self.provider_api_code = provider_api_code

        super().__init__(estado)


def identificador_seguro(value):

    if isinstance(value, bool):
        return None

    if not isinstance(value, (str, int)):
        return None

    value = str(value)

    if not re.fullmatch(
        r"[A-Za-z0-9_.:-]{1,128}", value
    ):
        return None

    return value


def extraer_error_proveedor(response):

    resultado = {
        "provider_error_code": None,
        "provider_request_id": None,
        "provider_fbtrace_id": None,
        "provider_api_code": None
    }

    try:
        data = response.json()
    except ValueError:
        return resultado

    if not isinstance(data, dict):
        return resultado

    error = data.get("error")

    if not isinstance(error, dict):
        return resultado

    meta = error.get("whatsappApiError")

    if not isinstance(meta, dict):
        meta = {}

    resultado.update({
        "provider_error_code":
            identificador_seguro(meta.get("code")),

        "provider_request_id":
            identificador_seguro(error.get("requestId")),

        "provider_fbtrace_id":
            identificador_seguro(meta.get("fbtrace_id")),

        "provider_api_code":
            identificador_seguro(error.get("code"))
    })

    return resultado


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
            estado,
            response.status_code,
            **extraer_error_proveedor(response)
        )

    try:
        result = response.json()

        if not isinstance(result, dict) or not result.get("id"):
            raise ValueError("Respuesta incompleta")

        return result

    except ValueError:
        raise YCloudError("uncertain") from None
