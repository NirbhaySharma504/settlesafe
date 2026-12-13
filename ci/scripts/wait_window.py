"""Wait for the next settlement window boundary and print it (the canary's SCOPE_END).

    SCOPE_END=$(python -m ci.scripts.wait_window --grace 15)
Prints e.g. 2026-12-14T10:02:00Z after sleeping until boundary + grace, so transactions of the
closing window are committed before the shadow and canary jobs read them.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime, timedelta


def next_boundary(now: datetime, window_minutes: int) -> datetime:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(UTC)
    minute_of_day = now.hour * 60 + now.minute
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        minutes=minute_of_day - minute_of_day % window_minutes)
    return start + timedelta(minutes=window_minutes)


def main(argv: list[str] | None = None, sleep=time.sleep, clock=lambda: datetime.now(UTC)) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window-minutes", type=int, default=2)
    ap.add_argument("--grace", type=float, default=15.0, help="seconds to wait after the boundary")
    ap.add_argument("--no-wait", action="store_true")
    args = ap.parse_args(argv)
    boundary = next_boundary(clock(), args.window_minutes)
    if not args.no_wait:
        delay = (boundary - clock()).total_seconds() + args.grace
        if delay > 0:
            print(f"waiting {delay:.0f}s for window boundary {boundary:%H:%M:%S}Z", file=sys.stderr)
            sleep(delay)
    print(boundary.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
