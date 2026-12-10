import unicodedata
import re


def normalizar(texto):

    texto = unicodedata.normalize("NFKD", texto)

    texto = "".join(
        c for c in texto
        if not unicodedata.combining(c)
    )

    texto = texto.casefold()

    texto = re.sub(r"[^\w\s]", "", texto)

    return " ".join(texto.split())


SERVICIOS_DEMO = {
    "limpieza": "limpieza dental",
    "consulta": "consulta dental",
    "implantes": "cirugia de implantes dentales"
}


PREGUNTAS_DEPENDIENTES = {
    "cuanto cuesta",
    "cual es el precio",
    "cuanto cobran",
    "que precio tiene",
    "cual es su costo"
}


def detectar_servicio(texto):

    texto = normalizar(texto)
    palabras = set(texto.split())

    encontrados = [
        servicio
        for palabra, servicio in SERVICIOS_DEMO.items()
        if palabra in palabras
    ]

    if len(encontrados) == 1:
        return encontrados[0]

    return None


def contextualizar_pregunta(pregunta, historial=None):

    if not isinstance(pregunta, str):
        raise ValueError("Pregunta invalida")

    actual = normalizar(pregunta)

    referencias = {
        "y la consulta": "consulta dental",
        "y la limpieza": "limpieza dental",
        "y los implantes": "cirugia de implantes dentales"
    }

    if actual in referencias:

        return (
            "Cuanto cuesta una "
            + referencias[actual]
            + "?"
        )

    if actual not in PREGUNTAS_DEPENDIENTES:
        return pregunta

    for item in reversed(historial or []):

        if not isinstance(item, dict):
            continue

        if item.get("role") != "user":
            continue

        contenido = item.get("content")

        if not isinstance(contenido, str):
            continue

        anterior = normalizar(contenido)

        if anterior in PREGUNTAS_DEPENDIENTES:
            continue

        servicio = detectar_servicio(contenido)

        if servicio:

            return (
                "Cuanto cuesta una "
                + servicio
                + "?"
            )

        break

    return pregunta
