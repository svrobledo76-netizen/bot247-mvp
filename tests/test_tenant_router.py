
import sys
import pytest
from unittest.mock import MagicMock

sys.path.insert(0, "src")

from ycloud.tenant_router import resolver_tenant

TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"

NUMBER_A = "+12025550101"
NUMBER_B = "+12025550102"


def test_independent_businesses():
    cur = MagicMock()

    cur.fetchone.side_effect = [
        (TENANT_A, "Clinica", NUMBER_A, "dental",
         "Atender pacientes", "America/Mexico_City",
         True, True),

        (TENANT_B, "Restaurante", NUMBER_B, "restaurant",
         "Informar sobre menu", "America/Mexico_City",
         True, False)
    ]

    a = resolver_tenant(cur, NUMBER_A)
    b = resolver_tenant(cur, NUMBER_B)

    assert a["tenant_id"] != b["tenant_id"]
    assert a["system_prompt"] != b["system_prompt"]
    assert a["booking_enabled"] is True
    assert b["booking_enabled"] is False
    assert a["number"] == NUMBER_A
    assert b["number"] == NUMBER_B


@pytest.mark.parametrize("number", [
    "invalido", "", None
])
def test_invalid_number(number):
    cur = MagicMock()

    assert resolver_tenant(cur, number) is None
    cur.execute.assert_not_called()


def test_unknown_business():
    cur = MagicMock()
    cur.fetchone.return_value = None

    assert resolver_tenant(cur, NUMBER_A) is None


def test_active_business_filter():
    cur = MagicMock()
    cur.fetchone.return_value = None

    resolver_tenant(cur, NUMBER_A)

    sql, params = cur.execute.call_args.args

    assert "c.active = true" in sql
    assert "s.active = true" in sql
    assert "c.provider = 'ycloud'" in sql
    assert params == (NUMBER_A,)


def test_disabled_ai_and_booking():
    cur = MagicMock()
    cur.fetchone.return_value = (
        TENANT_A, "Clinica", NUMBER_A, "dental",
        "Atender pacientes", "America/Mexico_City",
        False, False
    )

    result = resolver_tenant(cur, NUMBER_A)

    assert result["ai_enabled"] is False
    assert result["booking_enabled"] is False
