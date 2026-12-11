
import sys
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

sys.path.insert(0, "src")

from ycloud.conversation_state import resolver
from ycloud.services import NO_INFO

T = "db35eb18-9644-4377-9f0e-81cd8479ce39"

class TestCatalogMatching(unittest.TestCase):

    def test_unique_partial_match(self):
        cur = MagicMock()
        cur.fetchone.return_value = None
        cur.fetchall.return_value = [
            ("Extraccion dental", Decimal("900"),
             None, True, "extraccion dental")
        ]

        result, service = resolver(
            cur, T, "business", "client", "mid",
            "k precio tiene una extraccion"
        )

        self.assertIn("900.00 MXN", result["answer"])
        self.assertEqual(service, "extraccion dental")

    def test_ambiguous_match(self):
        cur = MagicMock()
        cur.fetchone.return_value = None
        cur.fetchall.return_value = [
            ("Consulta dental", Decimal("350"),
             30, True, "consulta dental"),
            ("Consulta especializada", Decimal("700"),
             60, True, "consulta especializada")
        ]

        result, service = resolver(
            cur, T, "business", "client", "mid",
            "cuanto sale una consulta"
        )

        self.assertIn("varios servicios", result["answer"])
        self.assertIsNone(service)

    def test_unknown_service(self):
        cur = MagicMock()
        cur.fetchone.return_value = None
        cur.fetchall.return_value = []

        result, service = resolver(
            cur, T, "business", "client", "mid",
            "cuanto sale un implante"
        )

        self.assertEqual(result["answer"], NO_INFO)
        self.assertIsNone(service)

    @patch("ycloud.conversation_state.leer_contexto")
    def test_informal_context(self, context):
        context.return_value = "limpieza dental"

        cur = MagicMock()
        cur.fetchone.return_value = (
            "Limpieza dental", Decimal("600"), 30, True
        )

        result, service = resolver(
            cur, T, "business", "client", "mid",
            "y cuanto tarda"
        )

        self.assertIn("30 minutos", result["answer"])
        self.assertEqual(service, "limpieza dental")
