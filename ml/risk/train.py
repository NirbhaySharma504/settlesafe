"""Train the commit-risk model on ApacheJIT (PLAN §4.8, CORE base).

    python -m ml.risk.train --data ml/data/apachejit/apachejit_total.csv

Calibrated logistic regression (log1p → standardise → LR, isotonic calibration) on the ten Kamei change
metrics, time-ordered 80/20 split. A HistGradientBoosting model is trained for comparison only.
Writes ml/models/risk_lr_v1.joblib, ml/models/risk_lr_v1.metrics.json and docs/figures/risk_effort_curve.png.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import FunctionTransformer, StandardScaler

from ml.features.change import JIT_FEATURES

ROOT = Path(__file__).resolve().parents[2]
LOW, HIGH = 0.30, 0.70  # PLAN §3.5 tier thresholds


def explainer() -> object:
    return make_pipeline(FunctionTransformer(np.log1p), StandardScaler(),
                         LogisticRegression(class_weight="balanced", max_iter=2000))


def time_split(df: pd.DataFrame, frac: float = 0.8) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = df.sort_values("author_date")
    cut = int(len(df) * frac)
    return df.iloc[:cut], df.iloc[cut:]


def effort_curve(y: np.ndarray, scores: np.ndarray, points: int = 101) -> tuple[np.ndarray, np.ndarray]:
    """Share of buggy commits caught when flagging the top-x share of commits by score."""
    order = np.argsort(-scores, kind="stable")
    caught = np.cumsum(y[order]) / max(1, y.sum())
    xs = np.linspace(0, 1, points)
    idx = np.clip((xs * len(y)).astype(int) - 1, -1, len(y) - 1)
    return xs, np.where(idx < 0, 0.0, caught[idx])


def tier_shares(scores: np.ndarray) -> dict[str, float]:
    return {"low": round(float((scores < LOW).mean()), 4),
            "medium": round(float(((scores >= LOW) & (scores <= HIGH)).mean()), 4),
            "high": round(float((scores > HIGH).mean()), 4)}


def train(data: Path, out_dir: Path, figure: Path, version: str = "risk_lr_v1") -> dict:
    df = pd.read_csv(data)
    df = df.dropna(subset=list(JIT_FEATURES))
    for col in JIT_FEATURES:
        df[col] = df[col].clip(lower=0)
    train_df, test_df = time_split(df)
    X_tr, y_tr = train_df[list(JIT_FEATURES)].to_numpy(float), train_df["buggy"].astype(int).to_numpy()
    X_te, y_te = test_df[list(JIT_FEATURES)].to_numpy(float), test_df["buggy"].astype(int).to_numpy()

    lr = CalibratedClassifierCV(explainer(), method="isotonic", cv=3).fit(X_tr, y_tr)
    expl = explainer().fit(X_tr, y_tr)
    hgb = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.08, random_state=0).fit(
        np.log1p(X_tr), y_tr)

    p_lr = lr.predict_proba(X_te)[:, 1]
    p_hgb = hgb.predict_proba(np.log1p(X_te))[:, 1]
    xs, ys_lr = effort_curve(y_te, p_lr)
    _, ys_hgb = effort_curve(y_te, p_hgb)
    at20 = float(ys_lr[20])  # buggy commits caught when 20% of commits are flagged

    scaler, model = expl.named_steps["standardscaler"], expl.named_steps["logisticregression"]
    metrics = {
        "version": version,
        "trained_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": {"rows": int(len(df)), "train": int(len(train_df)), "test": int(len(test_df)),
                 "buggy_rate_train": round(float(y_tr.mean()), 4), "buggy_rate_test": round(float(y_te.mean()), 4),
                 "split": "time-ordered 80/20 by author_date",
                 "test_from": datetime.fromtimestamp(int(test_df["author_date"].min()), UTC).strftime("%Y-%m-%d")},
        "lr": {"auc": round(float(roc_auc_score(y_te, p_lr)), 4), "brier": round(float(brier_score_loss(y_te, p_lr)), 4),
               "recall_at_20pct_effort": round(at20, 4), "tier_shares": tier_shares(p_lr)},
        "hgb": {"auc": round(float(roc_auc_score(y_te, p_hgb)), 4),
                "brier": round(float(brier_score_loss(y_te, p_hgb)), 4),
                "recall_at_20pct_effort": round(float(ys_hgb[20]), 4)},
        "random_baseline": {"auc": 0.5, "recall_at_20pct_effort": 0.2},
        "coefficients": dict(zip(JIT_FEATURES, (round(float(c), 4) for c in model.coef_[0]), strict=True)),
        "thresholds": {"low": LOW, "high": HIGH},
    }
    metrics["deployed"] = "lr"
    metrics["deploy_reason"] = ("LR deployed (explainable); HGB is within 0.03 AUC" if
                                metrics["hgb"]["auc"] - metrics["lr"]["auc"] <= 0.03 else
                                "HGB > 0.03 AUC better; LR still deployed in CORE for explanations (D3 revisits)")

    out_dir.mkdir(parents=True, exist_ok=True)
    bundle = {"version": version, "features": list(JIT_FEATURES), "calibrated": lr, "explainer": expl,
              "feature_means": dict(zip(JIT_FEATURES, scaler.mean_.tolist(), strict=True)),
              "thresholds": {"low": LOW, "high": HIGH}, "metrics": metrics}
    joblib.dump(bundle, out_dir / f"{version}.joblib", compress=3)
    (out_dir / f"{version}.metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    _plot(xs, ys_lr, ys_hgb, metrics, figure)
    return metrics


def _plot(xs, ys_lr, ys_hgb, metrics: dict, figure: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6.4, 4.6), dpi=150)
    ax.plot(xs, ys_lr, label=f"Calibrated LR (AUC {metrics['lr']['auc']:.3f}), deployed", color="#1f6feb", lw=2)
    ax.plot(xs, ys_hgb, label=f"HistGradientBoosting (AUC {metrics['hgb']['auc']:.3f})", color="#d4a72c", lw=1.6)
    ax.plot([0, 1], [0, 1], ls="--", color="#8b949e", label="Random gating")
    ax.set_xlabel("Share of commits flagged as risky")
    ax.set_ylabel("Share of bug-inducing commits caught")
    ax.set_title(f"Commit-risk model, ApacheJIT held-out (n = {metrics['data']['test']:,})")
    ax.grid(alpha=0.25)
    ax.legend(loc="lower right", frameon=False)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    figure.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(figure)
    plt.close(fig)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "ml/data/apachejit/apachejit_total.csv"))
    ap.add_argument("--out-dir", default=str(ROOT / "ml/models"))
    ap.add_argument("--figure", default=str(ROOT / "docs/figures/risk_effort_curve.png"))
    ap.add_argument("--version", default="risk_lr_v1")
    args = ap.parse_args(argv)
    metrics = train(Path(args.data), Path(args.out_dir), Path(args.figure), args.version)
    print(json.dumps({k: metrics[k] for k in ("lr", "hgb", "deploy_reason")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
