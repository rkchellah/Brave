"""Step 7: D30 exits, UK sessions (D31) and the bid/ask trigger rule (#17)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import exits
import sessions
import trade_executor
from conftest import make_account

UTC = timezone.utc


def utc(*a):
    return datetime(*a, tzinfo=UTC)


# ── Sessions in Europe/London ─────────────────────────────────────────
def test_windows_in_winter_gmt():
    # 14 Dec 2026 is a Monday; UK = UTC in winter
    assert sessions.current_window(utc(2026, 12, 14, 8, 0))[0] == "UK morning"
    assert sessions.current_window(utc(2026, 12, 14, 12, 0)) is None          # lunch
    assert sessions.current_window(utc(2026, 12, 14, 16, 59))[0] == "UK afternoon"
    assert sessions.current_window(utc(2026, 12, 14, 17, 0)) is None
    assert sessions.current_window(utc(2026, 12, 14, 13, 0))[1] == utc(2026, 12, 14, 17, 0)


def test_windows_follow_bst_in_summer():
    # 15 Jun 2026 (Monday): BST = UTC+1, so 08:00 UK = 07:00 UTC
    assert sessions.in_entry_window(utc(2026, 6, 15, 7, 0))
    assert not sessions.in_entry_window(utc(2026, 6, 15, 6, 59))
    assert sessions.holding_allowed(utc(2026, 6, 15, 16, 0))                   # Mon 17:00 UK: kept (D42)
    assert sessions.holding_allowed(utc(2026, 6, 19, 15, 59))                  # Fri 16:59 UK
    assert not sessions.holding_allowed(utc(2026, 6, 19, 16, 0))               # Fri 17:00 UK
    assert sessions.week_close(utc(2026, 6, 15, 9, 0)) == utc(2026, 6, 19, 16, 0)


def test_week_close_and_session_label():
    assert sessions.week_close(utc(2026, 12, 16, 12, 0)) == utc(2026, 12, 18, 17, 0)   # Wed → Fri
    assert sessions.week_close(utc(2026, 12, 18, 17, 0)) == utc(2026, 12, 25, 17, 0)   # at the close → next week
    assert sessions.session_label(utc(2026, 12, 14, 9, 0)) == "UK morning"
    assert sessions.session_label(utc(2026, 12, 14, 22, 10)) == "Outside UK windows"


def test_no_windows_at_weekends_and_next_open_skips_them():
    sat = utc(2026, 12, 19, 10, 0)
    assert not sessions.in_entry_window(sat) and not sessions.holding_allowed(sat)
    assert sessions.next_open(utc(2026, 12, 18, 17, 30)) == utc(2026, 12, 21, 8, 0)   # Fri → Mon
    assert sessions.next_open(utc(2026, 12, 14, 12, 30)) == utc(2026, 12, 14, 13, 0)


def test_session_status_shape():
    s = sessions.session_status(utc(2026, 12, 14, 13, 10))
    assert s == {"open": True, "name": "UK afternoon", "until": "2026-12-14T17:00:00+00:00",
                 "next_open": None, "hours_uk": "08:00–12:00 and 13:00–17:00"}
    closed = sessions.session_status(utc(2026, 12, 14, 18, 0))
    assert closed["open"] is False and closed["next_open"] == "2026-12-15T08:00:00+00:00"


# ── Bid/ask trigger rule (#17) ────────────────────────────────────────
def test_buy_stop_and_target_trigger_on_bid():
    # BUY sl 1.0990 tp 1.1020. Ask touching the stop is not enough; the bid must.
    assert exits.level_hit("BUY", 1.0990, 1.1020, bid=1.0991, ask=1.0989) is None
    assert exits.level_hit("BUY", 1.0990, 1.1020, bid=1.0990, ask=1.0992) == exits.STOP_LOSS
    assert exits.level_hit("BUY", 1.0990, 1.1020, bid=1.1019, ask=1.1021) is None
    assert exits.level_hit("BUY", 1.0990, 1.1020, bid=1.1020, ask=1.1022) == exits.TAKE_PROFIT


def test_sell_stop_and_target_trigger_on_ask():
    # SELL sl 1.1010 tp 1.0980. The bid touching the stop is not enough; the ask must.
    assert exits.level_hit("SELL", 1.1010, 1.0980, bid=1.1008, ask=1.1009) is None
    assert exits.level_hit("SELL", 1.1010, 1.0980, bid=1.1008, ask=1.1010) == exits.STOP_LOSS
    assert exits.level_hit("SELL", 1.1010, 1.0980, bid=1.0980, ask=1.0981) is None
    assert exits.level_hit("SELL", 1.1010, 1.0980, bid=1.0978, ask=1.0980) == exits.TAKE_PROFIT


def test_zero_levels_are_ignored():
    assert exits.level_hit("BUY", 0, 0, bid=0.5, ask=0.6) is None


# ── Reasons ───────────────────────────────────────────────────────────
def test_news_exit_window_is_ten_minutes_before_the_event():
    t = utc(2026, 12, 14, 15, 30)
    assert not exits.news_exit_due(t, t - timedelta(minutes=10, seconds=1))
    assert exits.news_exit_due(t, t - timedelta(minutes=10))
    assert exits.news_exit_due(t, t)
    assert not exits.news_exit_due(t, t + timedelta(seconds=1))
    assert not exits.news_exit_due(None, t)


def test_exit_reason_order_levels_then_session_then_news():
    in_session = utc(2026, 12, 14, 15, 25)
    event = utc(2026, 12, 14, 15, 30)
    args = ("BUY", 1.0990, 1.1020)
    assert exits.exit_reason(*args, 1.1000, 1.1001, in_session, None) is None
    assert exits.exit_reason(*args, 1.1000, 1.1001, in_session, event) == exits.NEWS_EXIT
    assert exits.exit_reason(*args, 1.1000, 1.1001, utc(2026, 12, 14, 17, 0), None) is None   # Mon: kept
    assert exits.exit_reason(*args, 1.1000, 1.1001, utc(2026, 12, 18, 17, 0), None) == exits.SESSION_CLOSE
    assert exits.exit_reason(*args, 1.0989, 1.0990, utc(2026, 12, 18, 17, 0), event) == exits.STOP_LOSS


def test_classify_close():
    assert exits.classify_close(4, None) == "stop_loss"
    assert exits.classify_close(5, "news_exit") == "take_profit"     # broker's level wins
    assert exits.classify_close(6, None) == "stop_out"
    assert exits.classify_close(3, "session_close") == "session_close"
    assert exits.classify_close(3, "news_exit") == "news_exit"
    assert exits.classify_close(0, None) == "manual"
    assert exits.classify_close(3, None) == "unknown"
    assert exits.classify_close(None, None) == "unknown"


# ── The manager ───────────────────────────────────────────────────────
def position(ticket, symbol="EURUSD", type_=0, sl=1.0990, tp=1.1020, magic=234000, volume=0.01):
    return SimpleNamespace(ticket=ticket, symbol=symbol, type=type_, sl=sl, tp=tp, magic=magic,
                           volume=volume, time=0)


def make_manager(mt5, tmp_path, positions, closes, event=None):
    mt5.positions_get = lambda **k: positions
    mt5.symbol_info_tick = lambda s: SimpleNamespace(bid=1.1000, ask=1.1001)

    def close(pos, reason):
        closes.append((pos.ticket, reason))
        return {"ok": True, "price": 1.1000}

    return exits.ExitManager(mt5, close, lambda sym, now: event, magic=234000,
                             path=tmp_path / "exits.json")


def test_manager_closes_at_friday_17_uk_and_records_reason(mt5, tmp_path):
    closes = []
    m = make_manager(mt5, tmp_path, [position(1), position(2, magic=999)], closes)
    assert m.run(utc(2026, 12, 14, 17, 0)) == []          # Monday evening: held (D42)
    assert m.run(utc(2026, 12, 18, 16, 59)) == []
    done = m.run(utc(2026, 12, 18, 17, 0))
    assert closes == [(1, "session_close")], "only the bot's own trade (magic) is closed"
    assert done[0]["reason"] == "session_close"
    assert exits.load_exits(tmp_path / "exits.json")["1"]["reason"] == "session_close"


def test_manager_news_exit(mt5, tmp_path):
    closes = []
    m = make_manager(mt5, tmp_path, [position(7)], closes, event=utc(2026, 12, 14, 15, 30))
    m.run(utc(2026, 12, 14, 15, 19))          # 11 min before: keep
    m.run(utc(2026, 12, 14, 15, 20, 30))
    assert closes == [(7, "news_exit")]


def test_manager_failed_close_is_retried_not_recorded(mt5, tmp_path):
    mt5.positions_get = lambda **k: [position(9)]
    mt5.symbol_info_tick = lambda s: SimpleNamespace(bid=1.1000, ask=1.1001)
    attempts = []
    m = exits.ExitManager(mt5, lambda p, r: attempts.append(r) or {"ok": False, "error": "market closed"},
                          lambda s, n: None, magic=234000, path=tmp_path / "exits.json")
    m.run(utc(2026, 12, 18, 18, 0))
    m.run(utc(2026, 12, 18, 18, 0, 1))
    assert attempts == ["session_close", "session_close"]
    assert exits.load_exits(tmp_path / "exits.json") == {}


# ── close_position sends the opposite deal at the right side ──────────
@pytest.mark.parametrize("type_,side,price", [(0, 1, 1.1000), (1, 0, 1.1002)])
def test_close_position_uses_bid_for_buys_and_ask_for_sells(mt5, type_, side, price):
    sent = []
    mt5.symbol_info = lambda s: SimpleNamespace(digits=5, filling_mode=1, name=s)
    mt5.symbol_info_tick = lambda s: SimpleNamespace(bid=1.1000, ask=1.1002)
    mt5.order_send = lambda req: sent.append(req) or SimpleNamespace(retcode=10009, price=req["price"])
    mt5.last_error = lambda: (0, "")
    result = trade_executor.close_position(position(5, type_=type_), "news_exit")
    assert result["ok"] and sent[0]["type"] == side and sent[0]["price"] == price
    assert sent[0]["position"] == 5 and sent[0]["comment"] == "Brave news_exit"
