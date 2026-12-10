import sys
import unittest
from decimal import Decimal
from unittest.mock import patch, MagicMock
sys.path.insert(0, "src")
from ycloud.services import interpretar_precio, responder_con_catalogo, respuesta_catalogo, NO_INFO, CLARIFY
from ycloud.ai_context import contextualizar_pregunta
T = "4899db16-edfa-476b-bf7e-270f58ca4cf9"

class TestServices(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(interpretar_precio("\u00bfCu\u00e1nto cuesta una limpieza dental?"), "limpieza dental")
    def test_context(self):
        q = contextualizar_pregunta("Cuanto cuesta?", [{"role":"user","content":"Cuanto cuesta una limpieza dental?"}])
        self.assertEqual(interpretar_precio(q), "limpieza dental")
    def test_no_intent(self):
        self.assertIsNone(interpretar_precio("Me interesa una limpieza dental."))
    def test_ambiguous_not_partial(self):
        self.assertEqual(interpretar_precio("Cuanto cuesta una limpieza dental y consulta?"), "limpieza dental y consulta")
    @patch("ycloud.services.conectar")
    @patch("ycloud.services.buscar_precio", return_value=("Limpieza dental", Decimal("600"), True))
    def test_exact_no_ai(self, lookup, conn):
        fallback = MagicMock(side_effect=AssertionError("No IA"))
        result = responder_con_catalogo(T,"Cuanto cuesta una limpieza dental?",fallback=fallback)
        self.assertIn("600.00 MXN",result["answer"])
        fallback.assert_not_called()
    @patch("ycloud.services.conectar")
    @patch("ycloud.services.buscar_precio", return_value=None)
    def test_unknown_no_ai(self, lookup, conn):
        fallback = MagicMock(side_effect=AssertionError("No IA"))
        self.assertEqual(responder_con_catalogo(T,"Cuanto cuesta un implante?",fallback=fallback)["answer"],NO_INFO)
        fallback.assert_not_called()
    @patch("ycloud.services.conectar")
    @patch("ycloud.services.buscar_precio", return_value=("Limpieza dental", Decimal("600"), False))
    def test_inactive(self, lookup, conn):
        self.assertEqual(respuesta_catalogo(T,"Cuanto cuesta una limpieza dental?")["answer"],NO_INFO)
    def test_clarify(self):
        self.assertEqual(respuesta_catalogo(T,"Cuanto cuesta?")["answer"],CLARIFY)
    def test_fallback(self):
        fallback=MagicMock(return_value={"answer":"Horario demo","sources":["demo"]})
        self.assertEqual(responder_con_catalogo(T,"Que dias y en que horarios atienden?",fallback=fallback)["answer"],"Horario demo")
        fallback.assert_called_once()
