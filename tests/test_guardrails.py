"""Guardrails (D16): daily loss, drawdown halt, loss streak, trades per hour, spread."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import guardrails as g
from conftest import make_account

TAG = "TEST 1"
T0 = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)


def acct(equity):
    return make_account(equity=equity, balance=equity)


@pytest.fixture
def rows():
    return []


@pytest.fixture
def guards(tmp_path, rows):
    return g.Guardrails(TAG, path=tmp_path / "guardrails.json", trade_rows=lambda: rows)


def reopen(guards, rows):
    """A fresh instance on the same file — what a restart sees."""
    return g.Guardrails(TAG, path=guards.path, trade_rows=lambda: rows)


def trade(minutes_ago=0, pnl=None, closed_minutes_ago=None, strategy=TAG, outcome="EXECUTED"):
    r = {"timestamp": (T0 - timedelta(minutes=minutes_ago)).isoformat(),
         "strategy": strategy, "outcome": outcome, "pnl": "", "exit_time": ""}
    if pnl is not None:
        r["pnl"] = str(pnl)
        r["exit_time"] = (T0 - timedelta(minutes=closed_minutes_ago or 0)).isoformat()
    return r


# ── Daily loss: UTC day, baseline on disk ──────────────────────────────
def test_daily_loss_blocks_at_limit(guards):
    assert guards.check(acct(1000), T0).ok
    assert guards.check(acct(971), T0).ok                      # 2.9%
    v = guards.check(acct(970), T0)                            # 3.0%
    assert not v.ok and v.code == g.DAILY_LOSS


def test_daily_baseline_survives_restart(guards, rows):
    guards.check(acct(1000), T0)
    after_restart = reopen(guards, rows)
    v = after_restart.check(acct(965), T0 + timedelta(hours=1))
    assert v.code == g.DAILY_LOSS, "a restart must not reset the day's starting equity"


def test_daily_loss_lifts_at_utc_midnight(guards):
    guards.check(acct(1000), T0)
    assert guards.check(acct(960), T0).code == g.DAILY_LOSS
    next_day = datetime(2026, 12, 15, 0, 0, 5, tzinfo=timezone.utc)
    assert guards.check(acct(960), next_day).ok
    assert guards.state["daily"]["start_equity"] == 960


# ── Drawdown: persistent halt of the version ───────────────────────────
def test_drawdown_halts_version_and_persists(guards, rows):
    guards.observe(acct(1000), T0)
    guards.observe(acct(1100), T0)                             # new peak
    events = guards.observe(acct(990), T0)                     # 10% below 1100
    assert [e.code for e in events] == [g.DRAWDOWN_HALT]
    assert guards.check(acct(1100), T0 + timedelta(days=3)).code == g.DRAWDOWN_HALT, \
        "recovering equity does not lift the halt"
    assert reopen(guards, rows).check(acct(1100), T0).code == g.DRAWDOWN_HALT


def test_drawdown_halt_is_per_version(guards):
    guards.observe(acct(1000), T0)
    guards.observe(acct(800), T0)
    other = g.Guardrails("TEST 2", path=guards.path, trade_rows=lambda: [])
    # Next UTC day, so the (account-wide) daily loss limit is not what is tested
    assert other.check(acct(800), T0 + timedelta(days=1)).ok
    assert guards.check(acct(800), T0 + timedelta(days=1)).code == g.DRAWDOWN_HALT


def test_clear_drawdown_halt_restarts_peak(guards, rows):
    guards.observe(acct(1000), T0)
    guards.observe(acct(850), T0)
    cleared = g.clear_drawdown_halt(TAG, path=guards.path)
    assert cleared and cleared["peak_equity"] == 1000
    fresh = reopen(guards, rows)
    assert fresh.check(acct(850), T0 + timedelta(days=1)).ok
    assert fresh.state["versions"][TAG]["peak_equity"] == 850
    assert g.clear_drawdown_halt(TAG, path=guards.path) is None


# ── Loss streak ────────────────────────────────────────────────────────
def test_four_losses_in_a_row_pause_for_an_hour(guards, rows):
    rows += [trade(pnl=-1, closed_minutes_ago=m) for m in (40, 30, 20)]
    assert guards.check(acct(1000), T0).ok
    rows.append(trade(pnl=-1, closed_minutes_ago=10))
    v = guards.check(acct(1000), T0)
    assert v.code == g.LOSS_STREAK_PAUSE and "10:50" in v.reason   # last loss 09:50 + 60 min
    assert guards.check(acct(1000), T0 + timedelta(minutes=49)).code == g.LOSS_STREAK_PAUSE
    assert guards.check(acct(1000), T0 + timedelta(minutes=51)).ok


def test_streak_restarts_after_a_pause(guards, rows):
    rows += [trade(pnl=-1, closed_minutes_ago=m) for m in (40, 30, 20, 10)]
    guards.check(acct(1000), T0)
    later = T0 + timedelta(minutes=55)
    rows.append(trade(pnl=-1, closed_minutes_ago=-52))           # a 5th loss after the pause
    assert guards.check(acct(1000), later).ok
    assert guards.status(acct(1000), later)["losses_in_a_row"] == 1


def test_a_win_breaks_the_streak(guards, rows):
    rows += [trade(pnl=-1, closed_minutes_ago=50), trade(pnl=-1, closed_minutes_ago=40),
             trade(pnl=2, closed_minutes_ago=30),
             trade(pnl=-1, closed_minutes_ago=20), trade(pnl=-1, closed_minutes_ago=10)]
    assert guards.check(acct(1000), T0).ok


def test_other_versions_do_not_count(guards, rows):
    rows += [trade(pnl=-1, closed_minutes_ago=m, strategy="OLD 0") for m in (40, 30, 20, 10)]
    assert guards.check(acct(1000), T0).ok


# ── Trades per hour (rolling) ──────────────────────────────────────────
def test_six_trades_in_sixty_minutes_block(guards, rows):
    rows += [trade(minutes_ago=m) for m in (55, 45, 35, 25, 15)]
    rows.append(trade(minutes_ago=5, outcome="RISK_FAIL"))      # blocked setups don't count
    assert guards.check(acct(1000), T0).ok
    rows.append(trade(minutes_ago=1))
    v = guards.check(acct(1000), T0)
    assert v.code == g.HOURLY_LIMIT and "10:05" in v.reason      # oldest 09:05 + 60 min
    assert guards.check(acct(1000), T0 + timedelta(minutes=6)).ok


# ── Fail closed ────────────────────────────────────────────────────────
def test_unreadable_state_file_blocks_and_is_left_alone(tmp_path):
    path = tmp_path / "guardrails.json"
    path.write_text("{oops", encoding="utf-8")
    guards = g.Guardrails(TAG, path=path, trade_rows=lambda: [])
    assert guards.check(acct(1000), T0).code == g.STATE_UNREADABLE
    guards.observe(acct(1000), T0)
    assert path.read_text(encoding="utf-8") == "{oops", "it may hold a drawdown halt"


def test_unreadable_trade_log_blocks(tmp_path):
    guards = g.Guardrails(TAG, path=tmp_path / "g.json", trade_rows=lambda: None)
    assert guards.check(acct(1000), T0).code == g.TRADE_LOG_UNREADABLE


def test_no_account_blocks(guards):
    assert guards.check(None, T0).code == g.NO_ACCOUNT


def test_status_reports_counters(guards, rows):
    rows += [trade(minutes_ago=10), trade(pnl=-1, closed_minutes_ago=5)]
    guards.observe(acct(1000), T0)
    s = guards.status(acct(990), T0)
    assert s["trades_this_hour"] == 2
    assert s["losses_in_a_row"] == 1
    assert s["daily_loss_pct"] == pytest.approx(0.01)
    assert s["drawdown_pct"] == pytest.approx(0.01)
    assert s["blocked"] is False


# ── Spread ─────────────────────────────────────────────────────────────
EURUSD = SimpleNamespace(point=0.00001, digits=5)
USDJPY = SimpleNamespace(point=0.001, digits=3)


def tick(bid, ask):
    return SimpleNamespace(bid=bid, ask=ask)


def test_spread_within_cap_passes():
    ok, reason, pips = g.spread_check(EURUSD, tick(1.10000, 1.10012), "BUY", 1.10200)
    assert ok and pips == pytest.approx(1.2)


def test_spread_above_cap_fails():
    ok, reason, pips = g.spread_check(EURUSD, tick(1.10000, 1.10016), "BUY", 1.10200)
    assert not ok and "1.6 pips" in reason


def test_spread_cap_on_a_jpy_pair():
    assert g.spread_check(USDJPY, tick(150.000, 150.015), "SELL", 149.800)[0]
    assert not g.spread_check(USDJPY, tick(150.000, 150.016), "SELL", 149.800)[0]


def test_tp_must_be_four_spreads_away():
    # 1.0-pip spread → TP must be at least 4.0 pips from the entry side
    assert g.spread_check(EURUSD, tick(1.10000, 1.10010), "BUY", 1.10050)[0]       # 4.0 pips
    ok, reason, _ = g.spread_check(EURUSD, tick(1.10000, 1.10010), "BUY", 1.10049)
    assert not ok and "4x" in reason
    assert not g.spread_check(EURUSD, tick(1.10000, 1.10010), "SELL", 1.09961)[0]  # 3.9 pips


def test_no_quote_fails():
    assert not g.spread_check(EURUSD, None, "BUY", 1.1)[0]
    assert not g.spread_check(EURUSD, tick(0, 1.1), "BUY", 1.2)[0]
