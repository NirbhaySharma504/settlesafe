import pytest
from fastapi.testclient import TestClient

from app.common import db
from app.payments_api import main as api
from app.settlement_job.main import SettlementParams, run_settlement
from tests.conftest import T0, seed_traffic

pytestmark = pytest.mark.integration


@pytest.fixture
def client(conn, monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc1234def")
    monkeypatch.setenv("BUILD_NUMBER", "42")
    monkeypatch.setenv("FAIL_RATE", "0")
    db.close_pool()
    with TestClient(api.app) as c:
        yield c
    db.close_pool()


def test_health_and_version(client):
    assert client.get("/health").json() == {"status": "ok"}
    v = client.get("/version").json()
    assert v["git_sha"] == "abc1234def" and v["build_number"] == "42" and v["banner"] == api.BANNER_TEXT


def test_create_payment(client, conn):
    r = client.post("/payments", json={"payer_vpa": "asha.k@oksbi", "merchant_id": "m007", "amount_paise": 12345})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "SUCCESS"
    row = conn.execute("SELECT * FROM transactions WHERE txn_id = %s", (body["txn_id"],)).fetchone()
    assert row["amount_paise"] == 12345 and row["merchant_id"] == "m007" and row["settled_batch_id"] is None


def test_failed_payments_are_recorded(client, conn, monkeypatch):
    monkeypatch.setenv("FAIL_RATE", "1")
    r = client.post("/payments", json={"payer_vpa": "ravi@ybl", "merchant_id": "m001", "amount_paise": 500})
    assert r.status_code == 201 and r.json()["status"] == "FAILED"


def test_unknown_merchant_is_404(client):
    r = client.post("/payments", json={"payer_vpa": "ravi@ybl", "merchant_id": "m999", "amount_paise": 500})
    assert r.status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"payer_vpa": "ravi@ybl", "merchant_id": "m001", "amount_paise": 0},
        {"payer_vpa": "ravi@ybl", "merchant_id": "m001", "amount_paise": -100},
        {"payer_vpa": "ravi@ybl", "merchant_id": "m001", "amount_paise": 10_000_001},
        {"payer_vpa": "ravi@ybl", "merchant_id": "m001", "amount_paise": 12.5},
        {"payer_vpa": "ravi@ybl", "merchant_id": "m001", "amount_paise": "500"},
        {"payer_vpa": "not-a-vpa", "merchant_id": "m001", "amount_paise": 500},
        {"payer_vpa": "ravi@ybl", "merchant_id": "shop1", "amount_paise": 500},
        {"payer_vpa": "ravi@ybl", "merchant_id": "m001"},
    ],
)
def test_invalid_payments_are_422(client, payload):
    assert client.post("/payments", json=payload).status_code == 422


def test_dashboard_renders_with_data(client, conn):
    seed_traffic(conn, buckets=[0, 1])
    run_settlement(conn, SettlementParams(buckets=[0, 1], scope_end=T0, batch_id="dash-batch"))
    html = client.get("/")
    assert html.status_code == 200
    assert api.BANNER_TEXT in html.text and "build #42" in html.text and "abc1234" in html.text
    assert "dash-batch" in html.text
    batches = client.get("/api/batches").json()
    assert batches[0]["batch_id"] == "dash-batch" and batches[0]["processed"] == 30
    assert client.get("/api/gates").json() == []
    summary = client.get("/api/summary").json()
    assert summary["held_net"] == 0 and summary["held_count"] == 0


def test_dashboard_renders_empty(client):
    assert client.get("/").status_code == 200


def test_health_reports_db_down(conn, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost:1/nothing?connect_timeout=1")
    monkeypatch.setenv("POOL_TIMEOUT", "1")
    db.close_pool()
    try:
        with TestClient(api.app) as c:
            r = c.get("/health")
            assert r.status_code == 503 and r.json()["status"] == "db_unavailable"
    finally:
        db.close_pool()


def test_banner_hue_is_stable():
    assert api.banner_hue("abc") == api.banner_hue("abc")
    assert 0 <= api.banner_hue("deadbeef") < 360
