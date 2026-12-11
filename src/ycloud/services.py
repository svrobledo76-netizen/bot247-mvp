"""Authoritative service prices for simple, unambiguous queries."""
import re
from contextlib import closing
from uuid import UUID
from .ai_context import normalizar_comercial
from .event_repository import conectar

NO_INFO = "No tengo esa informaci\u00f3n. Puedes consultarlo directamente con el responsable del negocio."
CLARIFY = "\u00bfDe qu\u00e9 servicio deseas conocer el precio?"


def interpretar_precio(pregunta):
    texto = normalizar_comercial(pregunta)
    if texto in {"cuanto cuesta", "cual es el precio", "cuanto cobran", "que precio tiene", "cual es su costo"}:
        return ""
    m = re.fullmatch(r"(?:cuanto cuesta|cual es el precio de|cuanto cobran por|que precio tiene) (?:un |una |el |la |los |las )?(.+)", texto)
    return m.group(1) if m else None


def buscar_precio(cur, tenant_id, nombre):
    cur.execute("""
        SELECT nombre, precio, activo
        FROM ycloud_test.servicios
        WHERE tenant_id = %s AND nombre_normalizado = %s
    """, (str(UUID(str(tenant_id))), nombre))
    return cur.fetchone()


def respuesta_catalogo(tenant_id, pregunta):
    nombre = interpretar_precio(pregunta)
    if nombre is None:
        return None
    if not nombre:
        return {"answer": CLARIFY, "sources": ["catalogo:clarificacion"]}
    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            row = buscar_precio(cur, tenant_id, nombre)
    if row is None or not row[2]:
        return {"answer": NO_INFO, "sources": ["catalogo:sin_coincidencia"]}
    servicio, precio, _ = row
    return {"answer": f"El costo de {servicio.lower()} es de {precio:.2f} MXN.",
            "sources": ["catalogo:servicios"]}


def responder_con_catalogo(tenant_id, pregunta, history=None, fallback=None):
    resultado = respuesta_catalogo(tenant_id, pregunta)
    if resultado is not None:
        return resultado
    if fallback is None:
        from query import answer_by_tenant_id
        fallback = answer_by_tenant_id
    return fallback(tenant_id, pregunta, history=history)
