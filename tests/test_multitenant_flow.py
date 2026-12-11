
import sys
import asyncio
import pytest
from unittest.mock import Mock, MagicMock

sys.path.insert(0, "src")

from ycloud import ai_activation
from ycloud import ai_dispatch
from ycloud import booking_config
from ycloud import tenant_router
from ycloud import message_service

A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"

NA = "+12025550101"
NB = "+12025550102"
CLIENTE = "+12025550103"
MID = "33333333-3333-4333-8333-333333333333"


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setenv("YCLOUD_TENANT_ROUTING_ENABLED", "true")
    monkeypatch.setenv("YCLOUD_AI_ENABLED", "true")
    monkeypatch.setenv("YCLOUD_BOOKING_ENABLED", "false")
    monkeypatch.setenv("YCLOUD_AI_SINCE", "2026-01-01T00:00:00Z")
    monkeypatch.setenv("YCLOUD_TENANT_ID", A)
    monkeypatch.setenv("MY_WHATSAPP_NUMBER", NA)


def negocio(tenant, enabled=True):
    return {
        "tenant_id": tenant,
        "ai_enabled": enabled
    }


def test_configuraciones_independientes(monkeypatch):
    monkeypatch.setattr(
        ai_activation, "resolver_tenant",
        lambda cur, numero: negocio(A if numero == NA else B)
    )

    cur = MagicMock()

    a = ai_activation.configuracion_individual(cur, A, NA, CLIENTE)
    b = ai_activation.configuracion_individual(cur, B, NB, CLIENTE)

    assert a["tenant_id"] == A
    assert b["tenant_id"] == B
    assert a["negocio"] != b["negocio"]


def test_tenant_cruzado(monkeypatch):
    monkeypatch.setattr(
        ai_activation, "resolver_tenant",
        Mock(return_value=negocio(B))
    )

    assert ai_activation.configuracion_individual(
        MagicMock(), A, NB, CLIENTE
    ) is None


@pytest.mark.parametrize("datos", [None, negocio(A, False)])
def test_negocio_no_autorizado(monkeypatch, datos):
    monkeypatch.setattr(
        ai_activation, "resolver_tenant",
        Mock(return_value=datos)
    )

    assert ai_activation.configuracion_individual(
        MagicMock(), A, NA, CLIENTE
    ) is None


def test_consultas_sin_reservas():
    assert booking_config.mensaje_admitido(
        "Cual es el precio del menu?", set(),
        multicliente=True
    )

    assert not booking_config.reservas_activas()


@pytest.mark.parametrize("texto", ["", " ", None, "x" * 4097])
def test_mensaje_invalido(texto):
    assert not booking_config.mensaje_admitido(
        texto, set(), multicliente=True
    )


def test_contexto_envio_independiente():
    assert message_service.contexto_envio(A, NA) == (A, NA)
    assert message_service.contexto_envio(B, NB) == (B, NB)


def test_contexto_incompleto():
    with pytest.raises(ValueError):
        message_service.contexto_envio(A, None)


def test_reserva_envio_cruzado(monkeypatch):
    monkeypatch.setattr(
        tenant_router, "resolver_tenant",
        Mock(return_value=negocio(B))
    )

    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value

    monkeypatch.setattr(
        message_service, "conectar",
        Mock(return_value=conn)
    )

    with pytest.raises(ValueError):
        message_service.marcar_sending(
            MID, tenant_id=A, sender=NB
        )

    cur.execute.assert_not_called()


def test_finalizacion_aislada(monkeypatch):
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.rowcount = 1

    monkeypatch.setattr(
        message_service, "conectar",
        Mock(return_value=conn)
    )

    message_service.finalizar_salida(
        MID, "accepted", "provider-test",
        tenant_id=B, sender=NB
    )

    sql, params = cur.execute.call_args.args

    assert "tenant_id = %s" in sql
    assert "de = %s" in sql
    assert params[-2:] == (B, NB)


def test_despacho_individual(monkeypatch):
    from unittest.mock import AsyncMock

    config = {
        "tenant_id": B,
        "negocio": NB,
        "cliente": CLIENTE
    }

    monkeypatch.setattr(
        ai_dispatch, "buscar_respuesta_ia",
        Mock(return_value=MID)
    )

    monkeypatch.setattr(
        ai_dispatch, "validar_configuracion",
        Mock(return_value=True)
    )

    envio = AsyncMock(return_value={"estado": "accepted"})

    monkeypatch.setattr(
        ai_dispatch, "enviar_registrado", envio
    )

    asyncio.run(
        ai_dispatch.despachar_respuesta_ia(
            config_individual=config
        )
    )

    envio.assert_awaited_once_with(
        MID, tenant_id=B, sender=NB
    )
