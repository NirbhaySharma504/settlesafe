"""Nightly misses (PLAN §4.12): tests that fail on the full nightly run of main but were *not* selected by the
last main build's test plan — what adaptive selection would have let through.

    python -m ci.scripts.nightly_misses reports/junit.xml --plan-dir <main build archive>/reports --out misses.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ci.scripts.ship_junit import parse_junit


def misses(results: list[dict], selected: list[str], mode: str) -> dict:
    failing = sorted(r["test_id"] for r in results if r["outcome"] in ("failed", "error"))
    if mode == "full":  # nothing was skipped, so nothing can be missed
        missed = []
    else:
        chosen = set(selected)
        missed = [t for t in failing if t not in chosen]
    return {"tests_run": len(results), "failing": failing, "missed": missed, "misses": len(missed),
            "selection_mode": mode, "tests_selected": len(selected)}  # not "selected": that is a per-test bool in ci-tests


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("junit")
    ap.add_argument("--plan-dir", required=True, help="reports/ of the last main build (tests.txt, test_plan.json)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    d = Path(args.plan_dir)
    try:
        mode = json.loads((d / "test_plan.json").read_text()).get("mode", "full")
        selected = [ln.strip() for ln in (d / "tests.txt").read_text().splitlines() if ln.strip()]
    except OSError:
        mode, selected = "unknown", []
    out = misses(parse_junit(args.junit), selected, mode if mode != "unknown" else "full")
    out["plan_source"] = str(d)
    Path(args.out).write_text(json.dumps(out, indent=2))
    print(json.dumps({k: v for k, v in out.items() if k != "failing"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
