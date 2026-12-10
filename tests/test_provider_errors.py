import sys
import unittest
import httpx

sys.path.insert(0, "src")

from ycloud.ycloud_client import (
    YCloudError,
    extraer_error_proveedor,
    identificador_seguro
)


class TestProviderErrors(unittest.TestCase):

    def setUp(self):

        self.response = httpx.Response(
            400,
            json={
                "error": {
                    "status": 400,
                    "code": "BAD_REQUEST",
                    "requestId": "req_demo_001",
                    "whatsappApiError": {
                        "code": 131037,
                        "fbtrace_id": "trace_demo_001"
                    }
                }
            }
        )

    def test_codigo_meta(self):
        r = extraer_error_proveedor(self.response)
        self.assertEqual(
            r["provider_error_code"], "131037"
        )

    def test_codigo_ycloud(self):
        r = extraer_error_proveedor(self.response)
        self.assertEqual(
            r["provider_api_code"], "BAD_REQUEST"
        )

    def test_request_id(self):
        r = extraer_error_proveedor(self.response)
        self.assertEqual(
            r["provider_request_id"], "req_demo_001"
        )

    def test_fbtrace_id(self):
        r = extraer_error_proveedor(self.response)
        self.assertEqual(
            r["provider_fbtrace_id"], "trace_demo_001"
        )

    def test_respuesta_no_json(self):
        r = extraer_error_proveedor(
            httpx.Response(502, text="Bad Gateway")
        )
        self.assertTrue(
            all(v is None for v in r.values())
        )

    def test_json_incompleto(self):
        r = extraer_error_proveedor(
            httpx.Response(400, json={})
        )
        self.assertTrue(
            all(v is None for v in r.values())
        )

    def test_error_malformado(self):
        r = extraer_error_proveedor(
            httpx.Response(
                400,
                json={"error": "invalid"}
            )
        )
        self.assertTrue(
            all(v is None for v in r.values())
        )

    def test_identificador_inseguro(self):
        self.assertIsNone(
            identificador_seguro("texto con espacios")
        )

    def test_identificador_excesivo(self):
        self.assertIsNone(
            identificador_seguro("a" * 129)
        )

    def test_booleano_invalido(self):
        self.assertIsNone(
            identificador_seguro(True)
        )

    def test_error_completo(self):
        exc = YCloudError(
            "rejected",
            400,
            **extraer_error_proveedor(self.response)
        )

        self.assertEqual(exc.estado, "rejected")
        self.assertEqual(exc.http_status, 400)
        self.assertEqual(
            exc.provider_error_code, "131037"
        )
        self.assertEqual(
            exc.provider_api_code, "BAD_REQUEST"
        )
        self.assertEqual(
            exc.provider_request_id, "req_demo_001"
        )
        self.assertEqual(
            exc.provider_fbtrace_id, "trace_demo_001"
        )

    def test_compatibilidad_anterior(self):
        exc = YCloudError("uncertain")

        self.assertEqual(exc.estado, "uncertain")
        self.assertIsNone(exc.http_status)
        self.assertIsNone(exc.provider_error_code)


if __name__ == "__main__":
    unittest.main()
