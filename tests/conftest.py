"""Shared test fixtures.

Integration tests need PostgreSQL: ``TEST_DATABASE_URL`` points at a server/database the
test user can ``CREATE DATABASE`` on. Each pytest-xdist worker gets its own database
(``<name>_<worker>``), the schema is applied once per worker and tables are truncated
before every test.

Fixture amounts are multiples of 200 paise and each scope holds < 200 rows (one page).
"""

from __future__ import annotations

import fcntl
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from app.common.migrate import apply_schema
from app.common.seed import seed_merchants

TABLES = "gate_results, recon_results, shadow_payouts, payouts, settlement_batches, transactions"


# --------------------------------------------------------------------------- flaky-test quarantine (CI)
# FLAKY_LOG: append the node id of every test that failed and is rerun (pytest-rerunfailures outcome "rerun").
# QUARANTINE_FILE + QUARANTINE_MODE=exclude|only: drop the quarantined tests, or run only them.

def pytest_runtest_logreport(report):
    path = os.environ.get("FLAKY_LOG")
    if path and report.outcome == "rerun":
        with open(path, "a") as fh:
            fh.write(report.nodeid + "\n")


def pytest_collection_modifyitems(config, items):
    path = os.environ.get("QUARANTINE_FILE")
    if not path or not os.path.exists(path):
        return
    quarantined = {ln.strip() for ln in open(path) if ln.strip()}
    only = os.environ.get("QUARANTINE_MODE") == "only"
    keep = [i for i in items if (i.nodeid in quarantined) == only]
    if len(keep) != len(items):
        kept = {id(i) for i in keep}
        config.hook.pytest_deselected(items=[i for i in items if id(i) not in kept])
        items[:] = keep


def _base_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL")


def _with_dbname(url: str, dbname: str) -> str:
    info = psycopg.conninfo.conninfo_to_dict(url)
    info["dbname"] = dbname
    return psycopg.conninfo.make_conninfo(**info)


@pytest.fixture(scope="session")
def db_url(worker_id: str) -> str:
    base = _base_url()
    if not base:
        pytest.skip("TEST_DATABASE_URL not set; skipping integration tests")
    base_name = psycopg.conninfo.conninfo_to_dict(base).get("dbname") or "settlesafe_test"
    name = f"{base_name}_{worker_id}".replace("-", "_")
    try:
        admin = psycopg.connect(base, autocommit=True)
    except psycopg.OperationalError as exc:
        pytest.skip(f"cannot connect to TEST_DATABASE_URL: {exc}")
    with admin:
        exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if exists:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = _with_dbname(base, name)
    # Roles are cluster-wide: serialise schema application across xdist workers.
    # per OS user: CI (jenkins) and other users (e.g. the mutation runner) can't share a lock file in /tmp
    lock_path = Path(tempfile.gettempdir()) / f"settlesafe-test-schema-{os.getuid()}.lock"
    with open(lock_path, "w") as lock, psycopg.connect(url, autocommit=True) as conn:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            apply_schema(conn)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    return url


@pytest.fixture(scope="session")
def worker_id(request) -> str:
    wid = getattr(request.config, "workerinput", {}).get("workerid")
    return wid or "main"


@pytest.fixture
def db_env(db_url, monkeypatch) -> str:
    """Point the app's DSN resolution at the per-worker test database."""
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DATABASE_DSN_FILE", "/nonexistent/settlesafe-dsn")
    return db_url


@pytest.fixture
def conn(db_env):
    with psycopg.connect(db_env, autocommit=True, row_factory=dict_row) as c:
        c.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
        seed_merchants(c)
        yield c


# --------------------------------------------------------------------------- helpers

T0 = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)  # a past window boundary (2-minute windows)


def at(minutes: float, base: datetime = T0) -> datetime:
    return base + timedelta(minutes=minutes)


def merchant_in_bucket(bucket: int, k: int = 0) -> str:
    """The k-th (0..4) merchant of a bucket: bucket = (n - 1) % 10."""
    return f"m{bucket + 1 + 10 * k:03d}"


def insert_txn(conn, merchant_id: str, amount: int, created_at: datetime, status: str = "SUCCESS",
               settled_batch_id: str | None = None) -> str:
    row = conn.execute(
        """INSERT INTO transactions (payer_vpa, merchant_id, amount_paise, status, created_at, settled_batch_id)
           VALUES ('payer@oksbi', %s, %s, %s, %s, %s) RETURNING txn_id""",
        (merchant_id, amount, status, created_at, settled_batch_id),
    ).fetchone()
    return row["txn_id"]


ALL_BUCKETS = tuple(range(10))


def seed_traffic(conn, buckets=ALL_BUCKETS, windows_back: int = 3, per_merchant: int = 1,
                 end: datetime = T0) -> int:
    """Deterministic SUCCESS traffic (amounts are multiples of 200 paise) before ``end``."""
    n = 0
    for w in range(windows_back):
        base = end - timedelta(minutes=2 * (w + 1))
        for b in buckets:
            for k in range(5):
                for i in range(per_merchant):
                    amount = 200 * (1 + (b * 7 + k * 3 + i + w) % 40)
                    insert_txn(conn, merchant_in_bucket(b, k), amount, base + timedelta(seconds=5 + 13 * i + k))
                    n += 1
    return n


@pytest.fixture
def helpers():
    class H:
        T0 = T0
        at = staticmethod(at)
        merchant_in_bucket = staticmethod(merchant_in_bucket)
        insert_txn = staticmethod(insert_txn)
        seed_traffic = staticmethod(seed_traffic)
    return H
