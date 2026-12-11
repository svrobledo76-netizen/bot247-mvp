
import sys
import asyncio
import pytest
from unittest.mock import Mock

sys.path.insert(0, "src")

from ycloud import ycloud_client as client
from ycloud import tenant_router

TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"

SENDER = "+12025550101"
RECIPIENT = "+12025550102"


@pytest.fixture(autouse=True)
def configurar(monkeypatch):
    monkeypatch.setenv("YCLOUD_MODE", "mock")
    monkeypatch.setenv("MY_WHATSAPP_NUMBER", SENDER)
    monkeypatch.setenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "true"
    )


def enviar(tenant):
    return asyncio.run(
        client.enviar_mensaje_whatsapp(
            RECIPIENT,
            "Mensaje ficticio",
            sender=SENDER,
            tenant_id=tenant
        )
    )


def test_authorized_sender(monkeypatch):
    monkeypatch.setattr(
        tenant_router, "obtener_tenant",
        Mock(return_value={
            "tenant_id": TENANT_A,
            "ai_enabled": True
        })
    )

    result = enviar(TENANT_A)

    assert result["simulated"] is True
    assert result["status"] == "accepted"


@pytest.mark.parametrize("config", [
    None,
    {"tenant_id": TENANT_B, "ai_enabled": True},
    {"tenant_id": TENANT_A, "ai_enabled": False}
])
def test_unauthorized_sender(monkeypatch, config):
    monkeypatch.setattr(
        tenant_router, "obtener_tenant",
        Mock(return_value=config)
    )

    with pytest.raises(ValueError):
        enviar(TENANT_A)


def test_routing_disabled(monkeypatch):
    monkeypatch.setenv(
        "YCLOUD_TENANT_ROUTING_ENABLED", "false"
    )

    with pytest.raises(ValueError):
        enviar(TENANT_A)


def test_missing_tenant():
    with pytest.raises(ValueError):
        enviar(None)
