from uuid import UUID, uuid4


MAX_INTENTOS = 3


def encolar_generacion(cur, tenant_id, mensaje_id):

    tenant_id = str(UUID(str(tenant_id)))
    mensaje_id = str(UUID(str(mensaje_id)))

    cur.execute("""
        INSERT INTO ycloud_test.generaciones (
            tenant_id,
            mensaje_entrada_id
        )
        SELECT tenant_id, id
        FROM ycloud_test.mensajes
        WHERE id = %s
          AND tenant_id = %s
          AND direccion = 'inbound'
          AND estado = 'received'
          AND tipo = 'text'
          AND timestamp <= NOW()
          AND timestamp > NOW() - INTERVAL '24 hours'
        ON CONFLICT (mensaje_entrada_id)
        DO NOTHING
        RETURNING id
    """, (mensaje_id, tenant_id))

    row = cur.fetchone()

    return str(row[0]) if row else None


def reservar_generacion(
    cur,
    tenant_id,
    mensaje_id=None
):

    tenant_id = str(UUID(str(tenant_id)))

    if mensaje_id is not None:
        mensaje_id = str(UUID(str(mensaje_id)))

    token = str(uuid4())

    cur.execute("""
        WITH candidato AS (
            SELECT g.id
            FROM ycloud_test.generaciones g
            JOIN ycloud_test.mensajes m
              ON m.id = g.mensaje_entrada_id
             AND m.tenant_id = g.tenant_id
            WHERE g.tenant_id = %s
              AND g.estado = 'pending'
              AND g.intentos < %s
              AND g.proximo_intento <= NOW()
              AND m.direccion = 'inbound'
              AND m.estado = 'received'
              AND m.tipo = 'text'
              AND m.timestamp <= NOW()
              AND m.timestamp >
                  NOW() - INTERVAL '24 hours'
              AND (
                  %s::uuid IS NULL
                  OR m.id = %s::uuid
              )
            ORDER BY g.creado_en, g.id
            LIMIT 1
            FOR UPDATE OF g SKIP LOCKED
        )
        UPDATE ycloud_test.generaciones g
        SET estado = 'processing',
            intentos = g.intentos + 1,
            bloqueado_en = NOW(),
            actualizado_en = NOW(),
            token_procesamiento = %s
        FROM candidato
        WHERE g.id = candidato.id
        RETURNING
            g.id,
            g.tenant_id,
            g.mensaje_entrada_id,
            g.intentos,
            g.token_procesamiento
    """, (
        tenant_id,
        MAX_INTENTOS,
        mensaje_id,
        mensaje_id,
        token
    ))

    row = cur.fetchone()

    if row is None:
        return None

    return {
        "id": str(row[0]),
        "tenant_id": str(row[1]),
        "mensaje_id": str(row[2]),
        "intentos": row[3],
        "token": str(row[4])
    }


def completar_generacion(cur, job, respuesta):

    if not isinstance(respuesta, str):
        raise ValueError("Respuesta invalida")

    respuesta = respuesta.strip()

    if not respuesta or len(respuesta) > 4096:
        raise ValueError("Longitud de respuesta invalida")

    from psycopg2.extras import Json

    cur.execute("""
        SELECT m.de, m.para
        FROM ycloud_test.generaciones g
        JOIN ycloud_test.mensajes m
          ON m.id = g.mensaje_entrada_id
         AND m.tenant_id = g.tenant_id
        WHERE g.id = %s
          AND g.tenant_id = %s
          AND g.mensaje_entrada_id = %s
          AND g.estado = 'processing'
          AND g.token_procesamiento = %s
          AND g.bloqueado_en >
              NOW() - INTERVAL '5 minutes'
          AND m.direccion = 'inbound'
          AND m.estado = 'received'
          AND m.tipo = 'text'
          AND m.timestamp <= NOW()
          AND m.timestamp >
              NOW() - INTERVAL '24 hours'
        FOR UPDATE OF g
    """, (
        job["id"],
        job["tenant_id"],
        job["mensaje_id"],
        job["token"]
    ))

    row = cur.fetchone()

    if row is None:
        return None

    cliente, negocio = row

    cur.execute("""
        INSERT INTO ycloud_test.mensajes (
            tenant_id,
            direccion,
            de,
            para,
            tipo,
            contenido,
            estado,
            respuesta_a
        )
        VALUES (
            %s, 'outbound', %s, %s,
            'text', %s, 'pending', %s
        )
        ON CONFLICT (respuesta_a)
        WHERE respuesta_a IS NOT NULL
        DO NOTHING
        RETURNING id
    """, (
        job["tenant_id"],
        negocio,
        cliente,
        Json({"body": respuesta}),
        job["mensaje_id"]
    ))

    row = cur.fetchone()

    if row is None:
        raise RuntimeError("Respuesta existente")

    salida_id = str(row[0])

    cur.execute("""
        UPDATE ycloud_test.generaciones
        SET estado = 'completed',
            actualizado_en = NOW(),
            bloqueado_en = NULL,
            token_procesamiento = NULL,
            ultimo_error = NULL
        WHERE id = %s
          AND tenant_id = %s
          AND token_procesamiento = %s
    """, (
        job["id"],
        job["tenant_id"],
        job["token"]
    ))

    if cur.rowcount != 1:
        raise RuntimeError("Finalizacion inconsistente")

    return salida_id


def fallar_generacion(cur, job, error):

    permitidos = {
        "timeout",
        "api_error",
        "invalid_response",
        "internal_error"
    }

    if error not in permitidos:
        error = "internal_error"

    cur.execute("""
        UPDATE ycloud_test.generaciones g
        SET estado = CASE
                WHEN m.timestamp <=
                    NOW() - INTERVAL '24 hours'
                    THEN 'expired'
                WHEN g.intentos >= %s
                    THEN 'failed'
                ELSE 'pending'
            END,
            actualizado_en = NOW(),
            proximo_intento =
                NOW() + INTERVAL '30 seconds'
                      * g.intentos,
            bloqueado_en = NULL,
            token_procesamiento = NULL,
            ultimo_error = %s
        FROM ycloud_test.mensajes m
        WHERE g.id = %s
          AND g.tenant_id = %s
          AND g.mensaje_entrada_id = %s
          AND g.estado = 'processing'
          AND g.token_procesamiento = %s
          AND g.bloqueado_en >
              NOW() - INTERVAL '5 minutes'
          AND m.id = g.mensaje_entrada_id
          AND m.tenant_id = g.tenant_id
        RETURNING g.estado
    """, (
        MAX_INTENTOS,
        error,
        job["id"],
        job["tenant_id"],
        job["mensaje_id"],
        job["token"]
    ))

    row = cur.fetchone()

    return row[0] if row else None


def recuperar_generaciones(
    cur,
    tenant_id,
    mensaje_id=None
):

    tenant_id = str(UUID(str(tenant_id)))

    if mensaje_id is not None:
        mensaje_id = str(UUID(str(mensaje_id)))

    cur.execute("""
        UPDATE ycloud_test.generaciones g
        SET estado = CASE
                WHEN m.timestamp <=
                    NOW() - INTERVAL '24 hours'
                    THEN 'expired'
                WHEN g.intentos >= %s
                    THEN 'failed'
                ELSE 'pending'
            END,
            actualizado_en = NOW(),
            proximo_intento = NOW(),
            bloqueado_en = NULL,
            token_procesamiento = NULL,
            ultimo_error = 'recovery'
        FROM ycloud_test.mensajes m
        WHERE g.tenant_id = %s
          AND m.id = g.mensaje_entrada_id
          AND m.tenant_id = g.tenant_id
          AND (
              %s::uuid IS NULL
              OR m.id = %s::uuid
          )
          AND (
              (
                  g.estado IN ('pending', 'processing')
                  AND m.timestamp <=
                      NOW() - INTERVAL '24 hours'
              )
              OR (
                  g.estado = 'processing'
                  AND (
                      g.bloqueado_en IS NULL
                      OR g.bloqueado_en <=
                          NOW() - INTERVAL '5 minutes'
                  )
              )
          )
        RETURNING g.estado
    """, (
        MAX_INTENTOS,
        tenant_id,
        mensaje_id,
        mensaje_id
    ))

    return [row[0] for row in cur.fetchall()]


def completar_respuesta_fija(
    cur, tenant_id, mensaje_id, respuesta
):

    generacion_id = encolar_generacion(
        cur, tenant_id, mensaje_id
    )

    if generacion_id is None:
        return None

    job = reservar_generacion(
        cur, tenant_id, mensaje_id
    )

    if job is None:
        raise RuntimeError(
            "No se pudo reservar respuesta fija"
        )

    return completar_generacion(
        cur, job, respuesta
    )
