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
from .ai_activation import (
    configuracion_ia,
    configuracion_individual
)
from .ai_queue import recuperar_generaciones
from .appointment_operations import recuperar_cancelaciones
from .appointment_rescheduling import recuperar_reprogramaciones
from .appointment_recovery import (
    recuperacion_activa,
    recuperar_citas,
    RECOVERY_INTERVAL
)

from .reminder_consent import recordatorios_activos
from .reminder_scheduler import mantenimiento_recordatorios
from .reminder_dispatch import despachar_recordatorio
from .reminder_sync import (
    sincronizar_citas_pendientes,
    SYNC_INTERVAL
)



logger = logging.getLogger("conecta.ycloud")

RETENTION_DAYS = 30
MAINTENANCE_SECONDS = 3600
RECOVERY_SECONDS = 60
REMINDER_MAINTENANCE_SECONDS = 60
REMINDER_DISPATCH_SECONDS = 5


def recuperar_envios(cur, tenant):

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

    return cur.rowcount


def tenants_recuperacion(cur):

    if os.getenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "false"
    ).lower() != "true":
        return [str(UUID(os.environ["YCLOUD_TENANT_ID"]))]

    cur.execute("""
        SELECT tenant_id
        FROM ycloud_test.mensajes
        WHERE estado = 'sending'
          AND direccion = 'outbound'
        UNION
        SELECT tenant_id
        FROM ycloud_test.generaciones
        WHERE estado = 'processing'
    """)

    return [str(row[0]) for row in cur.fetchall()]


def ejecutar_recuperacion():

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            return sum(
                recuperar_envios(cur, tenant)
                for tenant in tenants_recuperacion(cur)
            )


def mantenimiento(cur, tenant):

    recuperados = recuperar_envios(cur, tenant)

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

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            if os.getenv(
                "YCLOUD_TENANT_ROUTING_ENABLED", "false"
            ).lower() == "true":

                tenants = tenants_recuperacion(cur)

                recuperados = sum(
                    recuperar_envios(cur, tenant)
                    for tenant in tenants
                )

                cur.execute("""
                    UPDATE ycloud_test.webhook_events
                    SET estado = 'failed',
                        ultimo_error = 'RetentionExpired',
                        procesado_en = NOW()
                    WHERE estado IN ('pending', 'processing')
                      AND recibido_en <
                          NOW() - INTERVAL '1 day' * %s
                """, (RETENTION_DAYS,))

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

                return recuperados, cur.rowcount

            tenant = str(UUID(os.environ["YCLOUD_TENANT_ID"]))

            return mantenimiento(cur, tenant)


def mantenimiento_ia():

    if os.getenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "false"
    ).lower() == "true":

        recuperados = []

        with closing(conectar()) as conn:
            with conn, conn.cursor() as cur:

                for tenant in tenants_recuperacion(cur):
                    recuperados.extend(
                        recuperar_generaciones(cur, tenant)
                    )

        return recuperados

    config = configuracion_ia()

    if config is None:
        return []

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            return recuperar_generaciones(
                cur, config["tenant_id"]
            )


async def trabajador_recuperacion_citas():

    while True:
        tareas = []

        if recuperacion_activa():
            tareas.append(("Reservas", recuperar_citas))

        if os.getenv(
            "YCLOUD_APPOINTMENT_OPERATIONS_ENABLED",
            "false"
        ).lower() == "true":
            tareas.append(
                ("Cancelaciones", recuperar_cancelaciones)
            )

        tareas.append(
            ("Reprogramaciones", recuperar_reprogramaciones)
        )

        for nombre, recuperar in tareas:
            try:
                resultado = await run_in_threadpool(recuperar)

                if resultado:
                    logger.info(
                        "%s recuperadas=%s",
                        nombre, resultado
                    )

            except asyncio.CancelledError:
                raise

            except Exception as exc:
                logger.error(
                    "%s recovery error: %s",
                    nombre, type(exc).__name__
                )

        await asyncio.sleep(RECOVERY_INTERVAL)


def configuraciones_pendientes():

    configuraciones = []

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT DISTINCT
                    m.tenant_id, m.para, m.de
                FROM ycloud_test.generaciones g
                JOIN ycloud_test.mensajes m
                  ON m.id = g.mensaje_entrada_id
                 AND m.tenant_id = g.tenant_id
                WHERE m.direccion = 'inbound'
                  AND m.estado = 'received'
                  AND m.timestamp >
                      NOW() - INTERVAL '24 hours'
                  AND m.timestamp <= NOW()
                  AND (
                      g.estado = 'pending'
                      OR (
                          g.estado = 'completed'
                          AND EXISTS (
                              SELECT 1
                              FROM ycloud_test.mensajes s
                              WHERE s.respuesta_a = m.id
                                AND s.tenant_id = m.tenant_id
                                AND s.estado = 'pending'
                                AND s.direccion = 'outbound'
                          )
                      )
                  )
                ORDER BY m.tenant_id, m.para, m.de
            """)

            filas = cur.fetchall()

            for tenant, negocio, cliente in filas:

                config = configuracion_individual(
                    cur, tenant, negocio, cliente
                )

                if config is not None:
                    configuraciones.append(config)

    return configuraciones




async def trabajador_recordatorios():
    ultimo_mantenimiento_reminders = None
    ultimo_despacho_reminders = None
    ultima_sincronizacion_reminders = None

    while True:
        ahora = time.monotonic()

        if recordatorios_activos():

            try:

                if (
                    ultima_sincronizacion_reminders is None
                    or ahora - ultima_sincronizacion_reminders
                    >= SYNC_INTERVAL
                ):

                    ultima_sincronizacion_reminders = ahora

                    resumen_sync = await run_in_threadpool(
                        sincronizar_citas_pendientes
                    )

                    if resumen_sync["revisadas"]:
                        logger.info(
                            "Reminder sync: %s",
                            resumen_sync
                        )

                if (
                    ultimo_mantenimiento_reminders is None
                    or ahora - ultimo_mantenimiento_reminders
                    >= REMINDER_MAINTENANCE_SECONDS
                ):

                    ultimo_mantenimiento_reminders = ahora

                    await run_in_threadpool(
                        mantenimiento_recordatorios
                    )

                if (
                    ultimo_despacho_reminders is None
                    or ahora - ultimo_despacho_reminders
                    >= REMINDER_DISPATCH_SECONDS
                ):

                    ultimo_despacho_reminders = ahora

                    await despachar_recordatorio()

            except asyncio.CancelledError:
                raise

            except Exception as exc:

                logger.error(
                    "Reminder worker error: %s",
                    type(exc).__name__
                )

        await asyncio.sleep(2)


async def trabajador():

    ultimo_mantenimiento = None
    ultima_recuperacion = None
    ultimo_mantenimiento_ia = None

    logger.info("Worker YCloud iniciado")

    tarea_recuperacion = asyncio.create_task(
        trabajador_recuperacion_citas()
    )

    tarea_recordatorios = asyncio.create_task(
        trabajador_recordatorios()
    )

    try:
        while True:

            try:
                ahora = time.monotonic()

                if (
                    ultima_recuperacion is None
                    or ahora - ultima_recuperacion
                        >= RECOVERY_SECONDS
                ):

                    recuperados = await run_in_threadpool(
                        ejecutar_recuperacion
                    )

                    if recuperados:
                        logger.warning(
                            "Envios recuperados: %s",
                            recuperados
                        )

                    ultima_recuperacion = ahora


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

                inicio = time.perf_counter()
                resultado = await run_in_threadpool(
                    procesar_siguiente
                )
                if resultado is not None:
                    logger.info(
                        "PERF event_processing_ms=%.2f",
                        (time.perf_counter() - inicio) * 1000
                    )

                salida = None

                if os.getenv(
                    "YCLOUD_TENANT_ROUTING_ENABLED", "false"
                ).lower() != "true":
                    salida = await despachar_respuesta()

                generacion = None
                salida_ia = None

                multicliente = (
                    os.getenv(
                        "YCLOUD_TENANT_ROUTING_ENABLED",
                        "false"
                    ).lower() == "true"
                )

                if multicliente:

                    if (
                        ultimo_mantenimiento_ia is None
                        or ahora - ultimo_mantenimiento_ia >= 60
                    ):
                        await run_in_threadpool(
                            mantenimiento_ia
                        )

                        ultimo_mantenimiento_ia = ahora

                    configuraciones = await run_in_threadpool(
                        configuraciones_pendientes
                    )

                    for config in configuraciones:

                        g = await run_in_threadpool(
                            procesar_siguiente_ia,
                            config_individual=config
                        )

                        r = await despachar_respuesta_ia(
                            config_individual=config
                        )

                        if g is not None:
                            generacion = g

                        if r is not None:
                            salida_ia = r

                        await asyncio.sleep(0)

                elif configuracion_ia() is not None:

                    if (
                        ultimo_mantenimiento_ia is None
                        or ahora - ultimo_mantenimiento_ia >= 60
                    ):

                        await run_in_threadpool(
                            mantenimiento_ia
                        )

                        ultimo_mantenimiento_ia = ahora

                    inicio = time.perf_counter()
                    generacion = await run_in_threadpool(
                        procesar_siguiente_ia
                    )
                    if generacion is not None:
                        logger.info(
                            "PERF ai_generation_ms=%.2f",
                            (time.perf_counter() - inicio) * 1000
                        )

                    inicio = time.perf_counter()
                    salida_ia = await despachar_respuesta_ia()
                    if salida_ia is not None:
                        logger.info(
                            "PERF ai_dispatch_ms=%.2f",
                            (time.perf_counter() - inicio) * 1000
                        )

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
        tarea_recuperacion.cancel()
        tarea_recordatorios.cancel()

        await asyncio.gather(
            tarea_recuperacion,
            tarea_recordatorios,
            return_exceptions=True
        )

        logger.info("Worker YCloud detenido")
