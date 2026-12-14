"""
BraveBot runtime: demo-only startup, STOP/START, and guardrail reporting.
BraveBot.__init__ connects to MT5 and Firebase, so these tests build an
instance without it and stub the collaborators.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import bot as bot_module
import control
import guardrails
from bot import BraveBot
from conftest import make_account
from safety import LiveAccountError


@pytest.fixture(autouse=True)
def clean_control_state():
    control.CONTROL_PATH.unlink(missing_ok=True)
    yield
    control.CONTROL_PATH.unlink(missing_ok=True)


@pytest.fixture
def bot(monkeypatch, tmp_path):
    b = object.__new__(BraveBot)
    b.firebase_enabled    = False
    b.halted              = False
    b._control_checked_at = 0.0
    b._guard_code         = None
    b._last_news_publish  = 0.0
    b.guardrails          = guardrails.Guardrails("TEST 1", path=tmp_path / "guardrails.json",
                                                  trade_rows=lambda: [])
    b.last_health_check   = datetime.now()
    b._mt5_credentials    = (12345678, "pw", "Demo-Server", "environment")
    b.calls   = []
    b.alerts  = []
    b.status  = {}
    monkeypatch.setattr(b, "_push_alert", lambda payload: b.alerts.append(payload), raising=False)
    monkeypatch.setattr(b, "_update_status", lambda data: b.status.update(data), raising=False)
    return b


def stub_loop_parts(b, monkeypatch):
    for name in ("_update_fast_status", "_reconcile_closed_trades", "_refresh_universe", "_run_cycle",
                 "_run_exits", "_manage_orders",
                 "_observe_equity", "_publish_news", "_watch_guardrails"):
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


def test_no_entry_cycle_outside_uk_window(bot, mt5, monkeypatch):
    mt5.account_info = lambda: make_account()
    monkeypatch.setattr(bot_module.sessions, "in_entry_window", lambda now: False)
    monkeypatch.setattr(bot, "_open_markets", lambda: pytest.fail("must not look for markets"), raising=False)
    bot._run_cycle()
    assert bot.status["trading_active"] is False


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
    assert "_run_exits" in bot.calls, "the exit manager must run while STOPPED (D22, D30)"
    assert "_manage_orders" in bot.calls, "pending orders must be managed (cancelled) while STOPPED"
    assert "_update_fast_status" in bot.calls
    assert "_watch_guardrails" in bot.calls, "guardrail status must still be published while stopped"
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
def _cmd(action, seconds=0):
    ts = (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
    return SimpleNamespace(data={"action": action, "timestamp": ts})


def test_app_stop_halts_and_alerts(bot):
    bot._handle_command(_cmd("stop"))
    assert bot.halted is True
    assert control.is_halted()
    assert bot.alerts and bot.alerts[-1]["alert_type"] == "EMERGENCY_STOP"


def test_app_start_clears_manual_stop(bot):
    bot._handle_command(_cmd("stop", -10))
    bot._handle_command(_cmd("start", -5))
    assert bot.halted is False
    assert not control.is_halted()
    assert bot.alerts[-1]["alert_type"] == "APP_START"


def test_app_start_does_not_clear_a_guardrail_halt(bot, mt5):
    # Drawdown halt: peak 1000, equity 890 → 11% ≥ 10%
    bot.guardrails.observe(make_account(equity=1000.0))
    bot.guardrails.observe(make_account(equity=890.0))
    mt5.account_info = lambda: make_account(equity=890.0)
    bot._watch_guardrails()
    assert bot._guard_code == guardrails.DRAWDOWN_HALT

    bot._handle_command(_cmd("stop", -10))
    bot._handle_command(_cmd("start", -5))
    assert bot.halted is False                       # the manual stop is gone ...
    assert not bot.guardrails.check(make_account(equity=890.0)).ok   # ... the halt is not
    assert "still blocks" in bot.alerts[-1]["error"]


# ── Guardrails: reported on change, never latched into the manual stop ──
def test_guardrail_change_is_alerted_once_and_cleared(bot, mt5, monkeypatch):
    verdict = {"v": guardrails.Verdict(False, guardrails.DAILY_LOSS, "limit")}
    monkeypatch.setattr(bot.guardrails, "check", lambda acc, now=None: verdict["v"])
    mt5.account_info = lambda: make_account()

    bot._watch_guardrails()
    bot._watch_guardrails()
    assert [a["alert_type"] for a in bot.alerts] == ["GUARDRAIL"], "alert once, not once per bar"
    assert bot.status["paused_reason"] == guardrails.DAILY_LOSS
    assert bot.halted is False, "a guardrail must not become a manual stop"

    verdict["v"] = guardrails.OK     # next UTC day
    bot._watch_guardrails()
    assert bot.alerts[-1]["alert_type"] == "GUARDRAIL_CLEARED"
    assert bot.status["paused_reason"] is None
