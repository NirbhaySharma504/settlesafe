"""Payout oracle (PLAN §4.10): settle a fixed, realistic dataset with the clean code and with a candidate.

The template database holds 2,000 deterministic transactions over 3 two-minute windows: amounts that are
NOT multiples of 200 paise and > PAGE_SIZE rows in scope (unlike the test fixtures), plus rows outside the
scope. The candidate's settlement job runs twice (the second run must change nothing), with the pods'
timezone (TZ=IST-5:30). `bad` = any difference from the clean run's payouts, or a crash.
"""

from __future__ import annotations

import os
import random
import signal
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg import sql

SCOPE_END = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
N_TXNS = 2000
SEED = 816


def with_db(url: str, dbname: str) -> str:
    info = psycopg.conninfo.conninfo_to_dict(url)
    info["dbname"] = dbname
    return psycopg.conninfo.make_conninfo(**info)


def recreate(admin_url: str, name: str, template: str | None = None) -> str:
    with psycopg.connect(admin_url, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        q = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
        if template:
            q = sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template))
        c.execute(q)
    return with_db(admin_url, name)


def drop(admin_url: str, name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def dataset(n: int = N_TXNS, seed: int = SEED) -> list[tuple]:
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        m = f"m{rng.randint(1, 50):03d}"
        amount = rng.randint(101, 499_999)
        status = "SUCCESS" if rng.random() < 0.97 else "FAILED"
        created = SCOPE_END - timedelta(seconds=rng.uniform(0.5, 359.5))  # 3 windows before scope_end
        rows.append((str(uuid.UUID(int=rng.getrandbits(128))), f"payer{i % 97}@upi", m, amount, status, created))
    for i in range(60):  # outside the scope: after scope_end, and before the lookback
        created = SCOPE_END + timedelta(seconds=1 + i) if i % 2 else SCOPE_END - timedelta(minutes=61 + i)
        rows.append((str(uuid.UUID(int=10**9 + i)), "late@upi", f"m{1 + i % 50:03d}", 1000 + 7 * i, "SUCCESS", created))
    return rows


def build_template(admin_url: str, name: str = "ss_oracle_tpl") -> str:
    from app.common.migrate import apply_schema
    from app.common.seed import seed_merchants

    url = recreate(admin_url, name)
    with psycopg.connect(url, autocommit=True) as c:
        apply_schema(c)
        seed_merchants(c)
        with c.cursor() as cur:
            cur.executemany("INSERT INTO transactions (txn_id, payer_vpa, merchant_id, amount_paise, status, created_at)"
                            " VALUES (%s, %s, %s, %s, %s, %s)", dataset())
    return name


def _run(cmd: list[str], cwd: str, env: dict, timeout: float) -> tuple[int | str, str]:
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
        return "timeout", out or ""


def settle(code_dir: str, db_url: str, batch_id: str, python: str = sys.executable, timeout: float = 120) -> int | str:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"), "PYTHONPATH": code_dir,
           "DATABASE_URL": db_url, "DATABASE_DSN_FILE": "/nonexistent/db", "SCOPE_END": "2026-01-15T10:00:00Z",
           "BUCKETS": "0-9", "TRACK": "stable", "PAYOUT_STATUS": "released", "BATCH_ID": batch_id,
           "WINDOW_MINUTES": "2", "LOOKBACK_MINUTES": "60", "PAGE_SIZE": "200", "TZ": "IST-5:30",
           "GIT_SHA": "oracle", "SERVICE_NAME": "oracle"}
    rc, _ = _run([python, "-m", "app.settlement_job.main"], code_dir, env, timeout)
    return rc


def snapshot(db_url: str) -> dict:
    with psycopg.connect(db_url) as c:
        payouts = c.execute(
            "SELECT merchant_id, window_start, window_end, txn_count, gross_paise, fee_paise, net_paise, status "
            "FROM payouts WHERE status <> 'voided' ORDER BY merchant_id, window_start, window_end, status").fetchall()
        settled = c.execute("SELECT count(*) FROM transactions WHERE settled_batch_id IS NOT NULL").fetchone()[0]
    return {"payouts": [tuple(str(v) for v in r) for r in payouts], "settled_txns": int(settled)}


def evaluate(code_dir: str, admin_url: str, slot: str, template: str = "ss_oracle_tpl",
             python: str = sys.executable) -> dict:
    name = f"ss_oracle_{slot}"
    url = recreate(admin_url, name, template)
    try:
        rcs = [settle(code_dir, url, f"oracle-{slot}-{i}", python) for i in (1, 2)]
        snap = snapshot(url)
    except psycopg.Error as exc:
        return {"rcs": ["db_error"], "snapshot": None, "error": str(exc)[:200]}
    finally:
        drop(admin_url, name)
    return {"rcs": rcs, "snapshot": snap}


def compare(result: dict, ref: dict) -> dict:
    """`ref` is the clean code's snapshot."""
    crashed = any(rc != 0 for rc in result["rcs"])
    snap = result.get("snapshot")
    if snap is None:
        return {"oracle_bad": True, "crashed": True, "detail": result.get("error", "no snapshot")}
    a, b = set(snap["payouts"]), set(ref["payouts"])
    diff = {"missing": len(b - a), "extra": len(a - b), "settled_txns": snap["settled_txns"],
            "expected_settled_txns": ref["settled_txns"]}
    bad = crashed or a != b or snap["settled_txns"] != ref["settled_txns"]
    return {"oracle_bad": bool(bad), "crashed": crashed, "detail": diff, "rcs": result["rcs"]}
