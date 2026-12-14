"""Deliberately flaky tests (evaluation seed for flaky-test detection, PLAN §2b of the design guide).

Each one times a lookup against a deadline. The first lookup in a process is a cache miss and, when the CI sets
FLAKY_SEED=1, a slow one, so the first attempt fails and the automatic rerun (same process, warm cache) passes:
the classic timing-dependent flaky test. Without FLAKY_SEED they always pass, so local runs, the nightly suite and
the mutation corpus are unaffected.
"""

import os
import time

DEADLINE_S = 0.1
_warm: set[str] = set()


def _lookup(key: str) -> str:
    if key not in _warm and os.environ.get("FLAKY_SEED") == "1":
        time.sleep(3 * DEADLINE_S)  # cold cache: simulated slow backend
    _warm.add(key)
    return key.upper()


def _timed(key: str) -> float:
    start = time.perf_counter()
    assert _lookup(key) == key.upper()
    return time.perf_counter() - start


def test_merchant_cache_lookup_is_fast():
    assert _timed("merchant") < DEADLINE_S


def test_vpa_cache_lookup_is_fast():
    assert _timed("vpa") < DEADLINE_S


def test_fee_table_cache_lookup_is_fast():
    assert _timed("fee-table") < DEADLINE_S
