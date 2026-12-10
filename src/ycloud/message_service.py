import asyncio
import os
from uuid import UUID
from contextlib import closing

from psycopg2.extras import Json

from .config import (
    obtener_configuracion,
    numero_valido
)

from .event_repository import conectar

from .circuit_breaker import (
    canal_bloqueado,
    registrar_bloqueo
)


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
    sender = obtener_configuracion()["number"]

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            # Serialize reservations across PostgreSQL connections. The
            # transaction lock is released on commit; the durable sending
            # state then prevents another reservation until finalization.
            cur.execute("""
                SELECT pg_try_advisory_xact_lock(
                    hashtextextended(%s, 0)
                )
            """, ('ycloud:send:' + tenant + ':' + sender,))
            if not cur.fetchone()[0]:
                return None

            if canal_bloqueado(cur, tenant, sender):
                return None

            cur.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM ycloud_test.mensajes
                    WHERE tenant_id = %s AND de = %s
                      AND direccion = 'outbound'
                      AND estado = 'sending'
                )
            """, (tenant, sender))
            if cur.fetchone()[0]:
                return None

            cur.execute("""
                UPDATE ycloud_test.mensajes AS m
                SET estado = 'sending',
                    fecha_actualizacion = NOW()
                WHERE m.id = %s
                  AND m.tenant_id = %s
                  AND m.direccion = 'outbound'
                  AND m.estado = 'pending'
                  AND m.de = %s
                  AND NOT EXISTS (
                      SELECT 1
                      FROM ycloud_test.channel_blocks b
                      WHERE b.tenant_id = m.tenant_id
                        AND b.phone_number = m.de
                        AND b.status = 'OPEN'
                  )
                RETURNING m.para, m.contenido
            """, (mid, tenant, sender))

            row = cur.fetchone()

            if row is None:

                if canal_bloqueado(cur, tenant, sender):
                    return None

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


def finalizar_error_proveedor(mid, exc):

    tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))

    estado = (
        "failed"
        if exc.estado == "rejected"
        else "uncertain"
    )

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                UPDATE ycloud_test.mensajes
                SET estado = %s,
                    provider_error_code = %s,
                    provider_request_id = %s,
                    provider_http_status = %s,
                    provider_fbtrace_id = %s,
                    provider_api_code = %s,
                    fecha_actualizacion = NOW()
                WHERE id = %s
                  AND tenant_id = %s
                  AND direccion = 'outbound'
                  AND estado = 'sending'
                RETURNING de
            """, (
                estado,
                exc.provider_error_code,
                exc.provider_request_id,
                exc.http_status,
                exc.provider_fbtrace_id,
                exc.provider_api_code,
                mid,
                tenant
            ))

            row = cur.fetchone()

            if row is None:
                raise RuntimeError(
                    "Estado de envio invalido"
                )

            registrar_bloqueo(
                cur,
                tenant,
                row[0],
                exc.provider_error_code,
                exc.provider_request_id
            )

    return estado


async def enviar_registrado(mid):

    from starlette.concurrency import run_in_threadpool

    reserva = await run_in_threadpool(
        marcar_sending, mid
    )

    if reserva is None:
        return None

    to, body = reserva

    try:
        # Bound the complete request well below the five-minute recovery limit.
        result = await asyncio.wait_for(
            enviar_mensaje_whatsapp(to, body), timeout=60
        )

    except YCloudError as exc:

        estado = await run_in_threadpool(
            finalizar_error_proveedor,
            mid,
            exc
        )

        return {
            "id": mid,
            "estado": estado
        }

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
