import os


def reservas_activas():
    return (
        os.getenv(
            "YCLOUD_BOOKING_ENABLED", "false"
        ).lower() == "true"
    )


def mensaje_admitido(
    texto, preguntas_demo, *, multicliente=False
):
    if not isinstance(texto, str):
        return False

    texto = texto.strip()

    if not texto or len(texto) > 4096:
        return False

    return (
        multicliente or texto.casefold() in preguntas_demo
        or reservas_activas()
    )
