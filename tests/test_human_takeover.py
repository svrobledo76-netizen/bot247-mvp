import pytest
from unittest.mock import MagicMock
from ycloud import human_takeover as ht


TENANT = "11111111-1111-4111-8111-111111111111"
NEGOCIO = "+12025550101"
CLIENTE = "+12025550102"
MENSAJE = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def activo(monkeypatch):
    monkeypatch.setenv(
        "YCLOUD_HUMAN_TAKEOVER_ENABLED", "true"
    )


def test_takeover_disabled(monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_HUMAN_TAKEOVER_ENABLED", "false"
    )

    cur = MagicMock()

    assert ht.ia_pausada(
        cur, TENANT, NEGOCIO, CLIENTE
    ) is False

    cur.execute.assert_not_called()


def test_active_pause(activo):

    cur = MagicMock()
    cur.fetchone.return_value = (True,)

    assert ht.ia_pausada(
        cur, TENANT, NEGOCIO, CLIENTE
    ) is True


def test_no_active_pause(activo):

    cur = MagicMock()
    cur.fetchone.return_value = (False,)

    assert ht.ia_pausada(
        cur, TENANT, NEGOCIO, CLIENTE
    ) is False


def test_message_during_pause(activo):

    cur = MagicMock()
    cur.fetchone.return_value = (True,)

    assert ht.mensaje_intervenido(
        cur, TENANT, NEGOCIO, CLIENTE, MENSAJE
    ) is True


def test_message_not_intervened(activo):

    cur = MagicMock()
    cur.fetchone.return_value = (False,)

    assert ht.mensaje_intervenido(
        cur, TENANT, NEGOCIO, CLIENTE, MENSAJE
    ) is False


def test_tenant_and_conversation_scope(activo):

    cur = MagicMock()
    cur.fetchone.return_value = (False,)

    ht.mensaje_intervenido(
        cur, TENANT, NEGOCIO, CLIENTE, MENSAJE
    )

    sql, params = cur.execute.call_args.args

    assert params == (
        MENSAJE, TENANT, NEGOCIO, CLIENTE
    )

    assert "m.tenant_id = e.tenant_id" in sql
    assert "m.de = e.cliente" in sql
    assert "m.para = e.negocio" in sql


def test_old_messages_are_not_reactivated(activo):

    cur = MagicMock()
    cur.fetchone.return_value = (True,)

    ht.mensaje_intervenido(
        cur, TENANT, NEGOCIO, CLIENTE, MENSAJE
    )

    sql = cur.execute.call_args.args[0]

    assert "m.timestamp <= e.ai_paused_until" in sql


def test_api_status_does_not_pause(activo):

    cur = MagicMock()

    evento = {
        "type": "whatsapp.message.updated"
    }

    assert ht.procesar_intervencion_humana(
        cur, evento
    ) == "ignored"

    cur.execute.assert_not_called()


def test_invalid_echo_ignored(activo):

    cur = MagicMock()

    evento = {
        "type": ht.EVENTO_HUMANO,
        "whatsappMessage": None
    }

    assert ht.procesar_intervencion_humana(
        cur, evento
    ) == "ignored"

    cur.execute.assert_not_called()


def test_group_message_ignored(activo):

    cur = MagicMock()

    evento = {
        "type": ht.EVENTO_HUMANO,
        "whatsappMessage": {
            "groupId": "test-group"
        }
    }

    assert ht.procesar_intervencion_humana(
        cur, evento
    ) == "ignored"

    cur.execute.assert_not_called()


def test_disabled_echo_ignored(monkeypatch):

    monkeypatch.setenv(
        "YCLOUD_HUMAN_TAKEOVER_ENABLED", "false"
    )

    cur = MagicMock()

    assert ht.procesar_intervencion_humana(
        cur, {"type": ht.EVENTO_HUMANO}
    ) == "ignored"

    cur.execute.assert_not_called()
