import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "src")
)

import pytest
from datetime import datetime, timezone
from unittest.mock import MagicMock

from ycloud import appointment_management as am


TENANT = "11111111-1111-4111-8111-111111111111"
NEGOCIO = "+12025550101"
CLIENTE = "+12025550102"


@pytest.mark.parametrize("mensaje", [
    "Mis citas",
    "Mi cita",
    "Quiero consultar mis citas",
    "\u00bfCu\u00e1ndo es mi cita?",
    "\u00bfQu\u00e9 citas tengo?",
    "\u00bfA qu\u00e9 hora es mi cita?"
])
def test_consulta_reconocida(mensaje):
    assert am.solicita_consulta(mensaje)


@pytest.mark.parametrize("mensaje", [
    "Hola",
    "Quiero agendar una cita",
    "Cancelar mi cita",
    "Cuanto cuesta una limpieza"
])
def test_consulta_no_reconocida(mensaje):
    assert not am.solicita_consulta(mensaje)


def test_consulta_sin_citas(monkeypatch):

    monkeypatch.setattr(
        am, "consultar_citas",
        lambda *args: []
    )

    respuesta = am.responder_consulta(
        TENANT, NEGOCIO, CLIENTE, "mis citas"
    )

    assert "No encuentro citas" in respuesta


def test_consulta_con_cita(monkeypatch):

    inicio = datetime(
        2026, 12, 14, 17, 30,
        tzinfo=timezone.utc
    )

    monkeypatch.setattr(
        am, "consultar_citas",
        lambda *args: [
            (
                "appointment-id",
                "Limpieza dental DEMO",
                inicio,
                inicio,
                "America/Mexico_City"
            )
        ]
    )

    respuesta = am.responder_consulta(
        TENANT, NEGOCIO, CLIENTE, "mis citas"
    )

    assert "14/12/2026" in respuesta
    assert "11:30" in respuesta
    assert "Limpieza dental" in respuesta
    assert "DEMO" not in respuesta
    assert "appointment-id" not in respuesta


def test_aislamiento_consulta(monkeypatch):

    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = []

    monkeypatch.setattr(
        am, "conectar", lambda: conn
    )

    am.consultar_citas(
        TENANT, NEGOCIO, CLIENTE
    )

    sql, params = cur.execute.call_args.args

    assert params == (TENANT, NEGOCIO, CLIENTE)

    assert "a.tenant_id = %s" in sql
    assert "a.whatsapp_business_number = %s" in sql
    assert "a.whatsapp_customer_number = %s" in sql
    assert "a.status = 'confirmed'" in sql
    assert "a.start_time > NOW()" in sql
    assert "c.active = true" in sql
    assert "s.active = true" in sql


def test_numeros_iguales_rechazados():

    with pytest.raises(ValueError):
        am.consultar_citas(
            TENANT, NEGOCIO, NEGOCIO
        )


def test_mensaje_ajeno_no_consulta(monkeypatch):

    consulta = MagicMock()

    monkeypatch.setattr(
        am, "consultar_citas", consulta
    )

    assert am.responder_consulta(
        TENANT, NEGOCIO, CLIENTE, "Hola"
    ) is None

    consulta.assert_not_called()
