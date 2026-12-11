
import sys
import unittest
from unittest.mock import MagicMock, patch
from contextlib import closing
import psycopg2

sys.path.insert(0, "src")

from ycloud.event_repository import ConexionReutilizable


class TestDatabasePool(unittest.TestCase):

    def setUp(self):
        self.pool = MagicMock()
        self.conn = MagicMock()
        self.conn.closed = 0

    def test_return_connection(self):
        wrapped = ConexionReutilizable(self.pool, self.conn)
        wrapped.close()

        self.conn.rollback.assert_called_once()
        self.pool.putconn.assert_called_once_with(
            self.conn, close=False
        )

    def test_double_close(self):
        wrapped = ConexionReutilizable(self.pool, self.conn)
        wrapped.close()
        wrapped.close()

        self.pool.putconn.assert_called_once()

    def test_closed_connection(self):
        self.conn.closed = 1
        wrapped = ConexionReutilizable(self.pool, self.conn)
        wrapped.close()

        self.pool.putconn.assert_called_once_with(
            self.conn, close=True
        )

    def test_rollback_failure(self):
        self.conn.rollback.side_effect = psycopg2.OperationalError

        wrapped = ConexionReutilizable(self.pool, self.conn)
        wrapped.close()

        self.pool.putconn.assert_called_once_with(
            self.conn, close=True
        )

    def test_context_manager(self):
        with closing(ConexionReutilizable(
            self.pool, self.conn
        )) as wrapped:
            with wrapped:
                wrapped.cursor()

        self.conn.__enter__.assert_called_once()
        self.conn.__exit__.assert_called_once()
        self.pool.putconn.assert_called_once()

    def test_exception_releases_connection(self):
        with self.assertRaises(ValueError):
            with closing(ConexionReutilizable(
                self.pool, self.conn
            )):
                raise ValueError("Test")

        self.pool.putconn.assert_called_once()
