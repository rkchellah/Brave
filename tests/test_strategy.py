"""
Strategy v1 in the bot (src/strategy.py). The zone rules themselves are tested
in test_zone_rules.py; these tests cover what the live module adds: the checks
made when an order would be placed now, which zone becomes the setup, and the
one-order-per-zone record.
"""

from types import SimpleNamespace

import numpy as np
import pytest

import strategy
from conftest import make_account

zr, zs = strategy.zr, strategy.zs
UP, DOWN = zr.UP, zr.DOWN


def demand(near=1.1005, far=1.1002):
    return zr.Zone(UP, candle=10, first=11, last=11, near=near, far=far)


def htf(t4=UP, t1=UP, lo=1.0900, hi=1.1200):
    n = 30
    h4 = SimpleNamespace(trend=np.full(n, t4))
    h1 = SimpleNamespace(trend=np.full(n, t1), range_lo=np.full(n, lo), range_hi=np.full(n, hi))
    t = np.arange(n, dtype=np.int64)
    return {"h4": h4, "h1": h1, "h4b": {"time": t}, "h1b": {"time": t}}


def tfd(swing_high=1.1080, gaps=()):
    n = 40
    zst = SimpleNamespace(last_high=np.full(n, swing_high), last_low=np.full(n, np.nan))
    return {"bars": {"close": np.zeros(n)}, "zst": zst, "live": zs.LiveGaps(list(gaps))}


SPEC = {"pip": 0.0001, "spread_pips": 0.2, "allin_pips": 0.2, "pip_value_lot": 10.0}


def check(rec_zone=None, h=None, t=None, bid=1.1050, ask=1.1052, balance=100.0):
    rec = {"zone": rec_zone or demand()}
    return strategy.check_candidate(rec, t or tfd(), h or htf(), SPEC, bid, ask, balance)


# ── The checks made now ───────────────────────────────────────────────
def test_clean_demand_zone_passes_with_stop_beyond_far_edge_and_swing_target():
    why, plan = check()
    assert why == ""
    assert plan["stop"] == pytest.approx(1.1001)        # far 1.1002 - max(1 pip, 0.2 spread): 4-pip stop
    assert plan["target"] == pytest.approx(1.1080) and plan["target_kind"] == "swing"


def test_h4_and_h1_must_agree_now():
    why, _ = check(h=htf(t4=DOWN, t1=UP))
    assert why.startswith("S8") and why.endswith("now")


def test_zone_against_the_trend_is_refused():
    why, _ = check(h=htf(t4=DOWN, t1=DOWN))
    assert why.startswith("Z6")


def test_s9_buy_only_in_the_lower_half_of_the_h1_range():
    why, _ = check(h=htf(lo=1.0700, hi=1.1010))   # entry 1.1005 is in the upper half
    assert why.startswith("S9")


def test_no_target_above_the_entry_is_refused():
    why, _ = check(t=tfd(swing_high=1.1000))       # swing below the entry, no imbalance
    assert why.startswith("no target")


def test_target_under_1_5r_is_refused():
    why, _ = check(t=tfd(swing_high=1.1009))        # 4 pips reward for a 4-pip stop
    assert "1.5R" in why


def test_stop_over_half_percent_of_balance_is_refused():
    wide = demand(near=1.1005, far=1.0990)          # 16-pip stop: $1.60 at 0.01 lot > $0.50 of $100
    why, _ = check(rec_zone=wide, t=tfd(swing_high=1.1300), h=htf(lo=1.0800, hi=1.1400))
    assert why.startswith("stop") and "0.5%" in why


def test_price_already_at_the_near_edge_is_refused():
    why, _ = check(bid=1.1003, ask=1.1005)
    assert why == "price already at or through the near edge"


# ── analyze(): which zone becomes the setup ───────────────────────────
@pytest.fixture
def live(mt5, monkeypatch, tmp_path):
    """analyze() with two cached candidate zones; check_candidate faked per test."""
    monkeypatch.setattr(strategy, "ZONES_USED_PATH", tmp_path / "zones_used.json")
    mt5.symbol_info = lambda s: SimpleNamespace(point=0.00001, digits=5, trade_tick_value=1.0,
                                                trade_tick_size=0.00001)
    mt5.symbol_info_tick = lambda s: SimpleNamespace(bid=1.1050, ask=1.1052)
    mt5.account_info = lambda: make_account()
    st = strategy._PairState()
    st.htf = htf()
    far_zone, near_zone = demand(near=1.1005, far=1.0990), demand(near=1.1030, far=1.1020)
    recs = [{"zone": far_zone, "time": 1_797_000_000, "reason": "valid, not touched (end of data)"},
            {"zone": near_zone, "time": 1_797_000_900, "reason": "valid, not touched (end of data)"},
            {"zone": demand(), "time": 1_797_001_800, "reason": "Z8 trap: unfilled imbalance behind the zone"}]
    st.tfs = {"M15": {"recs": recs}}
    monkeypatch.setattr(strategy, "_zones", lambda symbol, s, spec: True)
    monkeypatch.setattr(strategy, "_state", lambda symbol: st)
    verdicts = {}

    def fake_check(rec, t, h, spec, bid, ask, balance=100.0):
        why = verdicts.get(rec["zone"].near, "")
        z = rec["zone"]
        return why, {"stop": z.far - 0.0001, "target": z.near + 0.0050, "target_kind": "swing",
                     "rr": 3.0, "stop_pips": (z.near - z.far) / 0.0001 + 1}
    monkeypatch.setattr(strategy, "check_candidate", fake_check)
    return SimpleNamespace(verdicts=verdicts, near=near_zone, far=far_zone)


def test_nearest_passing_zone_becomes_a_limit_at_its_near_edge(live):
    s = strategy.Strategy()
    sig = s.analyze("EURUSD")
    assert sig["order_type"] == "limit" and sig["direction"] == "BUY"
    assert sig["entry_price"] == live.near.near
    assert sig["zone"]["timeframe"] == "M15" and sig["zone"]["far"] == live.near.far
    assert sig["zone"]["id"] == strategy.zone_id("EURUSD", "M15", 1_797_000_900, UP)
    # MT5 rejected "Brave <zone id>" (31 chars) as the order comment: the signal id is short
    assert sig["signal_id"] == strategy.signal_id_for(sig["zone"]["id"])
    assert len(f"Brave {sig['signal_id']}") <= 18
    assert sig["zone"]["id"].startswith("EURUSD-M15-") and sig["zone"]["id"].endswith("-D")
    assert s.last_evaluation["features"]["candidates"] == 2   # the Z8-rejected zone is no candidate


def test_a_blocked_nearer_zone_gives_way_to_a_passing_farther_one(live):
    live.verdicts[live.near.near] = "S9 entry not in the lower half of the H1 range"
    sig = strategy.Strategy().analyze("EURUSD")
    assert sig["entry_price"] == live.far.near


def test_no_passing_zone_logs_why_the_nearest_was_refused(live):
    live.verdicts[live.near.near] = "S8 H4 down / H1 up disagree now"
    live.verdicts[live.far.near] = "S9 entry not in the lower half of the H1 range"
    s = strategy.Strategy()
    assert s.analyze("EURUSD") is None
    assert s.last_evaluation["stage"] == "zone_blocked"
    assert s.last_evaluation["features"]["why_not"].startswith("S8")


def test_a_zone_given_an_order_is_never_offered_again(live):
    first = strategy.Strategy().analyze("EURUSD")
    strategy.mark_zone_used(first["zone"]["id"])
    second = strategy.Strategy().analyze("EURUSD")
    assert second["entry_price"] == live.far.near
    strategy.mark_zone_used(second["zone"]["id"])
    s = strategy.Strategy()
    assert s.analyze("EURUSD") is None and s.last_evaluation["stage"] == "no_zone"


def test_used_zones_survive_a_restart(tmp_path):
    path = tmp_path / "zones_used.json"
    strategy.mark_zone_used("EURUSD-M5-20261216-1000-D", path)
    strategy.mark_zone_used("EURUSD-M5-20261216-1000-D", path)
    assert strategy._load_used(path) == {"EURUSD-M5-20261216-1000-D"}


# ── Order management hook ─────────────────────────────────────────────
def test_trend_of_needs_h4_h1_agreement_and_no_range(monkeypatch):
    st = strategy._PairState()
    monkeypatch.setattr(strategy, "_state", lambda s: st)
    for h, want in ((htf(UP, UP), "UP"), (htf(DOWN, DOWN), "DOWN"), (htf(DOWN, UP), None)):
        monkeypatch.setattr(strategy, "_htf", lambda s, _st, h=h: h)
        assert strategy.trend_of("EURUSD") == want
    flipping = htf()
    flipping["h1"].trend[-6:] = [UP, DOWN, UP, DOWN, UP, UP]
    monkeypatch.setattr(strategy, "_htf", lambda s, _st: flipping)
    assert strategy.trend_of("EURUSD") is None


def test_trend_of_no_bars_is_unknown_not_none(monkeypatch):
    """No H4/H1 bars from MT5 must not look like 'no trend' (USDJPY, 2026-12-17)."""
    monkeypatch.setattr(strategy, "_state", lambda s: strategy._PairState())
    monkeypatch.setattr(strategy, "_htf", lambda s, _st: None)
    assert strategy.trend_of("USDJPY") == "UNKNOWN"


def test_describe_is_fingerprintable_and_names_the_rules():
    import json
    d = strategy.Strategy.describe()
    assert d["name"] == "SD-Zones" and d["version"] == "v1.1"
    assert "D40" in d["params"]["rules"] and d["params"]["agent_choices_live"]
    json.dumps(d)
