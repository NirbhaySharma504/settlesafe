from datetime import UTC, datetime, timedelta

import pytest

from app.common import money, windows
from app.recon_job import compute

T = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def test_independent_fee_agrees_with_settlement_fee():
    for gross in range(0, 30_001):
        assert compute.fee_paise(gross) == money.fee_for(gross)


def test_independent_window_agrees_with_settlement_window():
    for s in range(0, 3 * 3600, 17):
        ts = T + timedelta(seconds=s, microseconds=s % 999)
        assert compute.window_start(ts, 2) == windows.floor_to_window(ts, 2)


def test_window_start_rejects_naive():
    with pytest.raises(ValueError):
        compute.window_start(datetime(2026, 1, 1), 2)


def _txn(m, amount, sec):
    return {"merchant_id": m, "amount_paise": amount, "created_at": T + timedelta(seconds=sec)}


def _payout(m, ws, count, gross, fee=None, net=None, minutes=2):
    fee = compute.fee_paise(gross) if fee is None else fee
    net = gross - fee if net is None else net
    return {"merchant_id": m, "window_start": ws, "window_end": ws + timedelta(minutes=minutes),
            "txn_count": count, "gross_paise": gross, "fee_paise": fee, "net_paise": net}


def test_recompute_groups_by_merchant_and_window():
    groups = compute.recompute([_txn("m001", 1000, 5), _txn("m001", 2000, 100), _txn("m001", 999, 130),
                                _txn("m002", 50, 10)], 2)
    assert groups[("m001", T)] == {"count": 2, "gross": 3000, "fee": 15, "net": 2985,
                                   "window_end": T + timedelta(minutes=2)}
    assert groups[("m001", T + timedelta(minutes=2))]["fee"] == 5  # ceil(4.995)
    assert groups[("m002", T)]["fee"] == 1


def test_compare_clean():
    txns = [_txn("m001", 1000, 5), _txn("m002", 400, 7)]
    groups = compute.recompute(txns, 2)
    assert compute.compare(groups, [_payout("m001", T, 1, 1000), _payout("m002", T, 1, 400)], 2) == []


def test_compare_detects_every_mismatch_type():
    groups = compute.recompute([_txn("m001", 1000, 5), _txn("m002", 400, 7), _txn("m003", 600, 9)], 2)
    payouts = [
        _payout("m001", T, 1, 1000, fee=4),            # wrong fee and ledger fine -> amount mismatch
        _payout("m002", T, 1, 400, net=999),           # ledger violation + net mismatch
        _payout("m002", T, 1, 400),                    # duplicate
        _payout("m009", T, 1, 1),                      # unexpected
        _payout("m001", T + timedelta(seconds=30), 1, 5),  # misaligned + unexpected
    ]
    kinds = {m["type"] for m in compute.compare(groups, payouts, 2)}
    assert kinds == {"amount_mismatch", "ledger_violation", "duplicate_payout", "unexpected_payout",
                     "window_misaligned", "missing_payout"}


def test_rounding_drift_is_detected():
    # Per-transaction float rounding summed (a classic bug) differs from per-window ceil.
    txns = [_txn("m001", a, i) for i, a in enumerate([101, 101, 101])]
    groups = compute.recompute(txns, 2)
    drift_fee = sum(round(a * 0.005) for a in (101, 101, 101))  # 3 x round(0.505) = 3
    bad = _payout("m001", T, 3, 303, fee=drift_fee, net=303 - drift_fee)
    assert groups[("m001", T)]["fee"] == 2
    assert any(m["field"] == "fee_paise" for m in compute.compare(groups, [bad], 2) if m["type"] == "amount_mismatch")
