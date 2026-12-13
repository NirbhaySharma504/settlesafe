from datetime import timedelta

import psycopg
import pytest

from app.common.checksum import idempotency_key
from app.common.migrate import apply_schema, ensure_app_user, migrate
from tests.conftest import T0, insert_txn

pytestmark = pytest.mark.integration


def test_schema_and_seed_are_idempotent(conn):
    apply_schema(conn)
    info = migrate(conn)
    migrate(conn)
    assert info["merchants"] == 50
    rows = conn.execute("SELECT bucket, count(*) AS n FROM merchants GROUP BY bucket ORDER BY bucket").fetchall()
    assert [(r["bucket"], r["n"]) for r in rows] == [(b, 5) for b in range(10)]


def test_tables_owned_by_owner_role_and_rw_has_dml(conn):
    owners = {r["tablename"]: r["tableowner"] for r in conn.execute(
        "SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'public'").fetchall()}
    assert set(owners.values()) == {"settlesafe_owner"}
    assert {"merchants", "transactions", "settlement_batches", "payouts", "shadow_payouts",
            "recon_results", "gate_results"} <= set(owners)
    ok = conn.execute("SELECT has_table_privilege('settlesafe_rw', 'payouts', 'INSERT') AS i, "
                      "has_table_privilege('settlesafe_rw', 'payouts', 'TRUNCATE') AS t").fetchone()
    assert ok["i"] is True and ok["t"] is False


@pytest.mark.safety
def test_constraints_reject_bad_money(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_txn(conn, "m001", 0, T0)
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_txn(conn, "m001", 100, T0, status="PENDING")


def _batch(conn, bid):
    conn.execute("""INSERT INTO settlement_batches (batch_id, track, buckets, scope_start, scope_end, git_sha,
                    image_tag, build_number, status) VALUES (%s, 'stable', '{0}', %s, %s, 'x', 'x', '0', 'finished')""",
                 (bid, T0 - timedelta(minutes=60), T0))


def _payout(conn, bid, status="pending"):
    ws = T0 - timedelta(minutes=2)
    conn.execute("""INSERT INTO payouts (batch_id, merchant_id, window_start, window_end, txn_count, gross_paise,
                    fee_paise, net_paise, status, idempotency_key)
                    VALUES (%s, 'm001', %s, %s, 1, 1000, 5, 995, %s, %s)""",
                 (bid, ws, T0, status, idempotency_key("m001", ws, T0)))


@pytest.mark.safety
def test_one_live_payout_per_merchant_window(conn):
    _batch(conn, "a")
    _batch(conn, "b")
    _payout(conn, "a")
    with pytest.raises(psycopg.errors.UniqueViolation):
        _payout(conn, "b")
    conn.execute("UPDATE payouts SET status = 'voided' WHERE batch_id = 'a'")
    _payout(conn, "b")  # voiding frees the key for re-settlement
    assert conn.execute("SELECT count(*) AS n FROM payouts").fetchone()["n"] == 2


def test_app_user_is_created_and_rotated(conn):
    user = "settlesafe_pytest_app"
    try:
        ensure_app_user(conn, user, "first-password")
        ensure_app_user(conn, user, "second-password")
        row = conn.execute("SELECT pg_has_role(%s, 'settlesafe_rw', 'member') AS m, rolcanlogin AS l "
                           "FROM pg_roles WHERE rolname = %s", (user, user)).fetchone()
        assert row["m"] is True and row["l"] is True
    finally:
        conn.execute(f'DROP ROLE IF EXISTS "{user}"')
