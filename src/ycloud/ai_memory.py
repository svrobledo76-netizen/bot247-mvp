from contextlib import closing
from uuid import UUID

from .event_repository import conectar
from .config import numero_valido


def obtener_historial(
    tenant_id,
    mensaje_id,
    cliente,
    negocio,
    limite=8
):

    tenant_id = str(UUID(str(tenant_id)))
    mensaje_id = str(UUID(str(mensaje_id)))

    if (
        not numero_valido(cliente)
        or not numero_valido(negocio)
        or cliente == negocio
    ):
        raise ValueError("Numeros invalidos")

    limite = max(1, min(int(limite), 12))

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            cur.execute("""
                WITH actual AS (
                    SELECT id, timestamp
                    FROM ycloud_test.mensajes
                    WHERE id = %s
                      AND tenant_id = %s
                      AND direccion = 'inbound'
                      AND estado = 'received'
                      AND de = %s
                      AND para = %s
                )
                SELECT
                    CASE
                        WHEN m.direccion = 'inbound'
                            THEN 'user'
                        ELSE 'model'
                    END,
                    m.contenido->>'body'
                FROM ycloud_test.mensajes m
                CROSS JOIN actual a
                WHERE m.tenant_id = %s
                  AND m.id <> a.id
                  AND m.tipo = 'text'
                  AND m.timestamp < a.timestamp
                  AND m.timestamp >=
                      a.timestamp - INTERVAL '24 hours'
                  AND (
                      (
                          m.direccion = 'inbound'
                          AND m.de = %s
                          AND m.para = %s
                          AND m.estado = 'received'
                      )
                      OR (
                          m.direccion = 'outbound'
                          AND m.de = %s
                          AND m.para = %s
                          AND m.estado IN (
                              'delivered', 'read'
                          )
                          AND m.respuesta_a IS NOT NULL
                      )
                  )
                ORDER BY m.timestamp DESC, m.id DESC
                LIMIT %s
            """, (
                mensaje_id,
                tenant_id,
                cliente,
                negocio,
                tenant_id,
                cliente,
                negocio,
                negocio,
                cliente,
                limite
            ))

            rows = cur.fetchall()

    return [
        {
            "role": role,
            "content": content
        }
        for role, content in reversed(rows)
        if isinstance(content, str)
        and content.strip()
    ]
