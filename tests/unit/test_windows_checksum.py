from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.common import windows
from app.common.checksum import checksum_ids, idempotency_key

IST = timezone(timedelta(hours=5, minutes=30))


@pytest.mark.parametrize(
    ("ts", "start"),
    [
        (datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC), datetime(2026, 12, 14, 10, 0, tzinfo=UTC)),
        (datetime(2026, 12, 14, 10, 1, 59, 999999, tzinfo=UTC), datetime(2026, 12, 14, 10, 0, tzinfo=UTC)),
        (datetime(2026, 12, 14, 10, 2, 0, tzinfo=UTC), datetime(2026, 12, 14, 10, 2, tzinfo=UTC)),
        (datetime(2026, 12, 14, 23, 59, 30, tzinfo=UTC), datetime(2026, 12, 14, 23, 58, tzinfo=UTC)),
    ],
)
def test_floor_to_window(ts, start):
    assert windows.floor_to_window(ts, 2) == start


def test_floor_converts_other_timezones_to_utc():
    ts = datetime(2026, 12, 14, 15, 31, 10, tzinfo=IST)  # 10:01:10 UTC
    assert windows.floor_to_window(ts, 2) == datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def test_window_bounds_and_alignment():
    s, e = windows.window_bounds(datetime(2026, 12, 14, 10, 3, 1, tzinfo=UTC), 2)
    assert (s, e) == (datetime(2026, 12, 14, 10, 2, tzinfo=UTC), datetime(2026, 12, 14, 10, 4, tzinfo=UTC))
    assert windows.is_aligned(s, 2) and not windows.is_aligned(s + timedelta(seconds=1), 2)


def test_naive_datetimes_are_rejected():
    with pytest.raises(ValueError):
        windows.floor_to_window(datetime(2026, 12, 14, 10, 0), 2)


@pytest.mark.parametrize("minutes", [0, -2, 7])
def test_bad_window_sizes(minutes):
    with pytest.raises(ValueError):
        windows.floor_to_window(datetime(2026, 1, 1, tzinfo=UTC), minutes)


@pytest.mark.parametrize(
    "text",
    ["2026-12-14T10:02:00Z", "2026-12-14T10:02:00+00:00", "2026-12-14T15:32:00+05:30", "2026-12-14T10:02:00"],
)
def test_parse_ts_variants(text):
    assert windows.parse_ts(text) == datetime(2026, 12, 14, 10, 2, tzinfo=UTC)


def test_iso_z_round_trip():
    ts = datetime(2026, 12, 14, 10, 2, tzinfo=UTC)
    assert windows.iso_z(ts) == "2026-12-14T10:02:00Z"
    assert windows.parse_ts(windows.iso_z(ts)) == ts


def test_now_is_aware():
    assert windows.now_utc().tzinfo is not None


def test_checksum_is_order_independent_and_sensitive():
    assert checksum_ids(["b", "a", "c"]) == checksum_ids(["c", "b", "a"])
    assert checksum_ids(["a", "b"]) != checksum_ids(["a", "b", "c"])
    assert checksum_ids([]) == checksum_ids(iter([]))


def test_idempotency_key_is_deterministic_and_timezone_normalised():
    s = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    e = s + timedelta(minutes=2)
    k = idempotency_key("m001", s, e)
    assert k == idempotency_key("m001", s.astimezone(IST), e.astimezone(IST))
    assert k != idempotency_key("m002", s, e)
    assert k != idempotency_key("m001", e, e + timedelta(minutes=2))
    with pytest.raises(ValueError):
        idempotency_key("m001", s.replace(tzinfo=None), e)
