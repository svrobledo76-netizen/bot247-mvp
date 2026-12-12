import asyncio
import pytest

from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock, AsyncMock

from ycloud import reminder_dispatch as dispatch


TENANT = "11111111-1111-4111-8111-111111111111"
APPOINTMENT = "22222222-2222-4222-8222-222222222222"
MESSAGE = "33333333-3333-4333-8333-333333333333"

NEGOCIO = "+12025550101"
CLIENTE = "+12025550102"


@pytest.fixture
def entorno(monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_REMINDERS_ENABLED", "true"
    )

    monkeypatch.setenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "true"
    )

    start = datetime.now(timezone.utc) + timedelta(hours=1)
    end = start + timedelta(minutes=30)

    fila = (
        MESSAGE,
        TENANT,
        NEGOCIO,
        CLIENTE,
        APPOINTMENT,
        "event-test",
        start,
        end,
        {
            "template_name": "contesta_cita_1h",
            "language": "es_MX"
        },
        "America/Mexico_City"
    )

    mocks = {
        "buscar_recordatorios": MagicMock(
            return_value=[fila]
        ),
        "verificar_cita": MagicMock(
            return_value="confirmed"
        ),
        "reservar_envio": MagicMock(
            return_value=True
        ),
        "invalidar": MagicMock(),
        "finalizar_salida": MagicMock(),
        "enviar_recordatorio": AsyncMock(
            return_value={
                "id": "mock-test",
                "status": "accepted",
                "simulated": True
            }
        )
    }

    for nombre, mock in mocks.items():
        monkeypatch.setattr(dispatch, nombre, mock)

    return mocks


def ejecutar():
    return asyncio.run(
        dispatch.despachar_recordatorio()
    )


def test_disabled_dispatch(entorno, monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_REMINDERS_ENABLED", "false"
    )

    assert ejecutar() is None

    entorno["buscar_recordatorios"].assert_not_called()
    entorno["enviar_recordatorio"].assert_not_called()


def test_no_pending_reminders(entorno):

    entorno["buscar_recordatorios"].return_value = []

    assert ejecutar() is None

    entorno["enviar_recordatorio"].assert_not_called()


def test_calendar_unavailable(entorno):

    entorno["verificar_cita"].return_value = "unavailable"

    assert ejecutar() is None

    entorno["reservar_envio"].assert_not_called()
    entorno["enviar_recordatorio"].assert_not_called()
    entorno["invalidar"].assert_not_called()


def test_cancelled_appointment(entorno):

    entorno["verificar_cita"].return_value = "cancelled"

    assert ejecutar() is None

    entorno["invalidar"].assert_called_once_with(
        MESSAGE, TENANT, False
    )

    entorno["enviar_recordatorio"].assert_not_called()


def test_rescheduled_appointment(entorno):

    entorno["verificar_cita"].return_value = "rescheduled"

    assert ejecutar() is None

    entorno["invalidar"].assert_called_once_with(
        MESSAGE, TENANT, True
    )

    entorno["enviar_recordatorio"].assert_not_called()


def test_send_reservation_denied(entorno):

    entorno["reservar_envio"].return_value = False

    assert ejecutar() is None

    entorno["enviar_recordatorio"].assert_not_called()


def test_successful_dispatch(entorno):

    resultado = ejecutar()

    assert resultado["estado"] == "accepted"
    assert resultado["simulated"] is True

    entorno["enviar_recordatorio"].assert_awaited_once()
    entorno["finalizar_salida"].assert_called_once()


def test_authorization_revoked(entorno):

    entorno["enviar_recordatorio"].side_effect = (
        ValueError("Recordatorio no autorizado")
    )

    resultado = ejecutar()

    assert resultado["estado"] == "failed"

    entorno["finalizar_salida"].assert_called_once_with(
        MESSAGE,
        "failed",
        tenant_id=TENANT,
        sender=NEGOCIO
    )


def test_uncertain_send_not_retried(entorno):

    entorno["enviar_recordatorio"].side_effect = (
        TimeoutError()
    )

    resultado = ejecutar()

    assert resultado["estado"] == "uncertain"

    entorno["enviar_recordatorio"].assert_awaited_once()

    entorno["finalizar_salida"].assert_called_once_with(
        MESSAGE,
        "uncertain",
        tenant_id=TENANT,
        sender=NEGOCIO
    )
