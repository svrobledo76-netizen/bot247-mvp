import os
import asyncio
import logging

from uuid import UUID
from contextlib import asynccontextmanager

from .config import obtener_configuracion, numero_valido
from .webhook import router
from .worker import trabajador
from .ai_activation import inteligencia_activa, configuracion_ia

logger = logging.getLogger("conecta.ycloud")


def instalar_ycloud(app):

    lifespan_original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan_ycloud(application):

        async with lifespan_original(application):

            task = None

            enabled = (
                os.getenv("YCLOUD_ENABLED", "false")
                .lower() == "true"
            )

            worker_enabled = (
                os.getenv("YCLOUD_WORKER_ENABLED", "false")
                .lower() == "true"
            )

            config = obtener_configuracion()

            if enabled and worker_enabled:

                UUID(os.environ["YCLOUD_TENANT_ID"])

                if not config["secret"]:
                    raise RuntimeError("Signing Secret ausente")

                if not numero_valido(config["number"]):
                    raise RuntimeError("Numero YCloud invalido")

                task = asyncio.create_task(trabajador())

                logger.info("Integracion YCloud iniciada")

            try:
                yield

            finally:

                if task is not None:
                    task.cancel()

                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

    app.include_router(router)
    app.router.lifespan_context = lifespan_ycloud

    @app.get("/health/ycloud")
    async def health_ycloud():

        return {
            "service": "YCloud",
            "ai_enabled": inteligencia_activa(),
            "ai_configured": configuracion_ia() is not None,
            "gemini_key_configured": bool(os.getenv("GEMINI_API_KEY")),
            "enabled": (
                os.getenv("YCLOUD_ENABLED", "false")
                .lower() == "true"
            ),
            "worker_enabled": (
                os.getenv("YCLOUD_WORKER_ENABLED", "false")
                .lower() == "true"
            ),
            "mode": obtener_configuracion()["mode"],
            "secret_configured": bool(
                obtener_configuracion()["secret"]
            )
        }
