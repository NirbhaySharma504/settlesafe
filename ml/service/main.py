"""ml-service (PLAN §3.6 / §4.11): serves the risk and test-selection models to the pipeline.

POST /risk          {build, features{...}, changed_files[]} → risk + tiers + reasons
POST /select-tests  {tier, rows:[{test_id, features{...}, duration_s, safety}]} → ordered/selected tests
GET  /model-info, GET /health
The CI clients fall back to the base scripts if this service is down or errors.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import joblib
import numpy as np
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.common.logging import log
from ml.risk.score import score_change
from ml.testsel import policy

MODEL_DIR = Path(os.environ.get("MODEL_DIR", Path(__file__).resolve().parents[1] / "models"))
RISK_MODEL = MODEL_DIR / os.environ.get("RISK_MODEL_FILE", "risk_lr_v1.joblib")
TESTSEL_MODEL = MODEL_DIR / os.environ.get("TESTSEL_MODEL_FILE", "testsel_v1.joblib")
PROJECT_MODEL = MODEL_DIR / os.environ.get("RISK_PROJECT_FILE", "risk_project_v1.joblib")  # optional stage 2

app = FastAPI(title="settlesafe-ml")
_testsel: dict | None = None


def testsel_bundle() -> dict:
    global _testsel
    if _testsel is None:
        _testsel = joblib.load(TESTSEL_MODEL)
    return _testsel


class RiskRequest(BaseModel):
    build: str | None = None
    features: dict
    changed_files: list[str] = []


class TestRow(BaseModel):
    test_id: str
    features: dict
    duration_s: float = 1.0
    safety: bool = False


class SelectRequest(BaseModel):
    tier: str
    rows: list[TestRow]


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/model-info")
def model_info() -> dict:
    info: dict = {"risk": None, "testsel": None}
    try:
        b = joblib.load(RISK_MODEL)
        info["risk"] = {"version": b.get("version"), "metrics": b.get("metrics")}
        if PROJECT_MODEL.exists():
            pb = joblib.load(PROJECT_MODEL)
            info["risk"]["project"] = {"version": pb.get("version"), "metrics": pb.get("metrics")}
    except Exception as exc:
        info["risk"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        b = testsel_bundle()
        info["testsel"] = {"version": b.get("version"), "metrics": b.get("metrics", {}).get("results"),
                           "deployed": b.get("metrics", {}).get("deployed")}
    except Exception as exc:
        info["testsel"] = {"error": f"{type(exc).__name__}: {exc}"}
    return info


@app.post("/risk")
def risk(req: RiskRequest) -> dict:
    t0 = time.perf_counter()
    out = score_change(req.features, RISK_MODEL, PROJECT_MODEL)
    if out["fallback"]:
        raise HTTPException(503, out["reasons"][0])
    log("ml.predict", "risk", endpoint="/risk", model_version=out["model_version"], build=req.build,
        latency_ms=round((time.perf_counter() - t0) * 1000, 2))
    return out


@app.post("/select-tests")
def select_tests(req: SelectRequest) -> dict:
    if req.tier not in policy.BUDGET:
        raise HTTPException(422, f"unknown tier {req.tier}")
    t0 = time.perf_counter()
    b = testsel_bundle()
    rows = [r.model_dump() for r in req.rows]
    X = np.array([[float(r["features"].get(f, 0.0)) for f in b["features"]] for r in rows], float)
    p = b["model"].predict_proba(X)[:, 1] if len(rows) else np.array([])
    out = policy.select(rows, [float(v) for v in p], req.tier) | {"model_version": b["version"]}
    log("ml.predict", "select-tests", endpoint="/select-tests", model_version=b["version"], tier=req.tier,
        rows=len(rows), latency_ms=round((time.perf_counter() - t0) * 1000, 2))
    return out
