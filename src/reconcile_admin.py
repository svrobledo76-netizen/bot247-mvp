
import argparse

from db import get_conn
from calendar_manager import reconcile_appointment


def find_candidates():
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT tenant_id,
                       id,
                       status,
                       start_time
                FROM appointments
                WHERE status = 'uncertain'
                   OR (
                       status = 'pending'
                       AND updated_at <
                           NOW() - INTERVAL '15 minutes'
                   )
                ORDER BY created_at
                """
            )

            return cur.fetchall()

    finally:
        conn.close()


def run_reconciliation(apply=False):

    rows = find_candidates()

    summary = {
        "detected": len(rows),
        "confirmed": 0,
        "review": 0,
        "errors": 0
    }

    print("MODO:", "RECUPERACION" if apply else "DIAGNOSTICO")
    print("CITAS DETECTADAS:", len(rows))

    for tenant_id, appointment_id, status, start in rows:

        print(
            "CITA:", appointment_id,
            "ESTADO:", status,
            "HORARIO:", start.isoformat()
        )

        if status == "pending":
            summary["review"] += 1
            print("PENDIENTE ANTIGUA: REVISION MANUAL")
            continue

        if not apply:
            continue

        try:
            result = reconcile_appointment(
                str(tenant_id),
                str(appointment_id)
            )

            if result.get("status") == "confirmed":
                summary["confirmed"] += 1
                print("RECONCILIACION: CONFIRMADA")

            else:
                summary["review"] += 1
                print("RECONCILIACION: REQUIERE REVISION")

        except Exception as exc:
            summary["errors"] += 1
            print("ERROR:", type(exc).__name__)

    print("RESUMEN:", summary)

    return summary


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--apply",
        action="store_true"
    )

    args = parser.parse_args()

    run_reconciliation(apply=args.apply)
