
import sys
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

sys.path.insert(0, "src")

from ycloud.conversation_state import interpretar, resolver
from ycloud.services import NO_INFO

T = "db35eb18-9644-4377-9f0e-81cd8479ce39"


class TestServiceDuration(unittest.TestCase):

    def test_context(self):
        self.assertEqual(
            interpretar("Y cuanto tiempo dura?"),
            ("duracion", "")
        )

    def test_explicit(self):
        self.assertEqual(
            interpretar("Cuanto tiempo dura una limpieza dental?"),
            ("duracion", "limpieza dental")
        )

    def test_alternative(self):
        self.assertEqual(
            interpretar("Cual es la duracion de la consulta dental?"),
            ("duracion", "consulta dental")
        )

    def test_price_preserved(self):
        self.assertEqual(
            interpretar("Cuanto cuesta una limpieza dental?"),
            ("precio", "limpieza dental")
        )

    def test_booking_preserved(self):
        self.assertEqual(
            interpretar("Quiero agendar una limpieza dental"),
            (None, None)
        )

    def test_database_duration(self):
        cur = MagicMock()
        cur.fetchone.return_value = (
            "Limpieza dental", Decimal("600"), 30, True
        )
        result, service = resolver(
            cur, T, "business", "client", "mid",
            "Cuanto dura una limpieza dental?"
        )
        self.assertIn("30 minutos", result["answer"])
        self.assertEqual(service, "limpieza dental")

    @patch("ycloud.conversation_state.leer_contexto")
    def test_context_duration(self, context):
        context.return_value = "limpieza dental"
        cur = MagicMock()
        cur.fetchone.return_value = (
            "Limpieza dental", Decimal("600"), 30, True
        )
        result, service = resolver(
            cur, T, "business", "client", "mid",
            "Y cuanto tiempo dura?"
        )
        self.assertIn("30 minutos", result["answer"])

    def test_undefined_duration(self):
        cur = MagicMock()
        cur.fetchone.return_value = (
            "Extraccion dental", Decimal("900"), None, True
        )
        result, service = resolver(
            cur, T, "business", "client", "mid",
            "Cuanto dura una extraccion dental?"
        )
        self.assertEqual(result["answer"], NO_INFO)

