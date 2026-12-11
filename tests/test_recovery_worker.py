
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
def test_worker_activation(monkeypatch, enabled):

    monkeypatch.setattr(
        worker, "recuperacion_activa",
        Mock(return_value=enabled)
    )

    run = AsyncMock()
    monkeypatch.setattr(worker, "run_in_threadpool", run)

    sleep = AsyncMock(side_effect=asyncio.CancelledError())
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker.trabajador_recuperacion_citas())

    assert run.call_count == int(enabled)
    sleep.assert_awaited_once_with(300)


def test_worker_failure(monkeypatch):

    monkeypatch.setattr(
        worker, "recuperacion_activa",
        Mock(return_value=True)
    )

    run = AsyncMock(side_effect=[
        TimeoutError(),
        {}
    ])

    monkeypatch.setattr(worker, "run_in_threadpool", run)

    sleep = AsyncMock(side_effect=[
        None,
        asyncio.CancelledError()
    ])

    monkeypatch.setattr(worker.asyncio, "sleep", sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker.trabajador_recuperacion_citas())

    assert run.call_count == 2
