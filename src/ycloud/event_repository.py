import time
import logging
import hashlib
import os
from contextlib import closing

import psycopg2
from psycopg2.extras import Json
from dotenv import load_dotenv

load_dotenv()


def conectar():
    inicio = time.perf_counter()
    try:
        return psycopg2.connect(
            os.environ["DATABASE_URL"],
            connect_timeout=3,
            options="-c statement_timeout=1500 -c lock_timeout=1000"
        )
    finally:
        logging.getLogger("conecta.ycloud").info(
            "PERF db_connect_ms=%.2f",
            (time.perf_counter() - inicio) * 1000
        )


def encolar_evento(evento, raw):
    event_id = evento["id"]
    event_type = evento["type"]

    digest = hashlib.sha256(raw).hexdigest()

    with closing(conectar()) as conn:
        with conn, conn.cursor() as cur:

            cur.execute("""
                INSERT INTO ycloud_test.webhook_events
                (event_id, event_type, payload, payload_hash)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_id
            """, (
                event_id,
                event_type,
                Json(evento),
                digest
            ))

            return cur.fetchone() is not None
