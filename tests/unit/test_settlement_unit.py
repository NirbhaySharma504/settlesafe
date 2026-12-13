from datetime import UTC, datetime, timedelta

import pytest

from app.common.seed import merchant_rows
from app.settlement_job.main import SettlementParams, group_rows, parse_buckets
from app.txn_generator.main import p95, random_payment

T = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("spec", "buckets"),
    [("0-9", list(range(10))), ("1-9", list(range(1, 10))), ("0", [0]), ("1,3,5", [1, 3, 5]),
     ("0-2, 7", [0, 1, 2, 7]), ("3,3", [3])],
)
def test_parse_buckets(spec, buckets):
    assert parse_buckets(spec) == buckets


@pytest.mark.parametrize("spec", ["", "10", "-1", "5-2", "a", "0-10"])
def test_parse_buckets_rejects(spec):
    with pytest.raises(ValueError):
        parse_buckets(spec)


def test_params_defaults_and_validation():
    p = SettlementParams(buckets=[0], scope_end=T)
    assert p.scope_start == T - timedelta(minutes=60)
    assert p.batch_id.startswith("stable-20261214T1000Z-") and p.run_id.startswith("run-")
    assert SettlementParams(buckets=[0], scope_end=T, dry_run=True).batch_id is None
    with pytest.raises(ValueError):
        SettlementParams(buckets=[0], scope_end=T, track="weird")
    with pytest.raises(ValueError):
        SettlementParams(buckets=[0], scope_end=T, payout_status="paid")
    with pytest.raises(ValueError):
        SettlementParams(buckets=[0], scope_end=T.replace(tzinfo=None))
    with pytest.raises(ValueError):
        SettlementParams(buckets=[0], scope_end=T, page_size=0)


@pytest.mark.safety
def test_shadow_track_is_dry_run_only():
    assert SettlementParams(buckets=[0], scope_end=T, track="shadow", dry_run=True).batch_id is None
    with pytest.raises(ValueError):
        SettlementParams(buckets=[0], scope_end=T, track="shadow")


def test_group_rows_across_pages():
    def row(m, a, s):
        return {"txn_id": f"{m}-{s}", "merchant_id": m, "amount_paise": a, "created_at": T + timedelta(seconds=s)}
    pages = iter([[row("m001", 200, 1), row("m001", 400, 119)], [row("m001", 600, 120), row("m002", 800, 5)]])
    groups = group_rows(pages, 2)
    assert set(groups) == {("m001", T), ("m001", T + timedelta(minutes=2)), ("m002", T)}
    assert groups[("m001", T)].gross == 600 and len(groups[("m001", T)].txn_ids) == 2


def test_seed_layout_five_merchants_per_bucket():
    rows = merchant_rows()
    assert len(rows) == 50 and len({r[2] for r in rows}) == 50
    for b in range(10):
        assert len([r for r in rows if r[3] == b]) == 5


def test_generator_payload_is_valid():
    import random

    rng = random.Random(7)
    merchants = [r[0] for r in merchant_rows()]
    for _ in range(500):
        p = random_payment(rng, merchants)
        assert 100 <= p["amount_paise"] <= 500_000 and isinstance(p["amount_paise"], int)
        assert p["merchant_id"] in merchants and "@" in p["payer_vpa"]


def test_p95():
    assert p95([]) is None
    assert p95([float(i) for i in range(1, 101)]) == 96.0


def test_generator_waits_for_health_then_gives_up():
    import asyncio

    import httpx

    from app.txn_generator.main import wait_until_ready

    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200 if calls["n"] >= 3 else 503)

    async def go(max_wait):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://api") as c:
            return await wait_until_ready(c, max_wait_s=max_wait, poll_s=0.01)

    assert asyncio.run(go(5)) is True and calls["n"] == 3
    calls["n"] = -1000
    assert asyncio.run(go(0.05)) is False


def test_generator_sheds_load_instead_of_queueing(monkeypatch):
    import asyncio

    import httpx

    from app.txn_generator import main as gen

    async def slow(request):
        await asyncio.sleep(0.3)
        return httpx.Response(201, json={})

    real_client = httpx.AsyncClient

    def client(**kw):
        return real_client(transport=httpx.MockTransport(slow), **kw)

    monkeypatch.setattr(gen.httpx, "AsyncClient", client)
    monkeypatch.setattr(gen, "log", lambda *a, **k: None)
    stats = asyncio.run(gen.run(rate=200, concurrency=5, api_url="http://api", duration=0.5, seed=1, ready_wait_s=0))
    t = stats.total
    assert t["dropped"] > 0 and t["sent"] <= 5 * 3 and t["ok"] == t["sent"] and t["conn_errors"] == 0
