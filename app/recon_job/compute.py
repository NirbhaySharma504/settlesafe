"""Independent recomputation of settlement payouts (PLAN §4.4).

INDEPENDENCE RULE: this package must not import ``app.settlement_job``,
``app.common.money`` or ``app.common.windows``. Fee and window logic are deliberately
re-implemented here in a different style, so a bug in the settlement path cannot
silently agree with itself. A safety test enforces the rule.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

FEE_RATE_PER_MILLE = 5  # 0.5 %


def fee_paise(gross: int) -> int:
    """0.5% rounded up to the next paisa, computed with divmod (not the settlement formula)."""
    if gross < 0:
        raise ValueError("gross must be >= 0")
    quotient, remainder = divmod(gross * FEE_RATE_PER_MILLE, 1000)
    return quotient + (1 if remainder else 0)


def window_start(ts: datetime, minutes: int) -> datetime:
    """Window start via epoch arithmetic (settlement uses calendar arithmetic)."""
    if ts.tzinfo is None:
        raise ValueError("naive timestamp in recon")
    span = minutes * 60
    epoch = int(ts.timestamp())
    return datetime.fromtimestamp(epoch - epoch % span, UTC)


def is_window_aligned(ts: datetime, minutes: int) -> bool:
    return window_start(ts, minutes) == ts.astimezone(UTC)


def recompute(txns: Iterable[dict], minutes: int) -> dict[tuple[str, datetime], dict]:
    """Group settled transactions and recompute what each payout must be."""
    groups: dict[tuple[str, datetime], dict] = {}
    for t in txns:
        key = (t["merchant_id"], window_start(t["created_at"], minutes))
        g = groups.setdefault(key, {"count": 0, "gross": 0})
        g["count"] += 1
        g["gross"] += int(t["amount_paise"])
    for (_, ws), g in groups.items():
        g["window_end"] = ws + timedelta(minutes=minutes)
        g["fee"] = fee_paise(g["gross"])
        g["net"] = g["gross"] - g["fee"]
    return groups


def compare(expected: dict[tuple[str, datetime], dict], payouts: Iterable[dict], minutes: int) -> list[dict]:
    """Return a list of mismatches between recomputed groups and the live payouts."""
    mismatches: list[dict] = []
    seen: set[tuple[str, datetime]] = set()
    for p in payouts:
        ws = p["window_start"].astimezone(UTC)
        key = (p["merchant_id"], ws)
        ref = {"merchant_id": p["merchant_id"], "window_start": ws.isoformat()}
        if key in seen:
            mismatches.append({"type": "duplicate_payout", **ref})
            continue
        seen.add(key)
        if p["gross_paise"] != p["fee_paise"] + p["net_paise"] or p["net_paise"] < 0:
            mismatches.append({"type": "ledger_violation", **ref, "gross": p["gross_paise"],
                               "fee": p["fee_paise"], "net": p["net_paise"]})
        if not is_window_aligned(ws, minutes) or p["window_end"] - p["window_start"] != timedelta(minutes=minutes):
            mismatches.append({"type": "window_misaligned", **ref})
        g = expected.get(key)
        if g is None:
            mismatches.append({"type": "unexpected_payout", **ref})
            continue
        for field_name, actual, want in (
            ("txn_count", p["txn_count"], g["count"]),
            ("gross_paise", p["gross_paise"], g["gross"]),
            ("fee_paise", p["fee_paise"], g["fee"]),
            ("net_paise", p["net_paise"], g["net"]),
        ):
            if actual != want:
                mismatches.append({"type": "amount_mismatch", **ref, "field": field_name,
                                   "actual": actual, "expected": want})
    for key in expected.keys() - seen:
        mismatches.append({"type": "missing_payout", "merchant_id": key[0],
                           "window_start": key[1].isoformat()})
    return mismatches
