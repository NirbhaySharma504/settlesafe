"""Two-stage commit risk (PLAN §4.8, D3).

Stage 1 (`jit_prior`): the ApacheJIT model's calibrated score — general "is this commit shaped like a buggy one".
Stage 2: a calibrated LR trained on SettleSafe's own mutation corpus with the change features and `jit_prior`.
(`max_p_fail` from the plan is left out: ml-service has no test tree to compute it the same way at serve time.)

Serving rule: risk = max(jit_prior, project score). Corpus mutants are one-line edits and refactors are larger, so
the project model partly learns diff *shape*; alone it would under-score big real commits. As a max it can only add
caution, never remove it (PLAN §1: slower, never less safe).
Labels: bad = a mutant that tests or the payout oracle catch; good = an oracle-clean refactor. Clean mutants are
left out (equivalent mutants: no observable change, so no honest label). Validation is grouped by file.

    python -m ml.risk.two_stage --corpus ml/data/mutation/corpus.jsonl            # train risk_project_v1
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import FunctionTransformer, StandardScaler

from ml.features.change import JIT_FEATURES

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("money_path", "schema_change", "deps_change", "infra_change", "batch_code", "test_ratio", "n_funcs_changed")
PROJECT_FEATURES = (*JIT_FEATURES, *FLAGS, "jit_prior")
DEFAULT_PROJECT_MODEL = ROOT / "ml/models/risk_project_v1.joblib"


def jit_prior(jit_bundle: dict, change: dict) -> float:
    x = [max(0.0, float(change.get(f, 0))) for f in JIT_FEATURES]
    return float(jit_bundle["calibrated"].predict_proba([x])[0, 1])


def vector(change: dict, prior: float) -> list[float]:
    return [max(0.0, float(change.get(f, 0))) for f in (*JIT_FEATURES, *FLAGS)] + [prior]


def project_score(project: dict, jit: dict, change: dict) -> tuple[float, float]:
    """(jit_prior, project probability) for a change."""
    prior = jit_prior(jit, change)
    return prior, float(project["calibrated"].predict_proba([vector(change, prior)])[0, 1])


def label(row: dict) -> int | None:
    if "error" in row or "change_features" not in row:
        return None
    caught = (not row["tests_all_pass"]) or bool(row["oracle_bad"])
    if row["kind"] == "mutant":
        return 1 if caught else None
    return 0 if not caught else None


def _model():
    base = make_pipeline(FunctionTransformer(np.log1p), StandardScaler(),
                         LogisticRegression(class_weight="balanced", max_iter=2000))
    return CalibratedClassifierCV(base, method="sigmoid", cv=3)


def train(corpus: Path, jit_path: Path, out_dir: Path, version: str = "risk_project_v1") -> dict:
    jit = joblib.load(jit_path)
    rows = [json.loads(ln) for ln in open(corpus) if ln.strip()]
    data = [(r, y) for r in rows if (y := label(r)) is not None]
    X = np.array([vector(r["change_features"], jit_prior(jit, r["change_features"])) for r, _ in data])
    y = np.array([lab for _, lab in data])
    groups = np.array([r["file"] for r, _ in data])
    prior_col = X[:, len(JIT_FEATURES) + len(FLAGS)]
    oof = np.zeros(len(y))
    for tr, te in GroupKFold(n_splits=min(5, len(set(groups)))).split(X, y, groups):
        if len(set(y[tr])) < 2:
            oof[te] = y[tr].mean()
            continue
        oof[te] = _model().fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
    metrics = {"version": version, "trained_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "rows": int(len(y)), "bad": int(y.sum()), "good": int(len(y) - y.sum()),
               "cv": "GroupKFold by mutated file",
               "lr": {"auc": round(float(roc_auc_score(y, oof)), 4), "brier": round(float(brier_score_loss(y, oof)), 4)},
               "jit_only": {"auc": round(float(roc_auc_score(y, prior_col)), 4)}}
    final = _model().fit(X, y)
    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"version": version, "features": list(PROJECT_FEATURES), "calibrated": final,
                 "jit_version": jit.get("version"), "metrics": metrics},
                out_dir / f"{version}.joblib", compress=3)
    (out_dir / f"{version}.metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    return metrics


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=str(ROOT / "ml/data/mutation/corpus.jsonl"))
    ap.add_argument("--jit", default=str(ROOT / "ml/models/risk_lr_v1.joblib"))
    ap.add_argument("--out-dir", default=str(ROOT / "ml/models"))
    ap.add_argument("--version", default="risk_project_v1")
    args = ap.parse_args(argv)
    print(json.dumps(train(Path(args.corpus), Path(args.jit), Path(args.out_dir), args.version),
                     indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
