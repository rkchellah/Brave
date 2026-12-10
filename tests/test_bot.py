"""
BraveBot runtime: demo-only startup, emergency halt, and the non-latching
daily loss gate. BraveBot.__init__ connects to MT5 and Firebase, so these
tests build an instance without it and stub the collaborators.
"""

from datetime import datetime
from types import SimpleNamespace

import pytest

import bot as bot_module
import control
from bot import BraveBot
from conftest import make_account
from safety import LiveAccountError


@pytest.fixture(autouse=True)
def clean_control_state():
    control.CONTROL_PATH.unlink(missing_ok=True)
    yield
    control.CONTROL_PATH.unlink(missing_ok=True)


@pytest.fixture
def bot(monkeypatch):
    b = object.__new__(BraveBot)
    b.firebase_enabled    = False
    b.halted              = False
    b._control_checked_at = 0.0
    b._loss_limit_alerted = None
    b.last_health_check   = datetime.now()
    b._mt5_credentials    = (12345678, "pw", "Demo-Server", "environment")
    b.calls   = []
    b.alerts  = []
    b.status  = {}
    monkeypatch.setattr(b, "_push_alert", lambda payload: b.alerts.append(payload), raising=False)
    monkeypatch.setattr(b, "_update_status", lambda data: b.status.update(data), raising=False)
    return b


def stub_loop_parts(b, monkeypatch):
    for name in ("_update_fast_status", "_reconcile_closed_trades", "_refresh_universe", "_run_cycle"):
        monkeypatch.setattr(b, name, (lambda n: lambda *a, **k: b.calls.append(n))(name), raising=False)


# ── Demo-only startup ─────────────────────────────────────────────────
@pytest.mark.parametrize("mode", [1, 2])
def test_startup_refuses_non_demo_account_without_retrying(bot, mt5, monkeypatch, mode):
    logins, shutdowns = [], []
    mt5.initialize = lambda: True
    mt5.login = lambda *a, **k: logins.append(1) or True
    mt5.account_info = lambda: make_account(mode=mode)
    mt5.shutdown = lambda: shutdowns.append(1)
    monkeypatch.setattr(bot_module.time_module, "sleep", lambda s: None)

    with pytest.raises(LiveAccountError):
        bot._init_mt5()
    assert len(logins) == 1, "a non-demo account must not be retried"
    assert shutdowns, "the terminal connection must be closed"


def test_startup_accepts_demo_account(bot, mt5):
    mt5.initialize = lambda: True
    mt5.login = lambda *a, **k: True
    mt5.account_info = lambda: make_account(mode=0)
    assert bot._init_mt5() is True


def test_cycle_stops_bot_if_account_switched_to_live(bot, mt5):
    mt5.account_info = lambda: make_account(mode=2)
    with pytest.raises(LiveAccountError):
        bot._run_cycle()


# ── Main loop: halt blocks new trades only ────────────────────────────
def test_halted_tick_skips_cycle_but_keeps_monitoring(bot, monkeypatch):
    stub_loop_parts(bot, monkeypatch)
    control.halt("test", control.SOURCE_TERMINAL)
    bot._tick(now_ts=100.0, next_bar=50.0)
    assert bot.halted is True
    assert "_run_cycle" not in bot.calls
    assert "_reconcile_closed_trades" in bot.calls, "exits must still be reconciled while halted"
    assert "_update_fast_status" in bot.calls
    assert bot.status["is_running"] is False and bot.status["halted"] is True


def test_running_tick_runs_cycle(bot, monkeypatch):
    stub_loop_parts(bot, monkeypatch)
    bot._tick(now_ts=100.0, next_bar=50.0)
    assert "_run_cycle" in bot.calls


def test_tick_before_bar_close_does_not_evaluate(bot, monkeypatch):
    stub_loop_parts(bot, monkeypatch)
    assert bot._tick(now_ts=10.0, next_bar=50.0) == 50.0
    assert "_run_cycle" not in bot.calls


def test_cli_resume_reaches_running_bot(bot, monkeypatch):
    stub_loop_parts(bot, monkeypatch)
    control.halt("test", control.SOURCE_TERMINAL)
    bot._tick(now_ts=100.0, next_bar=50.0)
    control.resume()
    bot._control_checked_at = 0.0   # skip the 5 s reload throttle
    bot._tick(now_ts=200.0, next_bar=150.0)
    assert bot.halted is False
    assert "_run_cycle" in bot.calls


def test_live_account_error_escapes_tick(bot, monkeypatch):
    stub_loop_parts(bot, monkeypatch)
    def boom():
        raise LiveAccountError("live")
    monkeypatch.setattr(bot, "_run_cycle", boom)
    with pytest.raises(LiveAccountError):
        bot._tick(now_ts=100.0, next_bar=50.0)


def test_other_cycle_errors_are_contained(bot, monkeypatch):
    stub_loop_parts(bot, monkeypatch)
    def boom():
        raise ValueError("bad symbol")
    monkeypatch.setattr(bot, "_run_cycle", boom)
    bot._tick(now_ts=100.0, next_bar=50.0)   # does not raise


def test_startup_is_not_paused_by_a_previous_shutdown(monkeypatch):
    # Pre-v4 bug: shutdown wrote is_running=False to Firebase and the next start
    # read it back as "paused". Halt state now comes only from control.json.
    assert control.is_halted() is False


# ── App command ───────────────────────────────────────────────────────
def test_app_stop_halts_and_alerts(bot):
    bot._handle_command(SimpleNamespace(data={"action": "stop",
                                              "timestamp": datetime.now().astimezone().isoformat()}))
    assert bot.halted is True
    assert control.is_halted()
    assert bot.alerts and bot.alerts[-1]["alert_type"] == "EMERGENCY_STOP"


def test_app_start_is_ignored(bot):
    control.halt("test", control.SOURCE_TERMINAL)
    bot.halted = True
    bot._handle_command(SimpleNamespace(data={"action": "start",
                                              "timestamp": datetime.now().astimezone().isoformat()}))
    assert control.is_halted()


# ── Daily loss limit: a gate, not a latch ─────────────────────────────
def test_daily_loss_limit_does_not_latch(bot, mt5, monkeypatch):
    mt5.account_info = lambda: make_account(mode=0)
    hit = {"value": True}
    monkeypatch.setattr(bot_module, "daily_loss_limit_hit", lambda acc, pct: (hit["value"], "limit"))
    monkeypatch.setattr(bot_module, "session_metrics", lambda acc: (-50.0, -5.0))

    assert bot._daily_loss_limit_hit() is True
    assert bot._daily_loss_limit_hit() is True
    assert len(bot.alerts) == 1, "alert once per day, not once per bar"
    assert bot.halted is False, "the daily limit must not become an emergency halt"

    hit["value"] = False   # new day: risk session rolled over
    assert bot._daily_loss_limit_hit() is False
