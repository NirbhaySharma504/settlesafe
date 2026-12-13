"""Pure gate checks (PLAN §4.5). Each check is ``{value, expected, pass, blocking}``.

Verdict: any failed *blocking* check → ``fail``; otherwise any failed non-blocking check
→ ``needs_approval``; otherwise ``pass``.
"""

from __future__ import annotations

from typing import Any


def check(value: Any, expected: Any, ok: bool, blocking: bool = True, **extra: Any) -> dict:
    return {"value": value, "expected": expected, "pass": bool(ok), "blocking": blocking, **extra}


def self_checks(result: dict | None) -> dict[str, dict]:
    """The candidate's own numbers. Missing numbers fail closed."""
    r = result or {}
    exp_n, got_n = r.get("records_expected"), r.get("records_processed")
    exp_a, got_a = r.get("amount_expected_paise"), r.get("amount_settled_paise")
    exp_c, got_c = r.get("checksum_expected"), r.get("checksum_actual")
    dups = r.get("duplicate_payouts")
    return {
        "count": check(got_n, exp_n, exp_n is not None and got_n == exp_n),
        "amount": check(got_a, exp_a, exp_a is not None and got_a == exp_a),
        "checksum": check(got_c, exp_c, exp_c is not None and got_c == exp_c),
        "duplicates": check(dups, 0, dups == 0),
    }


def recon_check(recon: dict | None) -> dict:
    if recon is None:
        return check(None, "recon result", False, reason="recon result missing (fail closed)")
    res = recon.get("result") or {}
    return check(
        "pass" if recon.get("passed") else "fail", "pass", bool(recon.get("passed")),
        mismatches=res.get("mismatch_count"), unsettled_in_scope=res.get("unsettled_in_scope"),
        out_of_scope_settled=res.get("out_of_scope_settled"),
    )


def shadow_check(diffs: list[dict] | None, allow_diff: bool = False) -> dict:
    if diffs is None:
        return check(None, 0, True, blocking=True, status="skipped")
    ok = len(diffs) == 0
    return check(len(diffs), 0, ok, blocking=not allow_diff,
                 status="ok" if ok else ("allowed_diff" if allow_diff else "diff"),
                 sample=diffs[:5])


def verdict(checks: dict[str, dict]) -> str:
    failed = [c for c in checks.values() if not c["pass"]]
    if any(c["blocking"] for c in failed):
        return "fail"
    if failed:
        return "needs_approval"
    return "pass"


def failed_checks(checks: dict[str, dict]) -> list[str]:
    return [name for name, c in checks.items() if not c["pass"]]
