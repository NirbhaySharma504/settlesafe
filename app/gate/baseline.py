"""Volume baseline: is this window's transaction count normal for this bucket?

Robust band = median ± max(K·MAD, MIN_REL·median) over recent closed windows. Windows
with zero traffic (VM stopped, generator off) are ignored. Fewer than MIN_HISTORY
windows of history → the check is skipped rather than guessed.

The history is taken before the window the batch actually *ran* in (the gate passes an anchor from the
batch's database `started_at`), never before the scope the candidate reports: a candidate that looks at
the wrong time range must not also choose its own comparison window.
"""

from __future__ import annotations

from collections.abc import Sequence

K_MAD = 4.0
MIN_REL = 0.20
MIN_HISTORY = 10


def median(values: Sequence[float]) -> float:
    if not values:
        raise ValueError("median of empty sequence")
    s = sorted(values)
    mid = len(s) // 2
    return float(s[mid]) if len(s) % 2 else (s[mid - 1] + s[mid]) / 2.0


def mad(values: Sequence[float], center: float | None = None) -> float:
    c = median(values) if center is None else center
    return median([abs(v - c) for v in values])


def band(history: Sequence[int]) -> tuple[float, float, float, int] | None:
    """Return (low, high, median, n_windows) or None when history is too short."""
    data = [h for h in history if h > 0]
    if len(data) < MIN_HISTORY:
        return None
    med = median(data)
    half = max(K_MAD * mad(data, med), MIN_REL * med)
    return med - half, med + half, med, len(data)


def evaluate(value: int, history: Sequence[int]) -> dict:
    b = band(history)
    if b is None:
        return {"value": value, "expected": None, "pass": True, "blocking": False,
                "status": "skipped", "windows": len([h for h in history if h > 0])}
    lo, hi, med, n = b
    ok = lo <= value <= hi
    return {"value": value, "expected": [round(lo, 1), round(hi, 1)], "median": med,
            "pass": ok, "blocking": False, "status": "ok" if ok else "flag", "windows": n}


def evaluate_windows(counts: dict[str, int], history: Sequence[int]) -> dict:
    """Judge every window a batch settled on its own (window start ISO → SUCCESS txns settled).

    A batch may legitimately cover several windows (e.g. the stable run that should have taken the previous
    window lost bucket 0 to the canary a few seconds after it started), so the batch total is not comparable
    with a one-window band. A batch that settled nothing is judged as a single window of 0; an extra,
    half-open window shows up as one window far below the band.
    """
    if not counts:
        r = evaluate(0, history)
        r.update(windows_settled=0, per_window=[])
        return r
    per = []
    for start, c in sorted(counts.items()):
        e = evaluate(c, history)
        per.append({"window_start": start, "value": c, "status": e["status"]})
    r = evaluate(per[0]["value"], history)
    flagged = [p for p in per if p["status"] == "flag"]
    worst = flagged[0] if flagged else min(per, key=lambda p: p["value"])
    r.update(value=worst["value"], total=sum(counts.values()), windows_settled=len(per), per_window=per)
    if r["status"] != "skipped":
        r["pass"] = not flagged
        r["status"] = "flag" if flagged else "ok"
    return r
