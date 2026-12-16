"""
Brave strategy v1 rules as pure functions: structure S1-S9, zones Z1-Z10,
stop/target (sections 5-6) and UK session hours (section 1).

Source of the rules: the owner's brave-strategy-v1.md (Drive, 14 Dec 2026).
No MT5, no Firebase, no files, no clock: arrays in, values out. Used by the
read-only zone scan (scripts/zone_scan.py) and its tests. Where the document
leaves a detail open, the choice made here is marked AGENT and is listed in
the scan report header so the owner can overrule it.

Price arrays are numpy float arrays of closed bars, oldest first. Times are
int epoch seconds in UTC (bar open time).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import numpy as np

UP, DOWN, NONE = 1, -1, 0

SWING_SIDE = 3          # S1: 3 bars either side
ATR_PERIOD = 14         # S2: ATR(14)
RANGE_LOOKBACK = 20     # S7: last 20 H1 bars
RANGE_FLIPS = 2         # S7: 2+ flips = ranging
MIN_RR = 1.5            # section 6
MIN_TARGET_SPREADS = 4  # section 6

LONDON = ZoneInfo("Europe/London")
NEW_YORK = ZoneInfo("America/New_York")
SESSIONS = ((time(8, 0), time(12, 0)), (time(13, 0), time(17, 0)))  # section 1


# --------------------------------------------------------------------------
# Time
# --------------------------------------------------------------------------

def server_to_utc(server_epoch: int, ny_offset_hours: int = 7) -> int:
    """
    Convert an MT5 server timestamp to UTC epoch seconds.

    MT5 stamps bars with the broker's wall clock written as if it were UTC.
    For RoboForex the week opens Monday 00:00 server time all year (checked on
    the demo, 2026-03 to 2026-12) and the clock is UTC+2 in December, which
    fits server time = New York time + 7 h. AGENT: that model is assumed for
    the whole history.
    """
    wall = datetime.fromtimestamp(server_epoch - ny_offset_hours * 3600, timezone.utc)
    ny = wall.replace(tzinfo=NEW_YORK)
    return int(ny.timestamp())


def in_uk_session(utc_epoch: int) -> bool:
    """Section 1: new entries only 08:00-12:00 and 13:00-17:00 Europe/London."""
    t = datetime.fromtimestamp(utc_epoch, timezone.utc).astimezone(LONDON)
    if t.weekday() >= 5:
        return False
    hm = t.time()
    return any(start <= hm < end for start, end in SESSIONS)


def uk_date(utc_epoch: int) -> str:
    return datetime.fromtimestamp(utc_epoch, timezone.utc).astimezone(LONDON).strftime("%Y-%m-%d")


# --------------------------------------------------------------------------
# Indicators and swings (S1, S2)
# --------------------------------------------------------------------------

def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = ATR_PERIOD) -> np.ndarray:
    """ATR as MT5's iATR computes it: simple mean of the true range. NaN until warm."""
    n = len(high)
    tr = np.empty(n)
    if n == 0:
        return tr
    tr[0] = high[0] - low[0]
    prev = close[:-1]
    tr[1:] = np.maximum.reduce([high[1:] - low[1:], np.abs(high[1:] - prev), np.abs(low[1:] - prev)])
    out = np.full(n, np.nan)
    if n >= period:
        csum = np.cumsum(tr)
        out[period - 1] = csum[period - 1] / period
        out[period:] = (csum[period:] - csum[:-period]) / period
    return out


def is_fractal_high(high: np.ndarray, i: int, side: int = SWING_SIDE) -> bool:
    """S1: highest wick with `side` bars either side. AGENT tie rule: strictly
    above the bars to the left, at least equal to the bars to the right."""
    if i < side or i + side >= len(high):
        return False
    return high[i] > high[i - side:i].max() and high[i] >= high[i + 1:i + side + 1].max()


def is_fractal_low(low: np.ndarray, i: int, side: int = SWING_SIDE) -> bool:
    if i < side or i + side >= len(low):
        return False
    return low[i] < low[i - side:i].min() and low[i] <= low[i + 1:i + side + 1].min()


@dataclass
class Swing:
    idx: int        # bar of the wick
    price: float
    kind: int       # UP = swing high, DOWN = swing low
    confirm: int    # bar whose close confirmed it (idx + side)


class SwingTracker:
    """
    Significant swings (S1 + S2), fed one bar at a time so nothing looks ahead.

    S2: a swing counts only if it is at least 1 x ATR(14) from the previous
    opposite swing. AGENT: when two swings of the same kind come with no
    counted swing between them, the more extreme one replaces the other (the
    leg simply extended); the less extreme one is ignored.
    """

    def __init__(self, high, low, atr_values, side: int = SWING_SIDE):
        self.high, self.low, self.atr, self.side = high, low, atr_values, side
        self.swings: list[Swing] = []

    def last(self, kind: int) -> Swing | None:
        for s in reversed(self.swings):
            if s.kind == kind:
                return s
        return None

    def update(self, t: int) -> list[Swing]:
        """Process the close of bar t; return swings added or replaced."""
        i = t - self.side
        changed = []
        if i < self.side:
            return changed
        a = self.atr[i]
        if np.isnan(a):
            return changed
        for kind, price, ok in (
            (UP, self.high[i], is_fractal_high(self.high, i, self.side)),
            (DOWN, self.low[i], is_fractal_low(self.low, i, self.side)),
        ):
            if not ok:
                continue
            s = Swing(i, float(price), kind, t)
            if not self.swings:
                self.swings.append(s)
                changed.append(s)
                continue
            prev = self.swings[-1]
            if prev.kind == kind:
                more_extreme = price > prev.price if kind == UP else price < prev.price
                if more_extreme:
                    self.swings[-1] = s
                    changed.append(s)
            else:
                far_enough = (price - prev.price >= a) if kind == UP else (prev.price - price >= a)
                if far_enough:
                    self.swings.append(s)
                    changed.append(s)
        return changed


# --------------------------------------------------------------------------
# Structure (S3-S7, S9)
# --------------------------------------------------------------------------

@dataclass
class Structure:
    """Per-bar state after each bar's close."""
    trend: np.ndarray          # UP / DOWN / NONE
    protected: np.ndarray      # protected low (UP) or protected high (DOWN); NaN if none
    protected_idx: np.ndarray  # bar of the protected level; -1 if none
    range_hi: np.ndarray       # S9 range: UP = latest high since the protected low
    range_lo: np.ndarray       #           DOWN = latest low since the protected high
    last_high: np.ndarray      # latest significant swing high known (price), NaN if none
    last_low: np.ndarray       # latest significant swing low known (price), NaN if none
    last_high_idx: np.ndarray  # bar of that swing high; -1 if none
    last_low_idx: np.ndarray   # bar of that swing low; -1 if none
    events: list = field(default_factory=list)  # (bar, "BOS up"/"reversal down"/...)


def structure(high, low, close, atr_values=None, side: int = SWING_SIDE) -> Structure:
    """
    S3: breaks only on a candle BODY close beyond the structural level.
    S4: uptrend = last break up and the protected low holds (downtrend mirrors).
        AGENT: protected low = lowest low between the broken high and the
        break candle (the swing low that led to the break).
    S5: the structural high in an uptrend is the highest significant swing
        high made since the last break, so smaller breaks inside the impulse
        range change nothing.
    S6: reversal = body close beyond the protected level. AGENT: the new
        protected high is the highest high since the old protected low.
    AGENT start-up: no trend until a close beyond the latest significant swing.
    """
    n = len(close)
    if atr_values is None:
        atr_values = atr(high, low, close)
    tr = SwingTracker(high, low, atr_values, side)
    trend = np.zeros(n, dtype=int)
    prot = np.full(n, np.nan)
    prot_idx = np.full(n, -1, dtype=int)
    rhi = np.full(n, np.nan)
    rlo = np.full(n, np.nan)
    lhi = np.full(n, np.nan)
    llo = np.full(n, np.nan)
    lhi_idx = np.full(n, -1, dtype=int)
    llo_idx = np.full(n, -1, dtype=int)
    events = []

    state = NONE
    p_idx = -1             # protected level bar
    struct: Swing | None = None   # level to break for continuation
    bos_t = -1             # bar of the last break

    for t in range(n):
        for s in tr.update(t):
            # S5: only swings at/after the last break define the next level
            if state == UP and s.kind == UP and s.idx >= bos_t:
                if struct is None or s.price > struct.price:
                    struct = s
            elif state == DOWN and s.kind == DOWN and s.idx >= bos_t:
                if struct is None or s.price < struct.price:
                    struct = s
        c = close[t]
        hs, ls = tr.last(UP), tr.last(DOWN)

        if state == NONE:
            if hs is not None and c > hs.price:
                state, p_idx = UP, hs.idx + int(np.argmin(low[hs.idx:t + 1]))
                struct, bos_t = None, t
                events.append((t, "BOS up"))
            elif ls is not None and c < ls.price:
                state, p_idx = DOWN, ls.idx + int(np.argmax(high[ls.idx:t + 1]))
                struct, bos_t = None, t
                events.append((t, "BOS down"))
        elif state == UP:
            if c < low[p_idx]:                                   # S6
                state, p_idx = DOWN, p_idx + int(np.argmax(high[p_idx:t + 1]))
                struct, bos_t = None, t
                events.append((t, "reversal down"))
            elif struct is not None and c > struct.price:        # S3
                p_idx = struct.idx + int(np.argmin(low[struct.idx:t + 1]))
                struct, bos_t = None, t
                events.append((t, "BOS up"))
        else:  # DOWN
            if c > high[p_idx]:
                state, p_idx = UP, p_idx + int(np.argmin(low[p_idx:t + 1]))
                struct, bos_t = None, t
                events.append((t, "reversal up"))
            elif struct is not None and c < struct.price:
                p_idx = struct.idx + int(np.argmax(high[struct.idx:t + 1]))
                struct, bos_t = None, t
                events.append((t, "BOS down"))

        trend[t] = state
        if state == UP:
            prot[t], prot_idx[t] = low[p_idx], p_idx
            rlo[t], rhi[t] = low[p_idx], high[p_idx:t + 1].max()
        elif state == DOWN:
            prot[t], prot_idx[t] = high[p_idx], p_idx
            rhi[t], rlo[t] = high[p_idx], low[p_idx:t + 1].min()
        if hs is not None:
            lhi[t], lhi_idx[t] = hs.price, hs.idx
        if ls is not None:
            llo[t], llo_idx[t] = ls.price, ls.idx

    return Structure(trend, prot, prot_idx, rhi, rlo, lhi, llo, lhi_idx, llo_idx, events)


def trend_flips(trend: np.ndarray, t: int, lookback: int = RANGE_LOOKBACK) -> int:
    """Number of UP<->DOWN changes within the last `lookback` bars ending at t."""
    lo = max(1, t - lookback + 1)
    flips = 0
    for k in range(lo, t + 1):
        a, b = trend[k - 1], trend[k]
        if a != b and a != NONE and b != NONE:
            flips += 1
    return flips


def is_ranging(trend: np.ndarray, t: int) -> bool:
    """S7: trend flipped 2+ times in the last 20 H1 bars."""
    return trend_flips(trend, t) >= RANGE_FLIPS


def in_discount(direction: int, entry: float, range_lo: float, range_hi: float) -> bool:
    """S9: buys only in the lower half of the H1 range, sells only in the upper half."""
    if np.isnan(range_lo) or np.isnan(range_hi):
        return False
    mid = (range_lo + range_hi) / 2
    return entry <= mid if direction == UP else entry >= mid


# --------------------------------------------------------------------------
# Imbalances and zones (Z1-Z10)
# --------------------------------------------------------------------------

@dataclass
class Gap:
    """Z1: one imbalance candle i. Bullish: high[i-1]..low[i+1]."""
    i: int
    direction: int
    lo: float
    hi: float
    fill: int  # first bar that filled it completely; len(bars) if never

    def unfilled_at(self, t: int) -> bool:
        """Formed by the close of t and not completely filled by then."""
        return self.i + 1 <= t < self.fill


def find_gaps(high: np.ndarray, low: np.ndarray) -> list[Gap]:
    """
    Z1: imbalance = wicks of candle i-1 and i+1 do not touch; any size counts.
    AGENT: a gap is filled (written off) when a later wick trades through its
    whole height (bullish: a low at or below high[i-1]).
    """
    n = len(high)
    gaps = []
    for i in range(1, n - 1):
        if low[i + 1] > high[i - 1]:
            lo, hi = high[i - 1], low[i + 1]
            hit = np.nonzero(low[i + 2:] <= lo)[0]
            gaps.append(Gap(i, UP, float(lo), float(hi), i + 2 + int(hit[0]) if len(hit) else n))
        elif high[i + 1] < low[i - 1]:
            lo, hi = high[i + 1], low[i - 1]
            hit = np.nonzero(high[i + 2:] >= hi)[0]
            gaps.append(Gap(i, DOWN, float(lo), float(hi), i + 2 + int(hit[0]) if len(hit) else n))
    return gaps


@dataclass
class Zone:
    direction: int    # UP = demand, DOWN = supply
    candle: int       # Z2 zone candle
    first: int        # first imbalance candle (the impulse candle)
    last: int         # last imbalance candle of the run
    near: float       # entry edge (demand: top; supply: bottom)
    far: float        # stop side edge

    @property
    def height(self) -> float:
        return abs(self.near - self.far)


def find_zones(high: np.ndarray, low: np.ndarray, gaps: list[Gap]) -> list[Zone]:
    """
    Z1 runs of consecutive same-direction imbalance candles; Z2 zone candle =
    the candle before the first imbalance candle (either colour); Z3 zone =
    its wick to wick; Z4 the far edge extends over the impulse candle's wick
    (the later candle) but never an earlier one. AGENT: the near edge stays at
    the zone candle's wick, which is where the imbalance starts, so reaching it
    means the imbalance is fully filled (section 4).
    """
    by_i = {(g.i, g.direction): g for g in gaps}
    zones = []
    for g in gaps:
        if (g.i - 1, g.direction) in by_i:
            continue  # not the first candle of its run
        z = g.i - 1
        if z < 0:
            continue
        last = g.i
        while (last + 1, g.direction) in by_i:
            last += 1
        if g.direction == UP:
            zones.append(Zone(UP, z, g.i, last, float(high[z]), float(min(low[z], low[g.i]))))
        else:
            zones.append(Zone(DOWN, z, g.i, last, float(low[z]), float(max(high[z], high[g.i]))))
    return zones


def impulse_break(zone: Zone, high, low, close, atr_values, struct_level: float) -> tuple[int | None, str]:
    """
    Z5: the impulse from the zone must close beyond the last structural
    high (demand) / low (supply). Returns (bar of the break, "") or
    (None, reason).

    AGENT: the impulse ends at the first pullback of at least 1 x ATR from
    its extreme (the S2 swing size). If price comes back to the near edge
    before the break, the imbalance is filled first (Z7).
    """
    if np.isnan(struct_level):
        return None, "Z5 no structural level before the zone"
    d = zone.direction
    extreme = None
    for j in range(zone.first, len(close)):
        if j >= zone.first + 2:
            touched = low[j] <= zone.near if d == UP else high[j] >= zone.near
            if touched:
                return None, "Z7 imbalance filled before the break"
        if (close[j] > struct_level) if d == UP else (close[j] < struct_level):
            return j, ""
        a = atr_values[j]
        if extreme is not None and not np.isnan(a):
            pulled = (extreme - low[j] >= a) if d == UP else (high[j] - extreme >= a)
            if pulled:
                return None, "Z5 impulse ended without a body close beyond structure"
        if d == UP:
            extreme = high[j] if extreme is None else max(extreme, high[j])
        else:
            extreme = low[j] if extreme is None else min(extreme, low[j])
    return None, "Z5 no break yet (end of data)"


def leg_start(zone: Zone, zst: Structure) -> int:
    """
    Z8 lookback (D40): first bar of the current leg on the zone's own
    timeframe, as known at the zone candle. Ep.4 21:38, 14:24; Ep.2 10:07,
    27:35.
    - The protected level (S4 on the zone timeframe) when that trend is the
      zone's direction (protected low for demand, protected high for supply).
    - Otherwise (owner's choice C1 = 2): the last significant swing on the
      zone timeframe (swing low for demand, swing high for supply).
    - AGENT: neither known yet (start of data) = 0, so every imbalance counts.
    """
    c = zone.candle
    if zst.trend[c] == zone.direction and zst.protected_idx[c] >= 0:
        return int(zst.protected_idx[c])
    idx = zst.last_low_idx[c] if zone.direction == UP else zst.last_high_idx[c]
    return int(idx) if idx >= 0 else 0


def trap_gap(zone: Zone, gaps: list[Gap], t: int, since_idx: int,
             eligible: set[int] | None = None) -> Gap | None:
    """
    Z8 TRAP: an unfilled imbalance behind the zone (toward the extreme) at
    bar t. Only same-direction imbalances formed at or after `since_idx` and
    lying at least partly beyond the zone's far edge count; any size counts
    (Ep.4 25:06).

    `eligible`: if given, only imbalance candles in this set count. D40 passes
    the imbalance candles of zones whose impulse broke structure (Z5) by bar
    t (Ep.4 23:21, 25:14); None = any imbalance (the rule before D40).
    """
    for g in gaps:
        if g.direction != zone.direction or g.i >= zone.first or g.i < since_idx:
            continue
        if eligible is not None and g.i not in eligible:
            continue
        if not g.unfilled_at(t):
            continue
        behind = g.lo < zone.far if zone.direction == UP else g.hi > zone.far
        if behind:
            return g
    return None


def first_touch(zone: Zone, high, low, start: int) -> tuple[int | None, bool]:
    """
    Z7/Z9: the first bar from `start` whose wick reaches the near edge (the
    imbalance is then filled and the zone is used up). Also returns whether
    the same bar printed beyond the far edge (Z10).
    """
    for j in range(start, len(high)):
        if zone.direction == UP and low[j] <= zone.near:
            return j, bool(low[j] < zone.far)
        if zone.direction == DOWN and high[j] >= zone.near:
            return j, bool(high[j] > zone.far)
    return None, False


# --------------------------------------------------------------------------
# Order execution on bid/ask
# --------------------------------------------------------------------------
# MT5 bars are BID prices; ask = bid + spread (spread in price units).
# Chart rules (zones, imbalance fills, Z10) use the bid bars as drawn.
# Execution follows how MT5 fills: a buy opens at the ask and closes at the
# bid; a sell opens at the bid and closes at the ask.

def limit_filled(direction: int, entry: float, bar_high: float, bar_low: float, spread: float) -> bool:
    """Buy limit fills when the ASK reaches entry; sell limit when the BID does."""
    if direction == UP:
        return bar_low + spread <= entry
    return bar_high >= entry


def stop_hit(direction: int, stop: float, bar_high: float, bar_low: float, spread: float) -> bool:
    """A buy's stop triggers on the BID; a sell's stop on the ASK."""
    if direction == UP:
        return bar_low <= stop
    return bar_high + spread >= stop


def target_hit(direction: int, target: float, bar_high: float, bar_low: float, spread: float) -> bool:
    """A buy's take-profit triggers on the BID; a sell's on the ASK."""
    if direction == UP:
        return bar_high >= target
    return bar_low + spread <= target


# --------------------------------------------------------------------------
# Stop and target (sections 5 and 6)
# --------------------------------------------------------------------------

def stop_price(zone: Zone, gaps: list[Gap], t: int, pip: float, spread_pips: float) -> float:
    """
    Section 5: beyond the far edge + max(1 pip, spread); never inside an
    unfilled imbalance (at bar t) - if it would be, move it beyond that
    imbalance plus the same buffer.
    """
    buf = max(1.0, spread_pips) * pip
    d = zone.direction
    stop = zone.far - buf if d == UP else zone.far + buf
    moved = True
    while moved:
        moved = False
        for g in gaps:
            if g.unfilled_at(t) and g.lo < stop < g.hi:
                stop = g.lo - buf if d == UP else g.hi + buf
                moved = True
    return stop


def target_price(zone: Zone, gaps: list[Gap], t: int, last_swing: float) -> tuple[float | None, str]:
    """
    Section 6: the nearer of the last structural swing (buys: high, sells:
    low) on the zone timeframe, or the next unfilled opposing imbalance
    (AGENT: its near side, where price reaches it first; the opposing zone's
    own edge lies beyond it, so the imbalance is always the nearer).
    """
    d, entry = zone.direction, zone.near
    cands = []
    if not np.isnan(last_swing) and ((last_swing > entry) if d == UP else (last_swing < entry)):
        cands.append((abs(last_swing - entry), last_swing, "swing"))
    for g in gaps:
        if g.direction == d or not g.unfilled_at(t):
            continue
        level = g.lo if d == UP else g.hi
        if (level > entry) if d == UP else (level < entry):
            cands.append((abs(level - entry), level, "opposing imbalance"))
    if not cands:
        return None, "no target"
    _, level, kind = min(cands)
    return level, kind


def target_ok(entry: float, stop: float, target: float, pip: float, cost_pips: float) -> tuple[bool, str]:
    """Section 6 skips: target < 1.5 x stop distance, or < 4 x spread."""
    risk = abs(entry - stop)
    reward = abs(target - entry) + 1e-6 * pip   # float tolerance, not a rule change
    if reward < MIN_RR * risk:
        return False, f"target {reward / pip:.1f}p < 1.5R ({MIN_RR * risk / pip:.1f}p)"
    if reward < MIN_TARGET_SPREADS * cost_pips * pip:
        return False, f"target {reward / pip:.1f}p < 4x spread ({MIN_TARGET_SPREADS * cost_pips:.2f}p)"
    return True, ""


def risk_fits(stop_pips: float, pip_value_per_001: float, balance: float = 100.0, risk_pct: float = 0.5) -> bool:
    """brave-plan.md: skip if even 0.01 lot risks more than 0.5% of balance."""
    return stop_pips * pip_value_per_001 <= balance * risk_pct / 100.0
