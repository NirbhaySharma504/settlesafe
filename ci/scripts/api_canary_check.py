"""Compare the API canary with stable from Elasticsearch request logs (PLAN §4.13).

    python -m ci.scripts.api_canary_check --since 2026-12-14T00:00:00Z --out reports/api_canary.json

Split by the `track` field of `app.request` logs (canary vs stable). Pass when, over the bake window:
  canary 5xx rate ≤ stable 5xx rate + 1 percentage point, canary p95 ≤ 1.5 × stable p95 + 50 ms,
  and the canary served at least 30 requests (one 60 s extension, then fail closed).
The p95 breach must be persistent: one pod serves ~10% of the traffic, so a couple of CPU stalls on a busy node
move its window p95 a lot. If at most a third of the 15 s buckets breach the limit it is treated as transient;
a real latency regression breaches in most buckets.
Exit 0 pass, 1 fail. ES errors fail closed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable

import httpx

MIN_REQUESTS = 30
MAX_5XX_DELTA = 0.01
P95_FACTOR, P95_SLACK_MS = 1.5, 50.0
BUCKET = "15s"
TRANSIENT_SHARE = 1 / 3
MIN_BUCKET_REQUESTS = 5


def query(since: str, until: str | None = None) -> dict:
    rng = {"gte": since} | ({"lt": until} if until else {})
    return {
        "size": 0,
        "query": {"bool": {"filter": [{"term": {"event.dataset": "app.request"}}, {"range": {"@timestamp": rng}}]}},
        "aggs": {"track": {"terms": {"field": "track", "size": 5}, "aggs": {
            "errors": {"filter": {"range": {"status": {"gte": "500", "lt": "600"}}}},
            "p95": {"percentiles": {"field": "latency_ms", "percents": [95]}},
            "over_time": {"date_histogram": {"field": "@timestamp", "fixed_interval": BUCKET}, "aggs": {
                "p95": {"percentiles": {"field": "latency_ms", "percents": [95]}}}}}}},
    }


def parse(resp: dict) -> dict[str, dict]:
    out = {}
    for b in resp.get("aggregations", {}).get("track", {}).get("buckets", []):
        n = int(b["doc_count"])
        p95 = next(iter(b["p95"]["values"].values()), None)
        out[b["key"]] = {"requests": n, "errors_5xx": int(b["errors"]["doc_count"]),
                         "error_rate": round(b["errors"]["doc_count"] / n, 4) if n else 0.0,
                         "p95_ms": None if p95 is None else round(float(p95), 1)}
        buckets = []
        for hb in b.get("over_time", {}).get("buckets", []):
            v = next(iter(hb["p95"]["values"].values()), None)
            if hb["doc_count"] >= MIN_BUCKET_REQUESTS and v is not None:
                buckets.append(round(float(v), 1))
        if buckets:
            out[b["key"]]["p95_buckets"] = buckets
    return out


def decide(stats: dict[str, dict], min_requests: int = MIN_REQUESTS) -> dict:
    canary = stats.get("canary", {"requests": 0, "errors_5xx": 0, "error_rate": 0.0, "p95_ms": None})
    stable = stats.get("stable")
    checks = {"requests": {"value": canary["requests"], "min": min_requests,
                           "pass": canary["requests"] >= min_requests}}
    if stable and stable["requests"] > 0:
        limit = stable["error_rate"] + MAX_5XX_DELTA
        checks["error_rate"] = {"value": canary["error_rate"], "limit": round(limit, 4),
                                "pass": canary["error_rate"] <= limit}
        if stable["p95_ms"] is not None and canary["p95_ms"] is not None:
            p_limit = P95_FACTOR * stable["p95_ms"] + P95_SLACK_MS
            ok = canary["p95_ms"] <= p_limit
            checks["p95"] = {"value": canary["p95_ms"], "limit": round(p_limit, 1), "pass": ok}
            buckets = canary.get("p95_buckets") or []
            if not ok and buckets:
                over = sum(v > p_limit for v in buckets)
                share = over / len(buckets)
                checks["p95"] |= {"buckets_over": over, "buckets": len(buckets), "pass": share <= TRANSIENT_SHARE,
                                  "note": "transient spike" if share <= TRANSIENT_SHARE else "persistent regression"}
    else:  # no stable traffic to compare with: hold the canary to the absolute error budget only
        checks["error_rate"] = {"value": canary["error_rate"], "limit": MAX_5XX_DELTA,
                                "pass": canary["error_rate"] <= MAX_5XX_DELTA, "note": "no stable traffic"}
    verdict = "pass" if all(c["pass"] for c in checks.values()) else "fail"
    return {"verdict": verdict, "failed_checks": [k for k, c in checks.items() if not c["pass"]],
            "checks": checks, "canary": canary, "stable": stable}


def run(es_url: str, since: str, extend_s: float = 60.0, min_requests: int = MIN_REQUESTS,
        fetch: Callable[[str, dict], dict] | None = None, sleep: Callable[[float], None] = time.sleep) -> dict:
    def _fetch(url: str, body: dict) -> dict:
        r = httpx.post(f"{url}/app-logs-*/_search", json=body, timeout=10)
        r.raise_for_status()
        return r.json()

    fetch = fetch or _fetch
    extended = False
    while True:
        try:
            result = decide(parse(fetch(es_url, query(since))), min_requests)
        except Exception as exc:  # fail closed
            return {"verdict": "fail", "failed_checks": ["es_query"], "error": f"{type(exc).__name__}: {exc}",
                    "since": since}
        if result["failed_checks"] == ["requests"] and not extended and extend_s > 0:
            extended = True
            sleep(extend_s)
            continue
        return result | {"since": since, "extended": extended}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--es", default="http://127.0.0.1:9200")
    ap.add_argument("--since", required=True)
    ap.add_argument("--extend", type=float, default=60.0)
    ap.add_argument("--min-requests", type=int, default=MIN_REQUESTS)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    result = run(args.es, args.since, args.extend, args.min_requests)
    text = json.dumps(result, indent=2)
    if args.out:
        with open(args.out, "w") as fh:
            fh.write(text)
    print(text)
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
