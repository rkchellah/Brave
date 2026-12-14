"""
Pipeline DETECT → NEWS → RISK_CHECK → EXECUTE. The strategy is faked: these
tests are about the gates after a setup forms, not the entry rule.
"""

from types import SimpleNamespace

import pytest

import pipeline as graph
import guardrails
from conftest import make_account
from news_filter import BLACKOUT, CALENDAR_DOWN, CLEAR

SIGNAL = {"direction": "BUY", "entry_price": 1.10010, "suggested_sl": 1.09800,
          "suggested_tp": 1.10300, "signal_id": "sig1", "risk_reward_ratio": 1.5}


class FakeStrategy:
    signal = SIGNAL

    def __init__(self, config):
        self.last_evaluation = {"stage": "signal"}

    def analyze(self, symbol):
        return dict(self.signal) if self.signal else None


class FakeNews:
    def __init__(self, state=CLEAR, reason=""):
        self.state, self.reason = state, reason

    def blackout_status(self, symbol):
        return self.state, self.reason


class FakeGuards:
    def __init__(self, verdict=guardrails.OK):
        self.verdict = verdict

    def check(self, account):
        return self.verdict


class Ref:
    def __init__(self):
        self.pushed = []

    def push(self, payload):
        self.pushed.append(payload)


class Events:
    """The activity feed, read back from a temporary activity.jsonl."""
    def __init__(self, path):
        self.path = path

    @property
    def pushed(self):
        import activity
        return activity.read_from(0, self.path)[0]


@pytest.fixture
def pipe(mt5, monkeypatch, tmp_path):
    import activity
    monkeypatch.setattr(activity, "ACTIVITY_PATH", tmp_path / "activity.jsonl")
    rows, sent = [], []
    monkeypatch.setattr(graph, "Strategy", FakeStrategy)
    monkeypatch.setattr(graph, "log_evaluation", lambda *a, **k: None)
    monkeypatch.setattr(graph, "log_signal", rows.append)
    FakeStrategy.signal = SIGNAL

    mt5.positions_get = lambda **k: ()
    mt5.orders_get = lambda **k: ()
    mt5.account_info = lambda: make_account()
    mt5.symbol_info = lambda s: SimpleNamespace(point=0.00001, digits=5)
    mt5.symbol_info_tick = lambda s: SimpleNamespace(bid=1.10000, ask=1.10010)

    def place_order(symbol, signal, config, comment=""):
        sent.append(signal)
        return {"ok": True, "ticket": 77, "price": 1.10010, "lot": 0.01, "error": None}
    monkeypatch.setattr(graph, "place_order", place_order)
    return SimpleNamespace(rows=rows, sent=sent, alerts=Events(tmp_path / "activity.jsonl"))


def run(pipe, news=None, guards=None):
    return graph.run_pipeline("EURUSD", {}, {"alerts_ref": pipe.alerts},
                                 news_filter=news or FakeNews(), guardrails=guards or FakeGuards())


def test_clean_setup_executes(pipe):
    result = run(pipe)
    assert result["executed"] and pipe.sent
    assert pipe.rows[-1]["outcome"] == "EXECUTED"
    assert pipe.rows[-1]["news_blackout"] == CLEAR
    assert result["spread_pips"] == pytest.approx(1.0)


def test_news_blackout_blocks_after_detect_and_is_recorded(pipe):
    result = run(pipe, news=FakeNews(BLACKOUT, "News blackout: CPI (USD) at 15:30 UTC"))
    assert not result["executed"] and not pipe.sent
    assert pipe.rows[-1]["outcome"] == "NEWS_BLOCKED"
    alert = pipe.alerts.pushed[-1]
    assert alert["type"] == "setup_blocked" and alert["blocked_by"] == "news"
    assert "CPI" in alert["reason"]


def test_missing_news_filter_fails_closed(pipe):
    result = graph.run_pipeline("EURUSD", {}, {}, news_filter=None, guardrails=FakeGuards())
    assert result["news_state"] == CALENDAR_DOWN and not pipe.sent


def test_guardrail_blocks_in_risk_check(pipe):
    v = guardrails.Verdict(False, guardrails.DAILY_LOSS, "Daily loss 3.0% ...")
    result = run(pipe, guards=FakeGuards(v))
    assert not pipe.sent
    assert result["risk_reason"].startswith("DAILY_LOSS")
    assert pipe.rows[-1]["outcome"] == "RISK_FAIL"
    assert pipe.alerts.pushed[-1]["blocked_by"] == "risk"


def test_missing_guardrails_fail_closed(pipe):
    result = graph.run_pipeline("EURUSD", {}, {}, news_filter=FakeNews(), guardrails=None)
    assert not result["risk_ok"] and not pipe.sent


def test_wide_spread_blocks_in_risk_check(pipe, mt5):
    mt5.symbol_info_tick = lambda s: SimpleNamespace(bid=1.10000, ask=1.10020)   # 2.0 pips
    result = run(pipe)
    assert not pipe.sent and "above the 1.5 cap" in result["risk_reason"]


def test_no_setup_writes_no_trade_row(pipe):
    FakeStrategy.signal = None
    run(pipe)
    assert pipe.rows == [] and pipe.alerts.pushed == []


def test_langgraph_is_gone():
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert "langgraph" not in (root / "requirements.txt").read_text(encoding="utf-8").lower()
    for py in (root / "src").glob("*.py"):
        assert "langgraph" not in py.read_text(encoding="utf-8").lower(), py.name


def test_limit_setup_goes_to_the_order_book(pipe, monkeypatch):
    FakeStrategy.signal = {**SIGNAL, "entry_price": 1.09950, "order_type": "limit",
                           "zone": {"timeframe": "M5", "near": 1.09950, "far": 1.09850}}
    added = []

    class Book:
        def add(self, ticket, symbol, signal, lot, digits):
            added.append((ticket, symbol, signal["direction"], lot, digits))

    monkeypatch.setattr(graph, "place_limit", lambda symbol, signal, comment="": {
        "ok": True, "ticket": 81, "price": 1.0995, "lot": 0.01, "digits": 5, "error": None})
    result = graph.run_pipeline("EURUSD", {}, {}, news_filter=FakeNews(), guardrails=FakeGuards(),
                                orders=Book())
    assert result["executed"] and not pipe.sent, "a limit setup must not send a market order"
    assert added == [(81, "EURUSD", "BUY", 0.01, 5)]
    assert pipe.rows[-1]["outcome"] == "ORDER_PLACED"


def test_limit_setup_without_order_book_is_refused(pipe):
    FakeStrategy.signal = {**SIGNAL, "order_type": "limit",
                           "zone": {"timeframe": "M5", "near": 1.1, "far": 1.099}}
    result = run(pipe)
    assert not result["executed"] and not pipe.sent
    assert pipe.rows[-1]["outcome"] == "EXECUTION_FAILED"
