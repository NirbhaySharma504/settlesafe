"""Canary gate (PLAN §4.5). Always runs the *stable* (trusted) image.

Judges a canary batch whose payouts are held (``pending``)::

    BATCH_ID=b-12-1 SHADOW_RUN_ID=s-12-1 python -m app.gate.main
    python -m app.gate.main --batch-id b-12-1 --resolve approve|reject

Outcomes: pass → release payouts (exit 0); fail → void payouts and free the
transactions for the stable track to re-settle (exit 1); needs approval → payouts stay
held for a human (exit 3).
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from app.common import config, db, windows
from app.common.logging import log
from app.gate import baseline, checks

EXIT_PASS, EXIT_FAIL, EXIT_NEEDS_APPROVAL = 0, 1, 3
HISTORY_WINDOWS = 30


def wait_for_recon(conn: psycopg.Connection, batch_id: str, timeout_s: float, poll_s: float = 2.0) -> dict | None:
    deadline = time.monotonic() + timeout_s
    while True:
        row = conn.execute("SELECT result, passed FROM recon_results WHERE batch_id = %s", (batch_id,)).fetchone()
        if row is not None or time.monotonic() >= deadline:
            return row
        time.sleep(poll_s)


def shadow_diff(conn: psycopg.Connection, batch_id: str, run_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT coalesce(p.merchant_id, s.merchant_id) AS merchant_id,
                  coalesce(p.window_start, s.window_start) AS window_start,
                  p.txn_count AS cand_count, s.txn_count AS shadow_count,
                  p.gross_paise AS cand_gross, s.gross AS shadow_gross,
                  p.fee_paise AS cand_fee, s.fee AS shadow_fee,
                  p.net_paise AS cand_net, s.net AS shadow_net
           FROM (SELECT * FROM payouts WHERE batch_id = %s AND status <> 'voided') p
           FULL OUTER JOIN (SELECT * FROM shadow_payouts WHERE run_id = %s) s
             ON p.merchant_id = s.merchant_id AND p.window_start = s.window_start
           WHERE p.merchant_id IS NULL OR s.merchant_id IS NULL
              OR p.txn_count <> s.txn_count OR p.gross_paise <> s.gross
              OR p.fee_paise <> s.fee OR p.net_paise <> s.net
           ORDER BY 1, 2""",
        (batch_id, run_id),
    ).fetchall()
    return [{**r, "window_start": r["window_start"].isoformat()} for r in rows]


def shadow_txn_count(conn: psycopg.Connection, run_id: str) -> int:
    row = conn.execute("SELECT coalesce(sum(txn_count), 0) AS n FROM shadow_payouts WHERE run_id = %s",
                       (run_id,)).fetchone()
    return int(row["n"])


def window_history(conn: psycopg.Connection, buckets: list[int], scope_end, minutes: int,
                   n_windows: int = HISTORY_WINDOWS) -> list[int]:
    """SUCCESS-transaction counts per closed window before the window being settled."""
    end = scope_end - timedelta(minutes=minutes)
    start = end - timedelta(minutes=minutes * n_windows)
    rows = conn.execute(
        """SELECT floor(extract(epoch FROM t.created_at) / %s) AS w, count(*) AS c
           FROM transactions t JOIN merchants m ON m.merchant_id = t.merchant_id
           WHERE t.status = 'SUCCESS' AND t.created_at >= %s AND t.created_at < %s
             AND m.bucket = ANY(%s)
           GROUP BY 1""",
        (minutes * 60, start, end, buckets),
    ).fetchall()
    return [int(r["c"]) for r in rows]


def settled_window_counts(conn: psycopg.Connection, batch_id: str, minutes: int) -> dict[str, int]:
    """SUCCESS transactions this batch marked settled, per window (from `transactions`, not its report)."""
    rows = conn.execute(
        """SELECT floor(extract(epoch FROM created_at) / %s)::bigint AS w, count(*) AS c
           FROM transactions WHERE settled_batch_id = %s AND status = 'SUCCESS' GROUP BY 1""",
        (minutes * 60, batch_id),
    ).fetchall()
    return {windows.iso_z(datetime.fromtimestamp(int(r["w"]) * minutes * 60, UTC)): int(r["c"]) for r in rows}


def release(conn: psycopg.Connection, batch_id: str) -> int:
    with conn.transaction():
        n = conn.execute(
            "UPDATE payouts SET status = 'released', updated_at = now() "
            "WHERE batch_id = %s AND status = 'pending'", (batch_id,)).rowcount
        conn.execute("UPDATE settlement_batches SET status = 'released' WHERE batch_id = %s", (batch_id,))
    return n


def void(conn: psycopg.Connection, batch_id: str) -> tuple[int, int]:
    """Void the batch's payouts and free its transactions for re-settlement."""
    with conn.transaction():
        voided = conn.execute(
            "UPDATE payouts SET status = 'voided', updated_at = now() "
            "WHERE batch_id = %s AND status <> 'voided'", (batch_id,)).rowcount
        freed = conn.execute(
            "UPDATE transactions SET settled_batch_id = NULL WHERE settled_batch_id = %s",
            (batch_id,)).rowcount
        conn.execute("UPDATE settlement_batches SET status = 'voided' WHERE batch_id = %s", (batch_id,))
    return voided, freed


def _record(conn: psycopg.Connection, batch: dict, build_number: str, candidate_sha: str,
            all_checks: dict, verdict: str, extra: dict) -> dict:
    conn.execute(
        "INSERT INTO gate_results (batch_id, build_number, git_sha, checks, verdict) VALUES (%s, %s, %s, %s, %s)",
        (batch["batch_id"], build_number, candidate_sha, Jsonb(all_checks), verdict),
    )
    summary = {
        "batch_id": batch["batch_id"],
        "build_number": build_number,
        "candidate_sha": candidate_sha,
        "judge_sha": config.git_sha(),
        "verdict": verdict,
        "failed_checks": checks.failed_checks(all_checks),
        "checks": all_checks,
        **extra,
    }
    log("deploy.gate", f"gate {batch['batch_id']}: {verdict.upper()}",
        level="info" if verdict == "pass" else "warning", **summary)
    return summary


def run_gate(conn: psycopg.Connection, batch_id: str, shadow_run_id: str | None = None,
             allow_diff: bool = False, recon_timeout_s: float = 120.0, build_number: str | None = None,
             candidate_sha: str | None = None, minutes: int | None = None) -> dict:
    minutes = minutes or config.window_minutes()
    batch = conn.execute("SELECT * FROM settlement_batches WHERE batch_id = %s", (batch_id,)).fetchone()
    if batch is None:
        raise LookupError(f"batch {batch_id} not found")
    build_number = build_number or batch["build_number"]
    candidate_sha = candidate_sha or batch["git_sha"]

    all_checks: dict[str, dict] = {
        "batch_finished": checks.check(batch["status"], "finished", batch["status"] == "finished"),
    }
    if batch["status"] in ("released", "voided"):
        all_checks["batch_finished"]["reason"] = "batch already resolved"
    recon = wait_for_recon(conn, batch_id, recon_timeout_s) if batch["status"] == "finished" else None
    result = batch["result"] or {}
    all_checks.update(checks.self_checks(result))
    all_checks["recon"] = checks.recon_check(recon)
    diffs = shadow_diff(conn, batch_id, shadow_run_id) if shadow_run_id else None
    all_checks["shadow_diff"] = checks.shadow_check(diffs, allow_diff)
    # Anchor the history on when the batch actually ran (database clock), never on the scope the candidate
    # reports: a candidate that looks at the wrong time range must not also pick its own comparison window.
    anchor = windows.floor_to_window(batch["started_at"], minutes)
    vb = baseline.evaluate_windows(settled_window_counts(conn, batch_id, minutes),
                                   window_history(conn, list(batch["buckets"]), anchor, minutes))
    vb["anchor"] = windows.iso_z(anchor)
    if shadow_run_id:
        vb["shadow_value"] = shadow_txn_count(conn, shadow_run_id)
    all_checks["volume_baseline"] = vb

    verdict = checks.verdict(all_checks)
    extra: dict = {}
    if batch["status"] == "finished":
        if verdict == "pass":
            extra["released_payouts"] = release(conn, batch_id)
        elif verdict == "fail":
            extra["voided_payouts"], extra["freed_txns"] = void(conn, batch_id)
        else:
            extra["held_payouts"] = True
    return _record(conn, batch, build_number, candidate_sha, all_checks, verdict, extra)


def resolve(conn: psycopg.Connection, batch_id: str, decision: str, build_number: str | None = None) -> dict:
    batch = conn.execute("SELECT * FROM settlement_batches WHERE batch_id = %s", (batch_id,)).fetchone()
    if batch is None:
        raise LookupError(f"batch {batch_id} not found")
    if batch["status"] != "finished":
        raise RuntimeError(f"batch {batch_id} is {batch['status']}, not awaiting approval")
    human = {"human": checks.check(decision, "approve", decision == "approve")}
    extra: dict = {"resolution": decision}
    if decision == "approve":
        extra["released_payouts"] = release(conn, batch_id)
        verdict = "pass"
    else:
        extra["voided_payouts"], extra["freed_txns"] = void(conn, batch_id)
        verdict = "fail"
    return _record(conn, batch, build_number or batch["build_number"], batch["git_sha"], human, verdict, extra)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SettleSafe canary gate")
    ap.add_argument("--batch-id", default=config.env_str("BATCH_ID"))
    ap.add_argument("--shadow-run-id", default=config.env_str("SHADOW_RUN_ID") or None)
    ap.add_argument("--resolve", choices=["approve", "reject"], default=config.env_str("RESOLVE") or None)
    args = ap.parse_args(argv)
    if not args.batch_id:
        ap.error("BATCH_ID / --batch-id is required")
    build = config.env_str("BUILD_NUMBER") or None
    try:
        with db.connect(autocommit=True) as conn:
            if args.resolve:
                summary = resolve(conn, args.batch_id, args.resolve, build)
                return EXIT_PASS if summary["verdict"] == "pass" else EXIT_FAIL
            summary = run_gate(
                conn, args.batch_id, args.shadow_run_id,
                allow_diff=config.env_bool("ALLOW_DIFF"),
                recon_timeout_s=config.env_float("GATE_RECON_TIMEOUT", 120.0),
                build_number=build, candidate_sha=config.env_str("CANDIDATE_SHA") or None,
            )
    except Exception as exc:
        log("deploy.gate", "gate crashed; failing closed", level="error", error=repr(exc),
            batch_id=args.batch_id, verdict="fail")
        try:  # fail closed: never leave a judged-unknown batch payable
            with db.connect(autocommit=True) as conn:
                row = conn.execute("SELECT status FROM settlement_batches WHERE batch_id = %s",
                                   (args.batch_id,)).fetchone()
                if row and row["status"] == "finished" and not args.resolve:
                    void(conn, args.batch_id)
        except Exception:
            pass
        return EXIT_FAIL
    return {"pass": EXIT_PASS, "fail": EXIT_FAIL}.get(summary["verdict"], EXIT_NEEDS_APPROVAL)


if __name__ == "__main__":
    sys.exit(main())
