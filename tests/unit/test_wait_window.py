from datetime import UTC, datetime

import pytest

from ci.scripts.wait_window import main, next_boundary


@pytest.mark.parametrize(
    ("now", "boundary"),
    [("10:00:00", "10:02:00"), ("10:01:59", "10:02:00"), ("10:02:00", "10:04:00"), ("23:59:10", "00:00:00")],
)
def test_next_boundary(now, boundary):
    h, m, s = map(int, now.split(":"))
    b = next_boundary(datetime(2026, 12, 14, h, m, s, tzinfo=UTC), 2)
    assert b.strftime("%H:%M:%S") == boundary and b > datetime(2026, 12, 14, h, m, s, tzinfo=UTC)


def test_naive_rejected():
    with pytest.raises(ValueError):
        next_boundary(datetime(2026, 12, 14, 10, 0), 2)


def test_main_sleeps_until_boundary_plus_grace(capsys):
    slept = []
    now = datetime(2026, 12, 14, 10, 1, 30, tzinfo=UTC)
    main(["--grace", "15"], sleep=slept.append, clock=lambda: now)
    assert slept == [45.0]
    assert capsys.readouterr().out.strip() == "2026-12-14T10:02:00Z"
