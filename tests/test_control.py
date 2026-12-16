"""Manual stop (D22): STOP and START from the app or terminal, ordered by timestamp."""

import csv
from datetime import datetime, timedelta, timezone

import control
import trade_logger


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def now(**delta) -> str:
    return iso(datetime.now(timezone.utc) + timedelta(**delta))


def cmd(action: str, ts: str | None) -> dict:
    return {"action": action, "timestamp": ts} if ts is not None else {"action": action}


def test_no_file_means_not_halted(control_path):
    assert control.is_halted(control_path) is False


def test_halt_persists_and_resume_clears(control_path):
    control.halt("test", control.SOURCE_TERMINAL, control_path)
    assert control.is_halted(control_path)          # survives: re-read from disk
    state = control.resume(control.SOURCE_TERMINAL, control_path)
    assert state["halted"] is False
    assert state["last_halt"]["reason"] == "test"
    assert control.is_halted(control_path) is False


def test_halt_is_idempotent(control_path):
    first = control.halt("first", control.SOURCE_APP, control_path)
    second = control.halt("second", control.SOURCE_TERMINAL, control_path)
    assert second["reason"] == "first"
    assert second["halted_at"] == first["halted_at"]


def test_app_stop_then_start(control_path):
    assert control.handle_app_command(cmd("stop", now(seconds=-10)), control_path) == "halted"
    assert control.load(control_path)["source"] == control.SOURCE_APP
    assert control.handle_app_command(cmd("start", now(seconds=-5)), control_path) == "started"
    state = control.load(control_path)
    assert state["halted"] is False and state["resumed_by"] == control.SOURCE_APP


def test_start_and_stop_when_already_in_that_state(control_path):
    assert control.handle_app_command(cmd("start", now(seconds=-10)), control_path) == "already_running"
    control.handle_app_command(cmd("stop", now(seconds=-5)), control_path)
    assert control.handle_app_command(cmd("stop", now(seconds=-1)), control_path) == "already_halted"


def test_start_older_than_stop_is_ignored(control_path):
    control.handle_app_command(cmd("stop", now(seconds=-5)), control_path)
    assert control.handle_app_command(cmd("start", now(seconds=-60)), control_path) == "ignored_stale"
    assert control.is_halted(control_path)


def test_replayed_stop_after_terminal_resume_is_ignored(control_path):
    # Firebase replays the last command on every listener attach
    old = now(minutes=-5)
    assert control.handle_app_command(cmd("stop", old), control_path) == "halted"
    control.terminal_resume(control_path)
    assert control.handle_app_command(cmd("stop", old), control_path) == "ignored_stale"
    assert control.is_halted(control_path) is False


def test_replayed_start_after_terminal_halt_is_ignored(control_path):
    old = now(minutes=-5)
    control.handle_app_command(cmd("start", old), control_path)
    control.terminal_halt(control_path)
    assert control.handle_app_command(cmd("start", old), control_path) == "ignored_stale"
    assert control.is_halted(control_path)


def test_new_stop_after_resume_halts_again(control_path):
    control.terminal_resume(control_path)
    assert control.handle_app_command(cmd("stop", now(seconds=1)), control_path) == "halted"


def test_stop_pressed_while_bot_offline_applies_at_startup(control_path):
    assert control.handle_app_command(cmd("stop", now(days=-3)), control_path) == "halted"


def test_undated_stop_halts_only_if_nothing_came_before(control_path):
    assert control.handle_app_command(cmd("stop", "garbage"), control_path) == "halted"
    control.terminal_resume(control_path)
    assert control.handle_app_command(cmd("stop", None), control_path) == "ignored_stale"
    assert control.is_halted(control_path) is False


def test_undated_start_never_starts(control_path):
    control.halt("x", control.SOURCE_APP, control_path)
    assert control.handle_app_command(cmd("start", None), control_path) == "ignored_invalid"
    assert control.handle_app_command(cmd("start", "garbage"), control_path) == "ignored_invalid"
    assert control.is_halted(control_path)


def test_invalid_payloads_are_ignored(control_path):
    assert control.handle_app_command(None, control_path) == "ignored_invalid"
    assert control.handle_app_command("stop", control_path) == "ignored_invalid"
    assert control.handle_app_command(cmd("pause", now()), control_path) == "ignored_unknown"
    assert control.is_halted(control_path) is False


def test_corrupt_state_file_fails_closed(control_path):
    control_path.write_text("{not json", encoding="utf-8")
    assert control.is_halted(control_path) is True


def test_pre_d22_file_uses_resumed_at_for_ordering(control_path):
    # control.json written by the STOP-only version has resumed_at, no last_command_at
    control_path.write_text('{"halted": false, "resumed_at": "%s"}' % now(minutes=-1), encoding="utf-8")
    assert control.handle_app_command(cmd("stop", now(minutes=-2)), control_path) == "ignored_stale"
    assert control.handle_app_command(cmd("stop", now()), control_path) == "halted"


def test_every_command_is_logged_with_time(control_path):
    trade_logger.EVENTS_PATH.unlink(missing_ok=True)
    ts = now()
    control.handle_app_command(cmd("stop", ts), control_path)
    control.handle_app_command(cmd("stop", now(minutes=-10)), control_path)
    with trade_logger.EVENTS_PATH.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [(r["action"], r["source"], r["outcome"]) for r in rows] == [
        ("stop", "app", "halted"), ("stop", "app", "ignored_stale")]
    assert rows[0]["issued_at"] == ts and rows[0]["timestamp"]


def test_save_retries_while_windows_holds_control_json(tmp_path, monkeypatch):
    """[WinError 5] on the rename (2026-12-16): retry instead of losing the STOP/START."""
    from pathlib import Path
    real, calls = Path.replace, []

    def flaky(self, target):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(5, "Access is denied")
        return real(self, target)
    monkeypatch.setattr(Path, "replace", flaky)
    monkeypatch.setattr(control.time, "sleep", lambda s: None)
    path = tmp_path / "control.json"
    control._save({"halted": True}, path)
    assert len(calls) == 3 and '"halted": true' in path.read_text(encoding="utf-8")
