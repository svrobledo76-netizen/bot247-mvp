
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
    # Eliminar espacios al principio y al final
    name = name.strip()

    # Evitar nombres vacios
    if not name:
        raise ValueError("El nombre del negocio no puede estar vacio")

    conn = get_conn()

    try:
        with conn.cursor() as cur:
            # Crear el negocio solo si no existe
            cur.execute(
                """
                INSERT INTO tenants (name)
                VALUES (%s)
                ON CONFLICT (name) DO NOTHING
                RETURNING id
                """,
                (name,)
            )

            row = cur.fetchone()

            if row:
                tenant_id = row[0]
            else:
                # Recuperar el negocio existente
                cur.execute(
                    "SELECT id FROM tenants WHERE name = %s",
                    (name,)
                )
                row = cur.fetchone()

                if not row:
                    raise RuntimeError(
                        "No se pudo recuperar el negocio"
                    )

                tenant_id = row[0]

        conn.commit()
        return str(tenant_id)

    finally:
        conn.close()
