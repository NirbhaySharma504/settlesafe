"""Collect B7 evaluation data (PLAN §8) from Elasticsearch and the fault-experiment log into docs/results/*.json.

    python -m ci.scripts.collect_results --es http://127.0.0.1:9200 --faults reports/fault_experiment.jsonl \
        --out-dir docs/results
E1 faults/clean (per branch: runs, caught, layers, voided, duplicates, bucket-0 leftovers, seconds),
E3 adaptive testing (per build: tier, tests run/total, test seconds, selection mode/source),
E5 zero downtime (per deploy: probes, errors).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import httpx


def es_docs(es: str, index: str, query: str, size: int = 500) -> list[dict]:
    r = httpx.post(f"{es}/{index}/_search", json={"size": size, "sort": [{"@timestamp": "asc"}],
                                                   "query": {"query_string": {"query": query}}}, timeout=30)
    r.raise_for_status()
    return [h["_source"] for h in r.json()["hits"]["hits"]]


def since(rows: list[dict], start: str) -> list[dict]:
    """Rows of one experiment batch: scope_end (ISO, UTC 'Z') at or after start; all rows if start is empty."""
    return [r for r in rows if not start or (r.get("scope_end") or "") >= start]


def e1(rows: list[dict]) -> dict:
    by: dict[str, dict] = defaultdict(lambda: {"runs": 0, "caught": 0, "voided": 0, "released": 0, "layers": Counter(),
                                               "job_complete": 0, "dups": 0, "bucket0_left": 0, "seconds": []})
    for r in rows:
        b = by[r["branch"]]
        b["runs"] += 1
        b["caught"] += r["verdict"] != "pass"
        b["voided"] += r.get("batch_status") == "voided"
        b["released"] += r.get("batch_status") == "released"
        b["job_complete"] += "Complete" in (r.get("canary_job") or "")
        b["layers"].update(r.get("failed_checks") or [])
        b["dups"] += int(r.get("live_duplicate_keys") or 0)
        b["bucket0_left"] += int(r.get("bucket0_unsettled_before_scope_end") or 0)
        b["seconds"].append(r.get("seconds"))
    return {k: v | {"layers": dict(v["layers"])} for k, v in by.items()}


def e3(builds: list[dict]) -> list[dict]:
    keep = ("build_number", "git_sha", "tier", "selection_mode", "selection_source", "tests_selected", "tests_total",
            "test_duration_s", "budget_s", "full_suite_s", "result", "failure_class", "commit_to_live_s")
    out = []
    for b in builds:
        row = {k: b.get(k) for k in keep}
        risk = b.get("risk") or {}
        row |= {"risk_score": risk.get("score"), "risk_source": risk.get("source"), "fallback": risk.get("fallback")}
        out.append(row)
    return out


def e5(deploys: list[dict]) -> list[dict]:
    out = []
    for d in deploys:
        z = d.get("zero_downtime") or (d.get("api_canary") or {}).get("zero_downtime") or {}
        out.append({"build_number": d.get("build_number"), "tier": d.get("tier"), "verdict": d.get("verdict"),
                    "probes": z.get("probes"), "errors": z.get("errors"), "duration_s": z.get("duration_s")})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--es", default="http://127.0.0.1:9200")
    ap.add_argument("--faults", default="reports/fault_experiment.jsonl")
    ap.add_argument("--since", default="", help="only E1 rows with scope_end >= this ISO time (e.g. the main batch)")
    ap.add_argument("--out-dir", default="docs/results")
    args = ap.parse_args(argv)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = since([json.loads(ln) for ln in open(args.faults) if ln.strip()], args.since)
    (out / "e1_faults.json").write_text(json.dumps(e1(rows), indent=2))
    (out / "e3_builds.json").write_text(json.dumps(e3(es_docs(args.es, "ci-builds-*", "event.dataset:ci.build")),
                                                   indent=2))
    (out / "e5_deploys.json").write_text(json.dumps(e5(es_docs(args.es, "deployments-*", "event.dataset:ci.deploy")),
                                                    indent=2))
    print(json.dumps({"e1_branches": len(e1(rows)), "out": str(out)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
