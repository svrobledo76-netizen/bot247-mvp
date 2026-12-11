
import sys
import unittest

sys.path.insert(0, "src")

from ycloud.conversation_state import interpretar

class TestInformalLanguage(unittest.TestCase):

    def test_colloquial_price(self):
        self.assertEqual(
            interpretar("en cuanto sale una limpiesa dental"),
            ("precio", "limpieza dental")
        )

    def test_abbreviation(self):
        self.assertEqual(
            interpretar("k precio tiene una extraccion dental"),
            ("precio", "extraccion dental")
        )

    def test_context_duration(self):
        self.assertEqual(
            interpretar("y cuanto tarda"),
            ("duracion", "")
        )

    def test_polite_abbreviation(self):
        self.assertEqual(
            interpretar("cuanto cuesta una limpieza dental xfa"),
            ("precio", "limpieza dental")
        )

    def test_colloquial_variant(self):
        self.assertEqual(
            interpretar("en cuanto anda la consulta dental"),
            ("precio", "consulta dental")
        )

    def test_booking_not_intercepted(self):
        self.assertEqual(
            interpretar("kiero una cita pal lunes"),
            (None, None)
        )
