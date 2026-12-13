"""payments-api: accepts UPI-style payments and shows the settlement dashboard (PLAN §4.1).

Run: ``uvicorn app.payments_api.main:app --host 0.0.0.0 --port 8000``
"""

from __future__ import annotations

import hashlib
import random
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, StrictInt
from starlette.concurrency import run_in_threadpool

from app.common import config, db, money
from app.common.logging import log

#: Change this line to demo "commit → pipeline → change visible on refresh".
BANNER_TEXT = "SettleSafe — every paisa reconciled"

IST = timezone(timedelta(hours=5, minutes=30), "IST")
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))
SKIP_LOG_PATHS = {"/health", "/favicon.ico"}

_merchants: set[str] = set()


def banner_hue(sha: str) -> int:
    return int(hashlib.sha256(sha.encode()).hexdigest()[:6], 16) % 360


def version_info() -> dict:
    return {
        "banner": BANNER_TEXT,
        "git_sha": config.git_sha(),
        "build_number": config.build_number(),
        "image_tag": config.image_tag(),
        "track": config.env_str("TRACK", "stable"),
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    pool = db.get_pool()
    try:  # open POOL_MIN connections before the pod reports ready: a fresh pod (e.g. a canary) must not pay
        pool.wait(timeout=15.0)  # connection setup + auth on its first real requests
    except Exception as exc:  # DB not reachable yet: start anyway, connections open on demand
        log("app.lifecycle", "pool warm-up incomplete", level="warning", error=f"{type(exc).__name__}: {exc}")
    log("app.lifecycle", "payments-api started", **version_info())
    yield
    db.close_pool()


app = FastAPI(title="SettleSafe payments-api", lifespan=lifespan)


@app.middleware("http")
async def request_log(request: Request, call_next):
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        if request.url.path not in SKIP_LOG_PATHS:
            log("app.request", f"{request.method} {request.url.path} {status}",
                level="error" if status >= 500 else "info",
                method=request.method, path=request.url.path, status=status,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                track=config.env_str("TRACK", "stable"))


class PaymentIn(BaseModel):
    payer_vpa: str = Field(pattern=r"^[A-Za-z0-9._-]{2,64}@[A-Za-z]{2,64}$")
    merchant_id: str = Field(pattern=r"^m\d{3}$")
    amount_paise: StrictInt = Field(ge=money.MIN_AMOUNT_PAISE, le=money.MAX_AMOUNT_PAISE)


def _known_merchant(conn, merchant_id: str) -> bool:
    if merchant_id in _merchants:
        return True
    rows = conn.execute("SELECT merchant_id FROM merchants").fetchall()
    _merchants.update(r["merchant_id"] for r in rows)
    return merchant_id in _merchants


def _create_payment(p: PaymentIn) -> dict | None:
    status = "FAILED" if random.random() < config.env_float("FAIL_RATE", 0.03) else "SUCCESS"
    with db.pooled() as conn:
        if not _known_merchant(conn, p.merchant_id):
            return None
        row = conn.execute(
            """INSERT INTO transactions (payer_vpa, merchant_id, amount_paise, status)
               VALUES (%s, %s, %s, %s) RETURNING txn_id, status, created_at""",
            (p.payer_vpa, p.merchant_id, p.amount_paise, status),
        ).fetchone()
        conn.commit()
    return row


@app.post("/payments", status_code=201)
async def create_payment(payment: PaymentIn):
    row = await run_in_threadpool(_create_payment, payment)
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown merchant {payment.merchant_id}")
    log("app.payment", f"payment {row['status']}", txn_id=str(row["txn_id"]),
        merchant_id=payment.merchant_id, amount_paise=payment.amount_paise, status=row["status"])
    return {"txn_id": str(row["txn_id"]), "status": row["status"],
            "created_at": row["created_at"].isoformat()}


def _db_ok() -> bool:
    try:
        with db.pooled() as conn:
            conn.execute("SELECT 1").fetchone()
        return True
    except Exception:
        return False


@app.get("/health")
async def health(response: Response):
    ok = await run_in_threadpool(_db_ok)
    if not ok:
        response.status_code = 503
    return {"status": "ok" if ok else "db_unavailable"}


@app.get("/version")
async def version():
    return version_info()


def _failed(checks: dict | None) -> list[str]:
    return [k for k, v in (checks or {}).items() if isinstance(v, dict) and not v.get("pass", True)]


def dashboard_data() -> dict:
    with db.pooled() as conn:
        recent = conn.execute(
            """SELECT count(*) AS n, count(*) FILTER (WHERE status = 'SUCCESS') AS ok
               FROM transactions WHERE created_at > now() - interval '5 minutes'""").fetchone()
        payments = conn.execute(
            """SELECT txn_id, merchant_id, payer_vpa, amount_paise, status, created_at, settled_batch_id
               FROM transactions ORDER BY created_at DESC LIMIT 20""").fetchall()
        batches = conn.execute(
            """SELECT b.batch_id, b.track, b.buckets, b.status, b.recon_status, b.started_at,
                      b.git_sha, b.build_number,
                      (b.result->>'records_expected')::bigint AS expected,
                      (b.result->>'records_processed')::bigint AS processed,
                      coalesce(sum(p.gross_paise), 0)::bigint AS gross, coalesce(sum(p.net_paise), 0)::bigint AS net,
                      count(p.payout_id) AS payouts
               FROM settlement_batches b LEFT JOIN payouts p ON p.batch_id = b.batch_id
               GROUP BY b.batch_id ORDER BY b.started_at DESC LIMIT 10""").fetchall()
        gates = conn.execute(
            """SELECT batch_id, build_number, git_sha, verdict, checks, created_at
               FROM gate_results ORDER BY created_at DESC LIMIT 5""").fetchall()
        held = conn.execute(
            "SELECT coalesce(sum(net_paise), 0)::bigint AS net, count(*) AS n FROM payouts WHERE status = 'pending'"
        ).fetchone()
        released = conn.execute(
            """SELECT coalesce(sum(net_paise), 0)::bigint AS net FROM payouts
               WHERE status = 'released' AND updated_at > now() - interval '1 hour'""").fetchone()
        conn.rollback()
    n, ok = int(recent["n"]), int(recent["ok"])
    return {
        "payments_5m": n,
        "success_pct": round(100.0 * ok / n, 1) if n else None,
        "payments": payments,
        "batches": batches,
        "gates": [{**g, "failed": _failed(g["checks"])} for g in gates],
        "held_net": int(held["net"]),
        "held_count": int(held["n"]),
        "released_net_1h": int(released["net"]),
    }


def _ist(ts: datetime | None) -> str:
    return ts.astimezone(IST).strftime("%H:%M:%S") if ts else "—"


TEMPLATES.env.filters["inr"] = money.format_inr
TEMPLATES.env.filters["ist"] = _ist


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    data = await run_in_threadpool(dashboard_data)
    info = version_info()
    return TEMPLATES.TemplateResponse(
        request, "dashboard.html", {"v": info, "hue": banner_hue(info["git_sha"]), **data})


def _jsonable(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        out.append({k: (v.isoformat() if isinstance(v, datetime) else (str(v) if k == "txn_id" else v))
                    for k, v in r.items()})
    return out


@app.get("/api/batches")
async def api_batches():
    data = await run_in_threadpool(dashboard_data)
    return JSONResponse(_jsonable(data["batches"]))


@app.get("/api/gates")
async def api_gates():
    data = await run_in_threadpool(dashboard_data)
    return JSONResponse(_jsonable(data["gates"]))


@app.get("/api/summary")
async def api_summary():
    data = await run_in_threadpool(dashboard_data)
    return {k: data[k] for k in ("payments_5m", "success_pct", "held_net", "held_count", "released_net_1h")}
