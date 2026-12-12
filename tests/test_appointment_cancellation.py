import sys
from pathlib import Path
from datetime import datetime, timezone
from uuid import UUID
from unittest.mock import patch

import pytest

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "src")
)

from ycloud.appointment_management import (
    solicita_cancelacion,
    solicita_gestion,
    responder_cancelacion,
    codigo_cita
)

from ycloud.appointment_calendar import verificar_evento


@pytest.mark.parametrize("mensaje", [
    "Cancelar cita",
    "Quiero cancelar mi cita",
    "Necesito cancelar mi cita",
    "CANCELAR CITA aabbccddeeff",
    "CONFIRMAR CANCELACION 123456789abc",
    "Confirmar cancelacion",
])
def test_intencion_cancelacion(mensaje):
    assert solicita_cancelacion(mensaje)


@pytest.mark.parametrize("mensaje", [
    "Hola",
    "Quiero agendar una cita",
    "Si",
    "Confirmo",
    "Cuanto cuesta una limpieza",
    "Mis citas",
])
def test_no_confundir_intenciones(mensaje):
    assert not solicita_cancelacion(mensaje)


def test_gestion_conserva_consultas():
    assert solicita_gestion("Mis citas")
    assert solicita_gestion("Que citas tengo")


def test_gestion_incluye_cancelacion():
    assert solicita_gestion("Cancelar cita")


def test_codigo_estable():
    identificador = UUID(
        "12345678-9abc-4000-8000-000000000001"
    )

    assert codigo_cita(identificador) == "123456789abc"


def test_cancelacion_desactivada(monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_APPOINTMENT_OPERATIONS_ENABLED",
        "false"
    )

    with patch(
        "ycloud.appointment_management.consultar_citas"
    ) as consultar:

        respuesta = responder_cancelacion(
            "tenant", "negocio", "cliente",
            "mensaje", "Cancelar cita"
        )

        assert "recepcion" in respuesta
        consultar.assert_not_called()


def test_mensaje_normal_no_activa_cancelacion():
    assert responder_cancelacion(
        "tenant", "negocio", "cliente",
        "mensaje", "Hola"
    ) is None


@pytest.fixture
def evento():

    return {
        "id": "evento123",
        "status": "confirmed",
        "extendedProperties": {
            "private": {
                "contesta_appointment_id": "cita123"
            }
        },
        "start": {
            "dateTime": "2026-12-15T15:00:00+00:00"
        },
        "end": {
            "dateTime": "2026-12-15T15:30:00+00:00"
        }
    }


def validar(evento):

    return verificar_evento(
        evento,
        "cita123",
        "evento123",
        datetime(
            2026, 12, 15, 15, 0,
            tzinfo=timezone.utc
        ),
        datetime(
            2026, 12, 15, 15, 30,
            tzinfo=timezone.utc
        )
    )


def test_evento_correcto(evento):
    assert validar(evento)


def test_evento_ajeno(evento):
    evento["id"] = "otro_evento"
    assert not validar(evento)


def test_identidad_incorrecta(evento):

    evento["extendedProperties"]["private"][
        "contesta_appointment_id"
    ] = "otra_cita"

    assert not validar(evento)


def test_evento_cancelado(evento):
    evento["status"] = "cancelled"
    assert not validar(evento)


def test_evento_reprogramado(evento):

    evento["start"]["dateTime"] = (
        "2026-12-15T16:00:00+00:00"
    )

    assert not validar(evento)


def test_evento_sin_identidad(evento):
    del evento["extendedProperties"]
    assert not validar(evento)


def test_evento_sin_horario(evento):
    del evento["start"]
    assert not validar(evento)


from unittest.mock import MagicMock
from googleapiclient.errors import HttpError

from ycloud.appointment_calendar import (
    cancelar_evento,
    comprobar_cancelacion
)


def error_google(status):

    respuesta = MagicMock()
    respuesta.status = status
    respuesta.reason = "Test error"

    return HttpError(respuesta, b"{}")


@pytest.mark.parametrize(
    "escenario, esperado, elimina",
    [
        ("success", "cancelled", True),
        ("modified", "review_required", False),
        ("blocked", "blocked", False),
        ("no_etag", "review_required", False),
        ("precondition", "review_required", True),
        ("timeout", "uncertain", True),
        ("after_404", "uncertain", True),
        ("after_410", "uncertain", True),
        ("after_403", "uncertain", True),
        ("still_confirmed", "uncertain", True),
        ("before_404", "unavailable", False),
    ]
)
def test_motor_cancelacion(
    evento, escenario, esperado, elimina
):

    evento["etag"] = '"version1"'

    inicio = datetime(
        2026, 12, 15, 15, 0,
        tzinfo=timezone.utc
    )

    fin = datetime(
        2026, 12, 15, 15, 30,
        tzinfo=timezone.utc
    )

    google = MagicMock()
    api = google.events.return_value

    eliminado = {
        "id": "evento123",
        "status": "cancelled"
    }

    posterior = eliminado

    delete = api.delete.return_value
    delete.headers = {}

    if escenario == "modified":
        evento["start"]["dateTime"] = (
            "2026-12-15T16:00:00+00:00"
        )

    if escenario == "no_etag":
        del evento["etag"]

    if escenario == "precondition":
        delete.execute.side_effect = error_google(412)

    if escenario == "timeout":
        delete.execute.side_effect = TimeoutError()

    if escenario == "after_404":
        posterior = error_google(404)

    if escenario == "after_410":
        posterior = error_google(410)

    if escenario == "after_403":
        posterior = error_google(403)

    if escenario == "still_confirmed":
        posterior = evento

    if escenario == "before_404":
        api.get.return_value.execute.side_effect = [
            error_google(404)
        ]
    else:
        api.get.return_value.execute.side_effect = [
            evento, posterior
        ]

    with patch(
        "ycloud.appointment_calendar.get_connection",
        return_value={
            "active": True,
            "calendar_id": "calendar_demo"
        }
    ), patch(
        "ycloud.appointment_calendar.get_calendar_service",
        return_value=google
    ):

        resultado = cancelar_evento(
            "tenant_demo",
            "cita123",
            "evento123",
            inicio,
            fin,
            autorizado=lambda: escenario != "blocked"
        )

    assert resultado == esperado

    if elimina:
        api.delete.assert_called_once()
        assert delete.headers["If-Match"] == '"version1"'
        delete.execute.assert_called_once_with(num_retries=0)
    else:
        api.delete.assert_not_called()


@pytest.mark.parametrize(
    "escenario, esperado",
    [
        ("cancelled", "cancelled"),
        ("confirmed", "still_confirmed"),
        ("modified", "review_required"),
        ("404", "not_found"),
        ("410", "not_found"),
        ("403", "unavailable"),
    ]
)
def test_recuperacion_sin_eliminar(
    evento, escenario, esperado
):

    google = MagicMock()
    api = google.events.return_value

    if escenario == "cancelled":
        evento["status"] = "cancelled"

    if escenario == "modified":
        evento["id"] = "otro_evento"

    if escenario in {"404", "410", "403"}:
        api.get.return_value.execute.side_effect = (
            error_google(int(escenario))
        )
    else:
        api.get.return_value.execute.return_value = evento

    with patch(
        "ycloud.appointment_calendar.get_connection",
        return_value={
            "active": True,
            "calendar_id": "calendar_demo"
        }
    ), patch(
        "ycloud.appointment_calendar.get_calendar_service",
        return_value=google
    ):

        resultado = comprobar_cancelacion(
            "tenant_demo",
            "cita123",
            "evento123",
            datetime(
                2026, 12, 15, 15, 0,
                tzinfo=timezone.utc
            ),
            datetime(
                2026, 12, 15, 15, 30,
                tzinfo=timezone.utc
            )
        )

    assert resultado == esperado
    api.delete.assert_not_called()
