"""Strategy v1 rules (S1-S9, Z1-Z10, sections 1, 5, 6) in scripts/zone_rules.py."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import zone_rules as zr  # noqa: E402
from zone_rules import DOWN, NONE, UP  # noqa: E402

PIP = 0.0001


def path(points, step=0.5, wick=0.1):
    """Bars walking linearly between pivot prices; close on the path."""
    closes = [points[0]]
    for a, b in zip(points[:-1], points[1:]):
        n = max(1, int(round(abs(b - a) / step)))
        closes += list(np.linspace(a, b, n + 1)[1:])
    c = np.array(closes, dtype=float)
    return c + wick, c - wick, c


def utc(*args):
    return int(datetime(*args, tzinfo=timezone.utc).timestamp())


# ── Indicators and swings ───────────────────────────────────────────────

def test_atr_is_simple_mean_of_true_range():
    h = np.full(20, 11.0)
    lo = np.full(20, 10.0)
    c = np.full(20, 10.5)
    a = zr.atr(h, lo, c)
    assert np.isnan(a[12]) and a[13] == pytest.approx(1.0) and a[19] == pytest.approx(1.0)


def test_fractal_needs_three_bars_either_side():
    h = np.array([1, 2, 3, 9, 3, 2, 1, 0], dtype=float)
    assert zr.is_fractal_high(h, 3)
    assert not zr.is_fractal_high(h, 2)
    assert not zr.is_fractal_high(h[:6], 3)  # only 2 bars on the right


def test_s2_small_swings_ignored_and_extension_replaces():
    # low 10, high 15, dip of 0.5 (< 1 ATR), higher high 16
    h, lo, c = path([11.5, 10, 15, 14.5, 16, 12])
    tr = zr.SwingTracker(h, lo, np.full(len(h), 1.0))
    for t in range(len(h)):
        tr.update(t)
    kinds = [(s.kind, round(s.price, 1)) for s in tr.swings]
    assert kinds[:2] == [(DOWN, 9.9), (UP, 16.1)]  # 15.1 replaced, 14.4 ignored


# ── Structure ───────────────────────────────────────────────────────────

def run_structure(points, **kw):
    h, lo, c = path(points, **kw)
    return zr.structure(h, lo, c, np.full(len(h), 1.0)), (h, lo, c)


def test_bos_up_and_protected_low():
    st, (h, lo, c) = run_structure([11, 10, 15, 12, 17, 14, 20])
    ev = [e for _, e in st.events]
    assert ev == ["BOS up", "BOS up"]
    assert st.trend[-1] == UP
    assert st.protected[-1] == pytest.approx(13.9)  # the 14 pullback low that led to the break


def test_wick_only_break_is_ignored():
    h, lo, c = path([11, 10, 15, 12, 14.8, 13])
    k = int(np.argmax(c[10:])) + 10   # the bar nearest the 15.1 high on the second leg
    h[k] = 15.6                        # wick pokes above, body stays below
    st = zr.structure(h, lo, c, np.full(len(h), 1.0))
    assert st.events == [] and st.trend[-1] == NONE


def test_internal_break_does_not_change_structure():
    # after BOS, high 17, internal lower high 16.5; crossing 16.5 is not a break
    st, (h, lo, c) = run_structure([11, 10, 15, 12, 17, 15.5, 16.5, 14, 16.9, 16])
    assert [e for _, e in st.events] == ["BOS up"]
    assert st.trend[-1] == UP


def test_reversal_on_close_beyond_protected_low():
    st, _ = run_structure([11, 10, 15, 12, 17, 14, 20, 13])
    assert st.events[-1][1] == "reversal down"
    assert st.trend[-1] == DOWN
    assert st.protected[-1] == pytest.approx(20.1)


def test_s7_ranging_and_s9_discount():
    trend = np.array([UP] * 10 + [DOWN] * 5 + [UP] * 5)
    assert zr.trend_flips(trend, 19) == 2 and zr.is_ranging(trend, 19)
    assert not zr.is_ranging(np.array([NONE] * 5 + [UP] * 15), 19)
    assert zr.in_discount(UP, 1.10, 1.00, 1.30)
    assert not zr.in_discount(UP, 1.20, 1.00, 1.30)
    assert zr.in_discount(DOWN, 1.20, 1.00, 1.30)
    assert not zr.in_discount(UP, 1.10, np.nan, 1.30)


# ── Imbalances and zones ────────────────────────────────────────────────

def bars(rows):
    a = np.array(rows, dtype=float)
    return a[:, 0], a[:, 1], a[:, 2]  # high, low, close


def test_gap_zone_candle_and_wick_extension():
    #          high   low   close
    h, lo, c = bars([
        [1.1000, 1.0990, 1.0995],
        [1.1005, 1.0992, 1.1003],   # zone candle (1)
        [1.1030, 1.0988, 1.1028],   # impulse candle: wick below the zone candle
        [1.1050, 1.1015, 1.1045],   # low above 1.1005 -> imbalance at 2
        [1.1070, 1.1055, 1.1065],   # low above 1.1030 -> imbalance at 3 (same run)
        [1.1068, 1.1045, 1.1062],
    ])
    gaps = zr.find_gaps(h, lo)
    assert [(g.i, g.direction) for g in gaps] == [(2, UP), (3, UP)]
    zones = zr.find_zones(h, lo, gaps)
    assert len(zones) == 1
    z = zones[0]
    assert (z.candle, z.first, z.last) == (1, 2, 3)
    assert z.near == pytest.approx(1.1005)       # Z3 top wick of the zone candle
    assert z.far == pytest.approx(1.0988)        # Z4 extended over the later candle's wick


def test_earlier_candle_wick_does_not_extend_zone():
    h, lo, c = bars([
        [1.1000, 1.0970, 1.0995],   # earlier candle with a deep wick
        [1.1005, 1.0992, 1.1003],   # zone candle
        [1.1030, 1.0995, 1.1028],
        [1.1050, 1.1015, 1.1045],
    ])
    z = zr.find_zones(h, lo, zr.find_gaps(h, lo))[0]
    assert z.far == pytest.approx(1.0992)


def test_gap_fill_writes_it_off():
    h, lo, c = bars([
        [1.1005, 1.0992, 1.1003],
        [1.1030, 1.0995, 1.1028],
        [1.1050, 1.1015, 1.1045],
        [1.1040, 1.1010, 1.1020],   # partial fill only
        [1.1030, 1.1004, 1.1010],   # reaches 1.1005: filled
    ])
    g = zr.find_gaps(h, lo)[0]
    assert g.fill == 4 and g.unfilled_at(3) and not g.unfilled_at(4)


def demand_zone():
    return zr.Zone(UP, candle=1, first=2, last=2, near=1.1005, far=1.0990)


def test_z5_break_on_close_beyond_structure():
    h, lo, c = bars([
        [1.1000, 1.0990, 1.0995],
        [1.1005, 1.0990, 1.1003],
        [1.1030, 1.0995, 1.1028],
        [1.1050, 1.1015, 1.1045],   # close 1.1045 < level 1.1048
        [1.1060, 1.1040, 1.1055],   # close beyond -> break here
    ])
    a = np.full(len(h), 0.0020)
    assert zr.impulse_break(demand_zone(), h, lo, c, a, 1.1048) == (4, "")


def test_z5_impulse_ends_on_atr_pullback():
    h, lo, c = bars([
        [1.1000, 1.0990, 1.0995],
        [1.1005, 1.0990, 1.1003],
        [1.1030, 1.0995, 1.1028],
        [1.1050, 1.1015, 1.1045],
        [1.1046, 1.1025, 1.1030],   # 1.1050 - 1.1025 = 25 pips >= ATR 20 pips
        [1.1100, 1.1030, 1.1090],
    ])
    a = np.full(len(h), 0.0020)
    j, why = zr.impulse_break(demand_zone(), h, lo, c, a, 1.1060)
    assert j is None and why.startswith("Z5")


def test_z7_filled_before_break():
    h, lo, c = bars([
        [1.1000, 1.0990, 1.0995],
        [1.1005, 1.0990, 1.1003],
        [1.1030, 1.0995, 1.1028],
        [1.1050, 1.1015, 1.1045],
        [1.1046, 1.1004, 1.1010],   # back to the near edge
        [1.1100, 1.1030, 1.1090],
    ])
    a = np.full(len(h), 0.0100)
    j, why = zr.impulse_break(demand_zone(), h, lo, c, a, 1.1060)
    assert j is None and why.startswith("Z7")


def test_z8_trap_unfilled_imbalance_behind_zone():
    z = zr.Zone(UP, candle=10, first=11, last=11, near=1.1005, far=1.0990)
    behind = zr.Gap(4, UP, 1.0960, 1.0975, fill=100)
    filled = zr.Gap(5, UP, 1.0950, 1.0955, fill=8)
    above = zr.Gap(6, UP, 1.1010, 1.1020, fill=100)
    assert zr.trap_gap(z, [behind, filled, above], t=12, since_idx=0) is behind
    assert zr.trap_gap(z, [filled, above], t=12, since_idx=0) is None
    assert zr.trap_gap(z, [behind], t=12, since_idx=5) is None  # older than the protected low
    # lever: only imbalances that lead into another valid zone count
    assert zr.trap_gap(z, [behind], t=12, since_idx=0, eligible={9}) is None
    assert zr.trap_gap(z, [behind], t=12, since_idx=0, eligible={4}) is behind


def test_z8_d40_only_structure_breaking_zones_and_any_size():
    """D40: an imbalance counts only if its zone broke structure; a 0.1-pip one still counts."""
    z = zr.Zone(UP, candle=10, first=11, last=11, near=1.1005, far=1.0990)
    tiny = zr.Gap(4, UP, 1.09800, 1.09801, fill=100)        # 0.1 pip, behind the zone
    assert zr.trap_gap(z, [tiny], t=12, since_idx=0, eligible={4}) is tiny     # its zone broke structure
    assert zr.trap_gap(z, [tiny], t=12, since_idx=0, eligible=set()) is None   # its zone did not
    assert zr.trap_gap(z, [tiny], t=12, since_idx=5, eligible={4}) is None     # before the leg start


def _structure(trend, prot_idx, lhi_idx, llo_idx):
    n = len(trend)
    nan = np.full(n, np.nan)
    return zr.Structure(np.array(trend), nan, np.array(prot_idx), nan, nan, nan, nan,
                        np.array(lhi_idx), np.array(llo_idx))


def test_z8_leg_start_protected_level_then_last_swing():
    demand = zr.Zone(UP, candle=2, first=3, last=3, near=1.1, far=1.09)
    supply = zr.Zone(DOWN, candle=2, first=3, last=3, near=1.1, far=1.11)
    # zone-timeframe trend agrees: the protected level is the leg start
    up = _structure([UP] * 4, [1] * 4, [0] * 4, [0] * 4)
    assert zr.leg_start(demand, up) == 1
    # trend against the zone (C1 = 2): the last swing high for supply
    assert zr.leg_start(supply, _structure([UP] * 4, [1] * 4, [0, 0, 2, 2], [-1] * 4)) == 2
    # no trend, no swing known yet: from the start of data
    assert zr.leg_start(supply, _structure([NONE] * 4, [-1] * 4, [-1] * 4, [-1] * 4)) == 0


def test_structure_records_swing_bars():
    h, lo, c = path([1.10, 1.12, 1.105, 1.13, 1.11])
    st = zr.structure(h, lo, c)
    for t in range(len(c)):
        if st.last_high_idx[t] >= 0:
            assert h[st.last_high_idx[t]] == st.last_high[t]
        if st.last_low_idx[t] >= 0:
            assert lo[st.last_low_idx[t]] == st.last_low[t]


def test_first_touch_and_z10_same_bar():
    z = demand_zone()
    h = np.array([1.1050, 1.1040, 1.1030, 1.1020])
    lo = np.array([1.1030, 1.1020, 1.1004, 1.0980])
    assert zr.first_touch(z, h, lo, 0) == (2, False)
    lo2 = lo.copy()
    lo2[2] = 1.0985
    assert zr.first_touch(z, h, lo2, 0) == (2, True)


# ── Stop and target ─────────────────────────────────────────────────────

def test_stop_buffer_is_max_of_one_pip_and_spread():
    z = demand_zone()
    assert zr.stop_price(z, [], 5, PIP, 0.56) == pytest.approx(1.0990 - 1.0 * PIP)
    assert zr.stop_price(z, [], 5, PIP, 1.3) == pytest.approx(1.0990 - 1.3 * PIP)


def test_stop_moved_beyond_unfilled_imbalance():
    z = demand_zone()
    g = zr.Gap(0, UP, 1.0985, 1.0995, fill=100)
    assert zr.stop_price(z, [g], 5, PIP, 1.0) == pytest.approx(1.0985 - PIP)
    filled = zr.Gap(0, UP, 1.0985, 1.0995, fill=3)
    assert zr.stop_price(z, [filled], 5, PIP, 1.0) == pytest.approx(1.0989)


def test_target_nearer_of_swing_and_opposing_imbalance():
    z = demand_zone()
    opp = zr.Gap(3, DOWN, 1.1040, 1.1050, fill=100)
    assert zr.target_price(z, [opp], 5, 1.1060) == (1.1040, "opposing imbalance")
    assert zr.target_price(z, [opp], 5, 1.1030) == (1.1030, "swing")
    assert zr.target_price(z, [], 5, 1.1000) == (None, "no target")


def test_target_rules_15r_and_4x_spread():
    ok, _ = zr.target_ok(1.1005, 1.0995, 1.1020, PIP, 1.3)   # 15p vs 10p risk
    assert ok
    ok, why = zr.target_ok(1.1005, 1.0995, 1.1019, PIP, 1.3)  # 14p < 15p
    assert not ok and "1.5R" in why
    ok, why = zr.target_ok(1.1005, 1.1003, 1.1009, PIP, 1.3)  # 4p < 5.2p
    assert not ok and "4x spread" in why


def test_risk_fits_half_percent_of_100_at_001_lot():
    assert zr.risk_fits(5.0, 0.10)
    assert not zr.risk_fits(5.1, 0.10)


# ── Time ────────────────────────────────────────────────────────────────

def test_uk_session_follows_bst_and_gmt():
    assert zr.in_uk_session(utc(2026, 7, 1, 7, 30))        # 08:30 BST
    assert not zr.in_uk_session(utc(2026, 12, 1, 7, 30))   # 07:30 GMT
    assert zr.in_uk_session(utc(2026, 12, 1, 8, 0))
    assert not zr.in_uk_session(utc(2026, 12, 1, 12, 30))  # lunch gap
    assert zr.in_uk_session(utc(2026, 12, 1, 16, 59))
    assert not zr.in_uk_session(utc(2026, 12, 1, 17, 0))
    assert not zr.in_uk_session(utc(2026, 12, 5, 10, 0))   # Saturday


def test_server_time_is_new_york_plus_seven():
    assert zr.server_to_utc(utc(2026, 12, 14, 10, 0)) == utc(2026, 12, 14, 8, 0)
    assert zr.server_to_utc(utc(2026, 7, 14, 10, 0)) == utc(2026, 7, 14, 7, 0)


# ── Execution on bid/ask (AGENT #17) ────────────────────────────────────
# Bars are bid prices; ask = bid + spread. Spread 0.2 pips here.
SPREAD = 0.2 * PIP


def test_buy_limit_fills_on_ask():
    entry = 1.1005
    assert not zr.limit_filled(UP, entry, 1.1020, entry, SPREAD)            # bid touched, ask 0.2p short
    assert zr.limit_filled(UP, entry, 1.1020, entry - SPREAD, SPREAD)       # ask reaches entry


def test_sell_limit_fills_on_bid():
    entry = 1.1005
    assert zr.limit_filled(DOWN, entry, entry, 1.0990, SPREAD)              # bid reaches entry
    assert not zr.limit_filled(DOWN, entry, entry - 0.1 * PIP, 1.0990, SPREAD)


def test_buy_stop_and_target_trigger_on_bid():
    stop, target = 1.0990, 1.1030
    assert zr.stop_hit(UP, stop, 1.1000, stop, SPREAD)
    assert not zr.stop_hit(UP, stop, 1.1000, stop + 0.1 * PIP, SPREAD)      # ask lower would not count
    assert zr.target_hit(UP, target, target, 1.1000, SPREAD)
    assert not zr.target_hit(UP, target, target - SPREAD / 2, 1.1000, SPREAD)  # only the ask got there


def test_sell_stop_and_target_trigger_on_ask():
    stop, target = 1.1030, 1.0990
    assert zr.stop_hit(DOWN, stop, stop - SPREAD, 1.1000, SPREAD)           # bid below, ask at stop
    assert not zr.stop_hit(DOWN, stop, stop - 2 * SPREAD, 1.1000, SPREAD)
    assert zr.target_hit(DOWN, target, 1.1010, target - SPREAD, SPREAD)     # ask down to target
    assert not zr.target_hit(DOWN, target, 1.1010, target, SPREAD)          # bid at target, ask still above
