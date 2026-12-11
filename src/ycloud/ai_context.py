from difflib import SequenceMatcher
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


def normalizar_comercial(texto):
    texto = normalizar(texto)

    sustituciones = {
        "k": "que",
        "q": "que",
        "ke": "que",
        "xfa": "por favor",
        "xfavor": "por favor",
        "limpiesa": "limpieza",
        "limpiesa dental": "limpieza dental",
        "extracion": "extraccion",
        "extracsion": "extraccion",
        "ortodonsia": "ortodoncia"
    }

    for original, destino in sustituciones.items():
        texto = re.sub(
            r"\b" + re.escape(original) + r"\b",
            destino,
            texto
        )

    texto = re.sub(r"\s*por favor$", "", texto)

    texto = re.sub(
        r"^(?:y )?(?:en cuanto sale|cuanto sale|"
        r"en cuanto anda|cuanto vale|"
        r"en cuanto esta|cuanto me cuesta)\b",
        "cuanto cuesta",
        texto
    )

    texto = re.sub(
        r"^y (?=cuanto|cual|que precio)",
        "",
        texto
    )

    return aproximar_intencion(" ".join(texto.split()))


INTENCIONES_COMERCIALES = (
    "cuanto cuesta",
    "cuanto tarda",
    "cuanto dura",
    "cuanto tiempo tarda",
    "cuanto tiempo dura",
    "cuanto tiempo lleva",
    "cuanto tiempo toma",
    "cuanto cobran",
    "que precio tiene",
    "que duracion tiene",
    "cual es el precio",
    "cual es la duracion"
)


def aproximar_intencion(texto):
    palabras = texto.removeprefix("y ").split()

    if not palabras:
        return texto

    if any(p in palabras for p in (
        "no", "ni", "cancelar", "cambiar",
        "reservar", "agendar", "cita", "confirmar"
    )):
        return texto

    candidatos = []

    for patron in INTENCIONES_COMERCIALES:
        partes = patron.split()
        n = len(partes)

        if len(palabras) < n:
            continue

        fragmento = " ".join(palabras[:n])

        if fragmento == patron:
            return texto

        puntuacion = SequenceMatcher(
            None, fragmento, patron
        ).ratio()

        if puntuacion >= 0.90:
            candidatos.append(
                (puntuacion, n, patron)
            )

    candidatos.sort(reverse=True)

    if not candidatos:
        return texto

    if len(candidatos) > 1:
        if candidatos[0][0] - candidatos[1][0] < 0.05:
            return texto

    _, n, patron = candidatos[0]

    return " ".join(
        [patron] + palabras[n:]
    )
