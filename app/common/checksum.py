"""Deterministic fingerprints used by settlement self-checks and idempotency."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from datetime import UTC, datetime


def checksum_ids(ids: Iterable[object]) -> str:
    """Order-independent sha256 over a set of ids (newline-joined, sorted)."""
    joined = "\n".join(sorted(str(i) for i in ids))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        raise ValueError("idempotency key needs timezone-aware datetimes")
    return ts.astimezone(UTC).isoformat()


def idempotency_key(merchant_id: str, window_start: datetime, window_end: datetime) -> str:
    """One live payout per (merchant, window): sha256("merchant|start|end")."""
    raw = f"{merchant_id}|{_iso(window_start)}|{_iso(window_end)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
