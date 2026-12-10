"""Emergency stop: persistent, STOP-only from the app, resume only from the terminal."""

from datetime import datetime, timedelta, timezone

import control


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def test_no_file_means_not_halted(control_path):
    assert control.is_halted(control_path) is False


def test_halt_persists_and_resume_clears(control_path):
    control.halt("test", control.SOURCE_TERMINAL, control_path)
    assert control.is_halted(control_path)          # survives: re-read from disk
    state = control.resume(control_path)
    assert state["halted"] is False
    assert state["last_halt"]["reason"] == "test"
    assert control.is_halted(control_path) is False


def test_halt_is_idempotent(control_path):
    first = control.halt("first", control.SOURCE_APP, control_path)
    second = control.halt("second", control.SOURCE_TERMINAL, control_path)
    assert second["reason"] == "first"
    assert second["halted_at"] == first["halted_at"]


def test_app_stop_halts(control_path):
    outcome = control.handle_app_command(
        {"action": "stop", "timestamp": iso(datetime.now(timezone.utc))}, control_path)
    assert outcome == "halted"
    assert control.load(control_path)["source"] == control.SOURCE_APP


def test_app_cannot_start_or_resume(control_path):
    control.halt("x", control.SOURCE_APP, control_path)
    outcome = control.handle_app_command(
        {"action": "start", "timestamp": iso(datetime.now(timezone.utc))}, control_path)
    assert outcome == "ignored_unknown"
    assert control.is_halted(control_path)


def test_replayed_stop_from_before_resume_is_ignored(control_path):
    # Firebase replays the last command on every listener attach
    old = iso(datetime.now(timezone.utc) - timedelta(minutes=5))
    control.halt("app", control.SOURCE_APP, control_path)
    control.resume(control_path)
    assert control.handle_app_command({"action": "stop", "timestamp": old}, control_path) == "ignored_stale"
    assert control.is_halted(control_path) is False


def test_new_stop_after_resume_halts_again(control_path):
    control.resume(control_path)
    new = iso(datetime.now(timezone.utc) + timedelta(seconds=1))
    assert control.handle_app_command({"action": "stop", "timestamp": new}, control_path) == "halted"


def test_stop_pressed_while_bot_offline_applies_at_startup(control_path):
    # Never resumed: any STOP found at startup halts
    old = iso(datetime.now(timezone.utc) - timedelta(days=3))
    assert control.handle_app_command({"action": "stop", "timestamp": old}, control_path) == "halted"


def test_undated_stop_halts_unless_after_resume(control_path):
    assert control.handle_app_command({"action": "stop", "timestamp": "garbage"}, control_path) == "halted"
    control.resume(control_path)
    assert control.handle_app_command({"action": "stop"}, control_path) == "ignored_stale"
    assert control.is_halted(control_path) is False


def test_invalid_payloads_are_ignored(control_path):
    assert control.handle_app_command(None, control_path) == "ignored_invalid"
    assert control.handle_app_command("stop", control_path) == "ignored_invalid"
    assert control.is_halted(control_path) is False


def test_corrupt_state_file_fails_closed(control_path):
    control_path.write_text("{not json", encoding="utf-8")
    assert control.is_halted(control_path) is True
