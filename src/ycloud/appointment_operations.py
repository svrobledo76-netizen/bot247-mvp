from contextlib import closing
from uuid import UUID

from .event_repository import conectar
from .config import numero_valido


def solicitar_cancelacion(
    tenant_id, negocio, cliente,
    appointment_id, mensaje_id
):

    tenant_id = str(UUID(str(tenant_id)))
    appointment_id = str(UUID(str(appointment_id)))
    mensaje_id = str(UUID(str(mensaje_id)))

    if (
        not numero_valido(negocio)
        or not numero_valido(cliente)
        or negocio == cliente
    ):
        raise ValueError("Numeros invalidos")

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            from .human_takeover import mensaje_intervenido

            if mensaje_intervenido(
                cur, tenant_id, negocio,
                cliente, mensaje_id
            ):
                return {"status": "blocked"}

            cur.execute("""
                SELECT pg_advisory_xact_lock(
                    hashtextextended(%s, 0)
                )
            """, (
                f"takeover:{tenant_id}:{negocio}:{cliente}",
            ))

            if mensaje_intervenido(
                cur, tenant_id, negocio,
                cliente, mensaje_id
            ):
                return {"status": "blocked"}

            # Validate the origin of the request.

            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM ycloud_test.mensajes
                    WHERE id = %s
                      AND tenant_id = %s
                      AND direccion = 'inbound'
                      AND estado = 'received'
                      AND de = %s
                      AND para = %s
                )
            """, (
                mensaje_id, tenant_id,
                cliente, negocio
            ))

            if not cur.fetchone()[0]:
                return {"status": "unauthorized"}

            # Expire previous unconfirmed requests.

            cur.execute("""
                UPDATE public.appointment_operations
                SET status = 'expired',
                    updated_at = NOW()
                WHERE tenant_id = %s
                  AND business_number = %s
                  AND customer_number = %s
                  AND status = 'pending'
                  AND expires_at <= NOW()
            """, (tenant_id, negocio, cliente))

            # Prevent duplicate requests.

            cur.execute("""
                SELECT id, status
                FROM public.appointment_operations
                WHERE tenant_id = %s
                  AND request_message_id = %s
                  AND business_number = %s
                  AND customer_number = %s
            """, (
                tenant_id, mensaje_id,
                negocio, cliente
            ))

            anterior = cur.fetchone()

            if anterior:
                return {
                    "status": anterior[1],
                    "operation_id": str(anterior[0])
                }

            # Prevent overlapping operations.

            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM public.appointment_operations
                    WHERE tenant_id = %s
                      AND business_number = %s
                      AND customer_number = %s
                      AND status IN (
                          'pending',
                          'processing',
                          'uncertain'
                      )
                )
            """, (tenant_id, negocio, cliente))

            if cur.fetchone()[0]:
                return {"status": "operation_exists"}

            # Verify ownership and save the original appointment.

            cur.execute("""
                INSERT INTO public.appointment_operations (
                    tenant_id,
                    appointment_id,
                    business_number,
                    customer_number,
                    operation,
                    request_message_id,
                    original_start_time,
                    original_end_time,
                    original_google_event_id
                )
                SELECT
                    a.tenant_id,
                    a.id,
                    a.whatsapp_business_number,
                    a.whatsapp_customer_number,
                    'cancel',
                    %s,
                    a.start_time,
                    a.end_time,
                    a.google_event_id
                FROM public.appointments a
                JOIN public.tenant_settings s
                  ON s.tenant_id = a.tenant_id
                JOIN public.whatsapp_channels c
                  ON c.tenant_id = a.tenant_id
                 AND c.phone_number =
                     a.whatsapp_business_number
                WHERE a.id = %s
                  AND a.tenant_id = %s
                  AND a.whatsapp_business_number = %s
                  AND a.whatsapp_customer_number = %s
                  AND a.status = 'confirmed'
                  AND a.start_time > NOW()
                  AND a.google_event_id IS NOT NULL
                  AND s.active = true
                  AND s.booking_enabled = true
                  AND c.active = true
                  AND c.provider = 'ycloud'
                ON CONFLICT DO NOTHING
                RETURNING id, expires_at
            """, (
                mensaje_id, appointment_id,
                tenant_id, negocio, cliente
            ))

            row = cur.fetchone()

            if row is None:
                return {"status": "unavailable"}

            return {
                "status": "pending",
                "operation_id": str(row[0]),
                "expires_at": row[1].isoformat()
            }


def confirmar_cancelacion(
    tenant_id, negocio, cliente, mensaje_id
):

    tenant_id = str(UUID(str(tenant_id)))
    mensaje_id = str(UUID(str(mensaje_id)))

    if (
        not numero_valido(negocio)
        or not numero_valido(cliente)
        or negocio == cliente
    ):
        raise ValueError("Numeros invalidos")

    from .human_takeover import mensaje_intervenido
    from .appointment_management import normalizar

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                SELECT pg_advisory_xact_lock(
                    hashtextextended(%s, 0)
                )
            """, (
                f"takeover:{tenant_id}:{negocio}:{cliente}",
            ))

            if mensaje_intervenido(
                cur, tenant_id, negocio,
                cliente, mensaje_id
            ):
                return {"status": "blocked"}

            cur.execute("""
                SELECT contenido->>'body', timestamp
                FROM ycloud_test.mensajes
                WHERE id = %s
                  AND tenant_id = %s
                  AND direccion = 'inbound'
                  AND estado = 'received'
                  AND tipo = 'text'
                  AND de = %s
                  AND para = %s
            """, (
                mensaje_id, tenant_id,
                cliente, negocio
            ))

            origen = cur.fetchone()

            if not origen or not isinstance(origen[0], str):
                return {"status": "unauthorized"}

            partes = normalizar(origen[0]).split()

            if (
                len(partes) != 3
                or partes[:2] != ["confirmar", "cancelacion"]
                or len(partes[2]) != 12
                or any(c not in "0123456789abcdef" for c in partes[2])
            ):
                return {"status": "invalid_confirmation"}

            codigo = partes[2]

            cur.execute("""
                SELECT id, status
                FROM public.appointment_operations
                WHERE tenant_id = %s
                  AND confirmation_message_id = %s
                  AND business_number = %s
                  AND customer_number = %s
                  AND operation = 'cancel'
            """, (
                tenant_id, mensaje_id,
                negocio, cliente
            ))

            anterior = cur.fetchone()

            if anterior:
                return {
                    "status": anterior[1],
                    "operation_id": str(anterior[0]),
                    "duplicate": True
                }

            cur.execute("""
                UPDATE public.appointment_operations
                SET status = 'expired',
                    updated_at = NOW()
                WHERE tenant_id = %s
                  AND business_number = %s
                  AND customer_number = %s
                  AND status = 'pending'
                  AND expires_at <= NOW()
            """, (
                tenant_id, negocio, cliente
            ))

            cur.execute("""
                SELECT request_message_id
                FROM public.appointment_operations
                WHERE tenant_id = %s
                  AND business_number = %s
                  AND customer_number = %s
                  AND operation = 'cancel'
                  AND status = 'pending'
                  AND expires_at > NOW()
                  AND LEFT(REPLACE(id::text, '-', ''), 12) = %s
            """, (tenant_id, negocio, cliente, codigo))

            solicitud = cur.fetchone()

            if solicitud is None:
                return {"status": "unavailable"}

            if mensaje_intervenido(
                cur, tenant_id, negocio,
                cliente, solicitud[0]
            ):
                return {"status": "blocked"}

            cur.execute("""
                UPDATE public.appointment_operations o
                SET status = 'processing',
                    confirmation_message_id = %s,
                    processing_started_at = NOW(),
                    updated_at = NOW()
                FROM public.appointments a,
                     public.tenant_settings s,
                     public.whatsapp_channels c
                WHERE o.tenant_id = %s
                  AND o.business_number = %s
                  AND o.customer_number = %s
                  AND o.operation = 'cancel'
                  AND o.status = 'pending'
                  AND o.expires_at > NOW()
                  AND LEFT(REPLACE(o.id::text, '-', ''), 12) = %s
                  AND %s >= o.created_at
                  AND %s <= o.expires_at
                  AND a.id = o.appointment_id
                  AND a.tenant_id = o.tenant_id
                  AND a.status = 'confirmed'
                  AND a.start_time > NOW()
                  AND a.whatsapp_business_number =
                      o.business_number
                  AND a.whatsapp_customer_number =
                      o.customer_number
                  AND a.start_time =
                      o.original_start_time
                  AND a.end_time =
                      o.original_end_time
                  AND a.google_event_id =
                      o.original_google_event_id
                  AND s.tenant_id = o.tenant_id
                  AND s.active = true
                  AND s.booking_enabled = true
                  AND c.tenant_id = o.tenant_id
                  AND c.phone_number = o.business_number
                  AND c.active = true
                  AND c.provider = 'ycloud'
                RETURNING o.id, o.appointment_id
            """, (
                mensaje_id, tenant_id,
                negocio, cliente,
                codigo, origen[1], origen[1]
            ))

            row = cur.fetchone()

            if not row:
                return {"status": "unavailable"}

            return {
                "status": "processing",
                "operation_id": str(row[0]),
                "appointment_id": str(row[1]),
                "duplicate": False
            }


def finalizar_cancelacion(tenant_id, operation_id, resultado):

    tenant_id = str(UUID(str(tenant_id)))
    operation_id = str(UUID(str(operation_id)))

    if resultado not in {
        "cancelled", "uncertain", "blocked",
        "unavailable", "review_required"
    }:
        raise ValueError("Resultado invalido")

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                SELECT
                    appointment_id,
                    business_number,
                    customer_number,
                    original_start_time,
                    original_end_time,
                    original_google_event_id
                FROM public.appointment_operations
                WHERE id = %s
                  AND tenant_id = %s
                  AND operation = 'cancel'
                  AND status = 'processing'
                FOR UPDATE
            """, (operation_id, tenant_id))

            row = cur.fetchone()

            if row is None:
                return {"status": "unavailable"}

            (
                appointment_id,
                negocio,
                cliente,
                inicio,
                fin,
                event_id
            ) = row

            estado = "failed"
            error = resultado

            if resultado == "cancelled":

                cur.execute("""
                    UPDATE public.appointments
                    SET status = 'cancelled',
                        reminders_opt_in = false,
                        updated_at = NOW()
                    WHERE id = %s
                      AND tenant_id = %s
                      AND whatsapp_business_number = %s
                      AND whatsapp_customer_number = %s
                      AND start_time = %s
                      AND end_time = %s
                      AND google_event_id = %s
                      AND status IN ('confirmed', 'cancelled')
                    RETURNING id
                """, (
                    appointment_id, tenant_id,
                    negocio, cliente,
                    inicio, fin, event_id
                ))

                if cur.fetchone() is None:
                    estado = "uncertain"
                    error = "appointment_changed"

                else:

                    cur.execute("""
                        UPDATE ycloud_test.mensajes
                        SET estado = 'failed',
                            fecha_actualizacion = NOW()
                        WHERE tenant_id = %s
                          AND appointment_id = %s
                          AND direccion = 'outbound'
                          AND estado = 'pending'
                          AND purpose IN (
                              'reminder_24h',
                              'reminder_1h'
                          )
                    """, (tenant_id, appointment_id))

                    estado = "completed"
                    error = None

            elif resultado in {
                "uncertain", "review_required"
            }:

                estado = "uncertain"

            cur.execute("""
                UPDATE public.appointment_operations
                SET status = %s,
                    last_error = %s,
                    updated_at = NOW()
                WHERE id = %s
                  AND tenant_id = %s
                  AND status = 'processing'
            """, (
                estado, error,
                operation_id, tenant_id
            ))

            return {
                "status": estado,
                "operation_id": operation_id
            }


def cancelacion_autorizada(tenant_id, operation_id):

    from .human_takeover import mensaje_intervenido

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    o.business_number,
                    o.customer_number,
                    o.confirmation_message_id
                FROM public.appointment_operations o
                JOIN public.appointments a
                  ON a.id = o.appointment_id
                 AND a.tenant_id = o.tenant_id
                JOIN public.tenant_settings s
                  ON s.tenant_id = o.tenant_id
                JOIN public.whatsapp_channels c
                  ON c.tenant_id = o.tenant_id
                 AND c.phone_number = o.business_number
                WHERE o.id = %s
                  AND o.tenant_id = %s
                  AND o.operation = 'cancel'
                  AND o.status = 'processing'
                  AND o.confirmation_message_id IS NOT NULL
                  AND a.status = 'confirmed'
                  AND a.start_time > NOW()
                  AND a.whatsapp_business_number =
                      o.business_number
                  AND a.whatsapp_customer_number =
                      o.customer_number
                  AND a.start_time =
                      o.original_start_time
                  AND a.end_time =
                      o.original_end_time
                  AND a.google_event_id =
                      o.original_google_event_id
                  AND s.active = true
                  AND s.booking_enabled = true
                  AND c.active = true
                  AND c.provider = 'ycloud'
            """, (operation_id, tenant_id))

            row = cur.fetchone()

            if row is None:
                return False

            negocio, cliente, mensaje_id = row

            return not mensaje_intervenido(
                cur, tenant_id, negocio,
                cliente, mensaje_id
            )


def ejecutar_cancelacion(
    tenant_id, negocio, cliente, mensaje_id
):

    from .appointment_calendar import cancelar_evento

    confirmacion = confirmar_cancelacion(
        tenant_id, negocio, cliente, mensaje_id
    )

    if confirmacion.get("status") != "processing":
        return confirmacion

    if confirmacion.get("duplicate"):
        return confirmacion

    operation_id = confirmacion["operation_id"]

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    appointment_id,
                    original_google_event_id,
                    original_start_time,
                    original_end_time
                FROM public.appointment_operations
                WHERE id = %s
                  AND tenant_id = %s
                  AND business_number = %s
                  AND customer_number = %s
                  AND operation = 'cancel'
                  AND status = 'processing'
            """, (
                operation_id, tenant_id,
                negocio, cliente
            ))

            row = cur.fetchone()

    if row is None:
        return {"status": "unavailable"}

    appointment_id, event_id, inicio, fin = row

    try:

        resultado = cancelar_evento(
            tenant_id,
            appointment_id,
            event_id,
            inicio,
            fin,
            autorizado=lambda: cancelacion_autorizada(
                tenant_id, operation_id
            )
        )

    except Exception:
        resultado = "uncertain"

    return finalizar_cancelacion(
        tenant_id, operation_id, resultado
    )


def recuperar_cancelaciones():

    from .appointment_calendar import comprobar_cancelacion

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            # Interrupted operations require reconciliation.

            cur.execute("""
                UPDATE public.appointment_operations
                SET status = 'uncertain',
                    last_error = 'processing_interrupted',
                    updated_at = NOW()
                WHERE operation = 'cancel'
                  AND status = 'processing'
                  AND processing_started_at <
                      NOW() - INTERVAL '10 minutes'
            """)

            # Expire unconfirmed operations.

            cur.execute("""
                UPDATE public.appointment_operations
                SET status = 'expired',
                    updated_at = NOW()
                WHERE status = 'pending'
                  AND expires_at <= NOW()
            """)

            cur.execute("""
                SELECT
                    id,
                    tenant_id,
                    appointment_id,
                    original_google_event_id,
                    original_start_time,
                    original_end_time
                FROM public.appointment_operations
                WHERE operation = 'cancel'
                  AND status = 'uncertain'
                  AND updated_at <
                      NOW() - INTERVAL '5 minutes'
                ORDER BY updated_at
                LIMIT 5
            """)

            operaciones = cur.fetchall()

    recuperadas = 0

    for fila in operaciones:

        (
            operation_id,
            tenant_id,
            appointment_id,
            event_id,
            inicio,
            fin
        ) = fila

        resultado = comprobar_cancelacion(
            str(tenant_id),
            str(appointment_id),
            event_id,
            inicio,
            fin
        )

        with closing(conectar()) as conn:
            with conn, conn.cursor() as cur:

                cur.execute("""
                    SELECT appointment_id,
                           business_number,
                           customer_number
                    FROM public.appointment_operations
                    WHERE id = %s
                      AND tenant_id = %s
                      AND status = 'uncertain'
                    FOR UPDATE
                """, (operation_id, tenant_id))

                row = cur.fetchone()

                if row is None:
                    continue

                _, negocio, cliente = row

                estado = "uncertain"
                error = resultado

                if resultado == "cancelled":

                    cur.execute("""
                        UPDATE public.appointments
                        SET status = 'cancelled',
                            reminders_opt_in = false,
                            updated_at = NOW()
                        WHERE id = %s
                          AND tenant_id = %s
                          AND google_event_id = %s
                          AND start_time = %s
                          AND end_time = %s
                          AND whatsapp_business_number = %s
                          AND whatsapp_customer_number = %s
                          AND status IN (
                              'confirmed', 'cancelled'
                          )
                        RETURNING id
                    """, (
                        appointment_id, tenant_id,
                        event_id, inicio, fin,
                        negocio, cliente
                    ))

                    if cur.fetchone():

                        cur.execute("""
                            UPDATE ycloud_test.mensajes
                            SET estado = 'failed',
                                fecha_actualizacion = NOW()
                            WHERE tenant_id = %s
                              AND appointment_id = %s
                              AND direccion = 'outbound'
                              AND estado = 'pending'
                              AND purpose IN (
                                  'reminder_24h',
                                  'reminder_1h'
                              )
                        """, (tenant_id, appointment_id))

                        estado = "completed"
                        error = None
                        recuperadas += 1

                    else:
                        error = "appointment_changed"

                cur.execute("""
                    UPDATE public.appointment_operations
                    SET status = %s,
                        last_error = %s,
                        updated_at = NOW()
                    WHERE id = %s
                      AND tenant_id = %s
                      AND status = 'uncertain'
                """, (
                    estado, error,
                    operation_id, tenant_id
                ))

    return recuperadas
