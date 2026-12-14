"""Flaky-test quarantine: which tests run in the non-blocking stage instead of the blocking one.

    python -m ci.scripts.flaky --es http://127.0.0.1:9200 --out reports/quarantine.txt --json reports/flaky.json

A test is *flaky in a run* when it failed and then passed on the automatic rerun (same commit; recorded by
tests/conftest.py and shipped as ``ci.test`` with ``flaky: true``). Quarantine = the manual list in
``ci/quarantine.yml`` + every test flaky in more than 5% of its last 30 runs (and at least twice).
Safety tests are never quarantined. ES unreachable → manual list only (the build is never blocked by this).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WINDOW, THRESHOLD, MIN_FLAKES = 30, 0.05, 2


def load_manual(path: Path) -> dict[str, str]:
    """``ci/quarantine.yml``: one ``- <test id>  # reason`` per line (a plain YAML list)."""
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line.startswith("- "):
                test, _, reason = line[2:].partition("#")
                out[test.strip()] = reason.strip() or "manual"
    return out


def detect(runs: list[dict], window: int = WINDOW, threshold: float = THRESHOLD,
           min_flakes: int = MIN_FLAKES) -> dict[str, dict]:
    """runs: newest first, ``{test_id, flaky}`` per test execution → {test_id: stats} for flaky tests."""
    per_test: dict[str, list[bool]] = defaultdict(list)
    for r in runs:
        hist = per_test[r["test_id"]]
        if len(hist) < window:
            hist.append(bool(r.get("flaky")))
    found = {}
    for test, hist in per_test.items():
        flakes = sum(hist)
        if flakes >= min_flakes and flakes / len(hist) > threshold:
            found[test] = {"flakes": flakes, "runs": len(hist), "flip_rate": round(flakes / len(hist), 3)}
    return found


def fetch_runs(es: str, timeout: float = 5.0) -> list[dict]:
    query = {"size": 10000, "_source": ["test_id", "flaky"], "sort": [{"@timestamp": "desc"}],
             "query": {"bool": {"filter": [{"term": {"event.dataset": "ci.test"}},
                                           {"term": {"job": "settlesafe-main"}}]}}}
    req = urllib.request.Request(f"{es}/ci-tests-*/_search", data=json.dumps(query).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return [h["_source"] for h in json.load(resp)["hits"]["hits"] if "test_id" in h["_source"]]


def quarantine(manual: dict[str, str], detected: dict[str, dict], safety: set[str]) -> dict:
    wanted = {**{t: f"auto: flaky in {s['flakes']}/{s['runs']} runs" for t, s in detected.items()}, **manual}
    return {"quarantined": {t: r for t, r in sorted(wanted.items()) if t not in safety},
            "kept_blocking_safety": sorted(t for t in wanted if t in safety), "detected": detected}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--es", default=os.environ.get("ES_URL"))
    ap.add_argument("--manual", default=str(ROOT / "ci/quarantine.yml"))
    ap.add_argument("--out", default="quarantine.txt")
    ap.add_argument("--json")
    args = ap.parse_args(argv)
    from ci.select_tests import collect  # pytest collection; imported late so the module stays cheap to test

    error = None
    try:
        detected = detect(fetch_runs(args.es)) if args.es else {}
    except Exception as exc:  # history unavailable: quarantine only what humans listed
        detected, error = {}, f"{type(exc).__name__}: {exc}"[:200]
    result = quarantine(load_manual(Path(args.manual)), detected, set(collect("safety")))
    result["es_error"] = error
    Path(args.out).write_text("".join(f"{t}\n" for t in result["quarantined"]))
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2))
    print(json.dumps({"quarantined": len(result["quarantined"]), "es_error": error}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
