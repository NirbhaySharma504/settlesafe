"""Test plan for a change: ml-service model ranking first, then the import-graph heuristic, then the full suite.

    python ci/scripts/select_client.py --changed reports/changed.txt --change reports/change.json --tier medium \
        [--history junit.xml] --out reports/tests.txt --json reports/test_plan.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ci.select_tests import FULL_SUITE_PREFIXES, collect, parse_junit, plan  # noqa: E402
from ml.features.importgraph import ImportGraph  # noqa: E402
from ml.features.tests import rows_for_change  # noqa: E402


def model_plan(url: str, changed: list[str], change: dict, tier: str, tests: list[str], safety: set[str],
               history: dict, graph: ImportGraph, timeout: float = 10.0) -> dict:
    hist = {t: {"duration_s": h.get("duration_s", 1.0), "fail_rate_50": float(h.get("outcome") == "failed"),
                "runs_since_last_fail": 0 if h.get("outcome") == "failed" else 50} for t, h in history.items()}
    rows = rows_for_change(graph, changed, tests, change, hist)
    payload = {"tier": tier, "rows": [{"test_id": r["test_id"], "duration_s": r["duration_s"],
                                       "safety": r["test_id"] in safety,
                                       "features": {k: v for k, v in r.items() if k != "test_id"}} for r in rows]}
    r = httpx.post(f"{url}/select-tests", json=payload, timeout=timeout)
    r.raise_for_status()
    return r.json()


def choose(changed: list[str], change: dict, tier: str, url: str | None, history: dict) -> dict:
    tests, safety, graph = collect(), collect("safety"), ImportGraph(ROOT)
    shared = [f for f in changed if f.startswith(FULL_SUITE_PREFIXES)]
    if url and tier != "high" and not shared:
        try:
            out = model_plan(url, changed, change, tier, tests, set(safety), history, graph)
            out.pop("ordered", None)
            return out | {"tests_total": len(tests), "source": "ml-service"}
        except Exception as exc:  # service down/broken → heuristic
            err = f"{type(exc).__name__}: {exc}"[:200]
            return plan(changed, tier, tests, safety, graph, history) | {
                "tests_total": len(tests), "source": "heuristic", "service_error": err}
    return plan(changed, tier, tests, safety, graph, history) | {"tests_total": len(tests), "source": "heuristic"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--changed", required=True)
    ap.add_argument("--change", required=True)
    ap.add_argument("--tier", default="high")
    ap.add_argument("--history")
    ap.add_argument("--out", default="tests.txt")
    ap.add_argument("--json")
    ap.add_argument("--url", default=os.environ.get("ML_URL"))
    args = ap.parse_args(argv)
    try:
        changed = [ln.strip() for ln in Path(args.changed).read_text().splitlines() if ln.strip()]
        change = json.loads(Path(args.change).read_text())
        history = {r["test_id"]: r for r in parse_junit(args.history)} if args.history and Path(
            args.history).exists() else {}
        result = choose(changed, change, args.tier, args.url, history)
    except Exception as exc:  # never block delivery: full suite
        result = {"mode": "full", "selected": [], "reason": f"selector error ({type(exc).__name__}: {exc})"}
    Path(args.out).write_text("\n".join(result["selected"]) + ("\n" if result["selected"] else ""))
    summary = {k: v for k, v in result.items() if k != "selected"} | {"tests_selected": len(result["selected"])}
    if args.json:
        Path(args.json).write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
