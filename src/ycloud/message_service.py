import os
from uuid import UUID
from contextlib import closing

from psycopg2.extras import Json

from .config import (
    obtener_configuracion,
    numero_valido
)

from .event_repository import conectar

from .ycloud_client import (
    enviar_mensaje_whatsapp,
    YCloudError
)


def registrar_salida(to, body):

    config = obtener_configuracion()
    sender = config["number"]
    tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))

    if not numero_valido(to) or not numero_valido(sender):
        raise ValueError("Numero invalido")

    if to == sender:
        raise ValueError("Destinatario invalido")

    if not isinstance(body, str):
        raise ValueError("Contenido invalido")

    if not body.strip() or len(body) > 4096:
        raise ValueError("Longitud invalida")

    if config["mode"] == "real":
        if to != config["test_recipient"]:
            raise ValueError("Destinatario no autorizado")

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                INSERT INTO ycloud_test.mensajes (
                    tenant_id, direccion, de, para,
                    tipo, contenido, estado
                )
                VALUES (
                    %s, 'outbound', %s, %s,
                    'text', %s, 'pending'
                )
                RETURNING id
            """, (
                tenant,
                sender,
                to,
                Json({"body": body})
            ))

            return str(cur.fetchone()[0])


def marcar_sending(mid):

    tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                UPDATE ycloud_test.mensajes
                SET estado = 'sending',
                    fecha_actualizacion = NOW()
                WHERE id = %s
                  AND tenant_id = %s
                  AND direccion = 'outbound'
                  AND estado = 'pending'
                RETURNING para, contenido
            """, (mid, tenant))

            row = cur.fetchone()

            if row is None:
                raise RuntimeError("Envio no disponible")

            return row[0], row[1]["body"]


def finalizar_salida(mid, estado,
                     provider_id=None, wamid=None):

    tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                UPDATE ycloud_test.mensajes
                SET estado = %s,
                    ycloud_message_id = %s,
                    wamid = %s,
                    fecha_actualizacion = NOW()
                WHERE id = %s
                  AND tenant_id = %s
                  AND estado = 'sending'
            """, (
                estado,
                provider_id,
                wamid,
                mid,
                tenant
            ))

            if cur.rowcount != 1:
                raise RuntimeError("Estado de envio invalido")


async def enviar_registrado(mid):

    from starlette.concurrency import run_in_threadpool

    to, body = await run_in_threadpool(
        marcar_sending, mid
    )

    try:
        result = await enviar_mensaje_whatsapp(to, body)

    except YCloudError as exc:

        estado = (
            "failed"
            if exc.estado == "rejected"
            else "uncertain"
        )

        await run_in_threadpool(
            finalizar_salida, mid, estado
        )

        return {"id": mid, "estado": estado}

    except ValueError:

        await run_in_threadpool(
            finalizar_salida, mid, "failed"
        )

        return {"id": mid, "estado": "failed"}

    except Exception:

        await run_in_threadpool(
            finalizar_salida, mid, "uncertain"
        )

        return {"id": mid, "estado": "uncertain"}

    estado = result.get("status")
    provider_id = result.get("id")
    wamid = result.get("wamid")

    if estado not in (
        "accepted", "sent", "delivered",
        "read", "failed"
    ):
        estado = "uncertain"

    if not isinstance(provider_id, str) or not provider_id:
        provider_id = None
        estado = "uncertain"

    if wamid is not None and (
        not isinstance(wamid, str) or not wamid
    ):
        wamid = None
        estado = "uncertain"

    await run_in_threadpool(
        finalizar_salida,
        mid,
        estado,
        provider_id,
        wamid
    )

    return {
        "id": mid,
        "estado": estado,
        "simulated": result.get("simulated", False)
    }
