"""Settlement job (PLAN §4.3).

Settles SUCCESS, not-yet-settled transactions of the selected merchant buckets inside
``[scope_end - LOOKBACK, scope_end)`` into one payout per (merchant, window).

* Each payout + the marking of its transactions is one DB transaction.
* ``ON CONFLICT ... DO NOTHING`` on the live idempotency key makes reruns safe.
* ``DRY_RUN=1`` (shadow mode) computes the same payouts into ``shadow_payouts`` only.
* The job records self-checks (expected vs processed counts/amounts/checksums,
  duplicate payouts) and always exits 0 unless it crashed: judging the numbers is
  the gate's job, run by the trusted stable image.

Usage (env-driven, see PLAN §3.1)::

    python -m app.settlement_job.main
"""

from __future__ import annotations

import sys
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from app.common import config, db, money, windows
from app.common.checksum import checksum_ids, idempotency_key
from app.common.logging import log

#: Never settle a window until this long after it closed, so in-flight inserts commit.
SETTLE_GRACE_SECONDS = 5

VALID_TRACKS = {"stable", "canary", "manual"}
VALID_PAYOUT_STATUSES = {"released", "pending"}


def parse_buckets(spec: str) -> list[int]:
    """Parse "0-9", "1-9", "0", "1,3,5" or "0-2,7" into a sorted list of buckets."""
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            if lo > hi:
                raise ValueError(f"bad bucket range {part!r}")
            out.update(range(lo, hi + 1))
        else:
            out.add(int(part))
    if not out or any(b < 0 or b > 9 for b in out):
        raise ValueError(f"buckets must be within 0-9, got {spec!r}")
    return sorted(out)


@dataclass
class SettlementParams:
    buckets: list[int]
    scope_end: datetime
    track: str = "stable"
    payout_status: str = "released"
    batch_id: str | None = None
    dry_run: bool = False
    run_id: str | None = None
    lookback_minutes: int = 60
    window_minutes: int = 2
    page_size: int = 200
    git_sha: str = "dev"
    image_tag: str = "local"
    build_number: str = "0"

    def __post_init__(self) -> None:
        if self.track == "shadow":
            if not self.dry_run:  # a shadow run must never write payouts
                raise ValueError("track 'shadow' requires a dry run")
        elif self.track not in VALID_TRACKS:
            raise ValueError(f"unknown track {self.track!r}")
        if self.payout_status not in VALID_PAYOUT_STATUSES:
            raise ValueError(f"unknown payout status {self.payout_status!r}")
        self.scope_end = windows.require_aware(self.scope_end)
        if self.page_size <= 0:
            raise ValueError("page size must be positive")
        if self.run_id is None:
            self.run_id = f"run-{uuid.uuid4().hex[:10]}"
        if self.batch_id is None and not self.dry_run:
            self.batch_id = f"{self.track}-{self.scope_end:%Y%m%dT%H%MZ}-{uuid.uuid4().hex[:6]}"

    @property
    def scope_start(self) -> datetime:
        return self.scope_end - timedelta(minutes=self.lookback_minutes)


@dataclass
class _Group:
    merchant_id: str
    window_start: datetime
    window_end: datetime
    txn_ids: list = field(default_factory=list)
    amounts: list[int] = field(default_factory=list)

    @property
    def gross(self) -> int:
        return sum(self.amounts)


class _GroupConflict(Exception):
    """A transaction of this group was settled concurrently; roll the group back."""


_CANDIDATES = """
    FROM transactions t
    JOIN merchants m ON m.merchant_id = t.merchant_id
    WHERE t.status = 'SUCCESS'
      AND t.settled_batch_id IS NULL
      AND t.created_at >= %(start)s AND t.created_at < %(end)s
      AND m.bucket = ANY(%(buckets)s)
"""


def _scope_args(p: SettlementParams) -> dict:
    return {"start": p.scope_start, "end": p.scope_end, "buckets": p.buckets}


def expected_snapshot(conn: psycopg.Connection, p: SettlementParams) -> dict:
    rows = conn.execute("SELECT t.txn_id, t.amount_paise" + _CANDIDATES, _scope_args(p)).fetchall()
    return {
        "count": len(rows),
        "amount": sum(int(r["amount_paise"]) for r in rows),
        "checksum": checksum_ids(r["txn_id"] for r in rows),
    }


def fetch_pages(conn: psycopg.Connection, p: SettlementParams) -> Iterator[list[dict]]:
    """Keyset pagination over the candidate set, ``PAGE_SIZE`` rows at a time."""
    args = _scope_args(p) | {"limit": p.page_size}
    after = None
    while True:
        query = "SELECT t.txn_id, t.merchant_id, t.amount_paise, t.created_at" + _CANDIDATES
        if after is not None:
            query += " AND t.txn_id > %(after)s"
            args["after"] = after
        query += " ORDER BY t.txn_id LIMIT %(limit)s"
        rows = conn.execute(query, args).fetchall()
        if not rows:
            return
        yield rows
        if len(rows) < p.page_size:  # a short page is the last page
            return
        after = rows[-1]["txn_id"]


def group_rows(pages: Iterator[list[dict]], window_minutes: int) -> dict[tuple, _Group]:
    groups: dict[tuple, _Group] = {}
    for page in pages:
        for row in page:
            ws, we = windows.window_bounds(row["created_at"], window_minutes)
            key = (row["merchant_id"], ws)
            g = groups.get(key)
            if g is None:
                g = groups[key] = _Group(row["merchant_id"], ws, we)
            g.txn_ids.append(row["txn_id"])
            g.amounts.append(int(row["amount_paise"]))
    return groups


def _create_batch(conn: psycopg.Connection, p: SettlementParams) -> None:
    conn.execute(
        """INSERT INTO settlement_batches
               (batch_id, track, buckets, scope_start, scope_end, git_sha, image_tag, build_number, status)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'running')""",
        (p.batch_id, p.track, p.buckets, p.scope_start, p.scope_end, p.git_sha, p.image_tag, p.build_number),
    )


_INSERT_PAYOUT = """INSERT INTO payouts (batch_id, merchant_id, window_start, window_end, txn_count,
                                        gross_paise, fee_paise, net_paise, status, idempotency_key)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""


def _settle_group(conn: psycopg.Connection, p: SettlementParams, g: _Group, page_no: int = 0) -> bool:
    """Write one payout and mark its transactions atomically. False if it was skipped."""
    gross, fee, net = money.split(g.gross)
    key = idempotency_key(g.merchant_id, g.window_start, g.window_end)
    values = (p.batch_id, g.merchant_id, g.window_start, g.window_end, len(g.txn_ids), gross, fee, net,
              p.payout_status)
    try:
        with conn.transaction():
            row = conn.execute(_INSERT_PAYOUT + " ON CONFLICT (idempotency_key) WHERE status <> 'voided' DO NOTHING"
                               " RETURNING payout_id", (*values, key)).fetchone()
            if row is None:
                owner = conn.execute("SELECT batch_id FROM payouts WHERE idempotency_key = %s AND status <> 'voided'",
                                     (key,)).fetchone()
                if owner is None or owner["batch_id"] != p.batch_id:
                    return False  # a live payout from another batch already covers this merchant-window
                # Our own earlier page already wrote this merchant-window: retry under a page-scoped key.
                row = conn.execute(_INSERT_PAYOUT + " RETURNING payout_id", (*values, f"{key}:p{page_no}")).fetchone()
            cur = conn.execute(
                "UPDATE transactions SET settled_batch_id = %s "
                "WHERE txn_id = ANY(%s) AND settled_batch_id IS NULL",
                (p.batch_id, g.txn_ids),
            )
            if cur.rowcount != len(g.txn_ids):
                raise _GroupConflict
    except _GroupConflict:
        return False
    return True


def _write_shadow(conn: psycopg.Connection, p: SettlementParams, g: _Group) -> None:
    gross, fee, net = money.split(g.gross)
    conn.execute(
        """INSERT INTO shadow_payouts (run_id, merchant_id, window_start, window_end,
                                       txn_count, gross, fee, net)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (run_id, merchant_id, window_start) DO NOTHING""",
        (p.run_id, g.merchant_id, g.window_start, g.window_end, len(g.txn_ids), gross, fee, net),
    )


def count_duplicate_payouts(conn: psycopg.Connection, batch_id: str) -> int:
    row = conn.execute(
        """SELECT count(*) AS n FROM (
               SELECT merchant_id, window_start FROM payouts
               WHERE status <> 'voided'
                 AND (merchant_id, window_start) IN
                     (SELECT merchant_id, window_start FROM payouts WHERE batch_id = %s)
               GROUP BY merchant_id, window_start HAVING count(*) > 1) d""",
        (batch_id,),
    ).fetchone()
    return int(row["n"])


def run_settlement(conn: psycopg.Connection, p: SettlementParams) -> dict:
    """Run one settlement (or dry run). ``conn`` must be in autocommit mode."""
    started = time.monotonic()
    if not p.dry_run:
        _create_batch(conn, p)

    expected = expected_snapshot(conn, p)

    processed_ids: list = []
    settled_amount = 0
    failed = 0
    created = 0
    # Settle page by page so memory stays flat however large the backlog is.
    for page_no, page in enumerate(fetch_pages(conn, p)):
        groups = group_rows(iter([page]), p.window_minutes)
        for key in sorted(groups):
            g = groups[key]
            if p.dry_run:
                _write_shadow(conn, p, g)
                ok = True
            else:
                ok = _settle_group(conn, p, g, page_no)
            if ok:
                created += 1
                processed_ids.extend(g.txn_ids)
                settled_amount += g.gross
            else:
                failed += len(g.txn_ids)

    duplicates = 0 if p.dry_run else count_duplicate_payouts(conn, p.batch_id)
    result = {
        "run_id": p.run_id,
        "batch_id": p.batch_id,
        "track": "shadow" if p.dry_run else p.track,
        "buckets": p.buckets,
        "dry_run": p.dry_run,
        "git_sha": p.git_sha,
        "build_number": p.build_number,
        "image_tag": p.image_tag,
        "scope_start": windows.iso_z(p.scope_start),
        "scope_end": windows.iso_z(p.scope_end),
        "payout_status": p.payout_status,
        "records_expected": expected["count"],
        "records_processed": len(processed_ids),
        "records_failed": failed,
        "amount_expected_paise": expected["amount"],
        "amount_settled_paise": settled_amount,
        "checksum_expected": expected["checksum"],
        "checksum_actual": checksum_ids(processed_ids),
        "payouts_written": created,
        "duplicate_payouts": duplicates,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "exit_code": 0,
    }
    if not p.dry_run:
        final_status = "released" if p.payout_status == "released" else "finished"
        conn.execute(
            "UPDATE settlement_batches SET status = %s, finished_at = now(), result = %s WHERE batch_id = %s",
            (final_status, Jsonb(result), p.batch_id),
        )
    log("settlement.result", f"settlement {'dry run' if p.dry_run else p.batch_id} done", **result)
    return result


def wait_for_grace(scope_end: datetime) -> None:
    """Sleep until scope_end + grace so transactions created before scope_end are committed."""
    target = scope_end + timedelta(seconds=SETTLE_GRACE_SECONDS)
    delay = (target - windows.now_utc()).total_seconds()
    if 0 < delay <= 600:
        time.sleep(delay)


def params_from_env() -> SettlementParams:
    wm = config.window_minutes()
    raw_end = config.env_str("SCOPE_END")
    if raw_end:
        scope_end = windows.floor_to_window(windows.parse_ts(raw_end), wm)
    else:
        scope_end = windows.floor_to_window(windows.now_utc(), wm)
    dry_run = config.env_bool("DRY_RUN")
    return SettlementParams(
        buckets=parse_buckets(config.env_str("BUCKETS", "0-9")),
        scope_end=scope_end,
        track=config.env_str("TRACK", "stable"),
        payout_status=config.env_str("PAYOUT_STATUS", "released"),
        batch_id=config.env_str("BATCH_ID") or None,
        dry_run=dry_run,
        run_id=config.env_str("RUN_ID") or None,
        lookback_minutes=config.lookback_minutes(),
        window_minutes=wm,
        page_size=config.page_size(),
        git_sha=config.git_sha(),
        image_tag=config.image_tag(),
        build_number=config.build_number(),
    )


def main() -> int:
    try:
        params = params_from_env()
        wait_for_grace(params.scope_end)
        with db.connect(autocommit=True) as conn:
            run_settlement(conn, params)
        return 0
    except Exception as exc:  # crash = non-zero exit; numbers are judged by the gate
        log("settlement.result", "settlement crashed", level="error", error=repr(exc), exit_code=1)
        return 1


if __name__ == "__main__":
    sys.exit(main())
