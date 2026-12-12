"""Read-only preflight. Does not create schemas, run migrations, or call providers."""

import os
import hashlib
import json
from contextlib import closing

import psycopg2
from dotenv import load_dotenv


def main():
    load_dotenv()
    dsn = os.environ.get('TEST_DATABASE_URL') or os.environ['DATABASE_URL']
    with closing(psycopg2.connect(dsn, connect_timeout=5)) as conn:
        # Explicit BEGIN READ ONLY works with transaction-pooling proxies; startup
        # options alone do not reliably apply to the next pooled transaction.
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO public, pg_catalog")
            cur.execute('SHOW transaction_read_only')
            readonly = cur.fetchone()[0]
            assert readonly == 'on', 'Refusing to inspect outside a read-only transaction'
            print('transaction_read_only:', readonly)
            cur.execute('''SELECT nspname, oid FROM pg_catalog.pg_namespace
                           WHERE nspname = %s OR starts_with(nspname, %s) ORDER BY nspname''',
                        ('contesta_test', 'contesta_test_'))
            schemas = cur.fetchall()
            print('existing_test_schemas:', schemas)
            if schemas:
                raise RuntimeError('Existing test schema detected; no changes performed')
            cur.execute("SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_extension WHERE extname = 'btree_gist')")
            print('btree_gist_already_installed:', cur.fetchone()[0])
            cur.execute('''SELECT conname, pg_get_constraintdef(oid)
                           FROM pg_catalog.pg_constraint
                           WHERE conrelid = 'public.appointments'::regclass AND contype = 'x'
                           ORDER BY conname''')
            print('production_exclusion_constraints:', cur.fetchall())
            cur.execute('''SELECT conname, pg_get_constraintdef(oid)
                           FROM pg_catalog.pg_constraint
                           WHERE conrelid = 'public.appointments'::regclass
                           ORDER BY conname''')
            constraints = cur.fetchall()
            # Captured in the initial read-only inspection, before any SQL tests.
            expected = {
                'appointments_check': 'CHECK ((end_time > start_time))',
                'appointments_check1': "CHECK (((status <> 'confirmed'::text) OR (google_event_id IS NOT NULL)))",
                'appointments_no_overlap': "EXCLUDE USING gist (tenant_id WITH =, tstzrange(start_time, end_time, '[)'::text) WITH &&) WHERE ((status = ANY (ARRAY['pending'::text, 'confirmed'::text, 'uncertain'::text])))",
                'appointments_pkey': 'PRIMARY KEY (id)',
                'appointments_status_check': "CHECK ((status = ANY (ARRAY['pending'::text, 'confirmed'::text, 'cancelled'::text, 'failed'::text, 'uncertain'::text])))",
                'appointments_tenant_id_fkey': 'FOREIGN KEY (tenant_id) REFERENCES calendar_connections(tenant_id)',
                'appointments_tenant_id_google_event_id_key': 'UNIQUE (tenant_id, google_event_id)',
                'appointments_tenant_id_id_unique': 'UNIQUE (tenant_id, id)',
                'reminder_consent_valid': 'CHECK (((NOT reminders_opt_in) OR ((reminders_consent_at IS NOT NULL) AND (whatsapp_customer_number IS NOT NULL) AND (whatsapp_business_number IS NOT NULL))))'
            }
            assert dict(constraints) == expected, 'Production constraints differ from the original definitions'
            print('production_constraints_match_original_definitions: True')
            print('production_constraint_count:', len(constraints))
            print('production_constraint_sha256:', hashlib.sha256(
                json.dumps(constraints, separators=(',', ':')).encode()).hexdigest())
            cur.execute('''SELECT EXISTS (SELECT 1 FROM information_schema.columns
                           WHERE table_schema = 'public' AND table_name = 'appointments'
                             AND column_name = 'occupied_slots')''')
            print('production_has_rescheduling_migration:', cur.fetchone()[0])
    print('Preflight complete: catalog reads only; no tests or external provider calls.')


if __name__ == '__main__':
    main()
