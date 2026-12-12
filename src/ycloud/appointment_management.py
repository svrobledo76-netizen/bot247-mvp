import unicodedata
from contextlib import closing
from uuid import UUID
from zoneinfo import ZoneInfo

from .event_repository import conectar
from .config import numero_valido


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto)
    return " ".join(
        "".join(
            c.lower()
            for c in texto
            if not unicodedata.combining(c)
            and (c.isalnum() or c.isspace())
        ).split()
    )


def solicita_consulta(mensaje):
    return normalizar(mensaje) in {
        "mis citas",
        "mi cita",
        "consultar mis citas",
        "consultar mi cita",
        "quiero consultar mis citas",
        "quiero consultar mi cita",
        "ver mis citas",
        "ver mi cita",
        "cuando es mi cita",
        "que citas tengo",
        "tengo alguna cita",
        "tengo cita",
        "a que hora es mi cita"
    }


def consultar_citas(tenant_id, negocio, cliente):

    tenant_id = str(UUID(str(tenant_id)))

    if (
        not numero_valido(negocio)
        or not numero_valido(cliente)
        or negocio == cliente
    ):
        raise ValueError("Numeros invalidos")

    with closing(conectar()) as conn:
        with conn.cursor() as cur:

            cur.execute("""
                SELECT
                    a.id,
                    a.service,
                    a.start_time,
                    a.end_time,
                    s.timezone
                FROM public.appointments a
                JOIN public.tenant_settings s
                  ON s.tenant_id = a.tenant_id
                JOIN public.whatsapp_channels c
                  ON c.tenant_id = a.tenant_id
                 AND c.phone_number =
                     a.whatsapp_business_number
                WHERE a.tenant_id = %s
                  AND a.whatsapp_business_number = %s
                  AND a.whatsapp_customer_number = %s
                  AND a.status = 'confirmed'
                  AND a.start_time > NOW()
                  AND s.active = true
                  AND s.booking_enabled = true
                  AND c.active = true
                  AND c.provider = 'ycloud'
                ORDER BY a.start_time
                LIMIT 10
            """, (tenant_id, negocio, cliente))

            return cur.fetchall()


def responder_consulta(
    tenant_id, negocio, cliente, mensaje
):

    if not solicita_consulta(mensaje):
        return None

    citas = consultar_citas(
        tenant_id, negocio, cliente
    )

    if not citas:
        return (
            "No encuentro citas futuras confirmadas "
            "asociadas a este numero. "
            "Si tienes una cita registrada por otro medio, "
            "consulta con recepcion."
        )

    lineas = ["Estas son tus proximas citas:"]

    for i, cita in enumerate(citas, 1):

        _, servicio, inicio, fin, zona = cita

        local = inicio.astimezone(ZoneInfo(zona))

        servicio = servicio.removesuffix(" DEMO")

        lineas.append(
            f"{i}. {servicio} - "
            f"{local:%d/%m/%Y a las %H:%M}"
        )

    return "\n".join(lineas)


def operaciones_activas():
    import os

    return os.getenv(
        "YCLOUD_APPOINTMENT_OPERATIONS_ENABLED",
        "false"
    ).lower() == "true"


def solicita_cancelacion(mensaje):

    texto = normalizar(mensaje)

    return (
        texto in {
            "cancelar cita",
            "cancelar mi cita",
            "quiero cancelar mi cita",
            "quiero cancelar una cita",
            "necesito cancelar mi cita",
            "cancelar una cita"
        }
        or texto.startswith("cancelar cita ")
        or texto == "confirmar cancelacion"
        or texto.startswith("confirmar cancelacion ")
    )


def solicita_gestion(mensaje):

    return (
        solicita_consulta(mensaje)
        or solicita_cancelacion(mensaje)
    )


def codigo_cita(identificador):

    return UUID(str(identificador)).hex[:12]


def descripcion_cita(cita):

    _, servicio, inicio, fin, zona = cita

    local = inicio.astimezone(ZoneInfo(zona))

    servicio = servicio.removesuffix(" DEMO")

    return (
        f"{servicio} - "
        f"{local:%d/%m/%Y a las %H:%M}"
    )


def responder_cancelacion(
    tenant_id, negocio, cliente,
    mensaje_id, mensaje
):

    if not solicita_cancelacion(mensaje):
        return None

    if not operaciones_activas():
        return (
            "Para cancelar tu cita, "
            "por favor contacta con recepcion."
        )

    from .appointment_operations import (
        solicitar_cancelacion,
        ejecutar_cancelacion
    )

    texto = normalizar(mensaje)

    if texto.startswith("confirmar cancelacion"):

        resultado = ejecutar_cancelacion(
            tenant_id, negocio, cliente,
            mensaje_id
        )

        estado = resultado.get("status")

        if estado == "completed":
            return (
                "Tu cita ha sido cancelada correctamente. "
                "Gracias por avisarnos."
            )

        if estado in {"processing", "uncertain"}:
            return (
                "No puedo confirmar todavia la cancelacion. "
                "Por favor consulta con recepcion."
            )

        if estado == "invalid_confirmation":
            return (
                "Escribe CONFIRMAR CANCELACION "
                "seguido del codigo que recibiste."
            )

        return (
            "No fue posible confirmar la cancelacion. "
            "Consulta con recepcion o inicia "
            "una nueva solicitud."
        )

    citas = consultar_citas(
        tenant_id, negocio, cliente
    )

    if not citas:
        return (
            "No encuentro citas futuras confirmadas "
            "asociadas a este numero."
        )

    if texto.startswith("cancelar cita "):

        codigo = texto.split()[-1]

        coincidencias = [
            cita for cita in citas
            if codigo_cita(cita[0]) == codigo
        ]

        if len(coincidencias) != 1:
            return (
                "El codigo de cita no es valido. "
                "Escribe CANCELAR CITA "
                "para consultar tus opciones."
            )

        cita = coincidencias[0]

        resultado = solicitar_cancelacion(
            tenant_id,
            negocio,
            cliente,
            cita[0],
            mensaje_id
        )

        estado = resultado.get("status")

        if estado == "pending":

            codigo = codigo_cita(
                resultado["operation_id"]
            )

            return (
                "Has seleccionado esta cita:\n"
                + descripcion_cita(cita)
                + "\n\nPara cancelarla escribe:\n"
                + f"CONFIRMAR CANCELACION {codigo}"
                + "\n\nEl codigo tiene una vigencia "
                  "de cinco minutos."
            )

        if estado == "operation_exists":
            return (
                "Ya tienes una solicitud de modificacion "
                "pendiente. Si no puedes completarla, "
                "consulta con recepcion."
            )

        return (
            "No fue posible preparar la cancelacion. "
            "Consulta con recepcion."
        )

    lineas = [
        "Estas son tus citas disponibles para cancelar:"
    ]

    for cita in citas:

        lineas.append(
            "\n" + descripcion_cita(cita)
            + "\n"
            + f"CANCELAR CITA {codigo_cita(cita[0])}"
        )

    lineas.append(
        "\nCopia el comando correspondiente "
        "a la cita que deseas cancelar."
    )

    return "\n".join(lineas)
