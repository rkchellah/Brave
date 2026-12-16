"""
sessions.py — the UK trading windows (D31), in Europe/London time.

    New orders are placed only 08:00–12:00 and 13:00–17:00 UK, Monday to
    Friday (D31). A pending order stays until it fills, whatever the
    session, and a filled trade runs to its stop or target (owner,
    2026-12-16, D42). The only time cut is the weekend: Friday 17:00 UK
    every pending order is cancelled and every open trade closed (D42
    interim, from D30's 17:00 close, until the owner decides).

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
SESSION_CLOSE = time(17, 0)  # D42: Friday at this time everything closes for the weekend
WEEK_CLOSE_DAY = 4           # Friday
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
    """False from Friday 17:00 UK to Monday 00:00 UK: open trades close, pending orders go (D42)."""
    local = uk(now)
    if local.weekday() < WEEK_CLOSE_DAY:
        return True
    return local.weekday() == WEEK_CLOSE_DAY and local.time() < SESSION_CLOSE


def week_close(now: datetime) -> datetime:
    """The next Friday 17:00 UK (as UTC) at or after `now`."""
    local = uk(now)
    day = local.date() + timedelta(days=(WEEK_CLOSE_DAY - local.weekday()) % 7)
    at = _utc(day, SESSION_CLOSE)
    return at if at > now else _utc(day + timedelta(days=7), SESSION_CLOSE)


def session_label(now: datetime) -> str:
    """Where a fill happened: the D31 window name, or "Outside UK windows" (the fill time is stored too)."""
    win = current_window(now)
    return win[0] if win else "Outside UK windows"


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
