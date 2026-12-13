"""Train the test-failure model on the mutation corpus (PLAN §4.9, D3).

    python -m ml.testsel.train --corpus ml/data/mutation/corpus.jsonl

Rows = (candidate change, test); label = the test failed on that change. Grouped 5-fold CV by mutated file
(held-out modules). HGB vs LR, chosen by mean APFD; baselines: random order and the import-graph heuristic.
Writes ml/models/testsel_v1.joblib + .metrics.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import FunctionTransformer, StandardScaler

from ci.select_tests import collect
from ml.features.importgraph import ImportGraph
from ml.features.tests import FEATURES, rows_for_change

ROOT = Path(__file__).resolve().parents[2]
BUDGETS = (0.10, 0.30, 0.60)


def models() -> dict:
    return {"hgb": lambda: HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, random_state=0),
            "lr": lambda: make_pipeline(FunctionTransformer(np.log1p), StandardScaler(),
                                        LogisticRegression(class_weight="balanced", max_iter=2000))}


def cofail_table(cands: list[dict], graph: ImportGraph) -> dict[tuple[str, str], float]:
    per_mod: dict[str, int] = defaultdict(int)
    hits: dict[tuple[str, str], int] = defaultdict(int)
    for c in cands:
        m = graph.module_for_file(c["file"])
        per_mod[m] += 1
        for t in c["failing_tests"]:
            hits[(m, t)] += 1
    return {k: v / per_mod[k[0]] for k, v in hits.items()}


def apfd(order: list[str], failing: set[str]) -> float:
    n = len(order)
    first = next(i for i, t in enumerate(order, 1) if t in failing)
    return 1 - first / n + 1 / (2 * n)


def caught_at(order: list[str], failing: set[str], budget: float) -> bool:
    k = max(1, int(round(budget * len(order))))
    return bool(set(order[:k]) & failing)


def evaluate(orders: list[tuple[list[str], set[str]]]) -> dict:
    found = [(o, f) for o, f in orders if f]
    if not found:
        return {"n": 0}
    return {"n": len(found), "apfd": round(float(np.mean([apfd(o, f) for o, f in found])), 4),
            **{f"caught_at_{int(b * 100)}": round(float(np.mean([caught_at(o, f, b) for o, f in found])), 4)
               for b in BUDGETS}}


def load(corpus: Path, known_tests: set[str]) -> list[dict]:
    """Usable candidates; failing tests limited to known ids (a pytest crash shows up as `pytest.py::internal`)."""
    rows = [json.loads(ln) for ln in open(corpus) if ln.strip()]
    out = []
    for r in rows:
        if "error" in r or "change_features" not in r:
            continue
        r["failing_tests"] = [t for t in r["failing_tests"] if t in known_tests]
        out.append(r)
    return out


def train(corpus: Path, out_dir: Path, version: str = "testsel_v1", seed: int = 0) -> dict:
    graph = ImportGraph(ROOT)
    tests = collect()
    cands = load(corpus, set(tests))
    groups = np.array([c["file"] for c in cands])
    n_splits = min(5, len(set(groups)))
    per_model: dict[str, list] = {k: [] for k in models()}
    base_rand, base_heur = [], []
    rng = np.random.default_rng(seed)
    for tr_idx, te_idx in GroupKFold(n_splits=n_splits).split(cands, groups=groups):
        train_c = [cands[i] for i in tr_idx]
        cof = cofail_table(train_c, graph)

        def mk(c, cof=cof):
            return rows_for_change(graph, c["change_features"]["files"], tests, c["change_features"], cofail=cof)

        X, y = [], []
        for c in train_c:
            fails = set(c["failing_tests"])
            for r in mk(c):
                X.append([r[f] for f in FEATURES])
                y.append(int(r["test_id"] in fails))
        X, y = np.array(X, float), np.array(y)
        fitted = {k: f().fit(X, y) for k, f in models().items()} if y.sum() and y.sum() < len(y) else {}
        for i in te_idx:
            c = cands[i]
            fails = set(c["failing_tests"])
            rows = mk(c)
            Xt = np.array([[r[f] for f in FEATURES] for r in rows], float)
            ids = [r["test_id"] for r in rows]
            for k, m in fitted.items():
                p = m.predict_proba(Xt)[:, 1]
                per_model[k].append(([ids[j] for j in np.argsort(-p, kind="stable")], fails))
            base_rand.append((list(rng.permutation(ids)), fails))
            dist = [r["import_distance"] for r in rows]
            base_heur.append(([ids[j] for j in np.argsort(dist, kind="stable")], fails))
    results = {k: evaluate(v) for k, v in per_model.items()}
    results["random"] = evaluate(base_rand)
    results["heuristic_import_graph"] = evaluate(base_heur)
    best = max(models(), key=lambda k: results[k].get("apfd", 0))

    cof = cofail_table(cands, graph)
    X, y = [], []
    for c in cands:
        fails = set(c["failing_tests"])
        for r in rows_for_change(graph, c["change_features"]["files"], tests, c["change_features"], cofail=cof):
            X.append([r[f] for f in FEATURES])
            y.append(int(r["test_id"] in fails))
    final = models()[best]().fit(np.array(X, float), np.array(y))
    metrics = {"version": version, "trained_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "candidates": len(cands), "tests": len(tests), "rows": len(y), "positive_rows": int(sum(y)),
               "cv": f"GroupKFold({n_splits}) by mutated file", "deployed": best, "results": results}
    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"version": version, "features": list(FEATURES), "model": final, "cofail": cof,
                 "metrics": metrics}, out_dir / f"{version}.joblib", compress=3)
    (out_dir / f"{version}.metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    return metrics


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=str(ROOT / "ml/data/mutation/corpus.jsonl"))
    ap.add_argument("--out-dir", default=str(ROOT / "ml/models"))
    ap.add_argument("--version", default="testsel_v1")
    args = ap.parse_args(argv)
    m = train(Path(args.corpus), Path(args.out_dir), args.version)
    print(json.dumps({k: m[k] for k in ("candidates", "rows", "positive_rows", "deployed", "results")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
