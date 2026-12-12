
import sys
import asyncio
import pytest
from unittest.mock import Mock, MagicMock, AsyncMock

sys.path.insert(0, "src")

from ycloud import appointment_recovery as recovery
from ycloud import worker

TENANT = "db35eb18-9644-4377-9f0e-81cd8479ce39"


def test_rotation(monkeypatch):
    monkeypatch.setattr(recovery, "_ultimo_revisado", {})

    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value

    cur.fetchall.side_effect = [
        [("appointment-1",), ("appointment-2",)],
        [("appointment-3",)]
    ]

    monkeypatch.setattr(
        recovery, "conectar", Mock(return_value=conn)
    )

    recovery.buscar_citas(TENANT)
    assert recovery._ultimo_revisado[TENANT] == "appointment-2"

    recovery.buscar_citas(TENANT)
    assert recovery._ultimo_revisado[TENANT] == "appointment-3"

    params = cur.execute.call_args.args[1]
    assert params[1] == "appointment-2"


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("operations_enabled", [True, False])
def test_worker_activation(
    monkeypatch, enabled, operations_enabled
):
    monkeypatch.setattr(
        worker, "recuperacion_activa",
        Mock(return_value=enabled)
    )

    monkeypatch.setenv(
        "YCLOUD_APPOINTMENT_OPERATIONS_ENABLED",
        str(operations_enabled).lower()
    )

    monkeypatch.setenv(
        "YCLOUD_APPOINTMENT_RESCHEDULING_ENABLED",
        "false"
    )

    run = AsyncMock(return_value=0)
    monkeypatch.setattr(worker, "run_in_threadpool", run)

    sleep = AsyncMock(
        side_effect=asyncio.CancelledError()
    )

    monkeypatch.setattr(worker.asyncio, "sleep", sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker.trabajador_recuperacion_citas())

    expected = []

    if enabled:
        expected.append(worker.recuperar_citas)

    if operations_enabled:
        expected.append(worker.recuperar_cancelaciones)

    expected.append(worker.recuperar_reprogramaciones)

    assert [c.args[0] for c in run.await_args_list] == expected
    sleep.assert_awaited_once_with(worker.RECOVERY_INTERVAL)


@pytest.mark.parametrize("failure_index", [0, 1, 2])
def test_worker_failure(monkeypatch, failure_index):

    monkeypatch.setattr(
        worker, "recuperacion_activa",
        Mock(return_value=True)
    )

    monkeypatch.setenv(
        "YCLOUD_APPOINTMENT_OPERATIONS_ENABLED", "true"
    )

    results = [0, 0, 0, 0, 0, 0]
    results[failure_index] = TimeoutError()

    run = AsyncMock(side_effect=results)

    monkeypatch.setattr(worker, "run_in_threadpool", run)

    sleep = AsyncMock(side_effect=[
        None,
        asyncio.CancelledError()
    ])

    monkeypatch.setattr(worker.asyncio, "sleep", sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker.trabajador_recuperacion_citas())

    expected = [
        worker.recuperar_citas,
        worker.recuperar_cancelaciones,
        worker.recuperar_reprogramaciones
    ] * 2

    assert [c.args[0] for c in run.await_args_list] == expected
