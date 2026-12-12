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
        or solicita_reprogramacion(mensaje)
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


def solicita_reprogramacion(mensaje):
    texto = normalizar(mensaje)
    return texto in {
        'reprogramar cita', 'reprogramar mi cita', 'quiero reprogramar mi cita',
        'cambiar mi cita', 'quiero cambiar mi cita', 'cambiar horario de mi cita',
        'necesito reprogramar mi cita', 'reprogramar una cita',
        'confirmar reprogramacion', 'horarios reprogramacion', 'elegir horario'
    } or any(texto.startswith(prefix) for prefix in (
        'reprogramar cita ', 'confirmar reprogramacion ',
        'horarios reprogramacion ', 'elegir horario '))


def reprogramacion_activa():
    import os
    return os.getenv(
        "YCLOUD_APPOINTMENT_RESCHEDULING_ENABLED",
        "false"
    ).lower() == "true"


def responder_reprogramacion(tenant_id, negocio, cliente, mensaje_id, mensaje):
    if not solicita_reprogramacion(mensaje):
        return None
    if not reprogramacion_activa():
        return 'Para reprogramar tu cita, por favor contacta con recepcion.'

    from datetime import datetime
    from .appointment_rescheduling import (
        solicitar_reprogramacion, consultar_operacion, horarios_reprogramacion,
        seleccionar_horario, ejecutar_reprogramacion)

    texto = normalizar(mensaje)
    unavailable = ('No fue posible preparar el cambio. Escribe REPROGRAMAR CITA '
                   'para consultar tus opciones o contacta con recepcion si tienes '
                   'una solicitud pendiente.')
    if texto.startswith('confirmar reprogramacion'):
        result = ejecutar_reprogramacion(tenant_id, negocio, cliente, mensaje_id)
        if result['status'] == 'completed':
            return 'Tu cita ha sido reprogramada correctamente.'
        if result['status'] in ('processing', 'uncertain'):
            return ('El cambio esta pendiente de verificacion. No puedo confirmar '
                    'todavia el nuevo horario; por favor consulta con recepcion.')
        if result['status'] == 'invalid_confirmation':
            return 'Escribe CONFIRMAR REPROGRAMACION seguido del codigo que recibiste.'
        return unavailable

    # Preserve separators in dates/times: normalizar is only for intent routing.
    parts = mensaje.strip().split()
    if texto.startswith('horarios reprogramacion'):
        if len(parts) != 4:
            return 'Escribe HORARIOS REPROGRAMACION codigo AAAA-MM-DD.'
        op = consultar_operacion(tenant_id, negocio, cliente, mensaje_id, parts[2].lower())
        if not op:
            return unavailable
        try:
            slots = horarios_reprogramacion(op, parts[3])
        except (ValueError, RuntimeError):
            return 'No pude consultar esa fecha. Usa AAAA-MM-DD o intenta mas tarde.'
        if not slots:
            return 'No hay horarios disponibles ese dia. Consulta otra fecha.'
        lines = [f"Horarios disponibles ({op['timezone']}):"]
        for slot in slots:
            start = datetime.fromisoformat(slot['start']).astimezone(ZoneInfo(op['timezone']))
            lines.append(f"ELEGIR HORARIO {parts[2].lower()} {start:%Y-%m-%d %H:%M}")
        return '\n'.join(lines)

    if texto.startswith('elegir horario'):
        if len(parts) != 5:
            return 'Copia un comando ELEGIR HORARIO de las opciones que recibiste.'
        try:
            result = seleccionar_horario(tenant_id, negocio, cliente, mensaje_id,
                                         parts[2].lower(), parts[3], parts[4])
        except (ValueError, RuntimeError):
            return unavailable
        if result['status'] == 'pending':
            return (f'Nuevo horario seleccionado: {parts[3]} a las {parts[4]}.\n'
                    'Tu cita original se conserva hasta verificar el cambio.\n'
                    f"CONFIRMAR REPROGRAMACION {codigo_cita(result['operation_id'])}\n"
                    'El codigo tiene una vigencia de cinco minutos. '
                    'La disponibilidad se verifica al confirmar.')
        if result['status'] == 'target_already_selected':
            return ('Ya seleccionaste un horario para esta solicitud. Confirma con el '
                    'codigo recibido o espera a que caduque para iniciar otra.')
        return unavailable

    citas = consultar_citas(tenant_id, negocio, cliente)
    if texto.startswith('reprogramar cita '):
        code = texto.split()[-1]
        matches = [c for c in citas if codigo_cita(c[0]) == code]
        if len(matches) != 1:
            return unavailable
        result = solicitar_reprogramacion(tenant_id, negocio, cliente, matches[0][0], mensaje_id)
        if result['status'] != 'pending':
            return unavailable
        code = codigo_cita(result['operation_id'])
        return ('Has seleccionado:\n' + descripcion_cita(matches[0]) +
                '\nConsulta una fecha escribiendo:\n'
                f'HORARIOS REPROGRAMACION {code} AAAA-MM-DD\n'
                'Sustituye AAAA-MM-DD por la fecha deseada. '
                'Selecciona el nuevo horario en los proximos cinco minutos.')
    if not citas:
        return 'No encuentro citas futuras confirmadas asociadas a este numero.'
    return '\n\n'.join(['Selecciona la cita que deseas reprogramar:'] + [
        descripcion_cita(c) + f'\nREPROGRAMAR CITA {codigo_cita(c[0])}' for c in citas])
