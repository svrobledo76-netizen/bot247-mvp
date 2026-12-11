
import sys
from unittest.mock import Mock, MagicMock

sys.path.insert(0, "src")

from ycloud import appointment_recovery as recovery
import calendar_manager

TENANT = "db35eb18-9644-4377-9f0e-81cd8479ce39"


def activar(monkeypatch):
    monkeypatch.setenv(
        "YCLOUD_APPOINTMENT_RECOVERY_ENABLED", "true"
    )
    monkeypatch.setenv("YCLOUD_TENANT_ID", TENANT)


def test_disabled(monkeypatch):
    monkeypatch.setenv(
        "YCLOUD_APPOINTMENT_RECOVERY_ENABLED", "false"
    )

    buscar = Mock()
    monkeypatch.setattr(recovery, "buscar_citas", buscar)

    result = recovery.recuperar_citas()

    assert result["detected"] == 0
    buscar.assert_not_called()


def test_empty(monkeypatch):
    activar(monkeypatch)

    monkeypatch.setattr(
        recovery, "buscar_citas", Mock(return_value=[])
    )

    result = recovery.recuperar_citas()
    assert result["detected"] == 0
    assert result["errors"] == 0


def test_confirmed(monkeypatch):
    activar(monkeypatch)

    buscar = Mock(return_value=["appointment-1"])
    monkeypatch.setattr(recovery, "buscar_citas", buscar)

    reconcile = Mock(return_value={"status": "confirmed"})

    monkeypatch.setattr(
        calendar_manager, "reconcile_appointment", reconcile
    )

    result = recovery.recuperar_citas()

    assert result["confirmed"] == 1
    buscar.assert_called_once_with(TENANT)
    reconcile.assert_called_once_with(
        TENANT, "appointment-1"
    )


def test_uncertain(monkeypatch):
    activar(monkeypatch)

    monkeypatch.setattr(
        recovery, "buscar_citas",
        Mock(return_value=["appointment-1"])
    )

    monkeypatch.setattr(
        calendar_manager, "reconcile_appointment",
        Mock(return_value={"status": "uncertain"})
    )

    result = recovery.recuperar_citas()

    assert result["review"] == 1
    assert result["confirmed"] == 0


def test_failure_does_not_stop_batch(monkeypatch):
    activar(monkeypatch)

    monkeypatch.setattr(
        recovery, "buscar_citas",
        Mock(return_value=["appointment-1", "appointment-2"])
    )

    monkeypatch.setattr(
        calendar_manager, "reconcile_appointment",
        Mock(side_effect=[
            TimeoutError(),
            {"status": "confirmed"}
        ])
    )

    result = recovery.recuperar_citas()

    assert result["detected"] == 2
    assert result["errors"] == 1
    assert result["confirmed"] == 1


def test_tenant_and_limit(monkeypatch):
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = [("appointment-1",)]

    monkeypatch.setattr(
        recovery, "conectar", Mock(return_value=conn)
    )

    assert recovery.buscar_citas(TENANT) == ["appointment-1"]

    sql, params = cur.execute.call_args.args

    assert "tenant_id = %s" in sql
    assert "15 minutes" in sql
    assert "LIMIT %s" in sql
    assert params[0] == TENANT
    assert params[-1] == 5
    assert "CASE WHEN id >" in sql
    conn.close.assert_called_once()
