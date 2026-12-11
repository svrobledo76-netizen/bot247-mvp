
import sys
import pytest
from datetime import datetime
from unittest.mock import Mock

sys.path.insert(0, "src")

import reconcile_admin as admin

TENANT = "db35eb18-9644-4377-9f0e-81cd8479ce39"
APPOINTMENT = "11111111-1111-4111-8111-111111111111"
START = datetime.fromisoformat("2026-12-14T10:00:00-06:00")


@pytest.mark.parametrize("status, apply, result, expected", [
    ("pending", False, "confirmed", "review"),
    ("pending", True, "confirmed", "confirmed"),
    ("uncertain", True, "confirmed", "confirmed"),
    ("uncertain", True, "uncertain", "review"),
    ("pending", True, "uncertain", "review"),
])
def test_admin_recovery(
    monkeypatch, status, apply, result, expected
):
    monkeypatch.setattr(
        admin, "find_candidates",
        Mock(return_value=[
            (TENANT, APPOINTMENT, status, START)
        ])
    )

    reconcile = Mock(return_value={"status": result})

    monkeypatch.setattr(
        admin, "reconcile_appointment", reconcile
    )

    summary = admin.run_reconciliation(apply=apply)

    assert summary["detected"] == 1
    assert summary[expected] == 1
    assert summary["errors"] == 0

    if apply:
        reconcile.assert_called_once_with(
            TENANT, APPOINTMENT
        )
    else:
        reconcile.assert_not_called()
        assert summary["confirmed"] == 0
