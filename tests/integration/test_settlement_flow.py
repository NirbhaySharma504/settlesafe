"""Settlement → recon → gate against a real PostgreSQL (PLAN §4.14)."""

from datetime import timedelta

import pytest

from app.gate import main as gate
from app.recon_job.main import pending_batches, reconcile_batch
from app.settlement_job.main import SettlementParams, run_settlement
from tests.conftest import ALL_BUCKETS, T0, at, insert_txn, merchant_in_bucket, seed_traffic

pytestmark = pytest.mark.integration


def settle(conn, buckets=ALL_BUCKETS, scope_end=T0, **kw):
    return run_settlement(conn, SettlementParams(buckets=list(buckets), scope_end=scope_end, **kw))


def ran_at(conn, batch_id, when):
    """Fixtures live at T0; make the batch look like it ran then (the gate anchors history on started_at)."""
    conn.execute("UPDATE settlement_batches SET started_at = %s WHERE batch_id = %s", (when, batch_id))


def canary(conn, scope_end=T0, batch_id="b-1", run_id="s-1"):
    shadow = settle(conn, [0], scope_end, dry_run=True, run_id=run_id)
    cand = settle(conn, [0], scope_end, track="canary", payout_status="pending", batch_id=batch_id)
    ran_at(conn, batch_id, scope_end + timedelta(seconds=15))
    return shadow, cand


def live_payouts(conn, **where):
    clause = " AND ".join(f"{k} = %({k})s" for k in where) or "TRUE"
    return conn.execute(f"SELECT * FROM payouts WHERE status <> 'voided' AND {clause}", where).fetchall()


def unsettled(conn):
    return conn.execute("SELECT count(*) AS n FROM transactions WHERE status='SUCCESS' AND settled_batch_id IS NULL"
                        ).fetchone()["n"]


# ----------------------------------------------------------------------------- settlement


@pytest.mark.safety
def test_stable_settles_everything_in_scope(conn):
    n = seed_traffic(conn)
    r = settle(conn)
    assert n == 150
    assert r["records_expected"] == r["records_processed"] == 150
    assert r["amount_expected_paise"] == r["amount_settled_paise"]
    assert r["checksum_expected"] == r["checksum_actual"]
    assert r["records_failed"] == 0 and r["duplicate_payouts"] == 0
    assert len(live_payouts(conn, batch_id=r["batch_id"], status="released")) == 150
    batch = conn.execute("SELECT * FROM settlement_batches WHERE batch_id=%s", (r["batch_id"],)).fetchone()
    assert batch["status"] == "released" and batch["result"]["records_processed"] == 150
    assert unsettled(conn) == 0


def test_payout_is_per_merchant_window_with_ceil_fee(conn):
    m = merchant_in_bucket(3)
    insert_txn(conn, m, 1000, at(-4, T0) + timedelta(seconds=1))
    insert_txn(conn, m, 1400, at(-4, T0) + timedelta(seconds=90))
    insert_txn(conn, m, 600, at(-2, T0) + timedelta(seconds=10))
    settle(conn, [3])
    rows = sorted(live_payouts(conn), key=lambda p: p["window_start"])
    assert [(p["txn_count"], p["gross_paise"], p["fee_paise"], p["net_paise"]) for p in rows] == [
        (2, 2400, 12, 2388), (1, 600, 3, 597)]
    assert rows[0]["window_start"] == at(-4) and rows[0]["window_end"] == at(-2)


@pytest.mark.safety
def test_rerun_settles_nothing_twice(conn):
    seed_traffic(conn)
    first = settle(conn)
    second = settle(conn)
    assert first["records_processed"] == 150
    assert second["records_expected"] == second["records_processed"] == 0
    assert len(live_payouts(conn)) == 150
    assert second["duplicate_payouts"] == 0


def test_only_selected_buckets_are_settled(conn):
    seed_traffic(conn)
    r = settle(conn, range(1, 10))
    assert r["records_processed"] == 135
    rows = conn.execute(
        """SELECT count(*) AS n FROM transactions t JOIN merchants m USING (merchant_id)
           WHERE m.bucket = 0 AND t.settled_batch_id IS NULL""").fetchone()
    assert rows["n"] == 15


def test_failed_and_out_of_scope_transactions_are_left_alone(conn):
    m = merchant_in_bucket(1)
    keep = insert_txn(conn, m, 200, at(-1))
    failed = insert_txn(conn, m, 400, at(-1), status="FAILED")
    after = insert_txn(conn, m, 600, T0)                        # scope end is exclusive
    before = insert_txn(conn, m, 800, at(-61))                  # older than the lookback
    settle(conn, [1])
    settled = {r["txn_id"] for r in conn.execute(
        "SELECT txn_id FROM transactions WHERE settled_batch_id IS NOT NULL").fetchall()}
    assert settled == {keep}
    assert not settled & {failed, after, before}


def test_dry_run_writes_shadow_only(conn):
    seed_traffic(conn, buckets=[0])
    r = settle(conn, [0], dry_run=True, run_id="s-dry")
    assert r["batch_id"] is None and r["records_processed"] == 15
    assert conn.execute("SELECT count(*) AS n FROM shadow_payouts WHERE run_id='s-dry'").fetchone()["n"] == 15
    assert conn.execute("SELECT count(*) AS n FROM payouts").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM settlement_batches").fetchone()["n"] == 0
    assert unsettled(conn) == 15


@pytest.mark.safety
def test_existing_live_payout_blocks_double_settlement(conn):
    m = merchant_in_bucket(2)
    insert_txn(conn, m, 200, at(-2) + timedelta(seconds=5))
    settle(conn, [2], batch_id="first")
    insert_txn(conn, m, 400, at(-2) + timedelta(seconds=50))  # late arrival in an already-paid window
    r = settle(conn, [2], batch_id="second")
    assert r["records_expected"] == 1 and r["records_processed"] == 0 and r["records_failed"] == 1
    assert len(live_payouts(conn, merchant_id=m)) == 1
    rec = reconcile_batch(conn, "second", 2)
    assert rec["passed"] is False and rec["unsettled_in_scope"] == 1


# ----------------------------------------------------------------------------- recon


def test_recon_passes_on_clean_batch(conn):
    seed_traffic(conn)
    r = settle(conn, batch_id="clean")
    rec = reconcile_batch(conn, "clean", 2)
    assert rec["passed"] is True and rec["mismatch_count"] == 0
    assert rec["expected_count"] == 150 and rec["payout_gross"] == r["amount_settled_paise"]
    assert conn.execute("SELECT recon_status FROM settlement_batches WHERE batch_id='clean'"
                        ).fetchone()["recon_status"] == "pass"


def test_recon_detects_tampered_payout(conn):
    seed_traffic(conn, buckets=[4])
    settle(conn, [4], batch_id="t")
    conn.execute("UPDATE payouts SET fee_paise = fee_paise + 1, net_paise = net_paise - 1 "
                 "WHERE payout_id = (SELECT min(payout_id) FROM payouts)")
    rec = reconcile_batch(conn, "t", 2)
    assert rec["passed"] is False
    assert {m["field"] for m in rec["mismatches"]} == {"fee_paise", "net_paise"}


def test_recon_detects_unsettled_and_missing(conn):
    seed_traffic(conn, buckets=[5])
    settle(conn, [5], batch_id="u")
    conn.execute("UPDATE transactions SET settled_batch_id = NULL WHERE txn_id = "
                 "(SELECT min(txn_id::text)::uuid FROM transactions)")
    rec = reconcile_batch(conn, "u", 2)
    assert rec["passed"] is False and rec["unsettled_in_scope"] == 1 and rec["mismatch_count"] >= 1


def test_recon_detects_scope_in_the_future(conn):
    seed_traffic(conn, buckets=[6])
    settle(conn, [6], batch_id="f", scope_end=at(4))
    conn.execute("UPDATE settlement_batches SET started_at = %s WHERE batch_id='f'", (T0,))
    rec = reconcile_batch(conn, "f", 2)
    assert rec["scope_not_future"] is False and rec["passed"] is False


def test_recon_skips_running_batches_and_cron_finds_finished(conn):
    seed_traffic(conn, buckets=[7])
    settle(conn, [7], batch_id="done")
    conn.execute("UPDATE settlement_batches SET finished_at = now() - interval '1 minute'")
    conn.execute("""INSERT INTO settlement_batches (batch_id, track, buckets, scope_start, scope_end, git_sha,
                    image_tag, build_number, status) VALUES ('run', 'stable', '{7}', %s, %s, 'x', 'x', '0', 'running')""",
                 (at(-60), T0))
    assert pending_batches(conn) == ["done"]
    assert reconcile_batch(conn, "run", 2) is None
    reconcile_batch(conn, "done", 2)
    assert pending_batches(conn) == []


# ----------------------------------------------------------------------------- gate


def test_canary_pending_then_gate_pass_releases(conn):
    seed_traffic(conn, buckets=[0])
    _, cand = canary(conn)
    assert {p["status"] for p in live_payouts(conn, batch_id="b-1")} == {"pending"}
    reconcile_batch(conn, "b-1", 2)
    summary = gate.run_gate(conn, "b-1", "s-1", recon_timeout_s=0)
    assert summary["verdict"] == "pass" and summary["released_payouts"] == cand["payouts_written"] == 15
    assert {p["status"] for p in live_payouts(conn, batch_id="b-1")} == {"released"}
    row = conn.execute("SELECT verdict, checks FROM gate_results").fetchone()
    assert row["verdict"] == "pass" and row["checks"]["shadow_diff"]["pass"] is True


@pytest.mark.safety
def test_gate_fail_voids_and_stable_resettles_exactly_once(conn):
    seed_traffic(conn, buckets=[0])
    canary(conn)
    conn.execute("UPDATE payouts SET fee_paise = fee_paise + 1, net_paise = net_paise - 1 "
                 "WHERE payout_id = (SELECT min(payout_id) FROM payouts)")
    reconcile_batch(conn, "b-1", 2)
    summary = gate.run_gate(conn, "b-1", "s-1", recon_timeout_s=0)
    assert summary["verdict"] == "fail"
    assert set(summary["failed_checks"]) == {"recon", "shadow_diff"}
    assert summary["voided_payouts"] == 15 and summary["freed_txns"] == 15
    assert unsettled(conn) == 15
    settle(conn, [0], batch_id="resettle")
    live = live_payouts(conn)
    assert len(live) == 15 and {p["batch_id"] for p in live} == {"resettle"}
    keys = [p["idempotency_key"] for p in live]
    assert len(keys) == len(set(keys))
    assert conn.execute("SELECT count(*) AS n FROM payouts WHERE status='voided'").fetchone()["n"] == 15
    assert conn.execute("SELECT status FROM settlement_batches WHERE batch_id='b-1'").fetchone()["status"] == "voided"


@pytest.mark.safety
def test_gate_fails_closed_without_recon(conn):
    seed_traffic(conn, buckets=[0])
    canary(conn)
    summary = gate.run_gate(conn, "b-1", "s-1", recon_timeout_s=0)
    assert summary["verdict"] == "fail" and "recon" in summary["failed_checks"]
    assert unsettled(conn) == 15


def _bucket0_history(conn, windows=12, per_window=5):
    """Settled history so the volume baseline has data (not picked up by the canary)."""
    for w in range(2, windows + 2):
        for i in range(per_window):
            insert_txn(conn, merchant_in_bucket(0, i % 5), 200, at(-2 * w) + timedelta(seconds=3 + i),
                       settled_batch_id="history")


@pytest.mark.safety
def test_gate_catches_scope_slip_that_self_checks_miss(conn):
    """A candidate that looks at the wrong time range settles 0 of 0: self-checks pass."""
    _bucket0_history(conn)
    for i in range(5):
        insert_txn(conn, merchant_in_bucket(0, i), 400, at(-2) + timedelta(seconds=10 + i))
    shadow = settle(conn, [0], T0, dry_run=True, run_id="s-tz")
    slipped = T0 - timedelta(hours=5, minutes=30)
    cand = settle(conn, [0], slipped, track="canary", payout_status="pending", batch_id="b-tz")
    assert cand["records_expected"] == cand["records_processed"] == 0  # self-checks are happy
    conn.execute("UPDATE settlement_batches SET scope_end = %s, scope_start = %s WHERE batch_id='b-tz'",
                 (slipped, slipped - timedelta(minutes=60)))
    ran_at(conn, "b-tz", T0 + timedelta(seconds=15))  # it really ran now, it only *looked* 5.5 h back
    reconcile_batch(conn, "b-tz", 2)
    summary = gate.run_gate(conn, "b-tz", "s-tz", recon_timeout_s=0)
    assert shadow["records_processed"] == 5
    assert summary["verdict"] == "fail"
    assert "shadow_diff" in summary["failed_checks"]
    assert not {"count", "amount", "checksum", "duplicates"} & set(summary["failed_checks"])
    # the baseline judges the window the batch ran in, not the slipped scope it reported
    vb = summary["checks"]["volume_baseline"]
    assert vb["status"] == "flag" and vb["value"] == 0 and vb["anchor"] == "2026-01-15T10:00:00Z"


def test_gate_baseline_flag_needs_approval_then_resolve(conn):
    _bucket0_history(conn)
    canary(conn)  # nothing unsettled in the canary window: 0 expected vs ~5 normal
    reconcile_batch(conn, "b-1", 2)
    summary = gate.run_gate(conn, "b-1", "s-1", recon_timeout_s=0)
    assert summary["verdict"] == "needs_approval"
    assert summary["failed_checks"] == ["volume_baseline"]
    assert summary["checks"]["volume_baseline"]["status"] == "flag"
    resolved = gate.resolve(conn, "b-1", "approve")
    assert resolved["verdict"] == "pass"
    assert conn.execute("SELECT status FROM settlement_batches WHERE batch_id='b-1'").fetchone()["status"] == "released"


def test_resolve_reject_voids(conn):
    seed_traffic(conn, buckets=[0])
    canary(conn)
    resolved = gate.resolve(conn, "b-1", "reject")
    assert resolved["verdict"] == "fail" and resolved["voided_payouts"] == 15
    with pytest.raises(RuntimeError):
        gate.resolve(conn, "b-1", "approve")


def test_allowed_shadow_diff_needs_approval(conn):
    seed_traffic(conn, buckets=[0])
    canary(conn)
    conn.execute("DELETE FROM shadow_payouts WHERE merchant_id = %s", (merchant_in_bucket(0, 0),))
    reconcile_batch(conn, "b-1", 2)
    summary = gate.run_gate(conn, "b-1", "s-1", allow_diff=True, recon_timeout_s=0)
    assert summary["verdict"] == "needs_approval"
    assert summary["checks"]["shadow_diff"]["status"] == "allowed_diff"


@pytest.mark.safety
def test_gate_on_already_released_batch_does_not_pay_twice(conn):
    seed_traffic(conn, buckets=[0])
    canary(conn)
    reconcile_batch(conn, "b-1", 2)
    gate.run_gate(conn, "b-1", "s-1", recon_timeout_s=0)
    again = gate.run_gate(conn, "b-1", "s-1", recon_timeout_s=0)
    assert again["verdict"] == "fail" and "released_payouts" not in again
    assert len(live_payouts(conn, batch_id="b-1", status="released")) == 15


def test_gate_main_exit_codes(conn, monkeypatch):
    seed_traffic(conn, buckets=[0])
    canary(conn)
    reconcile_batch(conn, "b-1", 2)
    monkeypatch.setenv("GATE_RECON_TIMEOUT", "0")
    assert gate.main(["--batch-id", "b-1", "--shadow-run-id", "s-1"]) == gate.EXIT_PASS
    assert gate.main(["--batch-id", "does-not-exist"]) == gate.EXIT_FAIL


def test_gate_baseline_accepts_catch_up_batch_of_two_windows(conn):
    """Bucket 0's previous window was never settled by stable: the canary legitimately settles two."""
    _bucket0_history(conn)
    for i in range(5):
        insert_txn(conn, merchant_in_bucket(0, i), 400, at(-2) + timedelta(seconds=10 + i))
        insert_txn(conn, merchant_in_bucket(0, i), 400, at(-4) + timedelta(seconds=10 + i))
    settle(conn, [0], T0, dry_run=True, run_id="s-2w")
    settle(conn, [0], T0, track="canary", payout_status="pending", batch_id="b-2w")
    ran_at(conn, "b-2w", T0 + timedelta(seconds=15))
    reconcile_batch(conn, "b-2w", 2)
    summary = gate.run_gate(conn, "b-2w", "s-2w", recon_timeout_s=0)
    vb = summary["checks"]["volume_baseline"]
    assert (vb["status"], vb["total"], vb["windows_settled"]) == ("ok", 10, 2)
    assert summary["verdict"] == "pass"
