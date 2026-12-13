"""Promote-if-better model registry (PLAN §4.12, D4).

    python -m ml.registry --kind testsel --candidate ml/models/testsel_v2.metrics.json \
        --current-url http://127.0.0.1:30090 --out reports/ml_decision.json

A candidate replaces the serving model only if its held-out metric beats it by MARGIN (APFD for test selection,
AUC for risk), or ties within MARGIN with a better Brier score (risk). No serving model → promote.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

MARGIN = 0.01


def headline(kind: str, metrics: dict | None) -> dict | None:
    """{'metric': value, 'brier': value|None} from a metrics document, or None when unknown."""
    if not metrics:
        return None
    if kind == "testsel":
        res = metrics.get("results") or {}
        best = metrics.get("deployed") or max(("hgb", "lr"), key=lambda k: (res.get(k) or {}).get("apfd", 0))
        v = (res.get(best) or {}).get("apfd")
        return None if v is None else {"metric": float(v), "brier": None}
    m = metrics.get("lr") or metrics.get("metrics", {}).get("lr") or metrics
    v = m.get("auc")
    return None if v is None else {"metric": float(v), "brier": m.get("brier")}


def decide(kind: str, candidate: dict, current: dict | None) -> dict:
    name = "APFD" if kind == "testsel" else "AUC"
    cand, cur = headline(kind, candidate), headline(kind, current)
    if cand is None:
        return {"promoted": False, "reason": f"candidate has no {name}"}
    if cur is None:
        return {"promoted": True, "reason": f"no serving model; candidate {name} {cand['metric']:.4f}",
                "candidate": cand}
    out = {"candidate": cand, "current": cur}
    delta = cand["metric"] - cur["metric"]
    if delta >= MARGIN:
        return out | {"promoted": True, "reason": f"{name} {cand['metric']:.4f} vs {cur['metric']:.4f} (+{delta:.4f})"}
    if abs(delta) < MARGIN and cand.get("brier") is not None and cur.get("brier") is not None \
            and cand["brier"] < cur["brier"]:
        return out | {"promoted": True,
                      "reason": f"{name} tie ({delta:+.4f}) with better Brier {cand['brier']:.4f} < {cur['brier']:.4f}"}
    return out | {"promoted": False,
                  "reason": f"{name} {cand['metric']:.4f} vs {cur['metric']:.4f} ({delta:+.4f}) below the +{MARGIN} bar"}


def serving_metrics(url: str, kind: str, timeout: float = 10.0) -> dict | None:
    info = httpx.get(f"{url}/model-info", timeout=timeout).json()
    m = info.get(kind) or {}
    if "error" in m:
        return None
    if kind == "testsel":
        return {"results": m.get("metrics"), "deployed": m.get("deployed"), "version": m.get("version")}
    return m.get("metrics")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["testsel", "risk"], required=True)
    ap.add_argument("--candidate", required=True, help="candidate metrics.json")
    ap.add_argument("--current-url")
    ap.add_argument("--current", help="current metrics.json (instead of asking ml-service)")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    cand = json.loads(Path(args.candidate).read_text())
    try:
        cur = json.loads(Path(args.current).read_text()) if args.current else \
            serving_metrics(args.current_url, args.kind) if args.current_url else None
    except Exception as exc:  # can't see the serving model: refuse rather than promote blindly
        out = {"promoted": False, "reason": f"serving model unavailable ({type(exc).__name__}); not promoting"}
    else:
        out = decide(args.kind, cand, cur)
    out |= {"kind": args.kind, "version": cand.get("version")}
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=2))
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
