"""Score a change: calibrated risk + explanation + guardrails → rollout tier (PLAN §4.8, §3.5).

    python -m ml.risk.score --change change.json --out risk.json [--model ml/models/risk_lr_v1.joblib]

Never fails the build: any error (missing/corrupt model, bad features) → tier "high" with fallback=true,
so a broken model makes delivery slower and safer, never less safe.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from ml.features.change import JIT_FEATURES
from ml.risk.guardrails import guardrail_tier, max_tier, tier_for

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = ROOT / "ml/models/risk_lr_v1.joblib"
LABELS = {
    "la": "lines added", "ld": "lines deleted", "nf": "files changed", "nd": "directories touched",
    "ns": "subsystems touched", "ent": "change spread across files", "ndev": "developers who touched these files",
    "age": "days since the files last changed", "nuc": "earlier changes to these files", "aexp": "author experience",
}


def load_model(path: Path) -> dict:
    import joblib

    bundle = joblib.load(path)
    if not isinstance(bundle, dict) or "calibrated" not in bundle or "explainer" not in bundle:
        raise ValueError(f"{path} is not a SettleSafe risk model bundle")
    return bundle


def explain(bundle: dict, x: list[float], top: int = 3) -> list[str]:
    """Top contributions coef × standardised value of the log1p features, as readable reasons."""
    expl = bundle["explainer"]
    scaler, lr = expl.named_steps["standardscaler"], expl.named_steps["logisticregression"]
    z = [(math.log1p(v) - m) / s for v, m, s in zip(x, scaler.mean_, scaler.scale_, strict=True)]
    contrib = sorted(((c * zi, f, v) for c, zi, f, v in zip(lr.coef_[0], z, bundle["features"], x, strict=True)),
                     key=lambda t: -abs(t[0]))
    out = []
    for c, f, v in contrib[:top]:
        direction = "raises" if c > 0 else "lowers"
        shown = f"{v:.0f}" if float(v).is_integer() or v >= 10 else f"{v:.2f}"
        out.append(f"{LABELS.get(f, f)} = {shown} {direction} risk ({c:+.2f})")
    return out


def score_change(change: dict, model_path: Path = DEFAULT_MODEL, project_path: Path | None = None) -> dict:
    """JIT risk (+ the two-stage project model when `project_path` exists: risk = max of the two)."""
    g_tier, g_reasons = guardrail_tier(change)
    try:
        bundle = load_model(model_path)
        x = [max(0.0, float(change[f])) for f in JIT_FEATURES]
        p = float(bundle["calibrated"].predict_proba([x])[0, 1])
        th = bundle.get("thresholds", {"low": 0.30, "high": 0.70})
        reasons = explain(bundle, x)
        version, fallback = bundle.get("version", "unknown"), False
        if project_path is not None and Path(project_path).exists():
            import joblib

            from ml.risk.two_stage import project_score
            project = joblib.load(project_path)
            prior, p2 = project_score(project, bundle, change)
            version = f"{version}+{project.get('version')}"
            if p2 > p:
                reasons = [f"project model (mutation corpus) {p2:.2f} > JIT prior {prior:.2f}", *reasons]
            p = max(p, p2)
        m_tier = tier_for(p, th["low"], th["high"])
    except Exception as exc:  # fail safe, never fail the build
        p, m_tier, version, fallback = None, "high", None, True
        reasons = [f"risk model unavailable ({type(exc).__name__}: {exc}); defaulting to the safest tier"]
    final = max_tier(m_tier, g_tier)
    return {"score": None if p is None else round(p, 4), "model_tier": m_tier, "guardrail_tier": g_tier,
            "final_tier": final, "reasons": reasons + g_reasons, "model_version": version, "fallback": fallback}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--change", required=True)
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        change = json.loads(Path(args.change).read_text())
    except Exception as exc:
        change = {}
        print(f"score: cannot read {args.change}: {exc}", file=sys.stderr)
    result = score_change(change, Path(args.model))
    text = json.dumps(result, indent=2)
    if args.out:
        Path(args.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
