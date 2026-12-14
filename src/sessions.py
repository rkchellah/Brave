"""
sessions.py — the UK trading windows (D31), in Europe/London time.

    New entries only 08:00–12:00 and 13:00–17:00 UK, Monday to Friday.
    Every open trade is closed at 17:00 UK (D30), so nothing is held
    17:00–08:00 UK.

Europe/London handles GMT/BST. The guardrails' daily-loss day stays 00:00 UTC
(D31); only the windows are UK time. Pure functions: pass `now` (aware UTC).
On Windows, zoneinfo needs the `tzdata` package (requirements.txt).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")

WINDOWS: tuple[tuple[time, time, str], ...] = (
    (time(8, 0), time(12, 0), "UK morning"),
    (time(13, 0), time(17, 0), "UK afternoon"),
)
DAY_OPEN = time(8, 0)        # holding is allowed 08:00–17:00 UK (lunch included)
SESSION_CLOSE = time(17, 0)  # D30: everything closes here
HOURS_UK = "08:00–12:00 and 13:00–17:00"


def uk(now: datetime) -> datetime:
    return now.astimezone(UK)


def _utc(d, t: time) -> datetime:
    return datetime.combine(d, t, UK).astimezone(timezone.utc)


def current_window(now: datetime) -> tuple[str, datetime] | None:
    """(name, end as UTC) of the entry window open at `now`, or None."""
    local = uk(now)
    if local.weekday() >= 5:
        return None
    for start, end, name in WINDOWS:
        if start <= local.time() < end:
            return name, _utc(local.date(), end)
    return None


def in_entry_window(now: datetime) -> bool:
    return current_window(now) is not None


def next_open(now: datetime) -> datetime:
    """The next window start after `now` (UTC), skipping weekends."""
    local = uk(now)
    day = local.date()
    for _ in range(8):
        if day.weekday() < 5:
            for start, _end, _name in WINDOWS:
                at = _utc(day, start)
                if at > now:
                    return at
        day += timedelta(days=1)
    raise RuntimeError("no window in the next week")   # unreachable


def holding_allowed(now: datetime) -> bool:
    """False from 17:00 to 08:00 UK and at weekends: open trades must be closed (D30)."""
    local = uk(now)
    return local.weekday() < 5 and DAY_OPEN <= local.time() < SESSION_CLOSE


def session_status(now: datetime) -> dict:
    """The contract's bot_status.session node."""
    win = current_window(now)
    return {
        "open":      win is not None,
        "name":      win[0] if win else None,
        "until":     win[1].isoformat() if win else None,
        "next_open": None if win else next_open(now).isoformat(),
        "hours_uk":  HOURS_UK,
    }
