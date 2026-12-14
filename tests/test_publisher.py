"""Step 9: the publisher writes exactly docs/firebase-contract.md."""

import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import activity
import ledger as L
import orders
import publisher as pub
import sessions
import version

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = (ROOT / "docs" / "firebase-contract.md").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 14, 13, 10, tzinfo=timezone.utc)


# ── Read the field names out of the contract's tables ─────────────────
def section(title: str) -> str:
    start = CONTRACT.index(f"### `{title}")
    end = CONTRACT.find("\n### ", start + 1)
    return CONTRACT[start:end if end > 0 else None]


def fields(text: str) -> set[str]:
    out = set()
    for line in text.splitlines():
        if not line.startswith("| `"):
            continue
        first = line.split("|")[1]
        prefix = ""
        for tok in re.findall(r"`([^`]+)`", first):
            tok = tok.replace("[]", "").split("/{")[0]
            if "." in tok:
                prefix = tok.rsplit(".", 1)[0] + "."
            elif prefix:
                tok = prefix + tok
            out.add(tok)
    return out


def built_fields(node: dict, nested: set[str]) -> set[str]:
    out = set()
    for k, v in node.items():
        if k in nested and isinstance(v, dict):
            out |= {f"{k}.{sub}" for sub in v}
        else:
            out.add(k)
    return out


def check(node: dict, contract: set[str]):
    nested = {f.split(".")[0] for f in contract if "." in f}
    got = built_fields(node, nested)
    assert got == contract, f"missing: {sorted(contract - got)}  extra: {sorted(got - contract)}"


# ── Nodes ─────────────────────────────────────────────────────────────
def test_bot_status_matches_contract():
    account = SimpleNamespace(balance=106.62, equity=106.99, profit=0.37, leverage=100, currency="USD")
    node = pub.bot_status_node(
        online=True, bot_version="Brave v4.0", observe_only=True,
        control_state={"halted": False, "last_command": {"action": "start", "issued_at": "x",
                                                         "outcome": "started", "handled_at": "y"}},
        trading_active=True, markets_open=8, session=sessions.session_status(NOW),
        account=pub.account_node(account, 67322577, "RoboForex-ECN", "ECN", "DEMO", 1, 2),
        last_cycle_at=NOW.isoformat())
    check(node, fields(section("bot_status")))
    assert node["heartbeat_at"] == {".sv": "timestamp"}
    assert node["control"] == {"state": "running", "stopped_by": None, "stopped_at": None,
                               "last_command": {"action": "start", "issued_at": "x",
                                                "outcome": "started", "handled_at": "y"}}
    assert node["account"]["type"] == "ECN" and node["account"]["login"] == 67322577


def test_stopped_control_node():
    c = pub.control_node({"halted": True, "source": "app", "halted_at": "2026-12-14T13:06:00+00:00"})
    assert c["state"] == "stopped" and c["stopped_by"] == "app"


def guard_status(code=None, until=None):
    return {"blocked": bool(code), "blocked_code": code, "blocked_reason": "r" if code else None,
            "blocked_until": until, "daily_loss_pct": 0.009, "daily_loss_limit_pct": 0.03,
            "day_start_equity": 107.58, "drawdown_pct": 0.038, "drawdown_limit_pct": 0.1,
            "peak_equity": 110.83, "version_halted": False, "trades_this_hour": 1,
            "max_trades_per_hour": 6, "losses_in_a_row": 0, "loss_streak_limit": 4,
            "loss_pause_until": None, "max_spread_pips": 1.5, "min_tp_spread_ratio": 4.0,
            "strategy": "MTF-M1 1.0-baseline"}


def test_guardrails_matches_contract_and_halt_split():
    check(pub.guardrails_node(guard_status(), NOW), fields(section("guardrails")))
    for code in ("DAILY_LOSS", "DRAWDOWN_HALT", "STATE_UNREADABLE", "TRADE_LOG_UNREADABLE"):
        assert pub.guardrails_node(guard_status(code), NOW)["halt"] is True
    for code in ("LOSS_STREAK_PAUSE", "HOURLY_LIMIT"):
        assert pub.guardrails_node(guard_status(code), NOW)["halt"] is False


def test_guardrails_blocked_until_from_guardrails(tmp_path):
    import guardrails as gr
    from conftest import make_account
    g = gr.Guardrails("T", path=tmp_path / "g.json", trade_rows=lambda: [])
    g.observe(make_account(equity=1000.0), NOW)
    s = g.status(make_account(equity=960.0), NOW)
    assert s["blocked_code"] == "DAILY_LOSS" and s["blocked_until"] == "2026-12-15T00:00:00+00:00"


def stats_tables():
    text = section("stats")
    v_start, t_start = text.index("`stats.version`"), text.index("`stats.today`")
    return fields(text[v_start:t_start]), fields(text[t_start:])


def test_stats_matches_contract():
    v_fields, t_fields = stats_tables()
    trades = [{"strategy_version": "1", "status": "closed", "net": 1.0, "r_multiple": 1.5,
               "opened_at": "2026-12-14T10:00:00+00:00", "closed_at": "2026-12-14T10:30:00+00:00"}]
    check(L.version_stats(trades, "1", "abc123", 100.0, None), v_fields)
    check(L.today_stats(trades, NOW), t_fields)


def test_trade_record_matches_contract(tmp_path):
    lg = L.Ledger(tmp_path / "t.json")
    t = lg.open_trade(trade_id=1, version="1", fingerprint="abc123", symbol="EURUSD", direction="BUY",
                      digits=5, point=0.00001, lot=0.01, opened_at=NOW.isoformat(), asked_price=1.084,
                      fill_price=1.084, sl=1.083, tp=1.086, tick_value=1.0, tick_size=0.00001,
                      spread_pips=0.1, spread_pips_at_send=0.2, session="UK afternoon", news_state="CLEAR",
                      zone={"timeframe": "M5", "near": 1.084, "far": 1.0832}, order_id="81")
    check(lg.public(t), fields(section("trades/{trade_id}")))


def test_orders_match_contract(mt5, tmp_path):
    book = orders.OrderBook(mt5, path=tmp_path / "o.json", activity_path=tmp_path / "a.jsonl")
    book.add(81, "GBPUSD", {"direction": "SELL", "entry_price": 1.2912, "suggested_sl": 1.2918,
                            "suggested_tp": 1.2899, "zone": {"timeframe": "M5", "near": 1.2912,
                                                             "far": 1.29165}}, 0.01, 5, now=NOW)
    check(book.public()["81"], fields(section("orders/{order_id}")))


def test_health_news_strategy_match_contract():
    check(pub.health_node({"status": "HEALTHY", "mt5_connected": True}, NOW), fields(section("health")))
    news = pub.news_node(calendar_ok=True, events_today=[], next_blackout=None, pause_before_min=30,
                         pause_after_min=30, headlines_ok=True, by_currency={}, now=NOW)
    check(news, fields(section("news")))
    assert news["calendar"]["news_exit_min"] == 10
    strat = pub.strategy_node({"name": "MTF-M1", "version": "1.0-baseline", "params": {}},
                              "abc123", version.exit_rules(), {}, ["EURUSD"])
    check(strat, fields(section("strategy")))


def test_activity_types_match_contract():
    table = section("activity/{push_id}")
    types = set(re.findall(r"^\| `([a-z_]+)` \|", table, re.M)) - {"type"}   # minus the header
    assert types == set(activity.TYPES)


# ── Writer ────────────────────────────────────────────────────────────
class FakeRef:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def set(self, value):
        self.store.setdefault("sets", []).append((self.path, value))

    def push(self, value):
        self.store.setdefault("pushes", []).append((self.path, value))


def make_publisher(tmp_path):
    store = {}
    p = pub.Publisher(lambda node: FakeRef(store, node), activity_path=tmp_path / "a.jsonl")
    return p, store


def test_unchanged_nodes_are_not_rewritten(tmp_path):
    p, store = make_publisher(tmp_path)
    assert p.set("orders", {}) and not p.set("orders", {})
    assert p.set("orders", {"1": {"price": 1.0}})
    assert p.set("bot_status", {"a": 1}, force=True) and p.set("bot_status", {"a": 1}, force=True)
    assert [s[0] for s in store["sets"]] == ["orders", "orders", "bot_status", "bot_status"]


def test_activity_is_pushed_once_and_survives_restart(tmp_path):
    p, store = make_publisher(tmp_path)
    activity.emit("system", tmp_path / "a.jsonl", NOW, code="BOT_STARTED", reason="x")
    assert p.flush_activity() == 1 and p.flush_activity() == 0
    activity.emit("order_cancelled", tmp_path / "a.jsonl", NOW, symbol="AUDUSD", reason="Entry window ended")
    p2, store2 = make_publisher(tmp_path)                 # a restart
    assert p2.flush_activity() == 1
    assert store2["pushes"][0][1]["type"] == "order_cancelled"
    assert store["pushes"][0] == ("activity", {"type": "system", "at": NOW.isoformat(),
                                               "code": "BOT_STARTED", "reason": "x"})


def test_values_firebase_rejects_fail_loudly(tmp_path):
    p, _ = make_publisher(tmp_path)
    with pytest.raises(ValueError):
        p.set("stats", {"x": float("nan")})
