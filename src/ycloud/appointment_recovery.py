
import os
import logging
from uuid import UUID
from contextlib import closing

from .event_repository import conectar

logger = logging.getLogger("conecta.ycloud")

RECOVERY_INTERVAL = 300
RECOVERY_LIMIT = 5

_ultimo_revisado = {}


def recuperacion_activa():
    return os.getenv(
        "YCLOUD_APPOINTMENT_RECOVERY_ENABLED", "false"
    ).lower() == "true"


def buscar_citas(tenant_id):
    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id
                FROM public.appointments
                WHERE tenant_id = %s
                  AND status IN ('pending', 'uncertain')
                  AND updated_at <
                      NOW() - INTERVAL '15 minutes'
                ORDER BY
                    CASE WHEN id > %s::uuid THEN 0 ELSE 1 END,
                    id
                LIMIT %s
            """, (
                tenant_id,
                _ultimo_revisado.get(
                    tenant_id,
                    "00000000-0000-0000-0000-000000000000"
                ),
                RECOVERY_LIMIT
            ))

            citas = [str(row[0]) for row in cur.fetchall()]

            if citas:
                _ultimo_revisado[tenant_id] = citas[-1]

            return citas


def negocios_con_citas_pendientes():

    if os.getenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "false"
    ).lower() != "true":
        return [str(UUID(os.environ["YCLOUD_TENANT_ID"]))]

    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT a.tenant_id
                FROM public.appointments a
                WHERE a.status IN ('pending', 'uncertain')
                  AND a.updated_at <
                      NOW() - INTERVAL '15 minutes'
                ORDER BY a.tenant_id
            """)

            return [str(row[0]) for row in cur.fetchall()]


def recuperar_citas():
    resumen = {
        "detected": 0,
        "confirmed": 0,
        "review": 0,
        "errors": 0
    }

    if not recuperacion_activa():
        return resumen

    from calendar_manager import reconcile_appointment

    for tenant in negocios_con_citas_pendientes():

        citas = buscar_citas(tenant)

        resumen["detected"] += len(citas)

        for appointment_id in citas:
            try:
                resultado = reconcile_appointment(
                    tenant, appointment_id
                )

                if resultado.get("status") == "confirmed":
                    resumen["confirmed"] += 1
                else:
                    resumen["review"] += 1

            except Exception as exc:
                resumen["errors"] += 1
                logger.warning(
                    "Appointment recovery error: %s",
                    type(exc).__name__
                )

    if resumen["detected"]:
        logger.info(
            "APPOINTMENT_RECOVERY detected=%s confirmed=%s review=%s errors=%s",
            resumen["detected"],
            resumen["confirmed"],
            resumen["review"],
            resumen["errors"]
        )

    return resumen
