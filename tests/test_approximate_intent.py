
import sys
import pytest

sys.path.insert(0, "src")

from ycloud.conversation_state import interpretar


@pytest.mark.parametrize("mensaje, esperado", [
    ("cuanta tarda", ("duracion", "")),
    ("cuanto tardaa", ("duracion", "")),
    ("cuanto durra", ("duracion", "")),
    ("cuanto kuesta una limpieza dental",
     ("precio", "limpieza dental")),
    ("cuanto cuestaa una consulta dental",
     ("precio", "consulta dental")),
    ("y cuanta tarda", ("duracion", "")),
    ("cancelar cita", (None, None)),
    ("quiero confirmar mi cita", (None, None)),
    ("no quiero reservar", (None, None)),
    ("buenas tardes", (None, None)),
    ("a nombre de jose perez", (None, None)),
    ("cuanto cuesta una limpieza dental",
     ("precio", "limpieza dental")),
])
def test_approximate_intent(mensaje, esperado):
    assert interpretar(mensaje) == esperado
