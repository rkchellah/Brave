"""
strategy.py — Brave's single strategy: analyse on M15 + M5, execute on M1.

This file is the one place trading rules live. The rules below are a BASELINE:
deliberately simple, each one a single measurable condition, so the logged data
can show which of them carry the edge and which only cost trades. Tune or
replace them from the evaluation logs — that is the point of the design.

Baseline rules (all must hold):

    M15  context   Trend: EMA(50) has moved at least `m15_min_slope_atr` M15-ATRs
                   over the last `m15_slope_bars` bars, and price is on the
                   trend side of it. No trend → no trade.
    M5   setup     Pullback: within the last `m5_pullback_bars` M5 bars price
                   touched EMA(20) against the trend, without going more than
                   `m5_max_depth_atr` M5-ATRs through it (that is a reversal,
                   not a pullback).
    M1   trigger   Resumption: the last closed M1 bar crossed back over EMA(9)
                   in the trend direction with a body in that direction.

    Stop     beyond the M5 pullback extreme + `sl_buffer_atr_m1` M1-ATRs,
             and between `min_sl_atr_m5` and `max_sl_atr_m5` M5-ATRs wide
    Target   `rr` × stop distance
    Cost     spread must be at most `max_spread_to_sl` of the stop distance —
             this is what keeps wide-spread pairs from trading at all
    Time     no entries during `blocked_hours_utc` (daily rollover spreads)

Every call to analyze() records `last_evaluation`: the stage it stopped at and
every feature computed so far, whether or not a signal fired. bot.py writes that
to logs/evaluations/ — near-misses included — so rule changes can be tested
against what the market actually offered.

Only closed bars are used (copy_rates_from_pos start=1): a forming bar repaints
and makes live behaviour differ from any backtest.

Contract (pipeline.py depends on this):
    Strategy(config).analyze(symbol, provided_rates=None) -> signal dict | None
    provided_rates = {mt5.TIMEFRAME_M15: [...], mt5.TIMEFRAME_M5: [...],
                      mt5.TIMEFRAME_M1: [...], "tick": {"bid": .., "ask": ..}}
    for backtests; candles are closed bars in the shape documented in
    ARCHITECTURE.md.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

import MetaTrader5 as mt5
import numpy as np

log = logging.getLogger(__name__)

STRATEGY_NAME    = "MTF-M1"
# Bump whenever a rule or parameter changes, so trades taken under different
# rules are never pooled together in the performance stats.
STRATEGY_VERSION = "1.0-baseline"


@dataclass(frozen=True)
class Params:
    atr_period:         int   = 14

    m15_ema:            int   = 50
    m15_slope_bars:     int   = 8
    m15_min_slope_atr:  float = 0.30

    m5_ema:             int   = 20
    m5_pullback_bars:   int   = 6
    m5_max_depth_atr:   float = 1.0

    m1_ema:             int   = 9

    sl_buffer_atr_m1:   float = 0.5
    min_sl_atr_m5:      float = 0.5
    max_sl_atr_m5:      float = 2.5
    rr:                 float = 1.5

    max_spread_to_sl:   float = 0.20
    blocked_hours_utc:  tuple = (21, 22)


PARAMS = Params()

# Fixed column order for logs/evaluations/*.csv. Add new features at the end;
# trade_logger archives the old file automatically if the header changes.
FEATURE_NAMES = (
    "hour_utc",
    "weekday",
    "trend",
    "m15_slope_atr",
    "m15_dist_ema_atr",
    "m15_atr_pips",
    "m5_touched_ema",
    "m5_pullback_depth_atr",
    "m5_atr_pips",
    "m1_cross",
    "m1_body_atr",
    "m1_atr_pips",
    "spread_pips",
    "sl_pips",
    "sl_atr_m5",
    "spread_to_sl",
)

# Stages, in pipeline order. The stage an evaluation stopped at is logged, so
# counting stages over a week shows which rule filters the most.
STAGES = (
    "news_pause",      # no longer emitted: the news blackout now runs after DETECT (pipeline.py)
    "no_data",
    "blocked_hour",
    "m15_no_trend",
    "m5_no_pullback",
    "m5_pullback_too_deep",
    "m1_no_trigger",
    "beyond_extreme",  # price already past the pullback extreme — no valid stop
    "sl_too_tight",
    "sl_too_wide",
    "spread_too_wide",
    "signal",
)


class Strategy:
    NAME    = STRATEGY_NAME
    VERSION = STRATEGY_VERSION

    def __init__(self, config: dict | None = None, params: Params = PARAMS):
        self.config = config or {}
        self.p = params
        self.last_evaluation: dict = {}

    # ── Public ────────────────────────────────────────────────────────
    def analyze(self, symbol: str, provided_rates: dict | None = None) -> dict | None:
        try:
            return self._analyze(symbol, provided_rates)
        finally:
            self._finalise_features()

    def _analyze(self, symbol: str, provided_rates: dict | None) -> dict | None:
        p = self.p
        f: dict = {}
        self.last_evaluation = {"symbol": symbol, "stage": "no_data", "direction": "",
                                "features": f}

        # ~4x the EMA period: an EMA seeded from its first value needs that
        # long to forget the seed, or the same bar reads differently by count
        m15 = self._candles(symbol, mt5.TIMEFRAME_M15, _bars(p.m15_ema, p), provided_rates)
        m5  = self._candles(symbol, mt5.TIMEFRAME_M5,  _bars(p.m5_ema, p),  provided_rates)
        m1  = self._candles(symbol, mt5.TIMEFRAME_M1,  _bars(p.m1_ema, p),  provided_rates)
        if not (m15 and m5 and m1):
            return None

        pip, point = self._pip(symbol, m1)
        now = datetime.fromtimestamp(m1[-1]["time"] + 60, tz=timezone.utc) if provided_rates \
            else datetime.now(timezone.utc)
        f["hour_utc"] = now.hour
        f["weekday"]  = now.weekday()

        if now.hour in p.blocked_hours_utc:
            return self._stop("blocked_hour")

        # ── M15 context ──────────────────────────────────────────────
        c15    = _closes(m15)
        ema15  = _ema(c15, p.m15_ema)
        atr15  = _atr(m15, p.atr_period)
        if atr15 <= 0:
            return self._stop("no_data")
        slope  = (ema15[-1] - ema15[-1 - p.m15_slope_bars]) / atr15
        dist   = (c15[-1] - ema15[-1]) / atr15
        f["m15_slope_atr"]    = round(slope, 3)
        f["m15_dist_ema_atr"] = round(dist, 3)
        f["m15_atr_pips"]     = round(atr15 / pip, 2)

        if slope >= p.m15_min_slope_atr and dist > 0:
            direction = "BUY"
        elif slope <= -p.m15_min_slope_atr and dist < 0:
            direction = "SELL"
        else:
            f["trend"] = "NONE"
            return self._stop("m15_no_trend")
        f["trend"] = "UP" if direction == "BUY" else "DOWN"
        self.last_evaluation["direction"] = direction

        # ── M5 setup: pullback to EMA ─────────────────────────────────
        c5    = _closes(m5)
        ema5  = _ema(c5, p.m5_ema)
        atr5  = _atr(m5, p.atr_period)
        if atr5 <= 0:
            return self._stop("no_data")
        f["m5_atr_pips"] = round(atr5 / pip, 2)

        window   = m5[-p.m5_pullback_bars:]
        ema_win  = ema5[-p.m5_pullback_bars:]
        if direction == "BUY":
            depths  = [(e - c["low"]) / atr5 for c, e in zip(window, ema_win)]
            extreme = min(c["low"] for c in window)
        else:
            depths  = [(c["high"] - e) / atr5 for c, e in zip(window, ema_win)]
            extreme = max(c["high"] for c in window)
        depth = max(depths)
        f["m5_touched_ema"]        = depth >= 0
        f["m5_pullback_depth_atr"] = round(depth, 3)

        if depth < 0:
            return self._stop("m5_no_pullback")
        if depth > p.m5_max_depth_atr:
            return self._stop("m5_pullback_too_deep")

        # ── M1 trigger: cross back over EMA with a directional body ──
        c1    = _closes(m1)
        ema1  = _ema(c1, p.m1_ema)
        atr1  = _atr(m1, p.atr_period)
        last  = m1[-1]
        body  = last["close"] - last["open"]
        f["m1_atr_pips"] = round(atr1 / pip, 2)
        f["m1_body_atr"] = round(body / atr1, 3) if atr1 > 0 else 0.0

        if direction == "BUY":
            crossed = c1[-2] <= ema1[-2] and c1[-1] > ema1[-1] and body > 0
        else:
            crossed = c1[-2] >= ema1[-2] and c1[-1] < ema1[-1] and body < 0
        f["m1_cross"] = crossed
        if not crossed:
            return self._stop("m1_no_trigger")

        # ── Levels ───────────────────────────────────────────────────
        bid, ask = self._quote(symbol, last, point, provided_rates)
        if bid is None:
            return self._stop("no_data")
        entry  = ask if direction == "BUY" else bid
        spread = ask - bid
        buffer = p.sl_buffer_atr_m1 * atr1
        sl     = extreme - buffer if direction == "BUY" else extreme + buffer
        sl_dist = abs(entry - sl)

        f["spread_pips"]  = round(spread / pip, 2)
        f["sl_pips"]      = round(sl_dist / pip, 2)
        f["sl_atr_m5"]    = round(sl_dist / atr5, 3)
        f["spread_to_sl"] = round(spread / sl_dist, 3) if sl_dist > 0 else None

        # Price already beyond the pullback extreme: no valid stop exists
        if (direction == "BUY" and sl >= entry) or (direction == "SELL" and sl <= entry):
            return self._stop("beyond_extreme")
        if sl_dist < p.min_sl_atr_m5 * atr5:
            return self._stop("sl_too_tight")
        if sl_dist > p.max_sl_atr_m5 * atr5:
            return self._stop("sl_too_wide")
        if spread > p.max_spread_to_sl * sl_dist:
            return self._stop("spread_too_wide")

        tp = entry + p.rr * sl_dist if direction == "BUY" else entry - p.rr * sl_dist

        signal_id = uuid.uuid4().hex[:12]
        self.last_evaluation.update({"stage": "signal", "signal_id": signal_id})
        log.info(
            f"[{symbol}] {STRATEGY_NAME} {direction} — entry {entry:.5f} SL {sl:.5f} "
            f"TP {tp:.5f} ({f['sl_pips']} pips, spread {f['spread_pips']})"
        )
        return {
            "symbol":            symbol,
            "signal_id":         signal_id,
            "direction":         direction,
            "strategy_name":     STRATEGY_NAME,
            "strategy_version":  STRATEGY_VERSION,
            "order_type":        "MARKET",
            "entry_price":       float(entry),
            "suggested_sl":      float(sl),
            "suggested_tp":      float(tp),
            "risk_reward_ratio": p.rr,
            "probability":       "MEDIUM",
            "structure":         dict(f),
        }

    @classmethod
    def describe(cls) -> dict:
        """Name, version and parameters — published so the app shows what is running."""
        return {"name": STRATEGY_NAME, "version": STRATEGY_VERSION, "params": asdict(PARAMS)}

    # ── Internals ─────────────────────────────────────────────────────
    def _stop(self, stage: str) -> None:
        self.last_evaluation["stage"] = stage
        return None

    def _finalise_features(self) -> None:
        # numpy scalars print fine in CSV but break JSON (Firebase, json.dumps)
        f = self.last_evaluation["features"]
        for k, v in f.items():
            if isinstance(v, np.generic):
                f[k] = v.item()

    @staticmethod
    def _candles(symbol: str, timeframe: int, count: int,
                 provided_rates: dict | None) -> list[dict] | None:
        if provided_rates is not None:
            candles = provided_rates.get(timeframe)
            if not candles or len(candles) < count:
                return None
            return candles[-count:]

        # start_pos=1 skips the forming bar — closed bars only
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 1, count)
        if rates is None or len(rates) < count:
            return None
        return [
            {
                "time":   int(r["time"]),
                "open":   float(r["open"]),
                "high":   float(r["high"]),
                "low":    float(r["low"]),
                "close":  float(r["close"]),
                "volume": float(r["tick_volume"]),
                "spread": int(r["spread"]),
            }
            for r in rates
        ]

    @staticmethod
    def _pip(symbol: str, candles: list[dict]) -> tuple[float, float]:
        """(pip, point) in price units — a pip is 10 points on 5/3-digit quotes."""
        try:
            info = mt5.symbol_info(symbol)
            if info and info.point > 0:
                pip = info.point * 10 if info.digits in (5, 3) else info.point
                return pip, info.point
        except Exception:
            pass
        return (0.01, 0.001) if candles[-1]["close"] > 20 else (0.0001, 0.00001)

    @staticmethod
    def _quote(symbol: str, last: dict, point: float,
               provided_rates: dict | None) -> tuple[float | None, float | None]:
        if provided_rates is not None:
            tick = provided_rates.get("tick")
            if tick:
                return float(tick["bid"]), float(tick["ask"])
            # Backtest without a tick: bar close as bid, bar spread (points) on top
            return last["close"], last["close"] + last.get("spread", 0) * point
        tick = mt5.symbol_info_tick(symbol)
        if tick is None or tick.bid <= 0 or tick.ask <= 0:
            return None, None
        return float(tick.bid), float(tick.ask)


# ── Indicators ────────────────────────────────────────────────────────
def _bars(ema_period: int, p: Params) -> int:
    return max(ema_period * 4, ema_period + p.m15_slope_bars + p.m5_pullback_bars + p.atr_period + 5)


def _closes(candles: list[dict]) -> np.ndarray:
    return np.array([c["close"] for c in candles], dtype=float)


def _ema(values: np.ndarray, period: int) -> np.ndarray:
    alpha = 2.0 / (period + 1)
    out = np.empty_like(values)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1 - alpha) * out[i - 1]
    return out


def _atr(candles: list[dict], period: int) -> float:
    if len(candles) < period + 1:
        return 0.0
    trs = []
    for prev, cur in zip(candles[-period - 1:-1], candles[-period:]):
        trs.append(max(cur["high"] - cur["low"],
                       abs(cur["high"] - prev["close"]),
                       abs(cur["low"] - prev["close"])))
    return float(np.mean(trs))
