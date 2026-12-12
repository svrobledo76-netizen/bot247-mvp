from unittest.mock import MagicMock

import pytest

from ycloud import ai_queue as queue


TENANT = "11111111-1111-4111-8111-111111111111"
MESSAGE = "22222222-2222-4222-8222-222222222222"

RESPUESTA = (
    "Hemos desactivado tus recordatorios."
)


def test_fixed_response_completed(monkeypatch):

    cur = MagicMock()
    job = {"id": "job-test"}

    encolar = MagicMock(
        return_value="job-test"
    )

    reservar = MagicMock(
        return_value=job
    )

    completar = MagicMock(
        return_value="outbound-test"
    )

    monkeypatch.setattr(
        queue, "encolar_generacion", encolar
    )

    monkeypatch.setattr(
        queue, "reservar_generacion", reservar
    )

    monkeypatch.setattr(
        queue, "completar_generacion", completar
    )

    resultado = queue.completar_respuesta_fija(
        cur, TENANT, MESSAGE, RESPUESTA
    )

    assert resultado == "outbound-test"

    encolar.assert_called_once_with(
        cur, TENANT, MESSAGE
    )

    reservar.assert_called_once_with(
        cur, TENANT, MESSAGE
    )

    completar.assert_called_once_with(
        cur, job, RESPUESTA
    )


def test_duplicate_response_not_created(monkeypatch):

    cur = MagicMock()

    encolar = MagicMock(return_value=None)
    reservar = MagicMock()
    completar = MagicMock()

    monkeypatch.setattr(
        queue, "encolar_generacion", encolar
    )

    monkeypatch.setattr(
        queue, "reservar_generacion", reservar
    )

    monkeypatch.setattr(
        queue, "completar_generacion", completar
    )

    assert queue.completar_respuesta_fija(
        cur, TENANT, MESSAGE, RESPUESTA
    ) is None

    reservar.assert_not_called()
    completar.assert_not_called()


def test_failed_reservation(monkeypatch):

    cur = MagicMock()

    monkeypatch.setattr(
        queue,
        "encolar_generacion",
        MagicMock(return_value="job-test")
    )

    monkeypatch.setattr(
        queue,
        "reservar_generacion",
        MagicMock(return_value=None)
    )

    completar = MagicMock()

    monkeypatch.setattr(
        queue, "completar_generacion", completar
    )

    with pytest.raises(RuntimeError):

        queue.completar_respuesta_fija(
            cur, TENANT, MESSAGE, RESPUESTA
        )

    completar.assert_not_called()
