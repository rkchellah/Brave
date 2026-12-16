"""
Read-only zone scan for Brave strategy v1 (brave-strategy-v1.md, section 9).

Pulls H4, H1, M15 and M5 history from the MT5 DEMO terminal, applies the
structure (S1-S9) and zone (Z1-Z10) rules from scripts/zone_rules.py, and
reports, per pair and zone timeframe, how many zones are valid, how tall they
are, how many fit the risk and target rules, and how many qualifying setups
appear per day inside UK session hours. Saves zone charts for the owner's
calibration review.

READ-ONLY: no orders (order_send is never called), no Firebase, no config.py.
It attaches to the terminal that is already running and logged in, and
refuses anything that is not a demo account.

    .venv\\Scripts\\python.exe scripts\\zone_scan.py --account N                 # 6 months, 40 charts
    .venv\\Scripts\\python.exe scripts\\zone_scan.py --account N --levers        # + the seven levers
    .venv\\Scripts\\python.exe scripts\\zone_scan.py --account N --assumed-cost 0.56 --charts 0

Needs measured costs (spread_log.py + costs_report.py) unless --assumed-cost
is given, which labels every result ASSUMED.

Outputs (logs/accounts/<account>/calibration/, gitignored): zone_scan_report.md,
levers_report.md, zones_<TF>.csv and the chart PNGs.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from dataclasses import dataclass, field, replace
import sys
import time as time_module
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zone_rules as zr  # noqa: E402
from account_check import find_symbol  # noqa: E402
from zone_rules import DOWN, NONE, UP  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = None  # logs/accounts/<account>/calibration, set in main() (D35)

PAIRS = ["EURUSD", "USDJPY", "GBPUSD", "USDCAD"]
EXTRA_PAIRS = ["AUDUSD", "NZDUSD", "USDCHF", "EURGBP"]
ZONE_TFS = ["M15", "M5"]
TF_SECONDS = {"H4": 4 * 3600, "H1": 3600, "M15": 900, "M5": 300}
WARMUP_DAYS = 60

# D34: the ECN demo is the only test account. Its costs per pair come from
# logs/accounts/<account>/costs/costs.json (costs_report.py, D37): the median
# spread (stop buffer) and spread + round-trip commission (the 4x rule).
ACCOUNTS = ("ECN",)
BALANCE = 100.0
RISK_PCT = 0.5

TREND_NAME = {UP: "up", DOWN: "down", NONE: "none"}


@dataclass(frozen=True)
class Options:
    """One scan configuration. The default is strategy v1 as written."""
    name: str = "Baseline (v1 as written)"
    lot: float = 0.01             # smallest lot, standard lots (ProCent: 0.001 = 100 units)
    use_h4: bool = True           # S8: H4 and H1 must agree
    s9: bool = True               # S9: discount / premium half
    z8_valid_only: bool = False   # Z8 counts only imbalances leading into another valid zone
    z8_legacy: bool = False       # Z8 as before D40: H1 protected level lookback, any imbalance
    zone_tfs: tuple = ("M15", "M5")
    pairs: tuple = tuple(PAIRS)


BASELINE = Options()
LEVERS = [
    replace(BASELINE, name="1. ProCent sizing (min 0.001 lot, no 5-pip cap)", lot=0.001),
    replace(BASELINE, name="2. Trend from H1 only (S8 off)", use_h4=False),
    replace(BASELINE, name="3. Eight majors (+AUDUSD, NZDUSD, USDCHF, EURGBP)", pairs=tuple(PAIRS + EXTRA_PAIRS)),
    replace(BASELINE, name="4. S9 off", s9=False),
    replace(BASELINE, name="5. Z8 narrowed further (only imbalances of zones that became valid)", z8_valid_only=True),
    replace(BASELINE, name="6. Zone timeframe H1, ProCent sizing", lot=0.001, zone_tfs=("H1",)),
    replace(BASELINE, name="7. Z8 as before D40 (H1 protected level, any imbalance)", z8_legacy=True),
]


# --------------------------------------------------------------------------
# MT5 (read only)
# --------------------------------------------------------------------------

def connect(account: int):
    import MetaTrader5 as mt5
    if not mt5.initialize():
        sys.exit(f"MT5 initialize failed: {mt5.last_error()} - open the terminal and log in to the demo")
    info = mt5.account_info()
    if info is None:
        mt5.shutdown()
        sys.exit("MT5 account info unavailable")
    if info.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
        mt5.shutdown()
        sys.exit("Refusing: the terminal is not logged in to a DEMO account")
    if info.login != account:
        mt5.shutdown()
        sys.exit(f"Refusing: the terminal is logged in to {info.login}, not {account} (D34/D35)")
    return mt5, info


def load_costs(account: int, assumed: float | None, pairs) -> tuple[dict, str]:
    """Per-pair {spread, allin} in pips, and a label for the report header."""
    path = ROOT / "logs" / "accounts" / str(account) / "costs" / "costs.json"
    if assumed is not None:
        return ({p: {"spread": assumed, "allin": assumed} for p in pairs},
                f"ASSUMED {assumed} pips for spread and for spread + commission on every pair "
                "(--assumed-cost); NOT measured")
    if not path.exists():
        sys.exit(f"No measured costs at {path}. Run spread_log.py and costs_report.py first, "
                 "or pass --assumed-cost PIPS for a clearly labelled preview.")
    data = json.loads(path.read_text(encoding="utf-8"))
    out, missing = {}, []
    for p in pairs:
        c = data["pairs"].get(p) or {}
        if c.get("spread_median_pips") is None or c.get("allin_pips") is None:
            missing.append(p)
            continue
        out[p] = {"spread": c["spread_median_pips"], "allin": c["allin_pips"],
                  "source": c.get("commission_source")}
    if missing:
        sys.exit(f"{path} has no measured spread/commission for {', '.join(missing)}")
    label = (f"MEASURED ({path.relative_to(ROOT)}, made {data['made_utc']}): median spread in UK session "
             "hours for the stop buffer; spread + round-trip commission for the 4x rule. "
             + "; ".join(f"{p} {c['spread']:.2f}/{c['allin']:.2f}p ({c['source']})" for p, c in out.items()))
    return out, label


def fetch(mt5, symbol: str, tf: str, start_utc: datetime, end_utc: datetime) -> dict:
    tf_const = {"H4": mt5.TIMEFRAME_H4, "H1": mt5.TIMEFRAME_H1,
                "M15": mt5.TIMEFRAME_M15, "M5": mt5.TIMEFRAME_M5}[tf]
    mt5.symbol_select(symbol, True)  # Market Watch only; history syncs for listed symbols
    # Server clock is ~UTC+2/+3; pad the request and trim after converting.
    # The terminal may still be syncing: the first request can end days early.
    for attempt in range(5):
        rates = mt5.copy_rates_range(symbol, tf_const, start_utc - timedelta(hours=6), end_utc + timedelta(hours=6))
        if rates is None or len(rates) == 0:
            sys.exit(f"No {tf} history for {symbol}: {mt5.last_error()}")
        last = zr.server_to_utc(int(rates["time"][-1]))
        if end_utc.timestamp() - last < 3 * 86400:
            break
        time_module.sleep(3)
    else:
        print(f"WARNING: {symbol} {tf} history ends {uk(last)} UK", flush=True)
    t_utc = np.array([zr.server_to_utc(int(x)) for x in rates["time"]], dtype=np.int64)
    now = int(time_module.time())
    keep = (t_utc >= int(start_utc.timestamp())) & (t_utc + TF_SECONDS[tf] <= min(now, int(end_utc.timestamp())))
    return {
        "time": t_utc[keep],
        "open": rates["open"][keep].astype(float),
        "high": rates["high"][keep].astype(float),
        "low": rates["low"][keep].astype(float),
        "close": rates["close"][keep].astype(float),
    }


def verify_server_clock(mt5, symbol: str) -> str:
    """
    zone_rules.server_to_utc assumes server time = New York + 7 h. Check it on
    this server before using it: every week in the last ~10 months must open
    at Monday 00:00 server time, and the offset now must be what the model
    gives for today. Stops the scan if not.
    """
    r = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_H1, datetime.now(timezone.utc) - timedelta(days=300),
                             datetime.now(timezone.utc) + timedelta(hours=6))
    opens = [int(b["time"]) for a, b in zip(r[:-1], r[1:]) if b["time"] - a["time"] > 24 * 3600]
    bad = [datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %a %H:%M") for t in opens
           if datetime.fromtimestamp(t, timezone.utc).strftime("%a %H:%M") != "Mon 00:00"]
    tick = mt5.symbol_info_tick(symbol)
    offset_now = round((tick.time - time_module.time()) / 3600)
    model_now = round((tick.time - zr.server_to_utc(int(tick.time))) / 3600)
    if bad or offset_now != model_now:
        sys.exit(f"Server clock does not fit New York + 7 h on this server (week opens not at Monday 00:00: "
                 f"{bad[:5]}; offset now {offset_now:+d} h, model {model_now:+d} h). Fix server_to_utc first.")
    return (f"{len(opens)} week opens since {datetime.fromtimestamp(opens[0], timezone.utc):%Y-%m-%d} all at "
            f"Monday 00:00 server time; offset now {offset_now:+d} h = model")


def symbol_spec(mt5, symbol: str) -> dict:
    s = find_symbol(mt5, symbol)
    if s is None:
        sys.exit(f"Symbol {symbol} not available")
    mt5.symbol_select(s.name, True)
    s = mt5.symbol_info(s.name)
    pip = s.point * 10 if s.digits in (3, 5) else s.point
    pip_value_lot = s.trade_tick_value * (pip / s.trade_tick_size)
    return {"name": s.name, "digits": s.digits, "point": s.point, "pip": pip,
            "tick_value": s.trade_tick_value, "tick_size": s.trade_tick_size,
            "volume_min": s.volume_min, "pip_value_lot": pip_value_lot,
            "pip_value_001": pip_value_lot * 0.01}


def history_depth(mt5, symbol: str, tf: str, maxbars: int) -> dict:
    """
    Earliest bar the terminal will hand out. A request that starts before the
    first available bar returns just that bar, so ask for a window in 1971.
    The terminal never returns more than its 'Max bars in chart' setting, so
    a depth close to that many bars means the limit is the terminal, not the
    server.
    """
    tf_const = {"H1": mt5.TIMEFRAME_H1, "M15": mt5.TIMEFRAME_M15, "M5": mt5.TIMEFRAME_M5}[tf]
    r = mt5.copy_rates_range(symbol, tf_const, datetime(1971, 1, 4, tzinfo=timezone.utc),
                             datetime(1971, 1, 10, tzinfo=timezone.utc))
    if r is None or len(r) == 0:
        return {"first": None, "years": None, "bars": None, "capped": None}
    first = zr.server_to_utc(int(r[0]["time"]))
    now = time_module.time()
    # Bars from `first` to now, counted in yearly chunks (one big request is refused)
    bars, t = 0, first
    print(f"  depth {symbol} {tf}: first bar {uk(first)}", flush=True)
    while t < now:
        t2 = min(now, t + 30 * 86400)   # small chunks: a long M5 request is refused
        chunk = mt5.copy_rates_range(symbol, tf_const, datetime.fromtimestamp(t, timezone.utc),
                                     datetime.fromtimestamp(t2, timezone.utc))
        if chunk is None:
            return {"first": first, "years": (now - first) / (365.25 * 86400), "bars": None,
                    "capped": None, "error": str(mt5.last_error())}
        bars += len(chunk)
        t = t2 + 1
    return {"first": first, "years": (now - first) / (365.25 * 86400), "bars": bars,
            "capped": bars >= maxbars * 0.98}


# --------------------------------------------------------------------------
# Scan
# --------------------------------------------------------------------------

class LiveGaps:
    """Fast lookup of the gaps unfilled at bar t (the rules re-check it)."""

    def __init__(self, gaps):
        self.gaps = gaps
        self.i = np.array([g.i for g in gaps], dtype=np.int64)
        self.fill = np.array([g.fill for g in gaps], dtype=np.int64)

    def at(self, t: int):
        if not self.gaps:
            return []
        idx = np.nonzero((self.i + 1 <= t) & (t < self.fill))[0]
        return [self.gaps[k] for k in idx]


def htf_index(htf_time: np.ndarray, tf_sec: int, decision_utc: int) -> int:
    """Last higher-timeframe bar closed by decision_utc (-1 if none)."""
    return int(np.searchsorted(htf_time + tf_sec, decision_utc, side="right")) - 1


def trend_check(direction, h4, h1, i4, i1, use_h4=True):
    """Z6 + S4 + S7 + S8 at one moment. Returns '' if it passes, else the reason."""
    if (use_h4 and i4 < 0) or i1 < 0:
        return "S4 no higher-timeframe history"
    t4, t1 = (h4.trend[i4] if use_h4 else None), h1.trend[i1]
    if t1 == NONE or (use_h4 and t4 == NONE):
        return "S4 no trend yet"
    if use_h4 and t4 != t1:
        return f"S8 H4 {TREND_NAME[t4]} / H1 {TREND_NAME[t1]} disagree"
    if zr.is_ranging(h1.trend, i1):
        return "S7 H1 ranging (2+ flips in 20 bars)"
    if t1 != direction:
        return f"Z6 {'demand' if direction == UP else 'supply'} zone in a {TREND_NAME[t1]}trend"
    return ""


def price_plan(zone, live, t, last_swing, spec, lot=0.01):
    """Stop buffer from the spread; the 4x rule on spread + commission (D37)."""
    stop = zr.stop_price(zone, live, t, spec["pip"], spec["spread_pips"])
    target, kind = zr.target_price(zone, live, t, last_swing)
    stop_pips = abs(zone.near - stop) / spec["pip"]
    fits = zr.risk_fits(stop_pips, spec["pip_value_lot"] * lot, BALANCE, RISK_PCT)
    if target is None:
        return {"stop": stop, "stop_pips": stop_pips, "fits": fits, "target": None,
                "target_kind": kind, "rr": None, "tgt_ok": False, "tgt_why": "no target"}
    ok, why = zr.target_ok(zone.near, stop, target, spec["pip"], spec["allin_pips"])
    rr = abs(target - zone.near) / abs(zone.near - stop)
    return {"stop": stop, "stop_pips": stop_pips, "fits": fits, "target": target,
            "target_kind": kind, "rr": rr, "tgt_ok": ok, "tgt_why": why}


def scan_pair_tf(symbol, tf, z, h4, h1, h4b, h1b, spec, window_start, opts: Options = BASELINE):
    """
    Every Z1-Z4 zone formed in the window, with the rule that stopped it.
    Zones before the window are run through formation too (Z5-Z8), so that
    lever 5 knows which earlier zones were valid; only window zones are kept.
    """
    tf_sec = TF_SECONDS[tf]
    hi, lo, cl, tm = z["high"], z["low"], z["close"], z["time"]
    a = zr.atr(hi, lo, cl)
    zst = zr.structure(hi, lo, cl, a)
    gaps = zr.find_gaps(hi, lo)
    live = LiveGaps(gaps)
    zones = zr.find_zones(hi, lo, gaps)   # ordered by their first imbalance candle
    # Z5 for every zone, before or in the window: D40's Z8 counts only the
    # imbalance candles of zones whose impulse broke structure, by that bar.
    breaks, broke_gaps = [], {}           # broke_gaps: imbalance candle -> bar its zone broke structure
    for zone in zones:
        level = zst.last_high[zone.candle] if zone.direction == UP else zst.last_low[zone.candle]
        b = zr.impulse_break(zone, hi, lo, cl, a, level)
        breaks.append(b)
        if b[0] is not None:
            for i in range(zone.first, zone.last + 1):
                broke_gaps[i] = b[0]
    valid_gaps: dict[int, int] = {}       # imbalance candle -> bar its zone became valid
    out = []
    for zone, (v, why) in zip(zones, breaks):
        d = zone.direction
        rec = {"symbol": symbol, "tf": tf, "zone": zone, "dir": "demand" if d == UP else "supply",
               "time": int(tm[zone.candle]), "height_pips": zone.height / spec["pip"],
               "stage": "formation", "reason": "", "passed": ["Z1-Z4 imbalance + zone candle"],
               "valid_at": None, "touch": None, "trap": None, "plans": {}, "setup": {}}
        if tm[zone.candle] >= window_start:
            out.append(rec)
        elif not opts.z8_valid_only:
            continue

        # Z5 (computed above)
        if v is None:
            rec["reason"] = why
            continue
        rec["valid_at"] = v
        rec["passed"].append("Z5 break of structure")

        # S4/S7/S8/Z6 at the moment the zone became valid
        decided = int(tm[v]) + tf_sec
        i4 = htf_index(h4b["time"], TF_SECONDS["H4"], decided)
        i1 = htf_index(h1b["time"], TF_SECONDS["H1"], decided)
        why = trend_check(d, h4, h1, i4, i1, opts.use_h4)
        if why:
            rec["reason"] = why
            continue
        rec["passed"].append(f"S4/S7/S8/Z6 {'H4+H1' if opts.use_h4 else 'H1'} {TREND_NAME[d]}")

        # Z8 trap (D40): look back to the start of the current leg on the zone
        # timeframe; count only imbalances of zones that broke structure by v.
        if opts.z8_legacy:
            since = int(np.searchsorted(tm, h1b["time"][h1.protected_idx[i1]], side="left"))
            eligible = None
        else:
            since = zr.leg_start(zone, zst)
            eligible = {i for i, b in broke_gaps.items() if b <= v}
        if opts.z8_valid_only:
            valid = {i for i, va in valid_gaps.items() if va <= v}
            eligible = valid if eligible is None else eligible & valid
        trap = zr.trap_gap(zone, live.at(v), v, since, eligible)
        if trap is not None:
            rec["reason"] = "Z8 trap: unfilled imbalance behind the zone"
            rec["trap"] = trap
            continue
        rec["passed"].append("Z8 nothing left behind")
        rec["stage"] = "valid"
        for i in range(zone.first, zone.last + 1):
            valid_gaps[i] = v
        if tm[zone.candle] < window_start:
            continue

        # Z7/Z9 first touch. Stop and target are priced at the bar before it,
        # when the limit order would be sitting at the near edge (or at the
        # last bar if price never came back).
        j, z10 = zr.first_touch(zone, hi, lo, v + 1)
        k = (j - 1) if j is not None else len(cl) - 1
        swing_k = zst.last_high[k] if d == UP else zst.last_low[k]
        for acct in ACCOUNTS:
            p = price_plan(zone, live.at(k), k, swing_k, spec, opts.lot)
            p["qualifies"] = False
            rec["plans"][acct] = p
        if j is None:
            rec["reason"] = "valid, not touched (end of data)"
            continue
        rec["touch"] = j
        rec["z10_same_bar"] = z10
        rec["stage"] = "touched"
        if not zr.in_uk_session(int(tm[j])):
            rec["reason"] = "S1 first touch outside UK session hours (zone used up)"
            continue
        i4 = htf_index(h4b["time"], TF_SECONDS["H4"], int(tm[j]))
        i1 = htf_index(h1b["time"], TF_SECONDS["H1"], int(tm[j]))
        why = trend_check(d, h4, h1, i4, i1, opts.use_h4)
        if why:
            rec["reason"] = why + " at touch"
            continue
        if opts.s9 and not zr.in_discount(d, zone.near, h1.range_lo[i1], h1.range_hi[i1]):
            rec["reason"] = f"S9 entry not in the {'lower' if d == UP else 'upper'} half of the H1 range"
            continue
        rec["passed"].append("S1 UK session, S9 discount/premium")
        # Z9: only the first touch may trade. The chart touch is on the bid;
        # a buy limit needs the ASK (bid + spread) to reach the entry on that bar.
        if not zr.limit_filled(d, zone.near, hi[j], lo[j], spec["spread_pips"] * spec["pip"]):
            rec["reason"] = "Z9 first touch did not fill the limit (ask short of the entry)"
            continue
        rec["passed"].append("limit filled on first touch")
        rec["stage"] = "setup-candidate"

        reasons = {}
        for acct in ACCOUNTS:
            p = rec["plans"][acct]
            p["qualifies"] = p["fits"] and p["tgt_ok"]
            rec["setup"][acct] = p
            if not p["fits"]:
                reasons[acct] = f"stop {p['stop_pips']:.1f}p over 0.5% at {opts.lot} lot"
            elif not p["tgt_ok"]:
                reasons[acct] = p["tgt_why"]
        rec["reason"] = "QUALIFYING setup" if not reasons else "cost/size: " + reasons["ECN"]
    return out, {"gaps": gaps, "zst": zst}


def session_days(times: np.ndarray) -> int:
    return len({zr.uk_date(int(t)) for t in times if zr.in_uk_session(int(t))})


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def pct(n, d):
    return "-" if d == 0 else f"{100 * n / d:.0f}%"


def summarize(recs, days, spec, lot=0.01):
    valid = [r for r in recs if r["stage"] in ("valid", "touched", "setup-candidate")]
    h = np.array([r["height_pips"] for r in valid]) if valid else np.array([])
    row = {"candidates": len(recs), "valid": len(valid), "days": days}
    row["height"] = (np.percentile(h, [10, 25, 50, 75, 90]).round(1).tolist() + [round(float(h.max()), 1)]) if len(h) else None
    for acct in ACCOUNTS:
        fits = sum(1 for r in valid if r["plans"][acct]["fits"])
        tgt = sum(1 for r in valid if r["plans"][acct]["tgt_ok"])
        both = sum(1 for r in valid if r["plans"][acct]["fits"] and r["plans"][acct]["tgt_ok"])
        setups = sum(1 for r in recs if r["setup"].get(acct, {}).get("qualifies"))
        row[acct] = {"fits": pct(fits, len(valid)), "tgt": pct(tgt, len(valid)), "both": pct(both, len(valid)),
                     "setups": setups, "per_day": setups / days if days else 0.0}
    row["touched_in_session_ok"] = sum(1 for r in recs if r["stage"] == "setup-candidate")
    row["max_stop_pips"] = BALANCE * RISK_PCT / 100 / (spec["pip_value_lot"] * lot)
    return row


def funnel(recs):
    c = Counter()
    for r in recs:
        reason = r["reason"]
        key = reason.split(":")[0] if reason.startswith("Z8") else reason
        if reason.startswith("S8"):
            key = "S8 H4/H1 disagree" + (" at touch" if "at touch" in reason else "")
        if reason.startswith("Z6"):
            key = "Z6 zone against trend" + (" at touch" if "at touch" in reason else "")
        if reason.startswith("cost/size"):
            key = "stop over 0.5%" if "over 0.5%" in reason else ("target < 1.5R" if "1.5R" in reason else
                  ("target < 4x cost" if "4x" in reason else "no target"))
        c[key] += 1
    return c


def write_report(path, header, results, specs, funnels):
    L = list(header)
    L += ["", "## Results per pair and zone timeframe", ""]
    L.append("Valid zone = passed Z1-Z5, S4/S7/S8/Z6 and Z8 when it became valid. Stop/target "
             "shares are over valid zones, priced at the bar before the first touch (last bar if untouched). Qualifying setup = "
             "a valid zone whose FIRST touch is inside UK session hours, with H4/H1 trend still "
             "agreeing, not ranging, S9 passing, stop fitting 0.5% of $100 at 0.01 lot, and the "
             "target passing 1.5R and 4x (spread + commission).")
    L.append("")
    L.append("| Pair | TF | Zones (Z1-Z4) | Valid | Height p10/p25/median/p75/p90/max (pips) | Max stop for 0.5% (pips) "
             "| Stop fits | Target ok | Both | Setups | Setups/day |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for (sym, tf), r in results.items():
        hgt = "/".join(str(x) for x in r["height"]) if r["height"] else "-"
        L.append(f"| {sym} | {tf} | {r['candidates']} | {r['valid']} | {hgt} | {r['max_stop_pips']:.1f} "
                 f"| {r['ECN']['fits']} | {r['ECN']['tgt']} | {r['ECN']['both']} | {r['ECN']['setups']} "
                 f"| {r['ECN']['per_day']:.2f} |")
    L += ["", "## All pairs together", "", "| TF | Valid zones | Setups | Setups/day |", "|---|---|---|---|"]
    for tf in ZONE_TFS:
        rs = [r for (s, t), r in results.items() if t == tf]
        days = max(r["days"] for r in rs)
        se = sum(r["ECN"]["setups"] for r in rs)
        L.append(f"| {tf} | {sum(r['valid'] for r in rs)} | {se} | {se / days:.2f} |")
    L.append("")
    L.append("Session days per pair: " + ", ".join(f"{s} {r['days']}" for (s, t), r in results.items() if t == ZONE_TFS[0])
             + ". All-pairs setups/day = total setups / the largest of these.")
    L += ["", "## Where zones drop out (first rule failed)", ""]
    for (sym, tf), c in funnels.items():
        L.append(f"**{sym} {tf}**: " + "; ".join(f"{k} {v}" for k, v in c.most_common()))
        L.append("")
    L += ["## Symbol specs used (from MT5 now)", "", "| Pair | Digits | Pip | Tick value | Tick size | Min lot | Pip value at 0.01 lot ($) |", "|---|---|---|---|---|---|---|"]
    for sym, s in specs.items():
        L.append(f"| {sym} | {s['digits']} | {s['pip']} | {s['tick_value']:.5f} | {s['tick_size']} | {s['volume_min']} | {s['pip_value_001']:.4f} |")
    text = "\n".join(L) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def write_csv(path, recs, tm_by_key):
    cols = ["symbol", "tf", "dir", "zone_time_uk", "near", "far", "height_pips", "stage", "reason",
            "valid_time_uk", "touch_time_uk",
            "stop_pips", "target", "rr"]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in recs:
            tm = tm_by_key[(r["symbol"], r["tf"])]
            plan = r["setup"] or r["plans"]
            def g(acct, k):
                v = plan.get(acct, {}).get(k)
                return "" if v is None else (f"{v:.2f}" if isinstance(v, float) and k != "target" else v)
            w.writerow([r["symbol"], r["tf"], r["dir"], uk(r["time"]), r["zone"].near, r["zone"].far,
                        f"{r['height_pips']:.1f}", r["stage"], r["reason"],
                        uk(tm[r["valid_at"]]) if r["valid_at"] is not None else "",
                        uk(tm[r["touch"]]) if r["touch"] is not None else "",
                        g("ECN", "stop_pips"), g("ECN", "target"), g("ECN", "rr")])


def uk(epoch) -> str:
    return datetime.fromtimestamp(int(epoch), timezone.utc).astimezone(zr.LONDON).strftime("%Y-%m-%d %H:%M")


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------

def pick_charts(all_recs, n, seed=14):
    rnd = random.Random(seed)
    qual = [r for r in all_recs if r["setup"] and any(p.get("qualifies") for p in r["setup"].values())]
    valid_other = [r for r in all_recs if r["stage"] in ("valid", "touched", "setup-candidate") and r not in qual]
    rejected = [r for r in all_recs if r["stage"] == "formation"]
    n_pass = n // 2
    picks = rnd.sample(qual, min(len(qual), (n_pass * 3) // 5))
    picks += rnd.sample(valid_other, min(len(valid_other), n_pass - len(picks)))
    by_reason = defaultdict(list)
    for r in rejected:
        key = r["reason"].split(" ")[0]
        by_reason[key].append(r)
    for v in by_reason.values():
        rnd.shuffle(v)
    keys = sorted(by_reason)
    while len(picks) < n and any(by_reason.values()):
        for k in keys:
            if by_reason[k] and len(picks) < n:
                picks.append(by_reason[k].pop())
    return picks


def draw(rec, z, spec, path):
    """One chart per zone. Two panels (formation | first touch) when they are far apart."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    zone = rec["zone"]
    n = len(z["close"])
    form_end = max(zone.last + 2, rec["valid_at"] or 0)
    touch = rec["touch"]
    if touch is not None and touch - form_end > 120:
        spans = [(max(0, zone.candle - 40), min(n, form_end + 30)), (max(0, touch - 60), min(n, touch + 25))]
    else:
        end = (touch if touch is not None else form_end) + 25
        spans = [(max(0, zone.candle - 40), min(n, end, zone.candle + 400))]
    widths = [b - a for a, b in spans]
    fig, axes = plt.subplots(1, len(spans), figsize=(14, 6.5), dpi=100, sharey=False,
                             gridspec_kw={"width_ratios": widths})
    axes = np.atleast_1d(axes)
    for ax, (a, b) in zip(axes, spans):
        _panel(ax, rec, z, spec, a, b)

    status = "PASS" if any(p.get("qualifies") for p in rec["setup"].values()) else \
             ("VALID" if rec["stage"] != "formation" else "REJECTED")
    fig.suptitle(f"{rec['symbol']} {rec['tf']} {rec['dir']} zone  {uk(rec['time'])} UK   "
                 f"height {rec['height_pips']:.1f} pips\n{status}: {rec['reason']}", fontsize=11, x=0.01, ha="left")
    lines = ["PASSED: " + "; ".join(rec["passed"])]
    for acct in ACCOUNTS:
        p = rec["plans"].get(acct)
        if p:
            rr = "-" if p["rr"] is None else f"{p['rr']:.2f}R"
            lines.append(f"stop {p['stop_pips']:.1f}p ({'fits' if p['fits'] else 'over'} 0.5%), "
                         f"target {rr} {'ok' if p['tgt_ok'] else '(' + p['tgt_why'] + ')'}")
    axes[0].text(0.01, 0.02, "\n".join(lines), transform=axes[0].transAxes, fontsize=8, va="bottom",
                 bbox={"facecolor": "white", "alpha": 0.85, "edgecolor": "#999"})
    axes[-1].legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return status


def _panel(ax, rec, z, spec, a, b):
    from matplotlib.patches import Rectangle

    zone = rec["zone"]
    hi, lo, op, cl, tm = z["high"], z["low"], z["open"], z["close"], z["time"]
    xs = np.arange(a, b)
    for k in xs:
        col = "#2e7d32" if cl[k] >= op[k] else "#c62828"
        ax.vlines(k, lo[k], hi[k], color=col, linewidth=0.8)
        ax.add_patch(Rectangle((k - 0.35, min(op[k], cl[k])), 0.7, max(abs(cl[k] - op[k]), spec["pip"] * 0.05),
                               color=col, linewidth=0))
    end = rec["touch"] if rec["touch"] is not None else b - 1
    zcol = "#1565c0" if zone.direction == UP else "#ef6c00"
    x0, x1 = max(a, zone.candle) - 0.5, min(b - 1, end) + 0.5
    if x1 > x0:
        ax.add_patch(Rectangle((x0, min(zone.near, zone.far)), x1 - x0, zone.height, color=zcol, alpha=0.18, linewidth=0))
        ax.hlines([zone.near], x0, x1, colors=zcol, linewidth=1.2, label="near edge (entry)")
        ax.hlines([zone.far], x0, x1, colors=zcol, linewidth=0.6, linestyles=":", label="far edge")
    for k in range(zone.first, zone.last + 1):
        if a <= k < b:
            g_lo, g_hi = (hi[k - 1], lo[k + 1]) if zone.direction == UP else (hi[k + 1], lo[k - 1])
            ax.add_patch(Rectangle((k - 0.5, g_lo), 1, g_hi - g_lo, color="#fdd835", alpha=0.6, linewidth=0))
    if rec["trap"] is not None and a <= rec["trap"].i < b:
        g = rec["trap"]
        ax.add_patch(Rectangle((g.i - 0.5, g.lo), min(b, (rec["valid_at"] or g.i) + 1) - g.i, g.hi - g.lo,
                               color="#8e24aa", alpha=0.45, linewidth=0, label="Z8 trap imbalance"))
    plan = rec["plans"].get("ECN")
    xp = rec["touch"] if rec["touch"] is not None else rec["valid_at"]
    if plan and xp is not None and a <= xp < b:
        ax.hlines(plan["stop"], xp - 5, xp + 15, colors="#b71c1c", linestyles="--", linewidth=1, label="stop")
        if plan["target"] is not None:
            ax.hlines(plan["target"], xp - 5, xp + 15, colors="#1b5e20", linestyles="--", linewidth=1,
                      label=f"target ({plan['target_kind']})")
    if rec["valid_at"] is not None and a <= rec["valid_at"] < b:
        ax.axvline(rec["valid_at"], color="#555", linestyle=":", linewidth=1, label="Z5 break (valid)")
    if rec["touch"] is not None and a <= rec["touch"] < b:
        ax.axvline(rec["touch"], color="#000", linestyle="-.", linewidth=1, label="first touch")
    step = max(1, (b - a) // 8)
    ax.set_xticks(xs[::step])
    ax.set_xticklabels([uk(tm[k])[5:] for k in xs[::step]], rotation=30, fontsize=8)
    ax.set_xlim(a - 1, b)
    ax.grid(alpha=0.2)


# --------------------------------------------------------------------------

AGENT_CHOICES = [
    # Rule details the strategy text leaves open (scripts/zone_rules.py)
    "ATR(14) = simple mean of the true range, as MT5's iATR (not Wilder smoothing).",
    "S1 tie rule: a swing high is strictly above the 3 bars to its left and at least equal to the 3 to its right (lows mirror).",
    "S2: when two swings of the same kind come with no counted swing between them, the more extreme replaces the other.",
    "S4: protected low = lowest low between the broken high and the break candle (downtrend mirrors).",
    "S6: after a reversal, the new protected high = highest high since the old protected low.",
    "Start-up: no trend until the first body close beyond the latest significant swing.",
    "S5: the level for the next break = highest significant swing high made since the last break; smaller highs are internal.",
    "S9: applied to the entry price (zone near edge) against the H1 range (protected level to latest extreme) at the touch.",
    "Z4: only the far edge extends over the impulse candle's wick; the near edge stays at the zone candle's wick.",
    "Z5: 'last structural high/low' = latest significant swing on the zone timeframe known at the zone candle.",
    "Z5: the impulse ends at the first pullback of 1 x ATR from its extreme; no body close beyond structure by then = rejected.",
    "Z7: an imbalance is filled only when a wick crosses its whole height; partial fills keep it alive.",
    "Z7/Z9: reaching the near edge = first touch = the entry; the zone is used up whether or not a trade was allowed then.",
    "Z8 (D40, owner-approved): traps are same-direction unfilled imbalances, any size, lying at least partly beyond the far edge, formed since the start of the current leg on the zone timeframe (its protected level if that trend is the zone's direction, else its last swing low/high, C1 = 2; from the start of data if neither is known yet), and belonging to a zone whose impulse broke structure (Z5) by the time the zone became valid.",
    "Section 5: the stop is pushed beyond ANY unfilled imbalance it would sit inside (either direction), plus the same buffer.",
    "Section 6: an opposing imbalance's target is its near side (where price reaches it first).",
    # How the scan models time and fills (scripts/zone_scan.py)
    "Fill model: bars are bid; a buy limit fills only if the ASK (bid + measured median spread) reaches the entry on the first-touch bar, a sell limit on the bid; otherwise the zone is used up unfilled (Z9). Buy SL/TP trigger on the bid, sell SL/TP on the ask.",
    "Touch time = open time of the touching bar; section 4 order conditions (session, trend, S7, S9) are checked at that bar.",
    "Higher-timeframe trend at a moment = state after the last H4/H1 bar that had closed by then.",
    "Server clock = New York time + 7 h (fits every 2026 week opening at Monday 00:00 server time).",
    "Pip value = today's MT5 tick value, applied to the whole history.",
    "News blackouts are not modelled (no calendar history).",
]


def run_scan(opts: Options, cache: dict, specs: dict, window_start: int):
    """Scan every pair and zone timeframe of `opts` on the fetched bars."""
    results, funnels, all_recs, data = {}, {}, [], {}
    for sym in opts.pairs:
        bars, h4, h1 = cache[sym]["bars"], cache[sym]["h4"], cache[sym]["h1"]
        for tf in opts.zone_tfs:
            z = bars[tf]
            data[(sym, tf)] = z
            recs, _ = scan_pair_tf(sym, tf, z, h4, h1, bars["H4"], bars["H1"], specs[sym], window_start, opts)
            in_window = z["time"][z["time"] >= window_start]
            results[(sym, tf)] = summarize(recs, session_days(in_window), specs[sym], opts.lot)
            funnels[(sym, tf)] = funnel(recs)
            all_recs += recs
    return results, funnels, all_recs, data


def lever_rows(opts, results):
    rows = []
    for tf in opts.zone_tfs:
        rs = [r for (s, t), r in results.items() if t == tf]
        days = max(r["days"] for r in rs)
        se = sum(r["ECN"]["setups"] for r in rs)
        rows.append({"tf": tf, "valid": sum(r["valid"] for r in rs), "setups": se, "per_day": se / days,
                     "days": days, "per_pair": {s: r["ECN"]["setups"] for (s, t), r in results.items() if t == tf}})
    return rows


def write_levers(path, head, runs, depth, maxbars, cost_label):
    base = {r["tf"]: r for r in runs[0][1]}
    L = list(head) + [
        "",
        "Counts only: no trade outcome or P/L is computed. Each lever changes ONE thing against the "
        "baseline; everything else is strategy v1 as written. 'Setups' = qualifying setups as "
        "defined in zone_scan_report.md.",
        f"Costs: {cost_label}.",
        "Levers 1 and 6 size with a 0.001-lot minimum (ProCent-style, 100 units) on this account's "
        "prices and costs; whether the ECN account itself allows 0.001 lot is in account_check.json.",
        "",
        "| Run | Zone TF | Pairs | Valid zones | Setups | Setups per day | vs baseline |",
        "|---|---|---|---|---|---|---|",
    ]
    for opts, rows in runs:
        for r in rows:
            b0 = base.get(r["tf"])
            if opts is runs[0][0]:
                delta = "-"
            elif b0 is None:
                delta = "no baseline on this TF"
            else:
                delta = f"{r['per_day'] / b0['per_day']:.1f}x" if b0["per_day"] else "baseline 0"
            L.append(f"| {opts.name} | {r['tf']} | {len(opts.pairs)} | {r['valid']} | {r['setups']} "
                     f"| {r['per_day']:.2f} | {delta} |")
    L += ["", "### Setups per pair", ""]
    for opts, rows in runs:
        for r in rows:
            L.append(f"- {opts.name}, {r['tf']}: " + ", ".join(f"{s} {n}" for s, n in r["per_pair"].items()))
    L += ["", "## History available on the demo server (per pair)", "",
          f"The terminal's 'Max bars in chart' is {maxbars:,}. MT5 never returns more bars than that, so where a "
          "depth is marked CAPPED the server may hold more; raising that setting (Tools > Options > Charts) "
          "and re-running would show it.", "",
          "| Pair | TF | First bar (UK) | Years | Bars | Limited by terminal setting? |", "|---|---|---|---|---|---|"]
    for (sym, tf), d in depth.items():
        if d["first"] is None:
            L.append(f"| {sym} | {tf} | none | - | - | - |")
        else:
            bars = "count failed: " + d.get("error", "?") if d["bars"] is None else f"{d['bars']:,}"
            capped = "?" if d["capped"] is None else ("CAPPED" if d["capped"] else "no")
            L.append(f"| {sym} | {tf} | {uk(d['first'])[:10]} | {d['years']:.1f} | {bars} | {capped} |")
    L += ["", "## AGENT choices (the owner can overrule each)", ""]
    L += [f"{k}. {c}" for k, c in enumerate(AGENT_CHOICES, 1)]
    text = "\n".join(L) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--months", type=int, default=6)
    ap.add_argument("--charts", type=int, default=40)
    ap.add_argument("--levers", action="store_true", help="also run the seven one-change levers (counts only)")
    ap.add_argument("--account", type=int, required=True, help="the ECN demo account number (D34)")
    ap.add_argument("--assumed-cost", type=float, default=None,
                    help="preview only: use this many pips instead of measured costs (labelled ASSUMED)")
    args = ap.parse_args()

    global OUT_DIR
    OUT_DIR = ROOT / "logs" / "accounts" / str(args.account) / "calibration"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pairs = list(dict.fromkeys(p for o in ([BASELINE] + (LEVERS if args.levers else [])) for p in o.pairs))
    costs, cost_label = load_costs(args.account, args.assumed_cost, pairs)
    mt5, info = connect(args.account)
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    window_start_dt = end - timedelta(days=round(args.months * 30.44))
    window_start = int(window_start_dt.timestamp())
    fetch_start = window_start_dt - timedelta(days=WARMUP_DAYS)
    maxbars = mt5.terminal_info().maxbars
    cache, specs, counts, depth = {}, {}, {}, {}
    try:
        clock_note = verify_server_clock(mt5, symbol_spec(mt5, PAIRS[0])["name"])
        for sym in pairs:
            specs[sym] = symbol_spec(mt5, sym)
            specs[sym]["spread_pips"] = costs[sym]["spread"]
            specs[sym]["allin_pips"] = costs[sym]["allin"]
            bars = {tf: fetch(mt5, specs[sym]["name"], tf, fetch_start, end) for tf in ("H4", "H1", "M15", "M5")}
            for tf, bz in bars.items():
                counts[(sym, tf)] = (len(bz["time"]), uk(bz["time"][0]), uk(bz["time"][-1]))
            cache[sym] = {"bars": bars,
                          "h4": zr.structure(bars["H4"]["high"], bars["H4"]["low"], bars["H4"]["close"]),
                          "h1": zr.structure(bars["H1"]["high"], bars["H1"]["low"], bars["H1"]["close"])}
            if args.levers:
                for tf in ("M5", "M15", "H1"):
                    depth[(sym, tf)] = history_depth(mt5, specs[sym]["name"], tf, maxbars)
            print(f"fetched {sym} ({time_module.strftime('%H:%M:%S')})", flush=True)
    finally:
        mt5.shutdown()  # read-only session ends; nothing was sent

    header = [
        "# Brave zone scan (read-only)",
        "",
        f"Run: {uk(end.timestamp())} UK. Account: {info.server}, DEMO (trade_mode {info.trade_mode}); "
        "no orders, no Firebase.",
        f"Window: {uk(window_start)} to {uk(end.timestamp())} UK ({args.months} months); "
        f"{WARMUP_DAYS} days of extra history before it to warm up structure.",
        "",
        "## Sources",
        "- Rules: brave-strategy-v1.md (Drive, 14 Dec 2026) S1-S9, Z1-Z10, sections 1, 5, 6; code in scripts/zone_rules.py.",
        "- Risk: brave-plan.md: 0.5% of $100 at 0.01 lot; target >= 1.5R and >= 4x spread.",
        f"- Costs: {cost_label}.",
        "- Prices: MT5 bid bars from the demo terminal; bar counts below.",
        "- Pip value: MT5 trade_tick_value now (one snapshot), applied to the whole history.",
        f"- Server clock: taken as New York time + 7 h (UTC+2 winter, UTC+3 in US summer time), checked on this server: "
        f"{clock_note}.",
        "",
        "## AGENT choices (where the strategy text is silent; owner can overrule)",
        "",
    ] + [f"{k}. {c}" for k, c in enumerate(AGENT_CHOICES, 1)] + [
        "",
        "Days for 'setups/day' = UK weekdays in the window with zone-timeframe bars inside session hours.",
        "",
        "## History pulled (including the warm-up)",
        "",
        "| Pair | TF | Bars | First (UK) | Last (UK) |",
        "|---|---|---|---|---|",
    ] + [f"| {s} | {tf} | {n} | {a} | {b} |" for (s, tf), (n, a, b) in counts.items() if s in BASELINE.pairs]

    results, funnels, all_recs, data = run_scan(BASELINE, cache, specs, window_start)
    text = write_report(OUT_DIR / "zone_scan_report.md", header, results,
                        {s: specs[s] for s in BASELINE.pairs}, funnels)
    tm_by_key = {k: v["time"] for k, v in data.items()}
    for tf in BASELINE.zone_tfs:
        write_csv(OUT_DIR / f"zones_{tf}.csv", [r for r in all_recs if r["tf"] == tf], tm_by_key)

    if args.charts:
        for old in OUT_DIR.glob("zone_*.png"):
            old.unlink()
        picks = pick_charts(all_recs, args.charts)
        for k, rec in enumerate(picks, 1):
            spec = specs[rec["symbol"]]
            name = f"zone_{k:02d}_{rec['symbol']}_{rec['tf']}_{uk(rec['time']).replace('-', '').replace(' ', '-').replace(':', '')}"
            status = draw(rec, data[(rec["symbol"], rec["tf"])], spec, OUT_DIR / f"{name}.png")
            (OUT_DIR / f"{name}.png").rename(OUT_DIR / f"{name}_{status}.png")
        print(f"{len(picks)} charts in {OUT_DIR}")
    print(text)

    if args.levers:
        runs = [(BASELINE, lever_rows(BASELINE, results))]
        for opts in LEVERS:
            res, _, _, _ = run_scan(opts, cache, specs, window_start)
            runs.append((opts, lever_rows(opts, res)))
            print(f"lever done: {opts.name}", flush=True)
        head = ["# Brave zone scan: levers (read-only, counts only)", "",
                f"Run: {uk(end.timestamp())} UK on {info.server} (DEMO). Window: {uk(window_start)} to "
                f"{uk(end.timestamp())} UK. Same sources and AGENT choices as zone_scan_report.md.", "",
                "## Setups per day, one change at a time"]
        print(write_levers(OUT_DIR / "levers_report.md", head, runs, depth, maxbars, cost_label))


if __name__ == "__main__":
    main()
