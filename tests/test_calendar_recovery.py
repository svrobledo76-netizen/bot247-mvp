
import sys
import pytest
from datetime import datetime
from unittest.mock import MagicMock

sys.path.insert(0, "src")

import calendar_manager as cm

TENANT = "db35eb18-9644-4377-9f0e-81cd8479ce39"
APPOINTMENT = "11111111-1111-4111-8111-111111111111"
EVENT = "11111111111141118111111111111111"

START = datetime.fromisoformat("2026-12-14T10:00:00-06:00")
END = datetime.fromisoformat("2026-12-14T10:30:00-06:00")


@pytest.mark.parametrize("status", ["pending", "uncertain"])
@pytest.mark.parametrize("scenario", [
    "valid",
    "wrong_id",
    "wrong_owner",
    "wrong_time",
    "cancelled",
    "api_failure"
])
def test_reconciliation(monkeypatch, status, scenario):

    read_conn = MagicMock()
    read_cur = read_conn.cursor.return_value.__enter__.return_value
    read_cur.fetchone.return_value = (status, EVENT, START, END)

    write_conn = MagicMock()
    write_cur = write_conn.cursor.return_value.__enter__.return_value
    write_cur.rowcount = 1

    db = MagicMock(side_effect=[read_conn, write_conn])
    monkeypatch.setattr(cm, "get_conn", db)

    monkeypatch.setattr(cm, "get_connection", MagicMock(
        return_value={"calendar_id": "test-calendar"}
    ))

    google = MagicMock()
    monkeypatch.setattr(cm, "get_calendar_service",
                        MagicMock(return_value=google))

    event = {
        "id": EVENT,
        "status": "confirmed",
        "start": {"dateTime": START.isoformat()},
        "end": {"dateTime": END.isoformat()},
        "extendedProperties": {
            "private": {
                "contesta_appointment_id": APPOINTMENT
            }
        }
    }

    if scenario == "wrong_id":
        event["id"] = "different"

    elif scenario == "wrong_owner":
        event["extendedProperties"]["private"][
            "contesta_appointment_id"
        ] = "different"

    elif scenario == "wrong_time":
        event["start"]["dateTime"] = END.isoformat()

    elif scenario == "cancelled":
        event["status"] = "cancelled"

    execute = google.events.return_value.get.return_value.execute

    if scenario == "api_failure":
        execute.side_effect = TimeoutError()
    else:
        execute.return_value = event

    result = cm.reconcile_appointment(TENANT, APPOINTMENT)

    if scenario == "valid":
        assert result["status"] == "confirmed"
        assert db.call_count == 2
        write_conn.commit.assert_called_once()
    else:
        assert result["status"] == "uncertain"
        assert db.call_count == 1
        write_conn.commit.assert_not_called()

    google.events.return_value.insert.assert_not_called()
