import os
import re
import uuid
import httpx

from contextlib import closing
from starlette.concurrency import run_in_threadpool

from .config import (
    BASE_URL,
    obtener_configuracion,
    numero_valido
)

from .event_repository import conectar
from .circuit_breaker import canal_bloqueado
from .reminder_consent import recordatorios_activos

from .ycloud_client import (
    YCloudError,
    extraer_error_proveedor
)


def construir_payload(
    sender, to, template_name,
    language, fecha, hora
):

    if not numero_valido(sender):
        raise ValueError("Emisor invalido")

    if not numero_valido(to) or sender == to:
        raise ValueError("Destinatario invalido")

    if not isinstance(template_name, str):
        raise ValueError("Plantilla invalida")

    if not re.fullmatch(
        r"[a-z0-9_]{1,512}", template_name
    ):
        raise ValueError("Nombre de plantilla invalido")

    if not isinstance(language, str):
        raise ValueError("Idioma invalido")

    if not re.fullmatch(
        r"[a-z]{2,3}(?:_[A-Z]{2})?", language
    ):
        raise ValueError("Idioma invalido")

    for value in (fecha, hora):

        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 50
            or "\n" in value
            or "\r" in value
        ):
            raise ValueError("Parametro invalido")

    return {
        "from": sender,
        "to": to,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {
                "code": language
            },
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {
                            "type": "text",
                            "text": fecha
                        },
                        {
                            "type": "text",
                            "text": hora
                        }
                    ]
                }
            ]
        }
    }


def envio_autorizado(
    mid, tenant_id, sender, to,
    template_name, language
):

    if not recordatorios_activos():
        return False

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            if canal_bloqueado(
                cur, tenant_id, sender
            ):
                return False

            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM ycloud_test.mensajes m
                    JOIN public.appointments a
                      ON a.id = m.appointment_id
                     AND a.tenant_id = m.tenant_id
                    JOIN public.tenant_settings s
                      ON s.tenant_id = m.tenant_id
                    JOIN public.whatsapp_channels c
                      ON c.tenant_id = m.tenant_id
                     AND c.phone_number = m.de
                    WHERE m.id = %s
                      AND m.tenant_id = %s
                      AND m.de = %s
                      AND m.para = %s
                      AND m.estado = 'sending'
                      AND m.direccion = 'outbound'
                      AND m.tipo = 'template'
                      AND m.purpose IN (
                          'reminder_24h',
                          'reminder_1h'
                      )
                      AND m.scheduled_at <= NOW()
                      AND m.expires_at > NOW()
                      AND a.status = 'confirmed'
                      AND NOT EXISTS (
                          SELECT 1
                          FROM public.appointment_operations o
                          WHERE o.tenant_id = a.tenant_id
                            AND o.appointment_id = a.id
                            AND o.operation = 'cancel'
                            AND o.status IN (
                                'processing',
                                'uncertain'
                            )
                      )
                      AND a.start_time > NOW()
                      AND a.start_time =
                          m.appointment_start
                      AND a.reminders_opt_in = true
                      AND a.reminders_consent_at
                          IS NOT NULL
                      AND a.google_event_id
                          IS NOT NULL
                      AND NOT EXISTS (
                          SELECT 1
                          FROM ycloud_test.webhook_events w
                          WHERE w.event_type =
                              'whatsapp.inbound_message.received'
                            AND w.estado IN (
                                'pending', 'processing'
                            )
                            AND w.payload
                                ->'whatsappInboundMessage'
                                ->>'from' = m.para
                            AND w.payload
                                ->'whatsappInboundMessage'
                                ->>'to' = m.de
                            AND regexp_replace(
                                lower(btrim(
                                    w.payload
                                    ->'whatsappInboundMessage'
                                    ->'text'
                                    ->>'body'
                                )),
                                '[[:space:]]+',
                                ' ',
                                'g'
                            ) = 'baja recordatorios'
                      )
                      AND a.whatsapp_customer_number =
                          m.para
                      AND a.whatsapp_business_number =
                          m.de
                      AND s.active = true
                      AND s.reminders_enabled = true
                      AND c.active = true
                      AND c.provider = 'ycloud'
                      AND m.contenido->>'template_name'
                          = %s
                      AND m.contenido->>'language'
                          = %s
                      AND s.reminder_template_language =
                          m.contenido->>'language'
                      AND CASE m.purpose
                          WHEN 'reminder_24h'
                          THEN s.reminder_template_24h
                          WHEN 'reminder_1h'
                          THEN s.reminder_template_1h
                      END =
                          m.contenido->>'template_name'
                )
            """, (
                mid,
                tenant_id,
                sender,
                to,
                template_name,
                language
            ))

            return bool(cur.fetchone()[0])


async def enviar_recordatorio(
    mid, tenant_id, sender, to,
    template_name, language,
    fecha, hora
):

    if not recordatorios_activos():
        raise ValueError("Recordatorios desactivados")

    if os.getenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "false"
    ).lower() != "true":
        raise ValueError("Enrutamiento desactivado")

    config = obtener_configuracion()

    payload = construir_payload(
        sender, to, template_name,
        language, fecha, hora
    )

    payload["externalId"] = (
        "contesta:" + str(uuid.UUID(str(mid)))
    )

    autorizado = await run_in_threadpool(
        envio_autorizado,
        mid, tenant_id, sender, to,
        template_name, language
    )

    if not autorizado:
        raise ValueError("Recordatorio no autorizado")

    if config["mode"] == "mock":

        return {
            "id": "mock-" + uuid.uuid4().hex,
            "status": "accepted",
            "simulated": True
        }

    if config["mode"] != "real":
        raise ValueError("Modo invalido")

    if to != config["test_recipient"]:

        if os.getenv(
            "YCLOUD_COMMERCIAL_ENABLED", "false"
        ).lower() != "true":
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
                BASE_URL +
                "/whatsapp/messages/sendDirectly",
                headers=headers,
                json=payload
            )

    except httpx.RequestError:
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

        if not isinstance(result, dict):
            raise ValueError("Respuesta invalida")

        if not result.get("id"):
            raise ValueError("ID ausente")

        return result

    except ValueError:
        raise YCloudError("uncertain") from None
