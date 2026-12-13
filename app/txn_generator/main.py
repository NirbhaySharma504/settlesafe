"""txn-generator: steady UPI-style payment traffic against payments-api (PLAN §4.2).

Every 10 s it logs a ``gen.summary`` record (sent / ok / non-2xx / connection errors /
p95). Zero non-2xx and zero connection errors across a deploy = zero-downtime evidence.

Env: RATE (req/s, default 20), CONCURRENCY (default 20), API_URL, DURATION (seconds, 0 = forever).
"""

from __future__ import annotations

import asyncio
import random
import sys
import time

import httpx

from app.common import config
from app.common.logging import log
from app.common.seed import merchant_ids

HANDLES = ["okaxis", "oksbi", "okhdfcbank", "okicici", "ybl", "paytm"]
SUMMARY_EVERY_S = 10.0


def random_payment(rng: random.Random, merchants: list[str]) -> dict:
    # Mostly everyday amounts (₹1–₹500), sometimes larger ones (up to ₹5,000).
    if rng.random() < 0.8:
        amount = rng.randint(100, 50_000)
    else:
        amount = rng.randint(50_000, 500_000)
    return {
        "payer_vpa": f"user{rng.randint(1, 5000)}@{rng.choice(HANDLES)}",
        "merchant_id": rng.choice(merchants),
        "amount_paise": amount,
    }


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(0.95 * len(s)))], 2)


class Stats:
    def __init__(self) -> None:
        self.total = {"sent": 0, "ok": 0, "non_2xx": 0, "conn_errors": 0, "dropped": 0}
        self.reset()

    def reset(self) -> None:
        # dropped = sends skipped because all `concurrency` requests were in flight (offered load above
        # what the API absorbs). It is client-side backpressure, not an API error.
        self.window = {"sent": 0, "ok": 0, "non_2xx": 0, "conn_errors": 0, "dropped": 0}
        self.latencies: list[float] = []

    def add(self, key: str, latency_ms: float | None = None) -> None:
        for bucket in (self.window, self.total):
            bucket[key] += 1
        if latency_ms is not None:
            self.latencies.append(latency_ms)

    def emit(self, rate: float) -> None:
        log("gen.summary", "generator summary", rate=rate, **self.window,
            p95_ms=p95(self.latencies), totals=dict(self.total))
        self.reset()


async def _one(client: httpx.AsyncClient, payload: dict, stats: Stats, sem: asyncio.Semaphore) -> None:
    async with sem:
        stats.add("sent")
        started = time.perf_counter()
        try:
            r = await client.post("/payments", json=payload)
            latency = (time.perf_counter() - started) * 1000
            stats.add("ok" if 200 <= r.status_code < 300 else "non_2xx", latency)
        except httpx.HTTPError:
            stats.add("conn_errors")


async def wait_until_ready(client: httpx.AsyncClient, max_wait_s: float = 120.0, poll_s: float = 1.0) -> bool:
    """Do not count a cold start as errors: wait for the API's /health before sending traffic."""
    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        try:
            if (await client.get("/health")).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        await asyncio.sleep(poll_s)
    log("gen.summary", "API not ready; starting anyway", level="warning")
    return False


async def run(rate: float, concurrency: int, api_url: str, duration: float = 0.0, seed: int | None = None,
              ready_wait_s: float = 120.0) -> Stats:
    rng = random.Random(seed)
    merchants = merchant_ids()
    stats = Stats()
    sem = asyncio.Semaphore(concurrency)
    interval = 1.0 / rate
    timeout = httpx.Timeout(5.0, connect=3.0)
    # Each payment is an independent payer: no keep-alive by default. Pinned keep-alive connections would keep all
    # traffic on the pods that existed when the generator started, starving new pods (HPA scale-out, canaries).
    keepalive = concurrency if config.env_int("GEN_KEEPALIVE", 0) else 0
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=keepalive)
    async with httpx.AsyncClient(base_url=api_url, timeout=timeout, limits=limits) as client:
        if ready_wait_s > 0:
            await wait_until_ready(client, ready_wait_s)
        start = next_send = last_summary = time.monotonic()
        tasks: set[asyncio.Task] = set()
        while duration <= 0 or time.monotonic() - start < duration:
            now = time.monotonic()
            if now < next_send:
                await asyncio.sleep(next_send - now)
            next_send += interval
            if now - next_send > 1.0:  # stalled (GC, CPU starvation): don't burst to catch up
                next_send = now + interval
            if len(tasks) >= concurrency:
                stats.add("dropped")
            else:
                task = asyncio.create_task(_one(client, random_payment(rng, merchants), stats, sem))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
            if time.monotonic() - last_summary >= SUMMARY_EVERY_S:
                stats.emit(rate)
                last_summary = time.monotonic()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        stats.emit(rate)
    return stats


def main() -> int:
    rate = config.env_float("RATE", 20.0)
    concurrency = config.env_int("CONCURRENCY", 20)
    api_url = config.env_str("API_URL", "http://payments-api:8000")
    duration = config.env_float("DURATION", 0.0)
    log("gen.lifecycle", "generator starting", rate=rate, concurrency=concurrency, api_url=api_url)
    try:
        asyncio.run(run(rate, concurrency, api_url, duration))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
