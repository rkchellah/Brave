"""
control.py — the manual stop. STOP and START from the app (D22), or the terminal.

    * persistent   saved to logs/control.json, so a restart stays stopped
    * narrow       a stop blocks NEW trades only. Open positions keep their
                   SL/TP, and the bot keeps reconciling exits and reporting
                   status (and, from step 7, running the exit rules).
    * manual only  this file holds the operator's stop and nothing else. The
                   guardrail halts (daily loss, drawdown) live in guardrails.py,
                   so START here can never clear them.

Ordering. Firebase keeps only the last `commands` value and replays it every
time the listener attaches, so the same command arrives again at each start
and after reconnects. A command is acted on only if its timestamp is newer
than the last command handled from either side (`last_command_at`):

    * a STOP replayed after the operator resumed on the PC does nothing
    * a START replayed after a later --halt on the PC does nothing
    * a STOP pressed while the bot was offline still takes effect at startup

Known limit: app timestamps come from the phone's clock, terminal ones from
the PC's. If the clocks disagree by more than the gap between a terminal
action and an app command, the app command can be ignored as stale.

Every command, acted on or ignored, is written to logs/events.csv.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from config import LOG_DIR
from trade_logger import log_event

log = logging.getLogger(__name__)

CONTROL_PATH = Path(LOG_DIR) / "control.json"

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
    """Current control state. A missing file means: not stopped."""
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


def _last_command_at(state: dict) -> datetime | None:
    # Files written before D22 only have resumed_at
    return _parse_ts(state.get("last_command_at")) or _parse_ts(state.get("resumed_at"))


def halt(reason: str, source: str, path: Path | None = None,
         issued_at: str | None = None) -> dict:
    """Stop new trades. An existing stop keeps its original reason and time."""
    path  = path or CONTROL_PATH
    state = load(path)
    stamp = issued_at or _now()
    if state.get("halted"):
        if source == SOURCE_TERMINAL or issued_at:
            _save({**state, "last_command_at": stamp}, path)
        return state
    state = {**state, "halted": True, "reason": reason, "source": source,
             "halted_at": _now(), "last_command_at": stamp}
    _save(state, path)
    log.warning(f"control: STOPPED by {source} — {reason}")
    return state


def resume(source: str = SOURCE_TERMINAL, path: Path | None = None,
           issued_at: str | None = None) -> dict:
    """Clear the manual stop. Guardrail halts are not touched (they live elsewhere)."""
    path   = path or CONTROL_PATH
    before = load(path)
    state  = {
        "halted":          False,
        "resumed_at":      _now(),
        "resumed_by":      source,
        "last_command_at": issued_at or _now(),
        "last_halt":       {k: v for k, v in before.items() if k in ("reason", "source", "halted_at")}
                           if before.get("halted") else before.get("last_halt", {}),
    }
    _save(state, path)
    log.info(f"control: started by {source}")
    return state


def terminal_halt(path: Path | None = None) -> dict:
    state = halt("stop from terminal", SOURCE_TERMINAL, path)
    log_event("control", "stop", SOURCE_TERMINAL, "halted")
    return state


def terminal_resume(path: Path | None = None) -> dict:
    before = load(path)
    state  = resume(SOURCE_TERMINAL, path)
    log_event("control", "start", SOURCE_TERMINAL,
              "resumed" if before.get("halted") else "was not stopped")
    return state


def handle_app_command(command, path: Path | None = None) -> str:
    """
    Apply a `commands` value written by the app: {"action": "stop"|"start",
    "timestamp": <ISO>}.

    Returns "halted", "started", "already_halted", "already_running",
    "ignored_stale", "ignored_unknown" or "ignored_invalid".
    """
    outcome, action, ts = _decide(command, path)
    log_event("control", action or "?", SOURCE_APP, outcome,
              issued_at=ts if isinstance(ts, str) else "")
    if isinstance(ts, str) and action:
        _record_last_command(action, ts, outcome, path or CONTROL_PATH)
    return outcome


def _record_last_command(action: str, issued_at: str, outcome: str, path: Path) -> None:
    """
    The app shows "sending…" until bot_status.control.last_command.issued_at
    equals the timestamp it wrote, so the app's string is kept exactly as sent.
    """
    state = load(path)
    state["last_command"] = {"action": action, "issued_at": issued_at, "outcome": outcome,
                             "handled_at": _now()}
    _save(state, path)


def _decide(command, path: Path | None) -> tuple[str, str, object]:
    if not isinstance(command, dict):
        return "ignored_invalid", "", None
    action = str(command.get("action", "")).strip().lower()
    ts     = command.get("timestamp")
    if action not in ("stop", "start"):
        if action:
            log.warning(f"control: unknown app command '{action}' ignored")
        return "ignored_unknown", action, ts

    state  = load(path)
    issued = _parse_ts(ts)
    last   = _last_command_at(state)

    if issued is None:
        if action == "start":
            # Starting is never done on a command we cannot order
            log.error("control: START without a readable timestamp — ignored")
            return "ignored_invalid", action, ts
        if last is not None:
            # Undatable and replayed on every start: halting on it would undo
            # every later START. Firebase rules require a string timestamp.
            log.error("control: STOP without a readable timestamp, after an earlier command — "
                      "ignored; press STOP in the app again")
            return "ignored_stale", action, ts
        # Never commanded before: a STOP we cannot date is still a STOP.
        # Stopping wrongly is recoverable; trading wrongly is not.
        log.warning("control: STOP without a readable timestamp — stopping anyway")
        halt("STOP from app", SOURCE_APP, path)
        return "halted", action, ts

    if last is not None and issued <= last:
        return "ignored_stale", action, ts

    if action == "stop":
        was = bool(state.get("halted"))
        halt("STOP from app", SOURCE_APP, path, issued_at=issued.isoformat())
        return ("already_halted" if was else "halted"), action, ts

    was = bool(state.get("halted"))
    resume(SOURCE_APP, path, issued_at=issued.isoformat())
    return ("started" if was else "already_running"), action, ts


def _replace(src: Path, dst: Path, tries: int = 20, wait: float = 0.05) -> None:
    """
    Windows refuses a rename onto a file another process has open at that
    instant ([WinError 5] Access is denied; seen 2026-12-16 when the app's
    command and a CLI/second reader touched control.json together). Retry
    for up to a second before giving up.
    """
    for attempt in range(tries):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(wait)


def _save(state: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="control_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, sort_keys=True)
        _replace(Path(tmp), path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
