import pytest

from unittest.mock import MagicMock
from datetime import datetime, timezone, timedelta

from ycloud import reminder_consent as consent
from ycloud import reminder_scheduler as scheduler
from ycloud import reminder_client as client
from ycloud import reminder_sync as sync


TENANT = "11111111-1111-4111-8111-111111111111"
APPOINTMENT = "22222222-2222-4222-8222-222222222222"
MESSAGE = "33333333-3333-4333-8333-333333333333"

NEGOCIO = "+12025550101"
CLIENTE = "+12025550102"


@pytest.fixture
def activo(monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_REMINDERS_ENABLED", "true"
    )


def test_reminders_disabled(monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_REMINDERS_ENABLED", "false"
    )

    assert not consent.recordatorios_activos()


def test_reminders_enabled(activo):

    assert consent.recordatorios_activos()


def test_consent_disabled(monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_REMINDERS_ENABLED", "false"
    )

    cur = MagicMock()

    assert not consent.registrar_consentimiento(
        cur, TENANT, APPOINTMENT, MESSAGE
    )

    cur.execute.assert_not_called()


def test_consent_without_whatsapp_message(activo):

    cur = MagicMock()

    assert not consent.registrar_consentimiento(
        cur, TENANT, APPOINTMENT, None
    )

    cur.execute.assert_not_called()


def test_explicit_consent(activo):

    cur = MagicMock()

    cur.fetchone.return_value = (
        CLIENTE,
        NEGOCIO,
        "SI CON RECORDATORIOS"
    )

    cur.rowcount = 1

    assert consent.registrar_consentimiento(
        cur, TENANT, APPOINTMENT, MESSAGE
    )

    assert cur.execute.call_count == 2


def test_normal_confirmation_not_consent(activo):

    cur = MagicMock()

    cur.fetchone.return_value = (
        CLIENTE, NEGOCIO, "si"
    )

    assert not consent.registrar_consentimiento(
        cur, TENANT, APPOINTMENT, MESSAGE
    )

    assert cur.execute.call_count == 1


def test_accented_consent(activo):

    cur = MagicMock()

    cur.fetchone.return_value = (
        CLIENTE,
        NEGOCIO,
        "S\u00cd CON RECORDATORIOS"
    )

    cur.rowcount = 1

    assert consent.registrar_consentimiento(
        cur, TENANT, APPOINTMENT, MESSAGE
    )


def test_revoke_consent():

    cur = MagicMock()

    assert consent.revocar_consentimiento(
        cur,
        TENANT,
        NEGOCIO,
        CLIENTE,
        "BAJA RECORDATORIOS"
    )

    assert cur.execute.call_count == 2


def test_regular_message_not_revocation():

    cur = MagicMock()

    assert not consent.revocar_consentimiento(
        cur,
        TENANT,
        NEGOCIO,
        CLIENTE,
        "Hola"
    )

    cur.execute.assert_not_called()


def test_scheduler_disabled(monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_REMINDERS_ENABLED", "false"
    )

    cur = MagicMock()

    assert scheduler.programar_recordatorios(cur) == 0

    cur.execute.assert_not_called()


def test_scheduler_idempotency_clause(activo):

    cur = MagicMock()
    cur.rowcount = 2

    assert scheduler.programar_recordatorios(cur) == 2

    sql = cur.execute.call_args.args[0]

    assert "ON CONFLICT (" in sql
    assert "DO UPDATE SET" in sql
    assert "invalidated_before_send" in sql
    assert "ycloud_message_id IS NULL" in sql
    assert "wamid IS NULL" in sql
    assert "reminders_opt_in = true" in sql
    assert "INTERVAL '24 hours'" in sql
    assert "INTERVAL '1 hour'" in sql


def test_template_payload():

    payload = client.construir_payload(
        NEGOCIO,
        CLIENTE,
        "contesta_cita_24h",
        "es_MX",
        "15/12/2026",
        "09:00"
    )

    assert payload["type"] == "template"

    assert payload["template"]["name"] == (
        "contesta_cita_24h"
    )

    parameters = (
        payload["template"]
        ["components"][0]["parameters"]
    )

    assert parameters[0]["text"] == "15/12/2026"
    assert parameters[1]["text"] == "09:00"


def test_invalid_template_name():

    with pytest.raises(ValueError):

        client.construir_payload(
            NEGOCIO,
            CLIENTE,
            "invalid template",
            "es_MX",
            "15/12/2026",
            "09:00"
        )


def test_same_sender_and_recipient_rejected():

    with pytest.raises(ValueError):

        client.construir_payload(
            NEGOCIO,
            NEGOCIO,
            "contesta_cita_1h",
            "es_MX",
            "15/12/2026",
            "09:00"
        )


def test_calendar_unavailable_preserves_data():

    cur = MagicMock()

    start = datetime.now(timezone.utc)
    end = start + timedelta(minutes=30)

    resultado = sync.aplicar_cambio(
        cur,
        TENANT,
        APPOINTMENT,
        "event-test",
        start,
        end,
        {"status": "unavailable"}
    )

    assert resultado == "unchanged"

    cur.execute.assert_not_called()
