"""Guardrails (D16): daily loss, drawdown halt, loss streak, trades per hour, spread."""

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import guardrails as g
import guardrails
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


def test_no_command_clears_a_drawdown_halt():
    # D29.3: a drawdown halt ends the version; there is no clear function or CLI flag.
    import bot
    assert not hasattr(g, "clear_drawdown_halt")
    assert "--clear-drawdown-halt" not in (bot.__doc__ or "")


# ── Daily baseline rebuilt from deal history (D29.2) ───────────────────
def deal(profit=0.0, commission=0.0, swap=0.0, fee=0.0, type=0):
    return SimpleNamespace(profit=profit, commission=commission, swap=swap, fee=fee, type=type)


def test_rebuild_day_start_subtracts_todays_deals():
    deals = [deal(profit=-12.0, commission=-0.07), deal(profit=5.0, commission=-0.07, swap=-0.02)]
    balance, source = g.rebuild_day_start(993.0, deals, 0)
    assert balance == pytest.approx(993.0 + 12.0 + 0.07 - 5.0 + 0.07 + 0.02)
    assert source == "deal_history"


def test_rebuild_day_start_ignores_deposits_and_flags_open_positions():
    # MT5 DEAL_TYPE_BALANCE = 2: a deposit is not trading P/L
    balance, source = g.rebuild_day_start(1500.0, [deal(profit=500.0, type=2)], 2)
    assert balance == pytest.approx(1500.0)
    assert "2 position(s) open at 00:00" in source


def test_no_deals_today_baseline_is_the_balance():
    assert g.rebuild_day_start(100.0, [], 0) == (100.0, "deal_history")


def test_account_funded_today_is_not_zero(tmp_path, mt5, caplog):
    """ECN, 2026-12-14: $100 deposited today, no trades → baseline $100 (was 0.00)."""
    midnight = datetime(2026, 12, 14, tzinfo=timezone.utc)
    import servertime
    mt5.account_info = lambda: make_account(balance=100.0)
    mt5.history_deals_get = lambda a, b: [SimpleNamespace(
        time=servertime.to_server_epoch(midnight + timedelta(hours=7)), type=2, entry=0, position_id=0,
        profit=100.0, commission=0.0, swap=0.0, fee=0.0)]
    mt5.positions_get = lambda: []
    guards = g.Guardrails(TAG, path=tmp_path / "gr.json", trade_rows=lambda: [], day_start=g.day_start_from_mt5)
    with caplog.at_level(logging.INFO, logger=g.log.name):
        for minute in range(3):           # three readings in the same day
            guards.observe(acct(100), T0 + timedelta(minutes=minute))
    assert guards.state["daily"]["start_equity"] == pytest.approx(100.0)
    assert sum("starts at" in r.getMessage() for r in caplog.records) == 1, "computed and logged once a day"


def test_saved_zero_baseline_is_recomputed(tmp_path):
    path = tmp_path / "gr.json"
    path.write_text('{"daily": {"date": "2026-12-14", "start_equity": 0.0, "source": "deal_history"}}')
    guards = g.Guardrails(TAG, path=path, trade_rows=lambda: [], day_start=lambda m, n: (100.0, "deal_history"))
    guards.observe(acct(100), T0)
    assert guards.state["daily"]["start_equity"] == 100.0


def test_non_positive_rebuild_falls_back_to_equity(tmp_path):
    guards = g.Guardrails(TAG, path=tmp_path / "gr.json", trade_rows=lambda: [],
                          day_start=lambda m, n: (0.0, "deal_history"))
    guards.observe(acct(100), T0)
    assert guards.state["daily"]["start_equity"] == 100.0


def test_offline_at_midnight_uses_rebuilt_baseline(tmp_path):
    calls = []

    def history(midnight, now):
        calls.append((midnight, now))
        return 1050.0, "deal_history"

    guards = g.Guardrails(TAG, path=tmp_path / "gr.json", trade_rows=lambda: [], day_start=history)
    verdict = guards.check(acct(1018), T0)          # first reading at 10:00, equity 1018
    daily = guards.state["daily"]
    assert calls and calls[0][0] == datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert daily["start_equity"] == 1050.0 and daily["source"] == "deal_history"
    assert verdict.code == g.DAILY_LOSS             # (1050 - 1018) / 1050 = 3.05% >= 3%


def test_reading_at_midnight_does_not_rebuild(tmp_path):
    def history(midnight, now):
        raise AssertionError("must not be called inside the grace period")

    guards = g.Guardrails(TAG, path=tmp_path / "gr.json", trade_rows=lambda: [], day_start=history)
    guards.observe(acct(1000), datetime(2026, 12, 14, 0, 0, 30, tzinfo=timezone.utc))
    assert guards.state["daily"]["start_equity"] == 1000
    assert guards.state["daily"]["source"] == "first reading of the day"


def test_unreadable_history_falls_back_to_first_reading(tmp_path):
    def history(midnight, now):
        raise OSError("terminal busy")

    guards = g.Guardrails(TAG, path=tmp_path / "gr.json", trade_rows=lambda: [], day_start=history)
    guards.observe(acct(990), T0)
    assert guards.state["daily"]["start_equity"] == 990
    assert "deal history unavailable" in guards.state["daily"]["source"]


def test_day_start_from_mt5_finds_positions_across_midnight(mt5):
    midnight = datetime(2026, 12, 14, tzinfo=timezone.utc)
    import servertime
    ts = lambda h: servertime.to_server_epoch(midnight + timedelta(hours=h))   # MT5 times are server time
    mt5.account_info = lambda: make_account(balance=1000.0)
    mt5.history_deals_get = lambda a, b: [
        SimpleNamespace(time=ts(-1), entry=0, position_id=1, profit=0, commission=-0.03, swap=0, fee=0),
        SimpleNamespace(time=ts(1), entry=1, position_id=1, profit=4.0, commission=-0.03, swap=0, fee=0),
        SimpleNamespace(time=ts(2), entry=0, position_id=2, profit=0, commission=-0.03, swap=0, fee=0),
    ]
    mt5.positions_get = lambda: [SimpleNamespace(ticket=3, time=ts(-5))]
    balance, source = g.day_start_from_mt5(midnight, midnight + timedelta(hours=3))
    assert balance == pytest.approx(1000.0 - 4.0 + 0.03 + 0.03)   # the 23:00 deal is yesterday's
    assert "2 position(s)" in source                                 # #1 closed today, #3 still open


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


# ── D32: one per pair, cooldown ───────────────────────────────────────
def test_check_pair_rules(tmp_path):
    g = guardrails.Guardrails("T", path=tmp_path / "g.json", trade_rows=lambda: [])
    now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
    assert g.check_pair("EURUSD", 0, None, now).ok
    assert g.check_pair("EURUSD", 1, None, now).code == guardrails.PAIR_OPEN
    v = g.check_pair("EURUSD", 0, now - timedelta(minutes=14, seconds=59), now)
    assert v.code == guardrails.PAIR_COOLDOWN and "until 10:00" in v.reason
    assert g.check_pair("EURUSD", 0, now - timedelta(minutes=15), now).ok


def test_last_entry_from_log_uses_filled_rows_of_that_pair(tmp_path):
    rows = [
        {"symbol": "EURUSD", "outcome": "EXECUTED", "timestamp": "2026-12-14T09:50:00+00:00"},
        {"symbol": "EURUSD", "outcome": "RISK_FAIL", "timestamp": "2026-12-14T09:58:00+00:00"},
        {"symbol": "EURUSD", "outcome": "ORDER_PLACED", "timestamp": "2026-12-14T09:59:00+00:00"},
        {"symbol": "GBPUSD", "outcome": "EXECUTED", "timestamp": "2026-12-14T09:59:30+00:00"},
    ]
    g = guardrails.Guardrails("T", path=tmp_path / "g.json", trade_rows=lambda: rows)
    assert g.last_entry_from_log("EURUSD") == datetime(2026, 12, 14, 9, 50, tzinfo=timezone.utc)


def test_status_reports_pair_rules(tmp_path):
    from conftest import make_account
    g = guardrails.Guardrails("T", path=tmp_path / "g.json", trade_rows=lambda: [])
    s = g.status(make_account())
    assert s["max_positions_per_pair"] == 1 and s["cooldown_min"] == 15
