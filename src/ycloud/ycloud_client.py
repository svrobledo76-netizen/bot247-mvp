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


async def enviar_mensaje_whatsapp(
    to, body, *, sender=None, tenant_id=None,
    external_id=None
):
    config = obtener_configuracion()

    if not numero_valido(to):
        raise ValueError("Destinatario invalido")

    if not isinstance(body, str):
        raise ValueError("Mensaje invalido")

    if not body.strip() or len(body) > 4096:
        raise ValueError("Longitud de mensaje invalida")

    if sender is None:
        if tenant_id is not None:
            raise ValueError("Emisor requerido")

        sender = config["number"]

    else:
        import os
        from uuid import UUID
        from starlette.concurrency import run_in_threadpool
        from .tenant_router import obtener_tenant

        if os.getenv(
            "YCLOUD_TENANT_ROUTING_ENABLED", "false"
        ).lower() != "true":
            raise ValueError("Enrutamiento desactivado")

        if tenant_id is None:
            raise ValueError("Tenant requerido")

        tenant_id = str(UUID(str(tenant_id)))

        negocio = await run_in_threadpool(
            obtener_tenant, sender
        )

        if (
            negocio is None
            or negocio["tenant_id"] != tenant_id
            or not negocio["ai_enabled"]
        ):
            raise ValueError("Emisor no autorizado")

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

    if external_id is not None:
        payload["externalId"] = (
            "contesta:" + str(uuid.UUID(str(external_id)))
        )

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

        import os

        if (
            tenant_id is None
            or os.getenv(
                "YCLOUD_COMMERCIAL_ENABLED", "false"
            ).lower() != "true"
        ):
            raise ValueError("Destinatario no autorizado")

        from contextlib import closing
        from .event_repository import conectar
        from .circuit_breaker import canal_bloqueado
        from .tenant_router import resolver_tenant
        from starlette.concurrency import run_in_threadpool

        def destinatario_autorizado():

            with closing(conectar()) as conn:
                with conn.cursor() as cur:

                    negocio = resolver_tenant(cur, sender)

                    if (
                        negocio is None
                        or negocio["tenant_id"] != tenant_id
                        or not negocio["ai_enabled"]
                    ):
                        return False

                    if canal_bloqueado(cur, tenant_id, sender):
                        return False

                    cur.execute("""
                        SELECT EXISTS (
                            SELECT 1
                            FROM ycloud_test.mensajes
                            WHERE tenant_id = %s
                              AND direccion = 'inbound'
                              AND estado = 'received'
                              AND de = %s
                              AND para = %s
                              AND timestamp >
                                  NOW() - INTERVAL '24 hours'
                              AND timestamp <= NOW()
                        )
                    """, (tenant_id, to, sender))

                    return bool(cur.fetchone()[0])

        autorizado = await run_in_threadpool(
            destinatario_autorizado
        )

        if not autorizado:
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
