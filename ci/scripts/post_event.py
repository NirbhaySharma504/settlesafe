"""Post one JSON event to Logstash's HTTP input (PLAN §3.3). Never fails the build.

    python -m ci.scripts.post_event ci.build result=SUCCESS build_number=17 --json extra.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import UTC, datetime


def _coerce(value: str):
    try:
        return json.loads(value)
    except (json.JSONDecodeError, ValueError):
        return value


def build_event(dataset: str, fields: dict, message: str | None = None) -> dict:
    now = datetime.now(UTC)
    event = {
        "@timestamp": now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z",
        "service": "jenkins",
        "level": "info",
        "message": message or dataset,
        "event": {"dataset": dataset},
    }
    event.update({k: v for k, v in fields.items() if k not in ("event", "@timestamp")})
    return event


def post(events: list[dict], url: str | None = None, timeout: float = 3.0) -> int:
    """Send events one by one; returns how many were accepted. Errors are reported, not raised."""
    url = url or os.environ.get("LOGSTASH_HTTP", "http://127.0.0.1:8081")
    ok = 0
    for ev in events:
        req = urllib.request.Request(url, data=json.dumps(ev, default=str).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ok += 200 <= resp.status < 300
        except Exception as exc:  # observability must never break delivery
            print(f"post_event: {type(exc).__name__}: {exc}", file=sys.stderr)
            break
    return ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("fields", nargs="*", help="key=value (value parsed as JSON when possible)")
    ap.add_argument("--json", help="file with a JSON object merged into the event")
    ap.add_argument("--message")
    args = ap.parse_args(argv)
    fields: dict = {}
    if args.json and os.path.exists(args.json):
        with open(args.json) as fh:
            fields.update(json.load(fh))
    for kv in args.fields:
        key, _, value = kv.partition("=")
        fields[key] = _coerce(value)
    event = build_event(args.dataset, fields, args.message)
    print(json.dumps(event, default=str))
    post([event])
    return 0


if __name__ == "__main__":
    sys.exit(main())
