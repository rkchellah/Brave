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
def activity_file(tmp_path, monkeypatch):
    import activity
    path = tmp_path / "activity.jsonl"
    monkeypatch.setattr(activity, "ACTIVITY_PATH", path)
    return path


def events(path):
    import activity
    return activity.read_from(0, path)[0]


@pytest.fixture(autouse=True)
def clean_control_state():
    control.CONTROL_PATH.unlink(missing_ok=True)
    yield
    control.CONTROL_PATH.unlink(missing_ok=True)


@pytest.fixture
def bot(monkeypatch, tmp_path):
    b = object.__new__(BraveBot)
    b.firebase_enabled    = False
    b._stopping           = False
    b._command_listener   = None
    b._instance_lock      = None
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
                 "_run_exits", "_manage_orders", "_check_midnight",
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


def test_app_stop_halts_and_records_activity(bot, activity_file):
    cmd = _cmd("stop")
    bot._handle_command(cmd)
    assert bot.halted is True
    assert control.is_halted()
    ev = events(activity_file)[-1]
    assert ev["type"] == "control" and ev["action"] == "stop" and ev["source"] == "app"
    assert ev["outcome"] == "halted" and ev["issued_at"] == cmd.data["timestamp"]
    # the app's "sending…" ends when issued_at matches the string it wrote, verbatim
    assert control.load()["last_command"]["issued_at"] == cmd.data["timestamp"]


def test_app_start_clears_manual_stop(bot, activity_file):
    bot._handle_command(_cmd("stop", -10))
    bot._handle_command(_cmd("start", -5))
    assert bot.halted is False
    assert not control.is_halted()
    assert events(activity_file)[-1]["outcome"] == "started"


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


# ── Step 8: closed trades reconciled from all their deals ─────────────
def test_reconcile_closes_ledger_trade_with_d25_costs_and_bot_reason(bot, mt5, tmp_path, monkeypatch):
    import activity
    import exits
    import ledger
    lg = ledger.Ledger(tmp_path / "trades.json")
    lg.open_trade(trade_id=501, version="1", fingerprint="abc123", symbol="EURUSD", direction="BUY",
                  digits=5, point=0.00001, lot=0.01, opened_at="2026-12-14T15:00:00+00:00",
                  asked_price=1.084, fill_price=1.084, sl=1.083, tp=1.086, tick_value=1.0,
                  tick_size=0.00001, spread_pips=0.1, spread_pips_at_send=0.1, session="UK afternoon",
                  news_state="CLEAR")
    bot.ledger = lg
    monkeypatch.setattr(exits, "EXITS_PATH", tmp_path / "exits.json")
    exits.record_exit(501, "session_close", path=tmp_path / "exits.json")
    act = tmp_path / "activity.jsonl"
    monkeypatch.setattr(activity, "ACTIVITY_PATH", act)
    mt5.positions_get = lambda **k: []
    import servertime
    t_close = servertime.to_server_epoch(datetime(2026, 12, 14, 17, 0, tzinfo=timezone.utc))
    mt5.history_deals_get = lambda **k: [
        SimpleNamespace(entry=0, profit=0, commission=-0.03, swap=0, fee=0, price=1.084, time=t_close - 3600, reason=3),
        SimpleNamespace(entry=1, profit=0.45, commission=-0.03, swap=0, fee=0, price=1.08445, time=t_close, reason=3),
    ] if k.get("position") == 501 else []

    assert bot._backfill_closed_fills() == 1
    t = lg.trades["501"]
    assert t["status"] == "closed" and t["exit_reason"] == "session_close"
    assert t["net"] == 0.39 and t["costs"] == 0.06
    ev = activity.read_from(0, act)[0][-1]
    assert ev["type"] == "trade_closed" and ev["net"] == 0.39 and ev["exit_reason"] == "session_close"
    assert ev["at"] == "2026-12-14T17:00:00+00:00"


# ── Step 9: one publish pass writes every contract node ───────────────
def test_publish_state_writes_all_nodes(bot, mt5, tmp_path, monkeypatch):
    import bot as bot_module
    monkeypatch.setattr(bot_module, "OBSERVE_ONLY", False)
    import ledger
    import orders
    import publisher as pub
    written = {}

    class Ref:
        def __init__(self, node):
            self.node = node

        def set(self, value):
            written[self.node] = value

    bot.publisher = pub.Publisher(Ref, activity_path=tmp_path / "a.jsonl")
    bot.ledger = ledger.Ledger(tmp_path / "trades.json")
    mt5.orders_get = lambda **k: []
    bot.orders = orders.OrderBook(mt5, path=tmp_path / "orders.json")
    bot.version_info = {"start_balance": 100.0, "first_start": "2026-12-14T08:00:00+00:00"}
    bot.fingerprint = "abc123"
    bot.market_status_cache = {"EURUSD": "OPEN"}
    bot._refresh_market_status = lambda force=False: {"EURUSD": "OPEN"}   # refreshed when publishing
    bot._status_local = {"last_cycle_at": "2026-12-14T13:09:58+00:00"}
    mt5.account_info = lambda: make_account(server="RoboForex-ECN", leverage=100, currency="USD")
    mt5.positions_get = lambda **k: []
    bot._publish_state(datetime(2026, 12, 14, 13, 10, tzinfo=timezone.utc))
    assert set(written) == {"bot_status", "guardrails", "stats", "trades", "orders"}
    status = written["bot_status"]
    assert status["account"]["type"] == "ECN" and status["account"]["login"] == 12345678
    assert status["session"]["name"] == "UK afternoon" and status["trading_active"] is True
    assert written["stats"]["version"]["verdict"] == "collecting"


def test_observe_only_publishes_but_never_trades(bot, mt5, tmp_path, monkeypatch):
    import bot as bot_module
    import publisher as pub
    monkeypatch.setattr(bot_module, "OBSERVE_ONLY", True)
    called = []
    monkeypatch.setattr(bot_module, "run_pipeline", lambda *a, **k: called.append(a) or {})
    monkeypatch.setattr(bot_module.sessions, "in_entry_window", lambda now: True)
    bot._open_markets = lambda: ["EURUSD"]
    mt5.account_info = lambda: make_account(server="RoboForex-ECN")
    bot._run_cycle()
    assert called == [], "observe-only must not call the strategy"
    assert bot.status["trading_active"] is False


# ── 1.0-baseline never trades on ECN (owner, 2026-12-14) ──────────────
def test_entry_refusal_rules():
    from safety import entry_refusal
    ecn, pro = SimpleNamespace(server="RoboForex-ECN"), SimpleNamespace(server="RoboForex-Pro")
    assert "observe-only" in entry_refusal(pro, "2", True)
    assert "ECN" in entry_refusal(ecn, "1.0-baseline", False)
    assert entry_refusal(pro, "1.0-baseline", False) is None
    assert entry_refusal(ecn, "1", False) is None


# ── Positions open at 00:00 UTC ───────────────────────────────────────
def _pos(ticket, opened_utc, magic=234000, symbol="EURUSD"):
    import servertime
    return SimpleNamespace(ticket=ticket, symbol=symbol, type=0, magic=magic,
                           time=servertime.to_server_epoch(opened_utc))


def test_midnight_alert_once_a_day(tmp_path):
    import exits
    path, got = tmp_path / "m.json", []
    emit = lambda t, **f: got.append((t, f))
    now = datetime(2026, 12, 15, 0, 0, 30, tzinfo=timezone.utc)
    positions = [_pos(1, datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)),
                 _pos(2, datetime(2026, 12, 14, 23, 30, tzinfo=timezone.utc), magic=0, symbol="GBPUSD"),
                 _pos(3, datetime(2026, 12, 15, 0, 0, 10, tzinfo=timezone.utc))]
    found = exits.check_midnight(positions, now, 234000, emit, path)
    assert [p["ticket"] for p in found] == [2], "the bot's own overnight trades are normal since D42"
    assert got[0][0] == "system" and got[0][1]["code"] == "OPEN_AT_MIDNIGHT"
    assert "GBPUSD #2 (manual)" in got[0][1]["reason"]
    assert exits.check_midnight(positions, now, 234000, emit, path) is None and len(got) == 1


def test_no_alert_when_flat_at_midnight(tmp_path):
    import exits
    got = []
    now = datetime(2026, 12, 15, 0, 1, tzinfo=timezone.utc)
    later = [_pos(3, datetime(2026, 12, 15, 0, 0, 30, tzinfo=timezone.utc))]
    assert exits.check_midnight(later, now, 234000, lambda *a, **k: got.append(a), tmp_path / "m.json") == []
    assert got == []


# ── Observe-run fixes (2026-12-14) ────────────────────────────────────
def test_discover_symbols_only_approved_and_finds_suffix(bot, mt5, monkeypatch):
    info = lambda name, base, quote: SimpleNamespace(name=name, currency_base=base, currency_profit=quote,
                                                     trade_mode=4, visible=True)
    broker = {"EURUSD.r": info("EURUSD.r", "EUR", "USD"), "USDJPY": info("USDJPY", "USD", "JPY")}
    mt5.SYMBOL_TRADE_MODE_FULL = 4
    mt5.symbol_info = lambda n: broker.get(n)
    mt5.symbols_get = lambda pattern=None: [s for n, s in broker.items() if pattern.strip("*") in n]
    monkeypatch.setattr(bot_module, "SYMBOLS", ["EURUSD", "USDJPY", "GBPUSD"])
    assert bot._discover_symbols() == ["EURUSD.r", "USDJPY"]


def test_pairs_are_never_disabled_automatically(tmp_path, monkeypatch):
    import pair_stats
    rows = [{"strategy": pair_stats.STRATEGY_TAG, "symbol": "EURUSD", "r_multiple": "-1", "pnl": "-1",
             "timestamp": f"2026-12-14T10:{m:02d}:00+00:00"} for m in range(50)]
    monkeypatch.setattr(pair_stats, "closed_trades", lambda: rows)
    book = pair_stats.PairBook(tmp_path / "p.json")
    book.sync_universe(["EURUSD"])
    book.refresh()
    assert book.is_active("EURUSD"), "pruning is off (D14)"


def test_no_pruning_or_password_in_startup_text():
    import inspect
    src = inspect.getsource(bot_module)
    assert "Pruning:" not in src and "password_fingerprint" not in src
    import credentials
    assert not hasattr(credentials, "password_fingerprint")


def test_credentials_log_line_has_no_password_trace(bot, mt5, caplog):
    import logging
    mt5.initialize = lambda: True
    mt5.login = lambda *a, **k: True
    mt5.account_info = lambda: make_account(mode=0)
    with caplog.at_level(logging.INFO):
        bot._init_mt5()
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "fingerprint" not in text.lower() and "pw" not in text.split("Server:")[-1]


@pytest.mark.parametrize("observe", [True, False])
def test_version_registered_only_when_trading(bot, monkeypatch, tmp_path, observe):
    import version
    path = tmp_path / "versions.json"
    monkeypatch.setattr(version, "VERSIONS_PATH", path)
    monkeypatch.setattr(bot_module, "OBSERVE_ONLY", observe)
    monkeypatch.setattr(bot_module, "STRATEGY_VERSION", "1")       # not the baseline
    bot._register_version(make_account(balance=100.0, server="RoboForex-ECN"))
    assert path.exists() is (not observe)
    assert bot.version_info["start_balance"] == (None if observe else 100.0)


def test_baseline_on_ecn_refused_before_registering(bot, monkeypatch, tmp_path):
    import version
    monkeypatch.setattr(version, "VERSIONS_PATH", tmp_path / "versions.json")
    monkeypatch.setattr(bot_module, "OBSERVE_ONLY", False)
    monkeypatch.setattr(bot_module, "STRATEGY_VERSION", "1.0-baseline")
    with pytest.raises(bot_module.BaselineOnEcnRefused):
        bot._register_version(make_account(server="RoboForex-ECN"))
    assert not (tmp_path / "versions.json").exists()


def test_log_file_rotates_under_the_account_folder():
    import logging.handlers
    from pathlib import Path
    files = [h for h in logging.getLogger().handlers if isinstance(h, logging.handlers.TimedRotatingFileHandler)]
    assert files, "the bot must log to a file, not only the console"
    assert Path(files[0].baseFilename).parent == Path(bot_module.LOG_DIR).resolve()
    assert files[0].backupCount == 7


class _Node:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def get(self, shallow=False):
        return self.store.get(self.path)

    def delete(self):
        self.store.pop(self.path)


def test_cleanup_says_deleted_only_for_nodes_that_existed():
    store = {f"users/{bot_module.USER_ID}/mt5_config": {"x": 1},
             f"{bot_module.firebase_base()}/alerts": {"a": 1}}
    lines = bot_module.cleanup_obsolete_nodes(lambda p: _Node(store, p))
    deleted = [l for l in lines if l.startswith("Deleted")]
    assert deleted == ["Deleted users/<uid>/mt5_config",
                       f"Deleted users/<uid>/accounts/{bot_module.MT5_LOGIN}/alerts"]
    assert "Not present: users/<uid>/bot_config" in lines
    assert store == {}


def test_observe_only_publishes_stats_without_a_registered_version(bot, mt5, tmp_path, monkeypatch):
    import ledger
    import orders
    import publisher as pub
    written = {}

    class Ref:
        def __init__(self, node):
            self.node = node

        def set(self, value):
            written[self.node] = value

    monkeypatch.setattr(bot_module, "OBSERVE_ONLY", True)
    bot.publisher = pub.Publisher(Ref, activity_path=tmp_path / "a.jsonl")
    bot.ledger = ledger.Ledger(tmp_path / "trades.json")
    mt5.orders_get = lambda **k: []
    bot.orders = orders.OrderBook(mt5, path=tmp_path / "orders.json")
    bot.version_info = {"start_balance": None, "first_start": None, "registered": False}
    bot.fingerprint = "abc123"
    bot.market_status_cache = {}
    bot._refresh_market_status = lambda force=False: {}
    bot._status_local = {}
    mt5.account_info = lambda: make_account(server="RoboForex-ECN", leverage=100, currency="USD")
    mt5.positions_get = lambda **k: []
    bot._publish_state(datetime(2026, 12, 14, 13, 10, tzinfo=timezone.utc))
    v = written["stats"]["version"]
    assert v["start_balance"] is None and v["max_drawdown_pct"] is None and v["trades_closed"] == 0
    assert written["bot_status"]["observe_only"] is True and written["bot_status"]["trading_active"] is False


def test_markets_open_is_refreshed_without_an_entry_cycle(bot, mt5, monkeypatch):
    """First ECN run: observe-only never ran the cycle, so markets_open stayed 0."""
    import servertime
    bot.universe = ["EURUSD", "USDJPY"]
    bot.market_status_cache, bot.last_market_check = {}, None
    mt5.SYMBOL_TRADE_MODE_FULL = 4
    mt5.symbol_info = lambda s: SimpleNamespace(trade_mode=4)
    fresh = servertime.to_server_epoch(datetime.now(timezone.utc)) - 5
    mt5.symbol_info_tick = lambda s: SimpleNamespace(time=fresh if s == "EURUSD" else fresh - 3600)
    assert bot._refresh_market_status() == {"EURUSD": "OPEN", "USDJPY": "CLOSED"}


# ── Shutdown (2026-12-16: a "shut down" bot kept handling STOP/START) ─────
def test_close_stops_the_command_listener_and_ignores_later_commands(bot, monkeypatch):
    import control
    closed, handled = [], []

    class Listener:
        def close(self):
            closed.append(True)

    bot._command_listener = Listener()
    monkeypatch.setattr(control, "handle_app_command", lambda data: handled.append(data))
    bot.close()
    assert closed == [True] and bot._command_listener is None
    bot._handle_command(SimpleNamespace(data={"action": "stop", "timestamp": "2026-12-16T10:00:00Z"}))
    assert handled == [], "a closing bot must leave commands to the next one"


def test_close_does_not_hang_on_a_stuck_listener(bot):
    import threading
    import time
    release = threading.Event()

    class Stuck:
        def close(self):
            release.wait(30)

    bot._command_listener = Stuck()
    started = time.monotonic()
    bot.close()
    release.set()
    assert time.monotonic() - started < 10


def test_main_exit_code_when_another_bot_holds_the_lock(monkeypatch):
    import instance_lock

    def refuse():
        raise instance_lock.AlreadyRunning("Another Brave bot is already running")
    monkeypatch.setattr(bot_module, "_cli", lambda argv: False)
    monkeypatch.setattr(bot_module, "BraveBot", refuse)
    assert bot_module.main() == 5



def test_limit_fill_records_trend_and_news_at_fill(bot, mt5, tmp_path, monkeypatch):
    """D43: no cancel for trend or news; the trade keeps both as seen at the fill."""
    import bot as bot_module
    import ledger
    from types import SimpleNamespace
    bot.ledger = ledger.Ledger(tmp_path / "trades.json")
    bot.fingerprint = "abc123"
    monkeypatch.setattr(bot_module, "update_row", lambda *a, **k: None)
    monkeypatch.setattr(bot_module.strategy_module, "trend_of", lambda s: "DOWN")
    bot.news_filter = SimpleNamespace(blackout_status=lambda s: ("BLACKOUT", "News blackout: CPI (USD)"))
    mt5.symbol_info = lambda s: SimpleNamespace(digits=5, point=0.00001, trade_tick_value=1.0,
                                                trade_tick_size=0.00001)
    order = {"order_id": "81", "symbol": "EURUSD", "direction": "BUY", "price": 1.084,
             "sl": 1.0831, "tp": 1.0855, "zone": {"timeframe": "M5", "near": 1.084, "far": 1.0832},
             "signal": {"signal_id": "abc", "news_state": "CLEAR"}}
    pos = SimpleNamespace(ticket=91, price_open=1.084, volume=0.01, time=1797778800)
    bot._on_limit_fill(order, pos)
    at_fill = bot.ledger.trades["91"]["entry"]["at_fill"]
    assert at_fill["trend"] == "DOWN" and at_fill["trend_agrees"] is False
    assert at_fill["news_state"] == "BLACKOUT" and at_fill["news_reason"].startswith("News blackout")
    assert bot.ledger.trades["91"]["entry"]["news_state"] == "CLEAR"      # at placement, unchanged
