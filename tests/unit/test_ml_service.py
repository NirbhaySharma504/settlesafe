import importlib
import json

import joblib
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sklearn.linear_model import LogisticRegression

from ml.features.tests import FEATURES
from ml.testsel import policy

CHANGE = {"la": 12, "ld": 3, "nf": 1, "nd": 1, "ns": 1, "ent": 0.0, "ndev": 2, "age": 3.0, "nuc": 4, "aexp": 50,
          "money_path": 0, "schema_change": 0, "deps_change": 0, "infra_change": 0, "batch_code": 0,
          "files": ["app/payments_api/main.py"]}


@pytest.fixture
def client(tmp_path, monkeypatch):
    rng = np.random.default_rng(0)
    X = rng.random((200, len(FEATURES)))
    y = (X[:, 0] < 0.2).astype(int)  # "close import distance fails"
    joblib.dump({"version": "testsel_t", "features": list(FEATURES), "model": LogisticRegression().fit(X, y),
                 "metrics": {"deployed": "lr", "results": {}}}, tmp_path / "testsel_v1.joblib")
    import ml.risk.score as score
    monkeypatch.setenv("MODEL_DIR", str(tmp_path))
    (tmp_path / "risk_lr_v1.joblib").write_bytes(score.DEFAULT_MODEL.read_bytes())
    import ml.service.main as svc
    svc = importlib.reload(svc)
    return TestClient(svc.app)


def row(tid, dist, dur=1.0, safety=False):
    f = {k: 0.0 for k in FEATURES} | {"import_distance": dist}
    return {"test_id": tid, "features": f, "duration_s": dur, "safety": safety}


def test_health_and_model_info(client):
    assert client.get("/health").json() == {"status": "ok"}
    info = client.get("/model-info").json()
    assert info["testsel"]["version"] == "testsel_t" and info["risk"]["version"]


def test_risk_endpoint(client):
    out = client.post("/risk", json={"build": "1", "features": CHANGE}).json()
    assert out["final_tier"] in ("low", "medium", "high") and out["fallback"] is False


def test_select_tests_ranks_and_keeps_safety(client):
    rows = [row("t_far", 0.9), row("t_near", 0.01), row("t_safe", 0.9, safety=True)] + \
           [row(f"t{i}", 0.9) for i in range(7)]
    out = client.post("/select-tests", json={"tier": "low", "rows": rows}).json()
    assert out["mode"] == "model" and "t_safe" in out["selected"] and "t_near" in out["selected"]
    assert out["ordered"][0] == "t_safe" and out["ordered"][1] == "t_near"
    assert len(out["selected"]) < len(rows)


def test_select_tests_high_is_full(client):
    out = client.post("/select-tests", json={"tier": "high", "rows": [row("a", 0.1)]}).json()
    assert out["mode"] == "full" and out["selected"] == []


@pytest.mark.safety
def test_policy_always_includes_safety_even_over_budget():
    rows = [{"test_id": f"s{i}", "duration_s": 10.0, "safety": True} for i in range(3)] + \
           [{"test_id": f"t{i}", "duration_s": 1.0, "safety": False} for i in range(20)]
    out = policy.select(rows, [0.0] * 3 + [0.5] * 20, "low")
    assert {"s0", "s1", "s2"} <= set(out["selected"])


@pytest.mark.safety
def test_risk_client_falls_back_to_base_when_service_down():
    from ci.scripts.risk_client import risk
    from ml.risk.score import DEFAULT_MODEL
    out = risk(CHANGE, "http://127.0.0.1:9", DEFAULT_MODEL, timeout=0.5)
    assert out["source"] == "base" and "service_error" in out and out["final_tier"]


@pytest.mark.safety
def test_select_client_falls_back_to_heuristic_when_service_down(monkeypatch):
    import ci.scripts.select_client as sc
    monkeypatch.setattr(sc, "model_plan", lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down")))
    out = sc.choose(["app/payments_api/main.py"], CHANGE, "low", "http://127.0.0.1:9", {})
    assert out["source"] == "heuristic" and "service_error" in out and out["mode"] in ("heuristic", "full")
    assert json.dumps(out)


@pytest.mark.safety
def test_two_stage_can_only_raise_risk(tmp_path):
    from sklearn.dummy import DummyClassifier

    from ml.risk.score import DEFAULT_MODEL, score_change
    from ml.risk.two_stage import PROJECT_FEATURES
    X = np.zeros((4, len(PROJECT_FEATURES)))
    for p_const, name in ((1.0, "hi"), (0.0, "lo")):
        clf = DummyClassifier(strategy="constant", constant=int(p_const)).fit(X, [0, 1, 0, 1])
        joblib.dump({"version": f"proj_{name}", "calibrated": clf}, tmp_path / f"{name}.joblib")
    base = score_change(CHANGE, DEFAULT_MODEL)
    hi = score_change(CHANGE, DEFAULT_MODEL, tmp_path / "hi.joblib")
    lo = score_change(CHANGE, DEFAULT_MODEL, tmp_path / "lo.joblib")
    assert hi["score"] == 1.0 and hi["final_tier"] == "high" and "+proj_hi" in hi["model_version"]
    assert lo["score"] == base["score"] and lo["final_tier"] == base["final_tier"]
    assert score_change(CHANGE, DEFAULT_MODEL, tmp_path / "missing.joblib")["score"] == base["score"]
