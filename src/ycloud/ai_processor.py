from .human_takeover import mensaje_intervenido, intervencion_vigente
import os
from .booking_config import mensaje_admitido, reservas_activas
from contextlib import closing
from uuid import UUID

from .event_repository import conectar
from .circuit_breaker import canal_bloqueado, entrada_admitida
from .ai_memory import obtener_historial
from .ai_context import contextualizar_pregunta
from .config import numero_valido

from .ai_queue import (
    reservar_generacion,
    completar_generacion,
    fallar_generacion
)


PREGUNTAS_DEMO = {
    "cuanto cuesta una limpieza dental?",
    "cuanto cuesta una consulta dental?",
    "que dias y en que horarios atienden?",
    "cuanto cuesta una cirugia de implantes dentales?",
    "cuanto cuesta?",
    "cual es el precio?",
    "y la consulta?",
    "y la limpieza?",
    "me interesa una limpieza dental.",
    "me interesa una consulta dental.",
    "cuanto tiempo tarda?", "¿cuánto tiempo tarda?", "cuanto dura?",
    "¿cuánto cuesta?", "¿y la consulta?", "¿y la limpieza?",
    "y los implantes?", "¿y los implantes?"
}


def procesar_generacion(
    tenant_id,
    mensaje_id,
    cliente_autorizado,
    numero_negocio,
    responder=None
):

    tenant_id = str(UUID(str(tenant_id)))
    mensaje_id = str(UUID(str(mensaje_id)))

    if (
        not numero_valido(cliente_autorizado)
        or not numero_valido(numero_negocio)
        or cliente_autorizado == numero_negocio
    ):
        raise ValueError("Numeros invalidos")

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                SELECT contenido->>'body'
                FROM ycloud_test.mensajes
                WHERE id = %s
                  AND tenant_id = %s
                  AND direccion = 'inbound'
                  AND estado = 'received'
                  AND tipo = 'text'
                  AND de = %s
                  AND para = %s
            """, (
                mensaje_id,
                tenant_id,
                cliente_autorizado,
                numero_negocio
            ))

            row = cur.fetchone()

            if not row or not isinstance(row[0], str):
                return None

            multicliente = (
                os.getenv(
                    "YCLOUD_TENANT_ROUTING_ENABLED", "false"
                ).lower() == "true"
            )

            permite_reservas = reservas_activas()

            if multicliente:
                from .tenant_router import resolver_tenant

                negocio = resolver_tenant(cur, numero_negocio)

                if (
                    negocio is None
                    or negocio["tenant_id"] != tenant_id
                    or not negocio["ai_enabled"]
                ):
                    return None

                permite_reservas = (
                    permite_reservas
                    and negocio["booking_enabled"]
                )

            pregunta = row[0].strip()

            if not mensaje_admitido(
                pregunta, PREGUNTAS_DEMO,
                multicliente=multicliente
            ):
                return None

            if canal_bloqueado(
                cur, tenant_id, numero_negocio
            ):
                return None

            if not entrada_admitida(cur, tenant_id, numero_negocio, mensaje_id):
                return None

            if mensaje_intervenido(
                cur, tenant_id, numero_negocio,
                cliente_autorizado, mensaje_id
            ):
                return None

            job = reservar_generacion(
                cur, tenant_id, mensaje_id
            )

            if job is None:
                return None

            # Local catalog/state resolution needs no external API. Keep it
            # in the reservation transaction, with a savepoint for failures.
            if responder is None:
                from .conversation_state import interpretar, resolver, guardar_contexto
                tipo, _ = interpretar(pregunta)
                from .appointment_management import solicita_consulta

                ruta_directa = (
                    tipo is not None
                    and not (
                        permite_reservas
                        and solicita_consulta(pregunta)
                    )
                )

                if ruta_directa and permite_reservas:
                    from booking_store import session_digest
                    from .ai_context import normalizar

                    sid = (
                        f"whatsapp:{tenant_id}:"
                        f"{numero_negocio}:{cliente_autorizado}"
                    )

                    cur.execute(
                        "SELECT EXISTS ("
                        "SELECT 1 FROM public.pending_proposals "
                        "WHERE session_hash = %s AND tenant_id = %s"
                        ")",
                        (session_digest(sid), tenant_id)
                    )

                    ruta_directa = (
                        not cur.fetchone()[0]
                        and not normalizar(pregunta).startswith("me interesa")
                    )

                if ruta_directa:
                    cur.execute("SAVEPOINT respuesta_directa")
                    try:
                        resultado, servicio = resolver(
                            cur, tenant_id, numero_negocio,
                            cliente_autorizado, mensaje_id, pregunta
                        )
                        respuesta = resultado.get("answer")
                        if (not isinstance(respuesta, str) or not respuesta.strip()
                                or len(respuesta.strip()) > 4096
                                or not resultado.get("sources")):
                            raise ValueError("Respuesta invalida")
                        if not entrada_admitida(cur, tenant_id, numero_negocio, mensaje_id):
                            cur.execute("ROLLBACK TO SAVEPOINT respuesta_directa")
                            return {"estado": "lease_lost", "generacion_id": job["id"]}
                        salida_id = completar_generacion(cur, job, respuesta)
                        if salida_id:
                            guardar_contexto(cur, tenant_id, numero_negocio,
                                             cliente_autorizado, mensaje_id, servicio)
                        cur.execute("RELEASE SAVEPOINT respuesta_directa")
                        return {"estado": "completed" if salida_id else "lease_lost",
                                "generacion_id": job["id"], "salida_id": salida_id}
                    except Exception as exc:
                        cur.execute("ROLLBACK TO SAVEPOINT respuesta_directa")
                        cur.execute("RELEASE SAVEPOINT respuesta_directa")
                        error = ("invalid_response" if isinstance(exc, ValueError)
                                 else "timeout" if isinstance(exc, TimeoutError)
                                 else "internal_error")
                        estado = fallar_generacion(cur, job, error)
                        return {"estado": estado or "lease_lost", "generacion_id": job["id"]}

    # La transaccion anterior ya termino.
    # No mantenemos abierta la conexion durante Gemini.

    if intervencion_vigente(
        tenant_id, numero_negocio,
        cliente_autorizado, mensaje_id
    ):
        return {
            "estado": "lease_lost",
            "generacion_id": job["id"]
        }

    usar_estado = responder is None
    servicio_contexto = None
    try:

        if responder is None:
            from .services import responder_con_catalogo
            responder = responder_con_catalogo

        if usar_estado:
            from .conversation_state import resolver_conexion

            resultado = None

            if permite_reservas:
                from .booking_adapter import responder_reserva

                resultado = responder_reserva(
                    tenant_id,
                    mensaje_id,
                    cliente_autorizado,
                    numero_negocio,
                    pregunta
                )

            if resultado is None:
                resultado, servicio_contexto = resolver_conexion(
                    tenant_id, numero_negocio,
                    cliente_autorizado, mensaje_id, pregunta
                )

            if resultado is None:

                if intervencion_vigente(
                    tenant_id, numero_negocio,
                    cliente_autorizado, mensaje_id
                ):
                    return {
                        "estado": "lease_lost",
                        "generacion_id": job["id"]
                    }

                resultado = responder(
                    tenant_id, pregunta, history=[]
                )
        else:
            historial = obtener_historial(
                tenant_id,
                mensaje_id,
                cliente_autorizado,
                numero_negocio
            )

            historial_seguro = []

            for item in historial:
                texto = item["content"].strip()

                if (
                    item["role"] == "user"
                    and texto.casefold() in PREGUNTAS_DEMO
                ):
                    historial_seguro.append({
                        "role": "user",
                        "content": texto
                    })

            pregunta_contextualizada = contextualizar_pregunta(
                pregunta,
                historial_seguro
            )

            resultado = responder(
                tenant_id,
                pregunta_contextualizada,
                history=[]
            )

        if not isinstance(resultado, dict):
            raise ValueError("Resultado invalido")

        respuesta = resultado.get("answer")

        if (
            not isinstance(respuesta, str)
            or not respuesta.strip()
            or len(respuesta.strip()) > 4096
            or not resultado.get("sources")
        ):
            raise ValueError("Respuesta invalida")

    except Exception as exc:

        if isinstance(exc, TimeoutError):
            error = "timeout"
        elif isinstance(exc, ValueError):
            error = "invalid_response"
        else:
            error = "api_error"

        with closing(conectar()) as conn:
            with conn, conn.cursor() as cur:

                estado = fallar_generacion(
                    cur, job, error
                )

        return {
            "estado": estado or "lease_lost",
            "generacion_id": job["id"]
        }

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            if usar_estado and not entrada_admitida(cur, tenant_id, numero_negocio, mensaje_id):
                return {"estado": "lease_lost", "generacion_id": job["id"]}
            if mensaje_intervenido(
                cur, tenant_id, numero_negocio,
                cliente_autorizado, mensaje_id
            ):
                return {
                    "estado": "lease_lost",
                    "generacion_id": job["id"]
                }

            salida_id = completar_generacion(
                cur, job, respuesta
            )
            if usar_estado and salida_id:
                from .conversation_state import guardar_contexto
                guardar_contexto(cur, tenant_id, numero_negocio, cliente_autorizado,
                                 mensaje_id, servicio_contexto)

    return {
        "estado": (
            "completed" if salida_id
            else "lease_lost"
        ),
        "generacion_id": job["id"],
        "salida_id": salida_id
    }
