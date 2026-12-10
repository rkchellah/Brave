"""
control.py — the emergency stop. Persistent, one-way from the app.

v4 has no human in the trading loop. The phone app's only control is STOP.
Stopping must therefore be:

    * persistent   saved to logs/control.json, so a restart stays stopped
    * one-way      the app can halt, never resume; resuming is a deliberate act
                   on the MT5 machine: `python src/bot.py --resume`
    * narrow       a halt blocks NEW trades only. Open positions keep their
                   SL/TP, and the bot keeps reconciling exits and reporting
                   status, so the dashboard and the trade log stay correct.

Firebase replays the last value of `commands` whenever the listener attaches,
so the same STOP is delivered again at every startup. A command is acted on
only if its timestamp is newer than the last resume — an old STOP cannot
re-halt a bot the operator has resumed, while a STOP pressed while the bot
was offline still takes effect when it starts.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from config import LOG_DIR

log = logging.getLogger(__name__)

CONTROL_PATH = Path(LOG_DIR) / "control.json"

# Who can halt. Only the terminal can resume.
SOURCE_APP      = "app"
SOURCE_TERMINAL = "terminal"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(value) -> datetime | None:
    """ISO-8601 → aware UTC datetime; None if unparseable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def load(path: Path | None = None) -> dict:
    """Current control state. A missing file means: not halted."""
    path = path or CONTROL_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
        log.error(f"control: {path.name} is not an object — treating as HALTED")
    except FileNotFoundError:
        return {"halted": False}
    except (OSError, ValueError) as e:
        log.error(f"control: could not read {path.name} ({e}) — treating as HALTED")
    # Unreadable state: fail closed. A corrupt file must not silently resume trading.
    return {"halted": True, "reason": "control.json unreadable", "source": SOURCE_TERMINAL}


def is_halted(path: Path | None = None) -> bool:
    return bool(load(path).get("halted"))


def halt(reason: str, source: str, path: Path | None = None) -> dict:
    """Halt new trades. Idempotent: an existing halt keeps its original reason/time."""
    path = path or CONTROL_PATH
    state = load(path)
    if state.get("halted"):
        return state
    state = {**state, "halted": True, "reason": reason, "source": source, "halted_at": _now()}
    _save(state, path)
    log.warning(f"control: HALTED by {source} — {reason}")
    return state


def resume(path: Path | None = None) -> dict:
    """Clear a halt. Terminal-only; also marks every earlier app command as handled."""
    path = path or CONTROL_PATH
    state = {"halted": False, "resumed_at": _now(), "last_halt": {
        k: v for k, v in load(path).items() if k in ("reason", "source", "halted_at")
    }}
    _save(state, path)
    log.info("control: resumed from terminal")
    return state


def handle_app_command(command, path: Path | None = None) -> str:
    """
    Apply a `commands` value written by the app.

    Returns what happened: "halted", "ignored_stale", "ignored_unknown",
    "ignored_invalid". Only {"action": "stop", "timestamp": <ISO>} halts.
    """
    if not isinstance(command, dict):
        return "ignored_invalid"
    action = str(command.get("action", "")).strip().lower()
    if action != "stop":
        if action:
            log.warning(f"control: app command '{action}' ignored — the app can only STOP")
        return "ignored_unknown"

    issued  = _parse_ts(command.get("timestamp"))
    resumed = _parse_ts(load(path).get("resumed_at"))
    if issued is None:
        if resumed is not None:
            # Undatable and replayed on every start: halting on it would undo
            # every --resume. Firebase rules require a string timestamp, so
            # this only happens with a malformed write.
            log.error("control: STOP without a readable timestamp, received after a resume — "
                      "ignored; press STOP in the app again to halt")
            return "ignored_stale"
        # Never resumed: a STOP we cannot date is still a STOP. Halting wrongly
        # is recoverable (--resume); trading wrongly is not.
        log.warning("control: STOP without a readable timestamp — halting anyway")
    elif resumed is not None and issued <= resumed:
        return "ignored_stale"

    halt("emergency STOP from app", SOURCE_APP, path)
    return "halted"


def _save(state: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="control_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, sort_keys=True)
        Path(tmp).replace(path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
