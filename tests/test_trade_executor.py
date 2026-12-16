"""Order placement: the demo guard right before order_send, and lot sizing."""

from types import SimpleNamespace

import pytest

import trade_executor
from conftest import make_account

SIGNAL = {"direction": "BUY", "entry_price": 1.10000, "suggested_sl": 1.09800,
          "suggested_tp": 1.10300, "signal_id": "abc123", "strategy_name": "TEST"}



@pytest.fixture(autouse=True)
def trading_allowed(monkeypatch):
    """These tests send orders: observe-only (default ON) is switched off here, and tested on its own."""
    import trade_executor as _te
    monkeypatch.setattr(_te, "OBSERVE_ONLY", False)

def eurusd_info(**overrides):
    fields = dict(visible=True, trade_mode=4, digits=5, point=0.00001,
                  trade_tick_size=0.00001, trade_tick_value=1.0, trade_tick_value_loss=1.0,
                  volume_step=0.01, volume_min=0.01, volume_max=100.0,
                  trade_stops_level=0, filling_mode=2)
    fields.update(overrides)
    return SimpleNamespace(**fields)


@pytest.fixture
def market(mt5, monkeypatch):
    """A tradable EURUSD with a recorded order_send."""
    sent = []
    mt5.symbol_info = lambda symbol: eurusd_info()
    mt5.symbol_info_tick = lambda symbol: SimpleNamespace(bid=1.09998, ask=1.10000)
    mt5.last_error = lambda: (0, "ok")

    def order_send(request):
        sent.append(dict(request))
        return SimpleNamespace(retcode=mt5.TRADE_RETCODE_DONE, order=555, price=request["price"],
                               comment="done")
    mt5.order_send = order_send
    monkeypatch.setattr(trade_executor, "log_execution", lambda *a, **k: None)
    return sent


@pytest.mark.parametrize("mode", [1, 2])
def test_order_refused_on_non_demo_account(mt5, market, mode):
    mt5.account_info = lambda: make_account(mode=mode)
    result = trade_executor.place_order("EURUSD", SIGNAL, {})
    assert result["ok"] is False
    assert "ORDER REFUSED" in result["error"]
    assert market == [], "order_send must never be called on a non-demo account"


def test_order_sent_on_demo_account(mt5, market):
    mt5.account_info = lambda: make_account(mode=0)
    result = trade_executor.place_order("EURUSD", SIGNAL, {})
    assert result["ok"] is True
    assert result["ticket"] == 555
    assert len(market) == 1
    assert market[0]["sl"] == 1.098 and market[0]["tp"] == 1.103


def test_order_refused_when_spread_widens_at_send(mt5, market):
    mt5.account_info = lambda: make_account(mode=0)
    mt5.symbol_info_tick = lambda symbol: SimpleNamespace(bid=1.09980, ask=1.10000)   # 2.0 pips
    result = trade_executor.place_order("EURUSD", SIGNAL, {})
    assert result["ok"] is False
    assert "At send" in result["error"]
    assert market == [], "order_send must not be called"


def test_lot_sizing_eurusd(monkeypatch):
    # 20-pip stop, $1 per tick per lot → $200 loss per lot; 1% of $10,000 = $100 → 0.50 lot
    monkeypatch.setattr(trade_executor, "LOT_SIZE", 100.0)
    monkeypatch.setattr(trade_executor, "RISK_PER_TRADE_PCT", 0.01)
    lot = trade_executor.calculate_lot("EURUSD", 1.10000, 1.09800, eurusd_info(),
                                       make_account(balance=10_000.0))
    assert lot == pytest.approx(0.50)


def test_lot_sizing_usdjpy_uses_account_currency_tick_value(monkeypatch):
    # USDJPY at 150: one 0.001 tick on 1 lot = 100 JPY = $0.6667. A 20-pip
    # (0.20) stop loses $133.33 per lot → $100 risk = 0.75 lot. The pre-v4
    # contract-size formula read the yen as dollars and sized ~150x too small.
    monkeypatch.setattr(trade_executor, "LOT_SIZE", 100.0)
    monkeypatch.setattr(trade_executor, "RISK_PER_TRADE_PCT", 0.01)
    info = eurusd_info(digits=3, point=0.001, trade_tick_size=0.001,
                       trade_tick_value=100 / 150, trade_tick_value_loss=100 / 150)
    lot = trade_executor.calculate_lot("USDJPY", 150.000, 149.800, info,
                                       make_account(balance=10_000.0))
    assert lot == pytest.approx(0.75)


def test_lot_is_capped_by_lot_size(monkeypatch):
    monkeypatch.setattr(trade_executor, "LOT_SIZE", 0.01)
    lot = trade_executor.calculate_lot("EURUSD", 1.10000, 1.09800, eurusd_info(),
                                       make_account(balance=10_000.0))
    assert lot == pytest.approx(0.01)


# ── D32 sizing: round down; below the minimum lot = skip ──────────────
def test_lot_rounds_down_never_up(monkeypatch):
    # $100 risk / $200 per lot... with $3,990 balance at 1%: $39.90 / $200 = 0.1995 → 0.19, not 0.20
    monkeypatch.setattr(trade_executor, "LOT_SIZE", 100.0)
    monkeypatch.setattr(trade_executor, "RISK_PER_TRADE_PCT", 0.01)
    lot = trade_executor.calculate_lot("EURUSD", 1.10000, 1.09800, eurusd_info(),
                                       make_account(balance=3_990.0))
    assert lot == pytest.approx(0.19)


def test_exact_step_survives_float_error(monkeypatch):
    # $6 risk / $200 per lot = 0.03 exactly; float division gives 2.9999… steps
    monkeypatch.setattr(trade_executor, "LOT_SIZE", 100.0)
    monkeypatch.setattr(trade_executor, "RISK_PER_TRADE_PCT", 0.005)
    lot = trade_executor.calculate_lot("EURUSD", 1.10000, 1.09800, eurusd_info(),
                                       make_account(balance=1_200.0))
    assert lot == pytest.approx(0.03)


def test_min_lot_exceeding_risk_is_a_skip(monkeypatch):
    # 0.5% of $107 = $0.535; a 20-pip stop costs $2 at 0.01 lot → 0.0027 lots → skip, never 0.01
    monkeypatch.setattr(trade_executor, "RISK_PER_TRADE_PCT", 0.005)
    with pytest.raises(trade_executor.ExecutionError, match="min lot exceeds risk"):
        trade_executor.calculate_lot("EURUSD", 1.10000, 1.09800, eurusd_info(),
                                     make_account(balance=107.0))


def test_observe_only_refuses_at_the_last_gate(mt5, market, monkeypatch):
    monkeypatch.setattr(trade_executor, "OBSERVE_ONLY", True)
    mt5.account_info = lambda: make_account(mode=0)
    result = trade_executor.place_order("EURUSD", SIGNAL, {})
    assert result["ok"] is False and "observe-only" in result["error"]
    assert market == [], "order_send must not be called"


def test_baseline_refused_on_ecn_at_the_last_gate(mt5, market, monkeypatch):
    import strategy
    monkeypatch.setattr(strategy, "STRATEGY_VERSION", "1.0-baseline")
    mt5.account_info = lambda: make_account(mode=0, server="RoboForex-ECN")
    result = trade_executor.place_order("EURUSD", SIGNAL, {})
    assert result["ok"] is False and "ECN" in result["error"]
    assert market == []


def test_strategy_v1_may_trade_on_ecn(mt5, market):
    """The ECN guard is for 1.0-baseline only: strategy v1 is what the ECN demo is for (D34)."""
    mt5.account_info = lambda: make_account(mode=0, server="RoboForex-ECN")
    result = trade_executor.place_order("EURUSD", SIGNAL, {})
    assert result["ok"] is True

