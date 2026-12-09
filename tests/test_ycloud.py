import sys
import time
import hmac
import hashlib
import unittest
import asyncio
import os

from unittest.mock import patch
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "src")
)

from ycloud.signature import verificar_firma
from ycloud.message_status import resolver_estado
from ycloud.ycloud_client import enviar_mensaje_whatsapp


class TestYCloud(unittest.TestCase):

    def setUp(self):
        self.raw = b'{"id":"test-001"}'
        self.secret = "synthetic-test-secret"
        self.timestamp = str(int(time.time()))

        signature = hmac.new(
            self.secret.encode(),
            self.timestamp.encode() + b"." + self.raw,
            hashlib.sha256
        ).hexdigest()

        self.header = (
            "t=" + self.timestamp + ",s=" + signature
        )

    def test_firma_valida(self):
        self.assertTrue(verificar_firma(
            self.raw, self.header, self.secret
        ))

    def test_cuerpo_alterado(self):
        self.assertFalse(verificar_firma(
            b"alterado", self.header, self.secret
        ))

    def test_secreto_incorrecto(self):
        self.assertFalse(verificar_firma(
            self.raw, self.header, "incorrecto"
        ))

    def test_firma_ausente(self):
        self.assertFalse(verificar_firma(
            self.raw, "", self.secret
        ))

    def test_secreto_ausente(self):
        self.assertFalse(verificar_firma(
            self.raw, self.header, ""
        ))

    def test_estado_atrasado(self):
        self.assertEqual(
            resolver_estado("read", "sent"), "read"
        )

    def test_entrega_confirmada(self):
        self.assertEqual(
            resolver_estado("delivered", "failed"),
            "delivered"
        )

    def test_envio_simulado(self):
        with patch.dict(os.environ, {
            "YCLOUD_MODE": "mock",
            "MY_WHATSAPP_NUMBER": "+15550000002"
        }):
            result = asyncio.run(
                enviar_mensaje_whatsapp(
                    "+15550000001",
                    "Prueba ficticia"
                )
            )
            self.assertTrue(result["simulated"])


if __name__ == "__main__":
    unittest.main()
