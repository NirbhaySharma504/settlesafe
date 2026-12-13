"""Probe the API continuously during a rollout; report errors and the versions seen.

    python -m ci.scripts.zero_downtime_check --url http://127.0.0.1:30080 --until-version <sha> --timeout 240
Exit 0 if the target version was reached with zero failed probes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request


def probe(url: str, timeout: float = 2.0) -> tuple[bool, str | None]:
    try:
        with urllib.request.urlopen(url + "/version", timeout=timeout) as resp:
            if resp.status != 200:
                return False, None
            return True, json.loads(resp.read()).get("git_sha")
    except Exception:
        return False, None


def run(url: str, target: str | None, timeout_s: float, interval: float = 0.1, settle_s: float = 5.0,
        stop_file: str | None = None) -> dict:
    """Probe /version until the target is served for settle_s, or (with stop_file) until that file exists."""
    start = time.monotonic()
    total = errors = 0
    seen: dict[str, int] = {}
    reached_at = None
    while time.monotonic() - start < timeout_s:
        ok, sha = probe(url)
        total += 1
        if ok and sha:
            seen[sha] = seen.get(sha, 0) + 1
        else:
            errors += 1
        if target and sha == target and reached_at is None:
            reached_at = time.monotonic()
        if stop_file:
            if os.path.exists(stop_file):
                break
        elif reached_at and time.monotonic() - reached_at >= settle_s:
            break
        elif not target and time.monotonic() - start >= settle_s:
            break
        time.sleep(interval)
    return {"probes": total, "errors": errors, "versions_seen": seen, "target": target,
            "reached": target is None or reached_at is not None,
            "duration_s": round(time.monotonic() - start, 1)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:30080")
    ap.add_argument("--until-version")
    ap.add_argument("--stop-file", help="probe until this file exists (covers a whole canary + rollout)")
    ap.add_argument("--timeout", type=float, default=240)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    result = run(args.url, args.until_version, args.timeout, stop_file=args.stop_file)
    print(json.dumps(result))
    if args.out:
        with open(args.out, "w") as fh:
            json.dump(result, fh)
    return 0 if result["reached"] and result["errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
