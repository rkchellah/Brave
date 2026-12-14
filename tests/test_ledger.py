"""Steps 8/8b: trade ledger, D25 costs, stats, entry-time pip value (AGENT #21), fingerprint (D18)."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import exits
import ledger as L
import version

UTC = timezone.utc


def deal(entry, profit=0.0, commission=0.0, swap=0.0, fee=0.0, price=1.1, t=0, reason=3):
    return SimpleNamespace(entry=entry, profit=profit, commission=commission, swap=swap, fee=fee,
                           price=price, time=t, reason=reason)


# ── D25 costs from every deal ─────────────────────────────────────────
def test_close_from_deals_counts_commission_on_both_deals_and_swap():
    deals = [deal(0, commission=-0.03, t=100), deal(1, profit=1.30, commission=-0.03, swap=-0.02,
                                                     price=1.0856, t=200, reason=5)]
    c = L.close_from_deals(deals)
    assert c["profit"] == 1.30 and c["commission"] == -0.06 and c["swap"] == -0.02
    assert c["net"] == 1.22 and c["costs"] == 0.08
    assert c["exit_price"] == 1.0856 and c["deal_reason"] == 5
    import servertime
    assert c["closed_at"] == servertime.to_utc(200).isoformat()


def test_close_from_deals_none_while_open():
    assert L.close_from_deals([deal(0, commission=-0.03)]) is None


# ── Estimates use the pip value at entry (AGENT #21) ──────────────────
def test_estimates_from_entry_values():
    pip = L.pip_size(0.001, 3)                                    # USDJPY: 0.01
    pv = L.pip_value_per_lot(0.6196, 0.001, pip)                  # ECN snapshot tick value
    assert pv == pytest.approx(6.196)
    e = L.estimates(spread_pips=0.2, slip_pips=0.1, pip_value=pv, lot=0.01)
    assert e == {"spread": 0.01, "slippage": 0.01}
    assert L.estimates(0.2, -0.3, pv, 0.01)["slippage"] == 0.0   # better fill: no slippage cost


def test_slippage_sign():
    assert L.slippage_pips("BUY", 1.08419, 1.08421, 0.0001) == 0.2
    assert L.slippage_pips("SELL", 1.29102, 1.29100, 0.0001) == 0.2


def make_ledger(tmp_path):
    return L.Ledger(tmp_path / "trades.json")


def open_one(lg, tid, symbol="EURUSD", version="1", tick_value=1.0):
    return lg.open_trade(trade_id=tid, version=version, fingerprint="abc123", symbol=symbol,
                         direction="BUY", digits=5, point=0.00001, lot=0.01,
                         opened_at="2026-12-14T12:05:00+00:00", asked_price=1.08419, fill_price=1.08421,
                         sl=1.08318, tp=1.08556, tick_value=tick_value, tick_size=0.00001,
                         spread_pips=0.1, spread_pips_at_send=0.2, session="UK morning",
                         news_state="CLEAR", zone={"timeframe": "M5", "near": 1.0842, "far": 1.0833})


def test_open_trade_numbers_and_keeps_entry_values(tmp_path):
    lg = make_ledger(tmp_path)
    a = open_one(lg, 1)
    b = open_one(lg, 2, symbol="USDJPY")
    c = open_one(lg, 3)
    d = open_one(lg, 4, version="2")
    assert (a["number"], b["number"], c["number"], d["number"]) == (1, 2, 3, 1)
    assert (a["pair_number"], b["pair_number"], c["pair_number"]) == (1, 1, 2)
    assert a["at_entry"]["pip_value_per_lot"] == pytest.approx(10.0)
    assert "at_entry" not in lg.public(a)
    # reopening the file keeps everything
    assert L.Ledger(tmp_path / "trades.json").trades["1"]["entry"]["session"] == "UK morning"


def test_close_trade_sets_result_and_r(tmp_path):
    lg = make_ledger(tmp_path)
    open_one(lg, 1)
    closed = L.close_from_deals([deal(0, commission=-0.02), deal(1, profit=1.35, commission=-0.02,
                                                               price=1.08556, t=10, reason=5)])
    t = lg.close_trade(1, closed, exits.classify_close(closed["deal_reason"], None))
    assert t["status"] == "closed" and t["exit_reason"] == "take_profit" and t["net"] == 1.31
    assert t["r_multiple"] == pytest.approx((1.08556 - 1.08421) / (1.08421 - 1.08318), abs=1e-3)
    assert lg.close_trade(1, closed, "take_profit") is None, "closing twice does nothing"


def test_unreadable_ledger_refuses_to_start(tmp_path):
    (tmp_path / "trades.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError):
        L.Ledger(tmp_path / "trades.json")


# ── Stats ─────────────────────────────────────────────────────────────
def closed(net, n, version="1", r=None, day="2026-12-14"):
    return {"strategy_version": version, "status": "closed", "net": net, "r_multiple": r,
            "opened_at": f"{day}T10:{n:02d}:00+00:00", "closed_at": f"{day}T11:{n:02d}:00+00:00"}


def test_version_stats_pf_without_best_and_drawdown():
    nets = [2.0, -1.0, 0.5, -1.0, 3.0]
    trades = [closed(x, i, r=x) for i, x in enumerate(nets)] + [closed(9.0, 9, version="0")]
    s = L.version_stats(trades, "1", "abc123", start_balance=100.0, started_at=None)
    assert s["trades_closed"] == 5 and s["wins"] == 3 and s["losses"] == 2
    assert s["net"] == 3.5
    assert s["profit_factor"] == 2.75                    # 5.5 / 2.0
    assert s["profit_factor_without_best"] == 1.25       # (5.5 - 3.0) / 2.0
    assert s["avg_win"] == round(5.5 / 3, 2) and s["avg_loss"] == -1.0
    assert s["max_drawdown_pct"] == round(1.5 / 102.0, 4)  # peak 102 → trough 100.5
    assert s["verdict"] == "collecting" and s["trades_target"] == 100
    assert s["started_at"] == "2026-12-14T10:00:00+00:00"


def test_zero_net_counts_as_a_win_and_pf_none_without_losses():
    s = L.version_stats([closed(0.0, 1), closed(1.0, 2)], "1", "f", 100.0, None)
    assert s["wins"] == 2 and s["losses"] == 0 and s["profit_factor"] is None


def test_verdict_at_one_hundred_trades():
    win_heavy = [closed(1.4, i % 60) for i in range(60)] + [closed(-1.0, i % 40) for i in range(40)]
    assert L.version_stats(win_heavy, "1", "f", 100.0, None)["verdict"] == "passed"   # PF 2.1
    even = [closed(1.0, i % 50) for i in range(50)] + [closed(-1.0, i % 50) for i in range(50)]
    assert L.version_stats(even, "1", "f", 100.0, None)["verdict"] == "failed"         # PF 1.0
    assert L.version_stats(even, "1", "f", 100.0, None, halted=True)["verdict"] == "halted"


def test_one_outlier_cannot_pass_a_version():
    # 99 trades: 40 wins of $1, 59 losses of $1; plus one $40 win.
    # PF = 80 / 59 = 1.36 (>= 1.30), but without the best: 40 / 59 = 0.68 (< 1.0) → failed
    trades = ([closed(1.0, i % 60) for i in range(40)] + [closed(-1.0, i % 60) for i in range(59)]
              + [closed(40.0, 1)])
    s = L.version_stats(trades, "1", "f", 100.0, None)
    assert s["profit_factor"] >= 1.30 and s["profit_factor_without_best"] < 1.0
    assert s["verdict"] == "failed" and s["profit_factor_without_best_target"] == 1.0


def test_today_stats_uses_utc_day():
    trades = [closed(1.0, 1), closed(-0.5, 2), closed(2.0, 3, day="2026-12-13")]
    assert L.today_stats(trades, datetime(2026, 12, 14, 15, 0, tzinfo=UTC)) == \
        {"date": "2026-12-14", "trades_closed": 2, "wins": 1, "net": 0.5}


# ── Fingerprint (8b, D18) ─────────────────────────────────────────────
def test_fingerprint_includes_exit_values(monkeypatch):
    base = version.fingerprint()
    assert len(base) == 6
    monkeypatch.setattr(exits, "NEWS_EXIT_MIN", 15)
    assert version.fingerprint() != base, "changing an exit value must change the fingerprint"


def test_register_refuses_changed_rules_without_new_version(tmp_path):
    path = tmp_path / "versions.json"
    first = version.register("1", 100.0, path=path, fp="aaaaaa")
    assert first["start_balance"] == 100.0
    assert version.register("1", 250.0, path=path, fp="aaaaaa")["start_balance"] == 100.0
    with pytest.raises(version.FingerprintMismatch):
        version.register("1", 100.0, path=path, fp="bbbbbb")
    assert version.register("2", 99.0, path=path, fp="bbbbbb")["fingerprint"] == "bbbbbb"


@pytest.mark.parametrize("name,value", [("RISK_PER_TRADE_PCT", 0.01), ("MAX_OPEN_TOTAL", 3)])
def test_fingerprint_includes_risk(monkeypatch, name, value):
    base = version.fingerprint()
    monkeypatch.setattr(version, name, value)
    assert version.fingerprint() != base


@pytest.mark.parametrize("field,value", [("daily_loss_pct", 0.02), ("max_drawdown_pct", 0.2),
                                         ("max_trades_per_hour", 3), ("loss_streak_limit", 5),
                                         ("loss_streak_pause_min", 30), ("max_spread_pips", 2.0),
                                         ("min_tp_spread_ratio", 3.0), ("pair_cooldown_min", 5)])
def test_fingerprint_includes_every_guardrail(monkeypatch, field, value):
    import dataclasses
    import guardrails
    base = version.fingerprint()
    changed = dataclasses.replace(guardrails.Limits(), **{field: value})
    monkeypatch.setattr(version, "limits_dict", lambda limits=None: dataclasses.asdict(changed))
    assert version.fingerprint() != base
