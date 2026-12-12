"""Persistent, channel-scoped context for the restricted demo."""
import re
from contextlib import closing
from .event_repository import conectar
from .ai_context import normalizar_comercial
from .services import interpretar_precio, NO_INFO, CLARIFY

REFERENCIAS = {"y la consulta": "consulta dental", "y la limpieza": "limpieza dental",
               "y los implantes": "cirugia de implantes dentales"}
DURACION = {"cuanto tiempo tarda", "cuanto tarda", "cuanto dura", "cual es la duracion"}


def interpretar(pregunta):
    texto = normalizar_comercial(pregunta)
    if texto in REFERENCIAS:
        return "precio", REFERENCIAS[texto]
    consulta = texto.removeprefix("y ")

    if consulta in DURACION or consulta in {
        "cuanto tiempo dura",
        "cuanto tiempo lleva",
        "cuanto tiempo se tarda",
        "cuanto tiempo toma",
        "que duracion tiene",
        "cual es su duracion"
    }:
        return "duracion", ""

    match = re.fullmatch(
        r"(?:cuanto tiempo dura|cuanto dura|"
        r"cuanto tiempo tarda|cuanto tarda|"
        r"cuanto tiempo lleva|cuanto tiempo toma|"
        r"que duracion tiene|cual es la duracion de)"
        r" (?:un |una |el |la |los |las )?(.+)",
        consulta
    )

    if match:
        return "duracion", match.group(1)
    if texto.startswith("me interesa una "):
        return "precio", texto[len("me interesa una "):]
    nombre = interpretar_precio(pregunta)
    if nombre is not None:
        return "precio", nombre
    return None, None


def leer_contexto(cur, tenant, negocio, cliente, mid):
    cur.execute("""
        SELECT e.servicio FROM ycloud_test.estado_conversacional e
        JOIN ycloud_test.mensajes m ON m.id=%s AND m.tenant_id=e.tenant_id
          AND m.direccion='inbound' AND m.de=e.cliente AND m.para=e.negocio
        WHERE e.tenant_id=%s AND e.negocio=%s AND e.cliente=%s
          AND (e.actualizado_en,e.ultimo_mensaje) < (m.timestamp,m.id)
          AND e.actualizado_en > m.timestamp - INTERVAL '24 hours'
          AND e.actualizado_en > NOW() - INTERVAL '24 hours'
          AND NOT EXISTS (SELECT 1 FROM ycloud_test.channel_blocks b
             WHERE b.tenant_id=e.tenant_id AND b.phone_number=e.negocio
               AND (b.status='OPEN' OR e.actualizado_en <= b.reopened_at))
    """, (mid,tenant,negocio,cliente))
    row=cur.fetchone()
    return row[0] if row else None


def guardar_contexto(cur, tenant, negocio, cliente, mid, servicio):
    # NULL is a deliberate reset; order by provider timestamp and message id.
    cur.execute("""
        INSERT INTO ycloud_test.estado_conversacional AS e
          (tenant_id,negocio,cliente,servicio,ultimo_mensaje,actualizado_en)
        SELECT m.tenant_id,m.para,m.de,%s,m.id,m.timestamp
        FROM ycloud_test.mensajes m WHERE m.id=%s AND m.tenant_id=%s
          AND m.direccion='inbound' AND m.de=%s AND m.para=%s
          AND NOT EXISTS (SELECT 1 FROM ycloud_test.channel_blocks b
             WHERE b.tenant_id=m.tenant_id AND b.phone_number=m.para
               AND (b.status='OPEN' OR m.timestamp <= b.reopened_at))
        ON CONFLICT (tenant_id,negocio,cliente) DO UPDATE SET
          servicio=EXCLUDED.servicio, ultimo_mensaje=EXCLUDED.ultimo_mensaje,
          actualizado_en=EXCLUDED.actualizado_en
        WHERE e.ultimo_mensaje IS NULL
            OR (e.actualizado_en,e.ultimo_mensaje) <
               (EXCLUDED.actualizado_en,EXCLUDED.ultimo_mensaje)
    """, (servicio,mid,tenant,cliente,negocio))
    return cur.rowcount == 1


def resolver(cur, tenant, negocio, cliente, mid, pregunta):
    tipo, nombre = interpretar(pregunta)
    if tipo is None:
        return None, None
    nombre = nombre or leer_contexto(cur,tenant,negocio,cliente,mid)
    if not nombre:
        texto = CLARIFY if tipo == 'precio' else '¿De qué servicio deseas conocer la duración?'
        return {'answer':texto,'sources':['catalogo:clarificacion']}, None
    cur.execute("""SELECT nombre,precio,duracion_min,activo
        FROM ycloud_test.servicios WHERE tenant_id=%s AND nombre_normalizado=%s""",(tenant,nombre))
    row=cur.fetchone()

    if row is None:
        cur.execute(
            "SELECT nombre,precio,duracion_min,activo,nombre_normalizado "
            "FROM ycloud_test.servicios "
            "WHERE tenant_id=%s AND activo=true "
            "AND (nombre_normalizado LIKE %s "
            "OR nombre_normalizado LIKE %s) LIMIT 2",
            (tenant, nombre + ' %', '% ' + nombre)
        )

        matches = cur.fetchall()

        if len(matches) == 1:
            row = matches[0][:4]
            nombre = matches[0][4]

        elif len(matches) > 1:
            return {
                'answer': 'Hay varios servicios que coinciden. '
                          'Cual de ellos te interesa: '
                          + ', '.join(r[0] for r in matches) + '?',
                'sources': ['catalogo:clarificacion']
            }, None

    if row is None or not row[3]:
        return {'answer':NO_INFO,'sources':['catalogo:sin_coincidencia']}, None
    servicio,precio,duracion,_=row
    if tipo=='precio':
        texto=f'El costo de {servicio.lower()} es de {precio:.2f} MXN.'
    elif duracion is None:
        texto=NO_INFO
    else:
        texto=f'La duración de {servicio.lower()} es de {duracion} minutos.'
    return {'answer':texto,'sources':['catalogo:servicios']}, nombre


def resolver_conexion(tenant, negocio, cliente, mid, pregunta):
    with closing(conectar()) as conn:
        with conn.cursor() as cur:
            return resolver(cur,tenant,negocio,cliente,mid,pregunta)
