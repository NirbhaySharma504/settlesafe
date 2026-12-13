"""Model-driven test selection (PLAN §4.9): safety set first, then tests by p_fail / duration within the budget."""

from __future__ import annotations

from collections.abc import Sequence

BUDGET = {"low": 0.30, "medium": 0.60, "high": 1.0}


def select(rows: Sequence[dict], p_fail: Sequence[float], tier: str) -> dict:
    """rows: {test_id, duration_s, safety}; returns ordered/selected test ids and the budget used."""
    if tier == "high":
        return {"mode": "full", "ordered": [r["test_id"] for r in rows], "selected": [],
                "reason": "tier high runs the full suite"}
    total = sum(max(r["duration_s"], 1e-3) for r in rows) or 1.0
    budget = BUDGET[tier] * total
    scored = sorted(zip(rows, p_fail, strict=True),
                    key=lambda rp: (not rp[0].get("safety"), -rp[1] / max(rp[0]["duration_s"], 1e-3)))
    ordered = [r["test_id"] for r, _ in scored]
    chosen, spent = [], 0.0
    for r, _p in scored:
        d = max(r["duration_s"], 1e-3)
        if r.get("safety") or spent + d <= budget:
            chosen.append(r["test_id"])
            spent += d
    if len(chosen) >= len(rows):
        return {"mode": "full", "ordered": ordered, "selected": [], "reason": "selection covers every test"}
    return {"mode": "model", "ordered": ordered, "selected": chosen, "budget_s": round(budget, 2),
            "selected_s": round(spent, 2), "full_suite_s": round(total, 2),
            "max_p_fail": round(float(max(p_fail, default=0.0)), 4),
            "reason": f"model ranking (p_fail/duration), filled to {int(BUDGET[tier] * 100)}% budget"}
