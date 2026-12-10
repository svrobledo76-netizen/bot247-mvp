import sys
import unittest

from datetime import datetime, timezone
from unittest.mock import patch, MagicMock

sys.path.insert(0, "src")

from ycloud.ai_activation import encolar_inteligente
from ycloud.ai_processor import procesar_generacion
from ycloud.ai_dispatch import seleccionar_respuesta_ia


TENANT = "4899db16-edfa-476b-bf7e-270f58ca4cf9"
MID = "00000000-0000-4000-8000-000000000001"

CONFIG = {
    "tenant_id": TENANT,
    "cliente": "+15550000002",
    "negocio": "+15550000001",
    "desde": datetime.now(timezone.utc)
}


class TestCircuitProtection(unittest.TestCase):

    @patch("ycloud.ai_activation.encolar_generacion")
    @patch("ycloud.ai_activation.canal_bloqueado")
    @patch("ycloud.ai_activation.configuracion_ia")
    def test_no_encolar_bloqueado(
        self, config, bloqueado, encolar
    ):

        config.return_value = CONFIG
        bloqueado.return_value = True

        cur = MagicMock()

        resultado = encolar_inteligente(cur, MID)

        self.assertIsNone(resultado)
        encolar.assert_not_called()
        cur.execute.assert_not_called()


    @patch("ycloud.ai_dispatch.canal_bloqueado")
    def test_no_despachar_bloqueado(
        self, bloqueado
    ):

        bloqueado.return_value = True
        cur = MagicMock()

        resultado = seleccionar_respuesta_ia(
            cur, CONFIG
        )

        self.assertIsNone(resultado)
        cur.execute.assert_not_called()


    @patch("ycloud.ai_processor.reservar_generacion")
    @patch("ycloud.ai_processor.canal_bloqueado")
    @patch("ycloud.ai_processor.conectar")
    def test_no_consumir_gemini_bloqueado(
        self, conectar, bloqueado, reservar
    ):

        conn = conectar.return_value

        cur = conn.cursor.return_value.__enter__.return_value

        cur.fetchone.return_value = (
            "Cuanto cuesta una limpieza dental?",
        )

        bloqueado.return_value = True
        responder = MagicMock()

        resultado = procesar_generacion(
            TENANT,
            MID,
            CONFIG["cliente"],
            CONFIG["negocio"],
            responder=responder
        )

        self.assertIsNone(resultado)
        reservar.assert_not_called()
        responder.assert_not_called()


if __name__ == "__main__":
    unittest.main()
