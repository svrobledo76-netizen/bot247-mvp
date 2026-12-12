from pathlib import Path

import pytest

from postgres_isolation import scoped_sql, migration_sql, validate_schema, validate_cleanup


SCHEMA = 'contesta_test_' + 'a' * 32


@pytest.mark.parametrize('schema', ['public', 'ycloud_test', 'contesta_test', 'contesta_test_%', '',
                                    SCHEMA + '; DROP SCHEMA public CASCADE'])
def test_cleanup_never_accepts_broad_or_production_targets(schema):
    with pytest.raises(ValueError):
        validate_schema(schema)


@pytest.mark.parametrize('identity', [None, (10, 20), (11, 19)])
def test_cleanup_requires_original_oid_and_owner(identity):
    with pytest.raises(RuntimeError):
        validate_cleanup(SCHEMA, 11, identity, 20)


def test_cleanup_accepts_only_created_schema():
    assert validate_cleanup(SCHEMA, 11, (11, 20), 20) == SCHEMA


@pytest.mark.parametrize('statement', [
    'CREATE EXTENSION btree_gist', 'ALTER ROLE postgres SUPERUSER', 'DROP DATABASE example',
    'ALTER SYSTEM SET work_mem = 100', 'COPY appointments TO PROGRAM xxx',
    'UPDATE pg_catalog.pg_class SET relname = 1', 'DELETE FROM another_schema.appointments',
    'SET search_path TO public', 'UPDATE "public"."appointments" SET status=1',
    'SET search_path TO another_schema, pg_catalog', 'DROP SCHEMA other_test CASCADE',
])
def test_forbidden_sql_fails_closed(statement):
    with pytest.raises(ValueError):
        scoped_sql(statement, SCHEMA)


@pytest.mark.parametrize('filename', ['012_appointment_operations.sql', '013_appointment_rescheduling.sql'])
def test_migrations_only_target_test_schema(filename):
    source = (Path(__file__).resolve().parents[1] / 'db' / 'migrations' / filename).read_text(encoding='utf-8')
    redirected = migration_sql(source, SCHEMA)
    assert 'public.' not in redirected
    assert 'ycloud_test.' not in redirected
    assert 'CREATE EXTENSION' not in redirected
    assert SCHEMA + '.appointments' in redirected
    assert 'DROP CONSTRAINT' not in redirected


def test_regular_queries_redirect_production_names():
    query = scoped_sql('UPDATE public.appointments SET status=%s; UPDATE ycloud_test.mensajes SET estado=%s', SCHEMA)
    assert query == f'UPDATE {SCHEMA}.appointments SET status=%s; UPDATE {SCHEMA}.mensajes SET estado=%s'


def test_network_and_unscoped_database_connections_are_blocked():
    from contextlib import contextmanager
    import socket
    import psycopg2
    from test_rescheduling_postgres import external_services_disabled

    with contextmanager(external_services_disabled.__wrapped__)():
        with pytest.raises(AssertionError, match='forbidden'):
            socket.create_connection(('www.googleapis.com', 443))
        with pytest.raises(AssertionError, match='forbidden'):
            socket.getaddrinfo('api.ycloud.com', 443)
        with socket.socket() as client:
            with pytest.raises(AssertionError, match='forbidden'):
                client.connect(('127.0.0.1', 443))
        with pytest.raises(AssertionError, match='forbidden'):
            psycopg2.connect('dbname=production')
