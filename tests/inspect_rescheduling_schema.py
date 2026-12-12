"""Read-only inventory for diagnosing a refused isolated-test cleanup."""

import os
from contextlib import closing
from dotenv import load_dotenv
import psycopg2


def main():
    load_dotenv()
    with closing(psycopg2.connect(os.environ.get('TEST_DATABASE_URL') or os.environ['DATABASE_URL'],
                                  connect_timeout=5)) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cur:
            cur.execute('SHOW transaction_read_only')
            assert cur.fetchone()[0] == 'on'
            cur.execute("SELECT nspname, oid, nspowner FROM pg_catalog.pg_namespace WHERE starts_with(nspname, 'contesta_test_') ORDER BY nspname")
            schemas = cur.fetchall()
            for schema, oid, owner in schemas:
                print('test_schema_identity:', schema, oid, owner)
                cur.execute('''
                    WITH RECURSIVE dependents(classid, objid) AS (
                        SELECT 'pg_catalog.pg_namespace'::regclass::oid, %s::oid
                        UNION
                        SELECT d.classid, d.objid FROM pg_catalog.pg_depend d
                        JOIN dependents p ON d.refclassid=p.classid AND d.refobjid=p.objid
                    )
                    SELECT i.type, i.schema, i.identity FROM dependents d
                    CROSS JOIN LATERAL pg_catalog.pg_identify_object(d.classid,d.objid,0) i
                    WHERE i.schema IS NOT NULL AND i.schema <> %s
                ''', (oid, schema))
                print('outside_dependencies:', cur.fetchall())
                cur.execute('SELECT relname, relkind FROM pg_catalog.pg_class WHERE relnamespace=%s ORDER BY relname', (oid,))
                print('objects:', cur.fetchall())
            print('schema_count:', len(schemas))


if __name__ == '__main__':
    main()
