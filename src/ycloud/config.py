import os
import re
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://api.ycloud.com/v2"


def numero_valido(numero):
    return isinstance(numero, str) and bool(
        re.fullmatch(r"\+[1-9][0-9]{6,14}", numero)
    )


def obtener_configuracion():
    modo = os.getenv("YCLOUD_MODE", "mock")

    if modo not in ("mock", "real"):
        raise ValueError("Modo YCloud invalido")

    return {
        "mode": modo,
        "api_key": os.getenv("YCLOUD_API_KEY", ""),
        "number": os.getenv("MY_WHATSAPP_NUMBER", ""),
        "secret": os.getenv("YCLOUD_WEBHOOK_SECRET", ""),
        "test_recipient": os.getenv(
            "YCLOUD_TEST_RECIPIENT", ""
        )
    }
