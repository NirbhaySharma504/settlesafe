"""Reconciliation job (PLAN §4.4).

For a finished batch it independently answers three questions:

(a) Was everything that should have been settled actually settled?
    (no SUCCESS transaction of the batch's buckets/scope left unsettled; nothing
    outside the scope or non-SUCCESS settled by the batch)
(b) Are the payouts right? (recompute count/gross/fee/net per merchant-window)
(c) Do the books balance? (gross = fee + net, net >= 0, aligned windows, one live payout each)

Modes::

    BATCH_ID=b-12-1 python -m app.recon_job.main   # one batch (canary pipeline)
    python -m app.recon_job.main                    # every finished, unreconciled batch (CronJob)
"""

from __future__ import annotations

import sys
from datetime import timedelta

import psycopg
from psycopg.types.json import Jsonb

from app.common import config, db
from app.common.logging import log
from app.recon_job import compute

MAX_MISMATCHES_STORED = 50
#: Clock tolerance when checking that a batch's scope ended before the batch started.
FUTURE_TOLERANCE = timedelta(seconds=1)


def _batch(conn: psycopg.Connection, batch_id: str) -> dict | None:
    return conn.execute("SELECT * FROM settlement_batches WHERE batch_id = %s", (batch_id,)).fetchone()


def reconcile_batch(conn: psycopg.Connection, batch_id: str, minutes: int | None = None) -> dict | None:
    """Reconcile one batch; returns the result, or None if the batch is not reconcilable yet."""
    minutes = minutes or config.window_minutes()
    batch = _batch(conn, batch_id)
    if batch is None:
        raise LookupError(f"batch {batch_id} not found")
    if batch["status"] not in ("finished", "released"):
        return None

    buckets = list(batch["buckets"])
    start, end = batch["scope_start"], batch["scope_end"]

    in_scope = conn.execute(
        """SELECT t.txn_id, t.amount_paise, t.settled_batch_id
           FROM transactions t JOIN merchants m ON m.merchant_id = t.merchant_id
           WHERE t.status = 'SUCCESS' AND t.created_at >= %s AND t.created_at < %s
             AND m.bucket = ANY(%s)
             AND (t.settled_batch_id = %s OR t.settled_batch_id IS NULL)""",
        (start, end, buckets, batch_id),
    ).fetchall()
    expected_count = len(in_scope)
    expected_gross = sum(int(r["amount_paise"]) for r in in_scope)
    unsettled = sum(1 for r in in_scope if r["settled_batch_id"] is None)

    settled = conn.execute(
        """SELECT t.txn_id, t.merchant_id, t.amount_paise, t.created_at, t.status, m.bucket
           FROM transactions t JOIN merchants m ON m.merchant_id = t.merchant_id
           WHERE t.settled_batch_id = %s""",
        (batch_id,),
    ).fetchall()
    out_of_scope = [
        str(r["txn_id"]) for r in settled
        if r["status"] != "SUCCESS" or not (start <= r["created_at"] < end) or r["bucket"] not in buckets
    ]

    payouts = conn.execute(
        """SELECT merchant_id, window_start, window_end, txn_count, gross_paise, fee_paise, net_paise
           FROM payouts WHERE batch_id = %s AND status <> 'voided'""",
        (batch_id,),
    ).fetchall()
    groups = compute.recompute(settled, minutes)
    mismatches = compute.compare(groups, payouts, minutes)

    scope_aligned = compute.is_window_aligned(end, minutes)
    scope_not_future = end <= batch["started_at"] + FUTURE_TOLERANCE

    payout_gross = sum(int(p["gross_paise"]) for p in payouts)
    passed = (
        unsettled == 0
        and not out_of_scope
        and not mismatches
        and scope_aligned
        and scope_not_future
        and payout_gross == expected_gross
    )
    result = {
        "batch_id": batch_id,
        "track": batch["track"],
        "buckets": buckets,
        "expected_count": expected_count,
        "expected_gross": expected_gross,
        "unsettled_in_scope": unsettled,
        "out_of_scope_settled": len(out_of_scope),
        "payout_count": len(payouts),
        "payout_txn_count": sum(int(p["txn_count"]) for p in payouts),
        "payout_gross": payout_gross,
        "payout_net": sum(int(p["net_paise"]) for p in payouts),
        "recomputed_net": sum(g["net"] for g in groups.values()),
        "scope_aligned": scope_aligned,
        "scope_not_future": scope_not_future,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:MAX_MISMATCHES_STORED],
        "passed": passed,
        "judge_sha": config.git_sha(),
    }
    with conn.transaction():
        conn.execute(
            """INSERT INTO recon_results (batch_id, result, passed) VALUES (%s, %s, %s)
               ON CONFLICT (batch_id) DO UPDATE
               SET result = EXCLUDED.result, passed = EXCLUDED.passed, updated_at = now()""",
            (batch_id, Jsonb(result), passed),
        )
        conn.execute(
            "UPDATE settlement_batches SET recon_status = %s WHERE batch_id = %s",
            ("pass" if passed else "fail", batch_id),
        )
    log("recon.result", f"recon {batch_id}: {'PASS' if passed else 'FAIL'}",
        level="info" if passed else "warning", **result)
    return result


def pending_batches(conn: psycopg.Connection, limit: int = 50) -> list[str]:
    rows = conn.execute(
        """SELECT batch_id FROM settlement_batches
           WHERE status IN ('finished', 'released') AND recon_status IS NULL
             AND finished_at < now() - interval '5 seconds'
           ORDER BY started_at LIMIT %s""",
        (limit,),
    ).fetchall()
    return [r["batch_id"] for r in rows]


def main() -> int:
    batch_id = config.env_str("BATCH_ID")
    try:
        with db.connect(autocommit=True) as conn:
            if batch_id:
                result = reconcile_batch(conn, batch_id)
                if result is None:
                    log("recon.result", f"batch {batch_id} not finished; nothing to reconcile", level="warning")
                    return 2
                return 0
            done = 0
            for bid in pending_batches(conn):
                reconcile_batch(conn, bid)
                done += 1
            log("recon.run", f"reconciled {done} batch(es)", reconciled=done)
        return 0
    except Exception as exc:
        log("recon.result", "recon crashed", level="error", error=repr(exc), batch_id=batch_id or None)
        return 1


if __name__ == "__main__":
    sys.exit(main())
