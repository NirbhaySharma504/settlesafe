"""Turn a JUnit XML report into ``ci.test`` events (one per test case) and post them."""

from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET

from ci.scripts.post_event import build_event, post


def parse_junit(path: str) -> list[dict]:
    root = ET.parse(path).getroot()
    rows = []
    for case in root.iter("testcase"):
        cls, name = case.get("classname", ""), case.get("name", "")
        outcome = "passed"
        for child in case:
            if child.tag in ("failure", "error"):
                outcome = "failed"
            elif child.tag == "skipped":
                outcome = "skipped"
        module = cls.replace(".", "/") + ".py" if cls else ""
        rows.append({"test_id": f"{module}::{name}" if module else name,
                     "outcome": outcome, "duration_s": round(float(case.get("time") or 0), 4)})
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("junit")
    ap.add_argument("--build-number", default="0")
    ap.add_argument("--job", default="settlesafe-main")
    ap.add_argument("--selected", default="", help="file with the selected test ids (one per line)")
    ap.add_argument("--flaky-log", default="", help="file with ids of tests rerun after a failure (conftest)")
    ap.add_argument("--quarantined", action="store_true", help="results of the non-blocking quarantine stage")
    args = ap.parse_args(argv)
    try:
        rows = parse_junit(args.junit)
    except (OSError, ET.ParseError) as exc:
        print(f"ship_junit: cannot read {args.junit}: {exc}", file=sys.stderr)
        return 0
    rerun = set(open(args.flaky_log).read().split()) if args.flaky_log and os.path.exists(args.flaky_log) else set()
    for r in rows:  # failed, then passed on the rerun → flaky in this run
        r.update(flaky=r["test_id"] in rerun and r["outcome"] == "passed", quarantined=args.quarantined)
    events = [build_event("ci.test", {"build_number": args.build_number, "job": args.job, "selected": True, **r},
                          message=f"{r['test_id']} {r['outcome']}") for r in rows]
    sent = post(events)
    failed = sum(r["outcome"] == "failed" for r in rows)
    print(f"ship_junit: {len(rows)} tests ({failed} failed), {sent} events sent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
