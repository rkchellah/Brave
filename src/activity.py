"""
activity.py — the bot's event feed, kept locally first.

Every event the app's Activity screen shows (contract: activity/{push_id}) is
appended here as one JSON line in logs/<account>/activity.jsonl, with `type`
and `at` (ISO UTC). The publisher (step 9) pushes lines it has not sent yet
and remembers how far it got, so nothing is lost while Firebase is down.
The local file is the record; Firebase keeps the last 7 days.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from config import LOG_DIR

log = logging.getLogger(__name__)

ACTIVITY_PATH = Path(LOG_DIR) / "activity.jsonl"

TYPES = ("trade_opened", "trade_closed", "trade_failed", "order_placed", "order_cancelled",
         "setup_blocked", "guardrail_on", "guardrail_off", "control", "system")


def emit(event_type: str, path: Path | None = None, now: datetime | None = None, **fields) -> dict:
    """Append one event. Never raises: a full disk must not stop trading logic."""
    if event_type not in TYPES:
        raise ValueError(f"unknown activity type {event_type!r}")
    event = {"type": event_type, "at": (now or datetime.now(timezone.utc)).isoformat(), **fields}
    path = path or ACTIVITY_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, default=str) + "\n")
    except OSError as e:
        log.error(f"activity: could not write {path.name} ({e})")
    return event


def read_from(offset: int, path: Path | None = None) -> tuple[list[dict], int]:
    """Events written after byte `offset`, and the new offset. Skips a torn last line."""
    path = path or ACTIVITY_PATH
    try:
        with path.open("rb") as f:
            f.seek(offset)
            data = f.read()
    except FileNotFoundError:
        return [], 0
    events, used = [], 0
    for line in data.split(b"\n")[:-1]:          # the part after the last newline is incomplete
        used += len(line) + 1
        try:
            events.append(json.loads(line.decode("utf-8")))
        except ValueError:
            log.error("activity: skipped an unreadable line")
    return events, offset + used
