import time
import logging
import hashlib
import os
from contextlib import closing

import psycopg2
from psycopg2.extras import Json
from dotenv import load_dotenv

load_dotenv()


import threading
import atexit
from psycopg2.pool import ThreadedConnectionPool

_pool = None
_pool_lock = threading.Lock()


def obtener_pool():
    global _pool

    with _pool_lock:
        if _pool is None:
            _pool = ThreadedConnectionPool(
                1, 5,
                os.environ["DATABASE_URL"],
                connect_timeout=3,
                options="-c statement_timeout=1500 -c lock_timeout=1000"
            )

        return _pool


class ConexionReutilizable:

    def __init__(self, pool, conn):
        self._pool = pool
        self._conn = conn
        self._released = False

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._conn.__exit__(
            exc_type, exc_value, traceback
        )

    def close(self):
        if self._released:
            return

        self._released = True
        descartar = bool(self._conn.closed)

        if not descartar:
            try:
                self._conn.rollback()
            except psycopg2.Error:
                descartar = True

        self._pool.putconn(
            self._conn, close=descartar
        )


def conectar():
    inicio = time.perf_counter()

    if os.getenv("YCLOUD_DB_POOL_ENABLED", "false").lower() != "true":
        return psycopg2.connect(
            os.environ["DATABASE_URL"],
            connect_timeout=3,
            options="-c statement_timeout=1500 -c lock_timeout=1000"
        )

    pool = obtener_pool()
    conn = pool.getconn()

    if conn.closed:
        pool.putconn(conn, close=True)
        conn = pool.getconn()

    logging.getLogger("conecta.ycloud").info(
        "PERF db_pool_acquire_ms=%.2f",
        (time.perf_counter() - inicio) * 1000
    )

    return ConexionReutilizable(pool, conn)


def cerrar_pool():
    global _pool

    with _pool_lock:
        if _pool is not None:
            _pool.closeall()
            _pool = None


atexit.register(cerrar_pool)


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
