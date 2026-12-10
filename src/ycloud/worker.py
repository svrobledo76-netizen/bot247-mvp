import os
import asyncio
import logging
import time

from uuid import UUID
from contextlib import closing
from starlette.concurrency import run_in_threadpool

from .event_repository import conectar
from .event_processor import procesar_siguiente
from .auto_dispatch import despachar_respuesta
from .ai_runtime import procesar_siguiente_ia
from .ai_dispatch import despachar_respuesta_ia
from .ai_activation import configuracion_ia
from .ai_queue import recuperar_generaciones

logger = logging.getLogger("conecta.ycloud")

RETENTION_DAYS = 30
MAINTENANCE_SECONDS = 3600


def mantenimiento(cur, tenant):

    # Recuperar envios interrumpidos sin reenviarlos.
    cur.execute("""
        UPDATE ycloud_test.mensajes
        SET estado = 'uncertain',
            fecha_actualizacion = NOW()
        WHERE tenant_id = %s
          AND direccion = 'outbound'
          AND estado = 'sending'
          AND fecha_actualizacion <
              NOW() - INTERVAL '5 minutes'
    """, (tenant,))

    recuperados = cur.rowcount

    # Cerrar eventos antiguos que siguen pendientes.
    cur.execute("""
        UPDATE ycloud_test.webhook_events
        SET estado = 'failed',
            ultimo_error = 'RetentionExpired',
            procesado_en = NOW()
        WHERE estado IN ('pending', 'processing')
          AND recibido_en <
              NOW() - INTERVAL '1 day' * %s
    """, (RETENTION_DAYS,))

    # Eliminar payloads antiguos.
    # Conservar IDs y hashes para deduplicacion.
    cur.execute("""
        UPDATE ycloud_test.webhook_events
        SET payload = NULL
        WHERE payload IS NOT NULL
          AND recibido_en <
              NOW() - INTERVAL '1 day' * %s
          AND estado IN (
              'processed', 'failed', 'ignored'
          )
    """, (RETENTION_DAYS,))

    eliminados = cur.rowcount

    return recuperados, eliminados


def ejecutar_mantenimiento():

    tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:
            return mantenimiento(cur, tenant)


def mantenimiento_ia():

    config = configuracion_ia()

    if config is None:
        return []

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            return recuperar_generaciones(
                cur, config["tenant_id"]
            )


async def trabajador():

    ultimo_mantenimiento = None
    ultimo_mantenimiento_ia = None

    logger.info("Worker YCloud iniciado")

    try:
        while True:

            try:
                ahora = time.monotonic()

                if (
                    ultimo_mantenimiento is None
                    or ahora - ultimo_mantenimiento
                        >= MAINTENANCE_SECONDS
                ):
                    recuperados, eliminados = (
                        await run_in_threadpool(
                            ejecutar_mantenimiento
                        )
                    )

                    logger.info(
                        "Mantenimiento: "
                        "recuperados=%s payloads=%s",
                        recuperados, eliminados
                    )

                    ultimo_mantenimiento = ahora

                resultado = await run_in_threadpool(
                    procesar_siguiente
                )

                salida = await despachar_respuesta()

                generacion = None
                salida_ia = None

                if configuracion_ia() is not None:

                    if (
                        ultimo_mantenimiento_ia is None
                        or ahora - ultimo_mantenimiento_ia >= 60
                    ):

                        await run_in_threadpool(
                            mantenimiento_ia
                        )

                        ultimo_mantenimiento_ia = ahora

                    generacion = await run_in_threadpool(
                        procesar_siguiente_ia
                    )

                    salida_ia = await despachar_respuesta_ia()

                if all(
                    item is None
                    for item in (
                        resultado,
                        salida,
                        generacion,
                        salida_ia
                    )
                ):
                    await asyncio.sleep(2)

                elif resultado == "error":
                    await asyncio.sleep(1)

                else:
                    await asyncio.sleep(0.1)

            except asyncio.CancelledError:
                raise

            except Exception as exc:
                logger.error(
                    "Error worker YCloud: %s",
                    type(exc).__name__
                )

                await asyncio.sleep(5)

    finally:
        logger.info("Worker YCloud detenido")
