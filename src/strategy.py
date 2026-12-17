"""
strategy.py — strategy v1 (D33, D40): JeaFx structure + supply/demand zones.

The rules are brave-strategy-v1.md (S1–S9, Z1–Z10, sections 4–6). They are NOT
re-implemented here: this module runs the same code the read-only zone scan
and the owner's calibration review use (`scripts/zone_rules.py`,
`scripts/zone_scan.scan_pair_tf`), on the bot's live closed bars. So the bot
and the scan cannot drift apart: a rule change shows up in both.

What a call does (once per closed M1 bar, per pair; pipeline.py DETECT):

    1. Zones (cached, rebuilt when a new M5 bar has closed): for M15 and M5,
       the last `ZONE_DAYS` days of closed bars go through Z1–Z8 exactly as
       in the scan. A zone that became valid and has not been touched yet
       (its near edge not reached by any closed bar) is a candidate.
    2. Each candidate is checked NOW (the limit order would be placed now):
       S4/S7/S8/Z6 trend on the last closed H4/H1 bars, S9 discount/premium
       half, the stop and target (section 5/6) priced with the current
       spread, the target >= 1.5R and >= 4x the spread, the stop within
       0.5% of the balance at the minimum lot, and the near edge on the
       right side of the market for a limit order.
    3. Of the candidates that pass, the one whose near edge is nearest to the
       price is the setup: a BUY/SELL LIMIT at the near edge, stop and target
       attached (orders.py manages it from there).

A zone gets one order at most (Z9: one chance): once an order is placed for
it, it is recorded in logs/<account>/zones_used.json and never offered
again, whether that order fills or is cancelled.

Every call records `last_evaluation` (stage + features), signal or not;
pipeline.py writes it to the evaluation log.

AGENT choices made here (where the strategy text and the scan say nothing
about a LIVE bot) are in AGENT_CHOICES below and published with the strategy.

Contract (pipeline.py depends on this):
    Strategy(config).analyze(symbol) -> signal dict | None
    Strategy.describe() -> {name, version, params}
    trend_of(symbol) -> "UP" | "DOWN" | None     (orders.py cancels on a change)
    mark_zone_used(zone_id)                       (after an order is placed)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5
import numpy as np

from config import LOG_DIR

# The rule code lives with the scan (one copy of the rules, see the docstring)
_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
import zone_rules as zr  # noqa: E402
import zone_scan as zs  # noqa: E402
from zone_rules import UP  # noqa: E402

log = logging.getLogger(__name__)

STRATEGY_NAME    = "SD-Zones"
# Bump whenever a rule or parameter changes, so trades taken under different
# rules are never pooled together in the performance stats (D18).
STRATEGY_VERSION = "v1.2"   # v1.1: orders kept past the windows (D42); v1.2: only daily loss/drawdown cancel (D43)

ZONE_TFS   = ("M15", "M5")
ZONE_DAYS  = 60          # same history the scan warms up on (zone_scan.WARMUP_DAYS)
H1_BARS    = 3000        # ~4.5 months of H1
H4_BARS    = 1500        # ~1 year of H4
_TF_CONST  = {"H4": "TIMEFRAME_H4", "H1": "TIMEFRAME_H1", "M15": "TIMEFRAME_M15", "M5": "TIMEFRAME_M5"}
_TF_SEC    = {"H4": 4 * 3600, "H1": 3600, "M15": 900, "M5": 300}

ZONES_USED_PATH = Path(LOG_DIR) / "zones_used.json"

AGENT_CHOICES = (
    "Live: the rule code is the scan's own (zone_rules.py, zone_scan.scan_pair_tf), run on the last 60 days "
    "of closed M15/M5 bars, ~4.5 months of H1 and ~1 year of H4.",
    "Live: a candidate is a zone that passed Z1-Z8 and whose near edge no closed bar has reached yet.",
    "Live: trend (S4/S7/S8/Z6) and S9 are checked when the limit order is placed; orders.py cancels the "
    "order if the H4/H1 trend later stops agreeing with it.",
    "Live: the stop buffer max(1 pip, spread) and the 4x rule use the current spread; commission is not "
    "known live, so the 4x rule is on the spread alone (the pipeline checks it again on a fresh quote).",
    "Live: several candidates on one pair -> the one whose near edge is nearest the price (one order per "
    "pair, D32).",
    "Live: a zone gets one order at most; once placed it is never offered again, filled or cancelled (Z9).",
)

# Fixed column order for the evaluation log. trade_logger archives the old
# file automatically when the header changes.
FEATURE_NAMES = (
    "hour_utc",
    "weekday",
    "candidates",
    "zone_tf",
    "zone_id",
    "zone_near",
    "zone_far",
    "zone_height_pips",
    "dist_pips",
    "h4_trend",
    "h1_trend",
    "spread_pips",
    "stop_pips",
    "target_pips",
    "rr",
    "target_kind",
    "why_not",
)

STAGES = (
    "no_data",
    "no_zone",          # no valid untouched zone on M15 or M5
    "zone_blocked",     # zones exist, none passes the checks now (why_not says which rule)
    "signal",
)

_TREND = {1: "UP", -1: "DOWN", 0: "NONE"}


# ── Zones already given an order (Z9) ─────────────────────────────────
_used_lock = threading.Lock()


def _load_used(path: Path | None = None) -> set[str]:
    try:
        data = json.loads((path or ZONES_USED_PATH).read_text(encoding="utf-8"))
        return set(data) if isinstance(data, list) else set()
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as e:
        log.error(f"strategy: {ZONES_USED_PATH.name} unreadable ({e}) — treating every zone as unused")
        return set()


def mark_zone_used(zone_id: str, path: Path | None = None) -> None:
    """Record that a zone was given an order; it is never offered again."""
    path = path or ZONES_USED_PATH
    with _used_lock:
        used = _load_used(path)
        if zone_id in used:
            return
        used.add(zone_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="zones_used_", suffix=".json", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(sorted(used), f, indent=1)
        Path(tmp).replace(path)


def signal_id_for(zid: str) -> str:
    """
    12 hex characters, stable per zone. The order comment is "Brave <signal_id>"
    and MT5 rejects a long comment (the full zone id gave 'Invalid "comment"
    argument', 2026-12-16), so the zone id travels in signal["zone"]["id"].
    """
    return hashlib.sha1(zid.encode("utf-8")).hexdigest()[:12]


def zone_id(symbol: str, tf: str, candle_utc: int, direction: int) -> str:
    stamp = datetime.fromtimestamp(candle_utc, timezone.utc).strftime("%Y%m%d-%H%M")
    return f"{symbol}-{tf}-{stamp}-{'D' if direction == UP else 'S'}"


# ── Bars (closed only, UTC) ───────────────────────────────────────────
def _bars(symbol: str, tf: str, count: int) -> dict | None:
    """The last `count` CLOSED bars (position 1 skips the forming bar), times in UTC."""
    rates = mt5.copy_rates_from_pos(symbol, getattr(mt5, _TF_CONST[tf]), 1, count)
    if rates is None or len(rates) < 50:
        return None
    return {
        "time":  np.array([zr.server_to_utc(int(t)) for t in rates["time"]], dtype=np.int64),
        "open":  rates["open"].astype(float),
        "high":  rates["high"].astype(float),
        "low":   rates["low"].astype(float),
        "close": rates["close"].astype(float),
    }


def _last_closed_time(symbol: str, tf: str) -> int | None:
    r = mt5.copy_rates_from_pos(symbol, getattr(mt5, _TF_CONST[tf]), 1, 1)
    return None if r is None or len(r) == 0 else int(r[0]["time"])


def _spec(symbol: str, tick) -> dict | None:
    info = mt5.symbol_info(symbol)
    if info is None or not info.point or tick is None or tick.bid <= 0 or tick.ask <= 0:
        return None
    pip = info.point * 10 if info.digits in (3, 5) else info.point
    spread = (tick.ask - tick.bid) / pip
    return {"name": symbol, "digits": info.digits, "pip": pip,
            "pip_value_lot": info.trade_tick_value * (pip / info.trade_tick_size),
            "spread_pips": spread, "allin_pips": spread}


# ── Per-pair cache ────────────────────────────────────────────────────
class _PairState:
    """Zones and higher-timeframe structure for one pair, rebuilt when bars close."""

    def __init__(self):
        self.m5_key = None     # last closed M5 bar time the zones were built on
        self.h1_key = None     # last closed H1 bar time the H4/H1 structure was built on
        self.htf = None        # {"h4b", "h1b", "h4", "h1"}
        self.tfs = {}          # tf -> {"bars", "recs", "gaps", "zst", "live"}


_cache: dict[str, _PairState] = {}
_cache_lock = threading.Lock()


def _htf(symbol: str, st: _PairState) -> dict | None:
    key = _last_closed_time(symbol, "H1")
    if key is None:
        return None
    if st.htf is None or key != st.h1_key:
        h4b, h1b = _bars(symbol, "H4", H4_BARS), _bars(symbol, "H1", H1_BARS)
        if h4b is None or h1b is None:
            return None
        st.htf = {"h4b": h4b, "h1b": h1b,
                  "h4": zr.structure(h4b["high"], h4b["low"], h4b["close"]),
                  "h1": zr.structure(h1b["high"], h1b["low"], h1b["close"])}
        st.h1_key = key
    return st.htf


def _zones(symbol: str, st: _PairState, spec: dict) -> bool:
    key = _last_closed_time(symbol, "M5")
    if key is None:
        return False
    htf = _htf(symbol, st)
    if htf is None:
        return False
    if key == st.m5_key and st.tfs:
        return True
    tfs = {}
    for tf in ZONE_TFS:
        bars = _bars(symbol, tf, ZONE_DAYS * 86400 // _TF_SEC[tf])
        if bars is None:
            return False
        recs, extra = zs.scan_pair_tf(symbol, tf, bars, htf["h4"], htf["h1"], htf["h4b"], htf["h1b"], spec, 0)
        tfs[tf] = {"bars": bars, "recs": recs, "gaps": extra["gaps"], "zst": extra["zst"],
                   "live": zs.LiveGaps(extra["gaps"])}
    st.tfs, st.m5_key = tfs, key
    return True


def _state(symbol: str) -> _PairState:
    with _cache_lock:
        return _cache.setdefault(symbol, _PairState())


def trend_of(symbol: str) -> str | None:
    """
    "UP" / "DOWN" when H4 and H1 agree and H1 is not ranging (S4/S7/S8) on the
    last closed bars, else None. orders.py cancels a pending order whose
    direction this no longer matches.

    "UNKNOWN" when MT5 did not give the H4/H1 bars: no answer is not a trend
    change, so orders.py skips the trend check that pass (a USDJPY order was
    cancelled 2 s after placement on 2026-12-17, most likely this way).
    """
    htf = _htf(symbol, _state(symbol))
    if htf is None:
        log.warning(f"[{symbol}] trend check: no H4/H1 bars from MT5 — trend unknown this pass")
        return "UNKNOWN"
    i4, i1 = len(htf["h4b"]["time"]) - 1, len(htf["h1b"]["time"]) - 1
    t4, t1 = htf["h4"].trend[i4], htf["h1"].trend[i1]
    if t1 == 0 or t4 != t1 or zr.is_ranging(htf["h1"].trend, i1):
        return None
    return _TREND[int(t1)]


# ── Checking one candidate now ────────────────────────────────────────
def check_candidate(rec: dict, tfd: dict, htf: dict, spec: dict, bid: float, ask: float,
                    balance: float = zs.BALANCE) -> tuple[str, dict]:
    """
    ('', plan) if this valid untouched zone may get a limit order now, else
    (the rule that stops it, what was computed). Pure: no MT5 calls.
    """
    zone, d = rec["zone"], rec["zone"].direction
    i4, i1 = len(htf["h4b"]["time"]) - 1, len(htf["h1b"]["time"]) - 1
    why = zs.trend_check(d, htf["h4"], htf["h1"], i4, i1)
    if why:
        return why + " now", {}
    if not zr.in_discount(d, zone.near, htf["h1"].range_lo[i1], htf["h1"].range_hi[i1]):
        return f"S9 entry not in the {'lower' if d == UP else 'upper'} half of the H1 range", {}
    k = len(tfd["bars"]["close"]) - 1
    zst = tfd["zst"]
    swing = zst.last_high[k] if d == UP else zst.last_low[k]
    plan = zs.price_plan(zone, tfd["live"].at(k), k, swing, spec)
    if plan["target"] is None:
        return "no target (no swing or opposing imbalance beyond the entry)", plan
    if not plan["tgt_ok"]:
        return plan["tgt_why"], plan
    if not zr.risk_fits(plan["stop_pips"], spec["pip_value_lot"] * 0.01, balance, zs.RISK_PCT):
        return f"stop {plan['stop_pips']:.1f}p over 0.5% of {balance:.0f} at 0.01 lot", plan
    if (d == UP and not zone.near < ask) or (d != UP and not zone.near > bid):
        return "price already at or through the near edge", plan
    return "", plan


# ── The strategy ──────────────────────────────────────────────────────
class Strategy:
    NAME    = STRATEGY_NAME
    VERSION = STRATEGY_VERSION

    def __init__(self, config: dict | None = None):
        self.config = config or {}
        self.last_evaluation: dict = {}

    def analyze(self, symbol: str) -> dict | None:
        f: dict = {}
        self.last_evaluation = {"symbol": symbol, "stage": "no_data", "direction": "", "features": f}
        now = datetime.now(timezone.utc)
        f["hour_utc"], f["weekday"] = now.hour, now.weekday()

        tick = mt5.symbol_info_tick(symbol)
        spec = _spec(symbol, tick)
        if spec is None:
            return None
        f["spread_pips"] = round(spec["spread_pips"], 2)
        st = _state(symbol)
        if not _zones(symbol, st, spec):
            return None
        account = mt5.account_info()
        balance = float(account.balance) if account else zs.BALANCE

        used = _load_used()
        found = []
        for tf, tfd in st.tfs.items():
            for rec in tfd["recs"]:
                if rec["reason"] != "valid, not touched (end of data)":
                    continue
                zid = zone_id(symbol, tf, int(rec["time"]), rec["zone"].direction)
                if zid in used:
                    continue
                why, plan = check_candidate(rec, tfd, st.htf, spec, tick.bid, tick.ask, balance)
                price = tick.ask if rec["zone"].direction == UP else tick.bid
                found.append((abs(price - rec["zone"].near), tf, zid, rec, why, plan))
        f["candidates"] = len(found)
        htf = st.htf
        f["h4_trend"] = _TREND[int(htf["h4"].trend[-1])]
        f["h1_trend"] = _TREND[int(htf["h1"].trend[-1])]
        if not found:
            self.last_evaluation["stage"] = "no_zone"
            return None

        found.sort(key=lambda x: x[0])
        passing = [x for x in found if not x[4]]
        dist, tf, zid, rec, why, plan = passing[0] if passing else found[0]
        zone, pip = rec["zone"], spec["pip"]
        direction = "BUY" if zone.direction == UP else "SELL"
        self.last_evaluation["direction"] = direction
        f.update({"zone_tf": tf, "zone_id": zid, "zone_near": zone.near, "zone_far": zone.far,
                  "zone_height_pips": round(zone.height / pip, 1), "dist_pips": round(dist / pip, 1)})
        if plan:
            f["stop_pips"] = round(plan["stop_pips"], 1)
            f["target_pips"] = None if plan["target"] is None else round(abs(plan["target"] - zone.near) / pip, 1)
            f["rr"] = None if plan.get("rr") is None else round(plan["rr"], 2)
            f["target_kind"] = plan.get("target_kind")
        if not passing:
            f["why_not"] = why
            self.last_evaluation["stage"] = "zone_blocked"
            return None

        sid = signal_id_for(zid)
        self.last_evaluation.update({"stage": "signal", "signal_id": sid})
        log.info(f"[{symbol}] {STRATEGY_NAME} {direction} limit — {tf} zone {zone.far:.5f}-{zone.near:.5f}, "
                 f"SL {plan['stop']:.5f} TP {plan['target']:.5f} ({plan['target_kind']}), "
                 f"{f['stop_pips']}p stop, RR {f['rr']}, spread {f['spread_pips']}")
        return {
            "symbol":            symbol,
            "signal_id":         sid,
            "direction":         direction,
            "strategy_name":     STRATEGY_NAME,
            "strategy_version":  STRATEGY_VERSION,
            "order_type":        "limit",
            "entry_price":       float(zone.near),
            "suggested_sl":      float(plan["stop"]),
            "suggested_tp":      float(plan["target"]),
            "risk_reward_ratio": round(float(plan["rr"]), 2),
            "zone":              {"timeframe": tf, "near": float(zone.near), "far": float(zone.far), "id": zid},
            "structure":         dict(f),
        }

    @classmethod
    def describe(cls) -> dict:
        """Name, version and parameters — published so the app shows what is running (and fingerprinted)."""
        return {"name": STRATEGY_NAME, "version": STRATEGY_VERSION,
                "params": {"rules": "brave-strategy-v1.md S1-S9, Z1-Z10, sections 4-6 (D33); Z8 as D40",
                           "zone_timeframes": list(ZONE_TFS), "trend_timeframes": ["H4", "H1"],
                           "zone_history_days": ZONE_DAYS, "h1_bars": H1_BARS, "h4_bars": H4_BARS,
                           "entry": "limit at the zone's near edge",
                           "agent_choices_scan": list(zs.AGENT_CHOICES), "agent_choices_live": list(AGENT_CHOICES)}}
