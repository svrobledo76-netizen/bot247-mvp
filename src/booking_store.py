
import hashlib

from db import get_conn


def session_digest(session_id):
    return hashlib.sha256(
        session_id.encode("utf-8")
    ).hexdigest()


def create_session(session_id, tenant_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:

            cur.execute(
                """
                DELETE FROM demo_sessions
                WHERE expires_at <= NOW()
                """
            )

            cur.execute(
                """
                INSERT INTO demo_sessions (
                    session_hash,
                    tenant_id,
                    expires_at
                )
                VALUES (
                    %s, %s,
                    NOW() + INTERVAL '1 hour'
                )
                """,
                (
                    session_digest(session_id),
                    tenant_id
                )
            )

        conn.commit()

    finally:
        conn.close()


def restore_session(session_id, tenant_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE demo_sessions
                SET expires_at =
                    NOW() + INTERVAL '1 hour'
                WHERE session_hash = %s
                  AND tenant_id = %s
                  AND expires_at > NOW()
                RETURNING session_hash
                """,
                (
                    session_digest(session_id),
                    tenant_id
                )
            )

            valid = cur.fetchone() is not None

        conn.commit()

        return valid

    finally:
        conn.close()


def save_proposal(session_id, tenant_id, slot, service):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pending_proposals (
                    session_hash,
                    tenant_id,
                    service,
                    start_time,
                    end_time,
                    expires_at
                )
                SELECT session_hash,
                       tenant_id,
                       %s, %s, %s,
                       NOW() + INTERVAL '5 minutes'
                FROM demo_sessions
                WHERE session_hash = %s
                  AND tenant_id = %s
                  AND expires_at > NOW()

                ON CONFLICT (session_hash)
                DO UPDATE SET
                    service = EXCLUDED.service,
                    start_time = EXCLUDED.start_time,
                    end_time = EXCLUDED.end_time,
                    created_at = NOW(),
                    expires_at = EXCLUDED.expires_at,
                    customer_name = NULL
                WHERE pending_proposals.tenant_id = EXCLUDED.tenant_id

                RETURNING id
                """,
                (
                    service,
                    slot["start"],
                    slot["end"],
                    session_digest(session_id),
                    tenant_id
                )
            )

            row = cur.fetchone()

            if not row:
                raise ValueError("Sesion no disponible")

        conn.commit()

    finally:
        conn.close()


def get_proposal(session_id, tenant_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.start_time,
                       p.end_time,
                       p.service,
                       p.expires_at > NOW(),
                       p.customer_name,
                       p.created_at
                FROM pending_proposals p
                JOIN demo_sessions s
                  ON s.session_hash = p.session_hash
                 AND s.tenant_id = p.tenant_id
                WHERE p.session_hash = %s
                  AND p.tenant_id = %s
                  AND s.expires_at > NOW()
                """,
                (
                    session_digest(session_id),
                    tenant_id
                )
            )

            row = cur.fetchone()

        if not row:
            return None

        return {
            "start": row[0].isoformat(),
            "end": row[1].isoformat(),
            "service": row[2],
            "valid": row[3],
            "customer_name": row[4],
            "created_at": row[5].isoformat()
        }

    finally:
        conn.close()


def consume_proposal(session_id, tenant_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM pending_proposals p
                USING demo_sessions s
                WHERE p.session_hash = %s
                  AND p.tenant_id = %s
                  AND p.expires_at > NOW()
                  AND s.session_hash = p.session_hash
                  AND s.tenant_id = p.tenant_id
                  AND s.expires_at > NOW()
                RETURNING p.start_time,
                          p.end_time,
                          p.service,
                          p.customer_name
                """,
                (
                    session_digest(session_id),
                    tenant_id
                )
            )

            row = cur.fetchone()

        conn.commit()

        if not row:
            return None

        return {
            "start": row[0].isoformat(),
            "end": row[1].isoformat(),
            "service": row[2],
            "customer_name": row[3]
        }

    finally:
        conn.close()


def discard_proposal(session_id, tenant_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM pending_proposals
                WHERE session_hash = %s
                  AND tenant_id = %s
                """,
                (
                    session_digest(session_id),
                    tenant_id
                )
            )

        conn.commit()

    finally:
        conn.close()


def ensure_session(session_id, tenant_id):
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO demo_sessions (
                    session_hash,
                    tenant_id,
                    expires_at
                )
                VALUES (
                    %s, %s,
                    NOW() + INTERVAL '1 hour'
                )
                ON CONFLICT (session_hash)
                DO UPDATE SET
                    expires_at = EXCLUDED.expires_at
                WHERE demo_sessions.tenant_id = EXCLUDED.tenant_id
                RETURNING session_hash
            """, (
                session_digest(session_id),
                tenant_id
            ))

            if cur.fetchone() is None:
                raise ValueError("Sesion incompatible")

        conn.commit()

    finally:
        conn.close()


def save_customer_name(session_id, tenant_id, name, proposal):
    name = " ".join(name.split())

    if not 2 <= len(name) <= 120:
        raise ValueError("Nombre invalido")

    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE pending_proposals p
                SET customer_name = %s
                FROM demo_sessions s
                WHERE p.session_hash = %s
                  AND p.tenant_id = %s
                  AND p.customer_name IS NULL
                  AND p.created_at = %s
                  AND p.start_time = %s
                  AND p.end_time = %s
                  AND p.service = %s
                  AND p.expires_at > NOW()
                  AND s.session_hash = p.session_hash
                  AND s.tenant_id = p.tenant_id
                  AND s.expires_at > NOW()
                RETURNING p.id
            """, (
                name,
                session_digest(session_id),
                tenant_id,
                proposal["created_at"],
                proposal["start"],
                proposal["end"],
                proposal["service"]
            ))

            updated = cur.fetchone() is not None

        conn.commit()
        return updated

    finally:
        conn.close()
