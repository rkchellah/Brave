"""Step 4: pending limit orders — placement, cancel reasons, fills, activity events."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import activity
import orders
import trade_executor
from conftest import make_account

UTC = timezone.utc
T = datetime(2026, 12, 14, 13, 10, tzinfo=UTC)          # Monday, inside 13:00–17:00 UK

SIGNAL = {"direction": "BUY", "entry_price": 1.08400, "suggested_sl": 1.08310,
          "suggested_tp": 1.08550, "order_type": "limit", "signal_id": "s1",
          "zone": {"timeframe": "M5", "near": 1.08400, "far": 1.08320}}



@pytest.fixture(autouse=True)
def trading_allowed(monkeypatch):
    """These tests send orders: observe-only (default ON) is switched off here, and tested on its own."""
    import trade_executor as _te
    monkeypatch.setattr(_te, "OBSERVE_ONLY", False)

# ── Pure rules (D43: only the two hard limits cancel) ─────────────────
def test_only_daily_loss_and_drawdown_cancel():
    import guardrails
    assert set(orders.HARD_HALTS) == {guardrails.DAILY_LOSS, guardrails.DRAWDOWN_HALT}
    assert orders.cancel_reason(guardrails.DAILY_LOSS) == "Guardrail: DAILY_LOSS"
    assert orders.cancel_reason(guardrails.DRAWDOWN_HALT) == "Guardrail: DRAWDOWN_HALT"
    for code in (None, guardrails.LOSS_STREAK_PAUSE, guardrails.HOURLY_LIMIT, guardrails.PAIR_OPEN,
                 guardrails.STATE_UNREADABLE):
        assert orders.cancel_reason(code) is None


def test_trend_agrees_for_the_fill_record():
    assert orders.trend_agrees("BUY", "UP") is True and orders.trend_agrees("SELL", "DOWN") is True
    assert orders.trend_agrees("BUY", "DOWN") is False and orders.trend_agrees("BUY", None) is False
    assert orders.trend_agrees("BUY", orders.TREND_UNKNOWN) is None


CLEAR = ("CLEAR", "")


def test_limit_price_side():
    assert orders.limit_price_valid("BUY", 1.0840, bid=1.0849, ask=1.0850)
    assert not orders.limit_price_valid("BUY", 1.0851, bid=1.0849, ask=1.0850)
    assert orders.limit_price_valid("SELL", 1.0860, bid=1.0849, ask=1.0850)
    assert not orders.limit_price_valid("SELL", 1.0849, bid=1.0849, ask=1.0850)


# ── The book ──────────────────────────────────────────────────────────
@pytest.fixture
def book(mt5, tmp_path):
    mt5.terminal_info = lambda: SimpleNamespace(connected=True)
    mt5.orders_get = lambda **k: [SimpleNamespace(ticket=81)]
    mt5.positions_get = lambda **k: []
    sent = []
    mt5.order_send = lambda req: sent.append(req) or SimpleNamespace(retcode=10009, comment="")
    mt5.last_error = lambda: (0, "")
    b = orders.OrderBook(mt5, path=tmp_path / "orders.json", activity_path=tmp_path / "activity.jsonl")
    b.sent = sent
    b.add(81, "EURUSD", SIGNAL, 0.01, 5, now=T)
    return b


def events(book):
    return activity.read_from(0, book.activity_path)[0]


def test_add_records_order_and_emits_order_placed(book, tmp_path):
    saved = json.loads((tmp_path / "orders.json").read_text())
    assert saved["81"]["expires_at"] is None                                 # waits until filled (D43)
    assert saved["81"]["expires_reason"] == "none: waits until filled (D43)"
    ev = events(book)[0]
    assert ev["type"] == "order_placed" and ev["price"] == 1.084 and ev["zone"]["far"] == 1.0832
    assert "signal" not in book.public()["81"]


def test_manage_cancels_on_daily_loss_and_emits(book):
    out = book.manage(T, guard_code="DAILY_LOSS")
    assert book.sent == [{"action": 8, "order": 81}]
    assert out[0]["type"] == "order_cancelled" and out[0]["reason"] == "Guardrail: DAILY_LOSS"
    assert book.orders == {} and events(book)[-1]["type"] == "order_cancelled"


@pytest.mark.parametrize("code", [None, "LOSS_STREAK_PAUSE", "HOURLY_LIMIT"])
def test_order_waits_through_stop_pauses_weekend_and_days(book, code):
    """Owner D43: STOP, pauses, news, trend, zone and the weekend no longer cancel."""
    for now in (T, datetime(2026, 12, 18, 17, 30, tzinfo=UTC), datetime(2026, 12, 21, 9, 0, tzinfo=UTC)):
        assert book.manage(now, guard_code=code) == []
    assert book.sent == [] and "81" in book.orders


def test_failed_cancel_keeps_the_order(book, mt5):
    mt5.order_send = lambda req: SimpleNamespace(retcode=10031, comment="no connection")
    assert book.manage(T, guard_code="DRAWDOWN_HALT") == []
    assert "81" in book.orders


def test_fill_is_detected_and_handed_on(mt5, tmp_path):
    fills = []
    mt5.terminal_info = lambda: SimpleNamespace(connected=True)
    mt5.orders_get = lambda **k: []
    mt5.positions_get = lambda **k: [SimpleNamespace(ticket=81, identifier=81, price_open=1.084,
                                                     volume=0.01, time=0)]
    b = orders.OrderBook(mt5, path=tmp_path / "o.json", on_fill=lambda o, p: fills.append((o, p)),
                         activity_path=tmp_path / "a.jsonl")
    b.add(81, "EURUSD", SIGNAL, 0.01, 5, now=T)
    out = b.manage(T, guard_code=None)
    assert out[0]["type"] == "order_filled" and fills and b.orders == {}


def test_order_removed_elsewhere_is_reported(mt5, tmp_path):
    mt5.terminal_info = lambda: SimpleNamespace(connected=True)
    mt5.orders_get = lambda **k: []
    mt5.positions_get = lambda **k: []
    b = orders.OrderBook(mt5, path=tmp_path / "o.json", activity_path=tmp_path / "a.jsonl")
    b.add(81, "EURUSD", SIGNAL, 0.01, 5, now=T)
    out = b.manage(T, guard_code=None)
    assert out[0]["reason"] == "Expired or removed outside the bot"


@pytest.mark.parametrize("answer, terminal", [
    (None, SimpleNamespace(connected=True)),          # MT5 gave no order list
    ([], SimpleNamespace(connected=False)),           # terminal lost the broker (2026-12-16 18:18)
    ([], None),                                       # terminal not reachable
])
def test_dead_link_never_drops_or_cancels_orders(mt5, tmp_path, answer, terminal):
    mt5.terminal_info = lambda: terminal
    mt5.orders_get = lambda **k: answer
    mt5.positions_get = lambda **k: []
    b = orders.OrderBook(mt5, path=tmp_path / "o.json", activity_path=tmp_path / "a.jsonl")
    b.add(81, "EURUSD", SIGNAL, 0.01, 5, now=T)
    assert b.manage(T, guard_code="DAILY_LOSS") == []
    assert "81" in b.orders


def broker_order(ticket=81, magic=777, type_=2, symbol="EURUSD"):
    return SimpleNamespace(ticket=ticket, magic=magic, type=type_, symbol=symbol, price_open=1.084,
                           sl=1.0831, tp=1.0855, volume_current=0.01, comment="Brave abc123def456")


def test_untracked_bot_order_is_adopted_with_its_zone(mt5, tmp_path):
    """The three orders lost on 2026-12-16 come back under management."""
    mt5.terminal_info = lambda: SimpleNamespace(connected=True)
    mt5.positions_get = lambda **k: []
    mt5.symbol_info = lambda s: SimpleNamespace(digits=5)
    mt5.orders_get = lambda **k: []
    first = orders.OrderBook(mt5, path=tmp_path / "o.json", activity_path=tmp_path / "a.jsonl")
    first.add(81, "EURUSD", SIGNAL, 0.01, 5, now=T)           # writes order_placed
    first.orders.clear(); first._save()                       # the book lost it
    mt5.orders_get = lambda **k: [broker_order(), broker_order(ticket=90, magic=0)]
    b = orders.OrderBook(mt5, path=tmp_path / "o.json", activity_path=tmp_path / "a.jsonl", magic=777)
    assert b.manage(T, guard_code=None) == []
    assert list(b.orders) == ["81"]                           # the manual order (magic 0) is left alone
    o = b.orders["81"]
    assert o["direction"] == "BUY" and o["zone"]["far"] == 1.0832 and o["signal"]["signal_id"] == "abc123def456"
    assert o["expires_at"] is None
    # and the normal rules now apply to it
    mt5.order_send = lambda req: SimpleNamespace(retcode=10009, comment="")
    mt5.last_error = lambda: (0, "")
    out = b.manage(T, guard_code="DAILY_LOSS")
    assert out[0]["reason"] == "Guardrail: DAILY_LOSS"


def test_adopted_order_without_a_record(mt5, tmp_path):
    mt5.terminal_info = lambda: SimpleNamespace(connected=True)
    mt5.positions_get = lambda **k: []
    mt5.symbol_info = lambda s: SimpleNamespace(digits=5)
    mt5.orders_get = lambda **k: [broker_order(type_=3)]
    b = orders.OrderBook(mt5, path=tmp_path / "o.json", activity_path=tmp_path / "a.jsonl", magic=777)
    assert b.manage(T, guard_code=None) == []
    assert b.orders["81"]["direction"] == "SELL" and b.orders["81"]["zone"]["far"] is None


def test_book_survives_restart(book, mt5, tmp_path):
    again = orders.OrderBook(mt5, path=tmp_path / "orders.json")
    assert list(again.orders) == ["81"]


# ── place_limit ───────────────────────────────────────────────────────
def setup_market(mt5, bid=1.08440, ask=1.08446):
    sent = []
    mt5.symbol_info = lambda s: SimpleNamespace(name=s, digits=5, point=0.00001, trade_mode=4,
                                                filling_mode=1, visible=True, trade_stops_level=0,
                                                trade_tick_value=1.0, trade_tick_size=0.00001,
                                                volume_min=0.01, volume_max=100.0, volume_step=0.01)
    mt5.symbol_info_tick = lambda s: SimpleNamespace(bid=bid, ask=ask)
    mt5.account_info = lambda: make_account(balance=1000.0)
    mt5.order_send = lambda req: sent.append(req) or SimpleNamespace(retcode=10009, order=81, price=req["price"])
    mt5.last_error = lambda: (0, "")
    return sent


def test_place_limit_sends_pending_buy_limit_with_levels(mt5):
    sent = setup_market(mt5)
    result = trade_executor.place_limit("EURUSD", SIGNAL)
    assert result["ok"], result["error"]
    req = sent[0]
    assert req["action"] == 5 and req["type"] == 2 and req["type_time"] == mt5.ORDER_TIME_GTC
    assert (req["price"], req["sl"], req["tp"]) == (1.084, 1.0831, 1.0855)


def test_place_limit_refuses_wrong_side_and_missing_zone(mt5):
    setup_market(mt5, bid=1.08390, ask=1.08396)            # ask already below the buy limit
    assert "wrong side" in trade_executor.place_limit("EURUSD", SIGNAL)["error"]
    setup_market(mt5)
    no_zone = {k: v for k, v in SIGNAL.items() if k != "zone"}
    assert "zone" in trade_executor.place_limit("EURUSD", no_zone)["error"]
