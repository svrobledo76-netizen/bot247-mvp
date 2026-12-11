import sys
from pathlib import Path
from unittest.mock import Mock
import pytest

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "src")
)

TENANT = "db35eb18-9644-4377-9f0e-81cd8479ce39"
MESSAGE = "11111111-1111-4111-8111-111111111111"

APPOINTMENT = {
    "appointment_id": MESSAGE,
    "status": "confirmed",
    "google_event_id": "testevent",
    "start": "2026-12-14T10:00:00-06:00",
    "end": "2026-12-14T10:30:00-06:00",
    "service": "Limpieza dental DEMO"
}


def test_booking_disabled(monkeypatch):
    from ycloud.booking_config import mensaje_admitido

    monkeypatch.setenv("YCLOUD_BOOKING_ENABLED", "false")

    assert mensaje_admitido("precio", {"precio"})
    assert not mensaje_admitido("quiero una cita", {"precio"})


def test_booking_enabled(monkeypatch):
    from ycloud.booking_config import mensaje_admitido

    monkeypatch.setenv("YCLOUD_BOOKING_ENABLED", "true")

    assert mensaje_admitido("quiero una cita", set())
    assert mensaje_admitido("confirmo", set())
    assert not mensaje_admitido("", set())
    assert not mensaje_admitido("x" * 4097, set())


def test_confirmed_booking_recovered(monkeypatch):
    import booking_chat
    import calendar_manager

    lookup = Mock(return_value=APPOINTMENT.copy())
    booking = Mock()
    proposal = Mock()

    monkeypatch.setattr(
        calendar_manager,
        "find_appointment_by_message",
        lookup
    )

    monkeypatch.setattr(
        booking_chat,
        "book_appointment",
        booking
    )

    monkeypatch.setattr(
        booking_chat.booking_store,
        "get_proposal",
        proposal
    )

    answer = booking_chat.handle_booking(
        "confirmo", [], {}, "test-session",
        tenant_id=TENANT,
        source_message_id=MESSAGE
    )

    assert "confirmada" in answer.lower()
    booking.assert_not_called()
    proposal.assert_not_called()


def test_uncertain_booking_recovered(monkeypatch):
    import booking_chat
    import calendar_manager

    uncertain = dict(APPOINTMENT, status="uncertain")

    lookup = Mock(
        side_effect=[uncertain, APPOINTMENT.copy()]
    )

    reconcile = Mock(return_value={"status": "confirmed"})

    monkeypatch.setattr(
        calendar_manager,
        "find_appointment_by_message",
        lookup
    )

    monkeypatch.setattr(
        calendar_manager,
        "reconcile_appointment",
        reconcile
    )

    booking = Mock()

    monkeypatch.setattr(
        booking_chat,
        "book_appointment",
        booking
    )

    answer = booking_chat.handle_booking(
        "confirmo", [], {}, "test-session",
        tenant_id=TENANT,
        source_message_id=MESSAGE
    )

    assert "confirmada" in answer.lower()
    reconcile.assert_called_once_with(TENANT, MESSAGE)
    booking.assert_not_called()


@pytest.mark.parametrize("status", ["pending", "uncertain"])
def test_unverified_booking_not_confirmed(monkeypatch, status):
    import booking_chat
    import calendar_manager

    existing = dict(APPOINTMENT, status=status)

    monkeypatch.setattr(
        calendar_manager,
        "find_appointment_by_message",
        Mock(return_value=existing)
    )

    monkeypatch.setattr(
        calendar_manager,
        "reconcile_appointment",
        Mock(return_value={"status": status})
    )

    booking = Mock()

    monkeypatch.setattr(
        booking_chat,
        "book_appointment",
        booking
    )

    answer = booking_chat.handle_booking(
        "confirmo", [], {}, "test-session",
        tenant_id=TENANT,
        source_message_id=MESSAGE
    )

    assert "confirmada" not in answer.lower()
    booking.assert_not_called()
