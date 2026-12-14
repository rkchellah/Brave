"""
servertime.py — MT5 timestamps are the broker's wall clock, not UTC.

MT5 stamps bars, ticks, deals and positions with the trade server's clock
written as if it were UTC. For RoboForex that clock is New York time + 7 h
(UTC+2 in winter, UTC+3 in US summer time): checked on the Pro and ECN demos
for bars (every week opens Monday 00:00 server time) and ticks (tick time −
now = +2 h in December 2026). Deal and position times are assumed to use the
same clock; the owner's 3 manual ECN trades are the check (compare a deal's
time with when it was placed).

Everything the bot stores or publishes is UTC (contract). Convert with
`to_utc` the moment a time comes out of MT5.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
NY_OFFSET_HOURS = 7


def to_utc(server_epoch: int | float) -> datetime:
    """An MT5 server timestamp → aware UTC datetime."""
    wall = datetime.fromtimestamp(int(server_epoch) - NY_OFFSET_HOURS * 3600, timezone.utc)
    return wall.replace(tzinfo=NEW_YORK).astimezone(timezone.utc)


def offset_hours(now: datetime) -> float:
    """Server clock − UTC at `now`, per the model (2 or 3)."""
    ny = now.astimezone(NEW_YORK)
    return NY_OFFSET_HOURS + ny.utcoffset().total_seconds() / 3600


def to_server_epoch(utc: datetime) -> int:
    """An aware UTC datetime → the server's epoch (for comparing with MT5 times)."""
    return int((utc + timedelta(hours=offset_hours(utc))).timestamp())


def clock_matches(tick_epoch: int, now: datetime, tolerance_min: int = 10) -> bool:
    """A fresh tick's server time should be now + the model's offset (weekends: ticks are old)."""
    return abs(tick_epoch - to_server_epoch(now)) <= tolerance_min * 60
