"""Settlement windows: fixed WINDOW_MINUTES-long buckets of UTC time.

Every timestamp in the system is timezone-aware UTC. Naive datetimes are rejected,
because a silently-assumed timezone is exactly the class of bug SettleSafe guards against.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

MINUTES_PER_DAY = 24 * 60


def require_aware(ts: datetime) -> datetime:
    if ts.tzinfo is None or ts.tzinfo.utcoffset(ts) is None:
        raise ValueError("naive datetime: all SettleSafe timestamps must be timezone-aware")
    return ts.astimezone(UTC)


def _check_minutes(minutes: int) -> int:
    if minutes <= 0 or MINUTES_PER_DAY % minutes:
        raise ValueError(f"window minutes must divide {MINUTES_PER_DAY}, got {minutes}")
    return minutes


def floor_to_window(ts: datetime, minutes: int) -> datetime:
    """Start of the window containing ``ts``."""
    _check_minutes(minutes)
    ts = require_aware(ts)
    minute_of_day = ts.hour * 60 + ts.minute
    floored = minute_of_day - minute_of_day % minutes
    return ts.replace(hour=floored // 60, minute=floored % 60, second=0, microsecond=0)


def window_bounds(ts: datetime, minutes: int) -> tuple[datetime, datetime]:
    start = floor_to_window(ts, minutes)
    return start, start + timedelta(minutes=minutes)


def is_aligned(ts: datetime, minutes: int) -> bool:
    return floor_to_window(ts, minutes) == require_aware(ts)


def now_utc() -> datetime:
    return datetime.now(UTC)


def parse_ts(value: str) -> datetime:
    """Parse an ISO-8601 timestamp; a missing offset means UTC."""
    ts = datetime.fromisoformat(value.strip())
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def iso_z(ts: datetime) -> str:
    return require_aware(ts).isoformat().replace("+00:00", "Z")
