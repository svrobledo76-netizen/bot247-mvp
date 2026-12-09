import hashlib
import hmac
import re
import time


def verificar_firma(raw, header, secret, tolerance=300):
    # TODO: validar con el Signing Secret real de YCloud.
    # Nunca aceptar peticiones sin firma.

    if not secret or not header:
        return False

    try:
        campos = {}

        for parte in header.split(","):
            clave, valor = parte.strip().split("=", 1)

            if clave in campos:
                return False

            campos[clave] = valor

        timestamp = campos["t"]
        signature = campos["s"]

        if not re.fullmatch(r"[0-9]{1,12}", timestamp):
            return False

        if not re.fullmatch(r"[a-fA-F0-9]{64}", signature):
            return False

        if abs(time.time() - int(timestamp)) > tolerance:
            return False

        contenido = timestamp.encode("ascii") + b"." + raw

        expected = hmac.new(
            secret.encode("utf-8"),
            contenido,
            hashlib.sha256
        ).hexdigest()

        return hmac.compare_digest(
            expected, signature.lower()
        )

    except (ValueError, KeyError, TypeError):
        return False
