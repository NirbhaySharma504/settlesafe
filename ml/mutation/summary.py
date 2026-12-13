"""Summarise a mutation corpus: per operator, how many were caught by tests, judged bad by the oracle, or silent.

    python -m ml.mutation.summary ml/data/mutation/corpus.jsonl [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict


def summarise(rows: list[dict]) -> dict:
    by: dict[str, dict] = defaultdict(lambda: {"n": 0, "tests_fail": 0, "oracle_bad": 0, "silent": 0,
                                               "clean": 0, "errors": 0})
    for r in rows:
        k = f"{r['kind']}:{r['operator']}"
        s = by[k]
        s["n"] += 1
        if "error" in r:
            s["errors"] += 1
            continue
        tf, ob = not r["tests_all_pass"], bool(r["oracle_bad"])
        s["tests_fail"] += tf
        s["oracle_bad"] += ob
        s["silent"] += (not tf) and ob
        s["clean"] += (not tf) and not ob
    total = {key: sum(v[key] for v in by.values()) for key in ("n", "tests_fail", "oracle_bad", "silent", "clean",
                                                               "errors")}
    return {"total": total, "by_operator": dict(sorted(by.items()))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    rows = [json.loads(ln) for ln in open(args.corpus) if ln.strip()]
    s = summarise(rows)
    if args.json:
        print(json.dumps(s, indent=2))
        return 0
    print(f"{'kind:operator':32} {'n':>4} {'tests✗':>7} {'oracle✗':>8} {'silent':>7} {'clean':>6} {'err':>4}")
    for k, v in [*s["by_operator"].items(), ("TOTAL", s["total"])]:
        print(f"{k:32} {v['n']:>4} {v['tests_fail']:>7} {v['oracle_bad']:>8} {v['silent']:>7} {v['clean']:>6} "
              f"{v['errors']:>4}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
