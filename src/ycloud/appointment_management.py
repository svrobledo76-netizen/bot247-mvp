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
