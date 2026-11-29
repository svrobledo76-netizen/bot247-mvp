import os
import psycopg2
from pgvector.psycopg2 import register_vector
from dotenv import load_dotenv

load_dotenv()

def get_conn():
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    register_vector(conn)
    return conn

def get_or_create_tenant(name: str) -> str:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM tenants WHERE name = %s", (name,))
            row = cur.fetchone()
            if row:
                return str(row[0])
            
            cur.execute("INSERT INTO tenants (name) VALUES (%s) RETURNING id", (name,))
            tenant_id = cur.fetchone()[0]
        conn.commit()
        return str(tenant_id)
    finally:
        conn.close()