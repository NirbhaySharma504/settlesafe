"""Base test selection (PLAN §4.9): change impact via the import graph + safety set + tier budget.

    python -m ci.select_tests --changed changed.txt --tier low --history last-junit.xml --out tests.txt --json plan.json

tests.txt holds pytest node ids (run with `pytest @tests.txt`); an empty selection means "full suite".
Rules: tier high, or a change to shared code (app/common, ci/, tests/conftest.py, dependencies) → full suite.
Otherwise: every safety test + every test whose transitive imports include a changed module, then other tests
(recent failures first, then shortest) until the tier budget (low 30 %, medium 60 % of full-suite time).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from ci.scripts.ship_junit import parse_junit
from ml.features.importgraph import ImportGraph

ROOT = Path(__file__).resolve().parents[1]
BUDGET = {"low": 0.30, "medium": 0.60, "high": 1.0}
FULL_SUITE_PREFIXES = ("app/common/", "ci/", "tests/conftest.py", "pyproject.toml", "requirements",
                       "Dockerfile", "deploy/docker-compose.ci.yml")
DEFAULT_DURATION = 1.0


def collect(marker: str | None = None, root: Path = ROOT) -> list[str]:
    cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "tests"]
    if marker:
        cmd += ["-m", marker]
    out = subprocess.run(cmd, cwd=root, capture_output=True, text=True).stdout
    return [line.strip() for line in out.splitlines() if "::" in line and not line.startswith(" ")]


def test_module(node_id: str) -> str:
    return node_id.split("::", 1)[0].removesuffix(".py").replace("/", ".")


def plan(changed: list[str], tier: str, all_tests: list[str], safety: list[str], graph: ImportGraph,
         history: dict[str, dict] | None = None) -> dict:
    history = history or {}
    full = {"mode": "full", "selected": [], "reason": ""}
    if tier == "high":
        return full | {"reason": "tier high runs the full suite"}
    shared = [f for f in changed if f.startswith(FULL_SUITE_PREFIXES)]
    if shared:
        return full | {"reason": f"shared code changed: {', '.join(sorted(shared)[:3])}"}

    changed_modules = {m for m in (graph.module_for_file(f) for f in changed) if m}
    changed_tests = {f for f in changed if f.startswith("tests/")}
    impacted = [t for t in all_tests
                if t.split("::", 1)[0] in changed_tests or graph.closure(test_module(t)) & changed_modules]

    def dur(t: str) -> float:
        return history.get(t, {}).get("duration_s", DEFAULT_DURATION)

    total = sum(dur(t) for t in all_tests) or 1.0
    budget = BUDGET[tier] * total
    chosen: list[str] = []
    for t in [*safety, *sorted(impacted, key=lambda t: (history.get(t, {}).get("outcome") != "failed", dur(t)))]:
        if t not in chosen:
            chosen.append(t)
    spent = sum(dur(t) for t in chosen)
    rest = sorted((t for t in all_tests if t not in chosen),
                  key=lambda t: (history.get(t, {}).get("outcome") != "failed", dur(t)))
    for t in rest:
        if spent + dur(t) > budget:
            continue
        chosen.append(t)
        spent += dur(t)
    if len(chosen) >= len(all_tests):
        return full | {"reason": "selection covers every test"}
    return {"mode": "heuristic", "selected": chosen, "impacted": len(impacted), "safety": len(safety),
            "budget_s": round(budget, 2), "selected_s": round(spent, 2), "full_suite_s": round(total, 2),
            "reason": f"{len(impacted)} impacted + {len(safety)} safety, filled to {int(BUDGET[tier] * 100)}% budget"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--changed", required=True, help="file with changed paths, one per line")
    ap.add_argument("--tier", choices=list(BUDGET), default="high")
    ap.add_argument("--history", help="JUnit XML of the previous run (durations, failures)")
    ap.add_argument("--out", default="tests.txt")
    ap.add_argument("--json")
    args = ap.parse_args(argv)
    try:
        changed = [ln.strip() for ln in Path(args.changed).read_text().splitlines() if ln.strip()]
        history = {}
        if args.history and Path(args.history).exists():
            history = {r["test_id"]: r for r in parse_junit(args.history)}
        result = plan(changed, args.tier, collect(), collect("safety"), ImportGraph(ROOT), history)
        result["tests_total"] = len(collect())
    except Exception as exc:  # selection must never block delivery: fall back to the full suite
        result = {"mode": "full", "selected": [], "reason": f"selector error ({type(exc).__name__}: {exc})"}
    Path(args.out).write_text("\n".join(result["selected"]) + ("\n" if result["selected"] else ""))
    summary = {k: v for k, v in result.items() if k != "selected"} | {"tests_selected": len(result["selected"])}
    if args.json:
        Path(args.json).write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
