"""
calibration_review.py: 40 zone charts for the owner's calibration review (2026-12-14).

    .venv\\Scripts\\python.exe scripts\\calibration_review.py build --account 67322577 --assumed-cost 0.2
    .venv\\Scripts\\python.exe scripts\\calibration_review.py serve
    .venv\\Scripts\\python.exe scripts\\calibration_review.py page   (rewrite review.html only)
    .venv\\Scripts\\python.exe scripts\\calibration_review.py compare   (round 1 vs round 2 calls, every chart in the old file)
    .venv\\Scripts\\python.exe scripts\\calibration_review.py redraw --account 67322577 --assumed-cost 0.2

build: runs the zone scan (scripts/zone_scan.py rules, READ-ONLY, demo only),
picks 40 zones with a fixed seed and writes logs/calibration/:
    review.html             one chart at a time, blind: the rule results show only
                            after the owner's call
    review/NN_....png       the 40 charts
    review_items.json       what the page shows (pair, timeframe, rules)
Picks: 20 accepted (passed every rule, a qualifying setup) and 20 rejected,
at least 8 of them by Z8, spread over the 4 pairs and M15/M5. Rejections are
also spread over the rules that decided them.

Charts never show the result: every chart ends BEFORE the bar where price
first comes back to the near edge (the entry), so no bar after it is drawn.
Charts never show the verdict either (2026-12-16): every chart is drawn the
same way from the zone and the bars alone - one panel or two by time to the
return, every unfilled imbalance since the H1 protected level in one neutral
grey (the Z8 trap is not marked), stop and target as priced on the last
drawn bar, no Z5 break line, no rule wording. test_chart_png_is_the_same_
for_accepted_and_rejected checks it.

redraw: draws the same 40 again with the first build's end time; stops
without changing anything if the picks or rule results differ.

Blind mode (2026-12-16): each chart first shows only the image and asks
"Would JeaFx take this zone?" (Y yes / N no / U unsure). The call is final;
only then do the verdict, the deciding rule and the rule list appear, with a
note box for the rule the owner thinks is wrong.

serve: opens the page on http://127.0.0.1:8765/review.html (this PC only)
and saves every answer to logs/calibration/review_answers.csv
(chart, pair, timeframe, accepted/rejected, rule that decided it, my_call,
rules_verdict (yes = accepted), match (yes/no, unsure if my_call is unsure), note).

page: rewrites review.html from review_items.json (no MT5), e.g. after a
change to calibration_review.html.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import tempfile
import webbrowser
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zone_scan as zs  # noqa: E402
import zone_rules as zr  # noqa: E402
from zone_rules import UP  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "logs" / "calibration"
ANSWERS = OUT / "review_answers.csv"


def set_out(path: Path) -> None:
    """Point the page, charts and answers at another folder (checks and tests use a copy)."""
    global OUT, ANSWERS
    OUT = Path(path)
    ANSWERS = OUT / "review_answers.csv"
ANSWER_COLUMNS = ["chart", "pair", "timeframe", "accepted_rejected", "decided_by",
                  "my_call", "rules_verdict", "match", "note"]
CALLS = ("yes", "no", "unsure")
# Round 2 (2026-12-16): the page posts {"round": 2, "rows": [...]}; a page from an
# earlier round (posting a bare list) is refused, so it cannot bring old calls back.
ROUND = 2
OLD_ANSWERS_NAME = "review_answers_old_unblind.csv"   # round 1 calls, made on the old charts
COMPARE_NAME = "rerun_compare.md"
SEED = 1214
N_ACCEPTED, N_REJECTED, MIN_Z8 = 20, 20, 8

# AGENT_CHOICES in zone_scan.py, numbered from 1 as in the scan report.
A = {k: i + 1 for i, k in enumerate([
    "atr", "swing_tie", "s2", "s4", "s6", "startup", "s5", "s9", "z4", "z5_level", "z5_impulse",
    "z7_fill", "first_touch", "z8", "stop", "target", "fill", "touch_time", "htf_time", "clock",
    "pip_value", "news"])}
assert len(A) == len(zs.AGENT_CHOICES)

# The rule steps, in the order the scan applies them.
STEPS = [
    ("zone", "Z1-Z4", "Zone found",
     "An imbalance (a gap between candle 1 and candle 3) with the zone candle right before it.",
     ["z4"]),
    ("z7pre", "Z7", "Imbalance still open at the break",
     "No wick crossed the zone's whole imbalance before structure broke.",
     ["z7_fill"]),
    ("z5", "Z5", "Break of structure",
     "The move away from the zone closed a candle body beyond the last structural high/low "
     "before pulling back 1 x ATR.",
     ["atr", "swing_tie", "z5_level", "z5_impulse"]),
    ("trend", "S4 S7 S8 Z6", "Trend when the zone became valid",
     "H4 and H1 trends agree (S8), H1 is not ranging (S7), and the zone is on the trend's side (Z6).",
     ["swing_tie", "s2", "s4", "s6", "startup", "s5", "htf_time"]),
    ("z8", "Z8", "No trap left behind",
     "No unfilled same-direction imbalance between the H1 protected level and the zone's far edge.",
     ["s4", "z8"]),
    ("touch", "Z7 Z9", "First touch",
     "Price came back to the near edge (the entry). Only this first touch may trade.",
     ["first_touch", "touch_time"]),
    ("s1", "S1", "Touch inside UK session hours",
     "08:00-12:00 or 13:00-17:00 UK.",
     ["touch_time", "clock"]),
    ("trend_touch", "S4 S7 S8 Z6", "Trend still agrees at the touch",
     "Same trend checks again, at the moment of the touch.",
     ["htf_time", "s4", "s6"]),
    ("s9", "S9", "Entry in the right half of the H1 range",
     "Buys in the lower (discount) half, sells in the upper (premium) half.",
     ["s9"]),
    ("fill", "Z9", "Limit order filled on the first touch",
     "For a buy, the ask (bid + spread) reached the entry on the touching bar.",
     ["fill"]),
    ("cost", "Risk/target", "Stop and target fit",
     "Stop fits 0.5% of $100 at 0.01 lot; target at least 1.5R and 4x costs.",
     ["stop", "target", "pip_value"]),
]
STEP_KEYS = [s[0] for s in STEPS]


def failed_step(reason: str) -> str | None:
    """The step a scan reason belongs to; None for a qualifying setup."""
    if reason.startswith("QUALIFYING"):
        return None
    if reason.startswith("Z7 imbalance filled before the break"):
        return "z7pre"
    if reason.startswith("Z5"):
        return "z5"
    if reason.startswith(("S4", "S7", "S8", "Z6")):
        return "trend_touch" if reason.endswith("at touch") else "trend"
    if reason.startswith("Z8"):
        return "z8"
    if reason.startswith("valid, not touched"):
        return "touch"
    if reason.startswith("S1"):
        return "s1"
    if reason.startswith("S9"):
        return "s9"
    if reason.startswith("Z9"):
        return "fill"
    if reason.startswith("cost/size"):
        return "cost"
    raise ValueError(f"unknown scan reason: {reason!r}")


def decided_by(reason: str) -> str:
    """Short label of the rule that decided a zone, for the CSV and the spread of picks."""
    step = failed_step(reason)
    if step is None:
        return "all rules passed"
    return reason.split(":")[0] if step == "cost" else reason


def rule_key(reason: str) -> str:
    step = failed_step(reason)
    return "pass" if step is None else f"{step}:{reason.split(' ')[0]}"


def step_results(reason: str) -> list[dict]:
    """passed / failed / not reached for every step, in plain words."""
    fail = failed_step(reason)
    fail_at = len(STEPS) if fail is None else STEP_KEYS.index(fail)
    out = []
    for k, (key, rules, title, words, agent) in enumerate(STEPS):
        # Z7 is checked bar by bar during the Z5 impulse, so it comes first:
        # a Z5 failure means Z7 held; a Z7 failure means Z5 was never decided.
        result = "passed" if k < fail_at else "failed" if k == fail_at else "not reached"
        out.append({"key": key, "rules": rules, "title": title, "words": words, "result": result,
                    "why": reason if result == "failed" else "",
                    "agent": [A[a] for a in agent]})
    return out


# ---------------------------------------------------------------------------
# Picking
# ---------------------------------------------------------------------------

def cell(r) -> tuple[str, str]:
    return r["symbol"], r["tf"]


def pick_spread(pool: list, n: int, rnd: random.Random, used: Counter, group=None) -> list:
    """n records, each from the least-used (pair, timeframe) so far; round-robin over `group`."""
    pool = list(pool)
    rnd.shuffle(pool)
    groups = defaultdict(list)
    for r in pool:
        groups[group(r) if group else ""].append(r)
    order = sorted(groups)
    rnd.shuffle(order)
    picks = []
    while len(picks) < n and any(groups.values()):
        for g in order:
            if len(picks) >= n or not groups[g]:
                continue
            best = min(groups[g], key=lambda r: used[cell(r)])
            groups[g].remove(best)
            used[cell(best)] += 1
            picks.append(best)
    return picks


def select(all_recs: list, seed: int = SEED) -> list:
    rnd = random.Random(seed)
    used: Counter = Counter()
    accepted = [r for r in all_recs if r["reason"].startswith("QUALIFYING")]
    z8 = [r for r in all_recs if failed_step(r["reason"]) == "z8"]
    other = [r for r in all_recs if failed_step(r["reason"]) not in (None, "z8", "touch")]
    picks = pick_spread(accepted, N_ACCEPTED, rnd, used)
    picks += pick_spread(z8, MIN_Z8, rnd, used)
    picks += pick_spread(other, N_REJECTED - MIN_Z8, rnd, used, group=lambda r: rule_key(r["reason"]))
    if len(picks) < N_ACCEPTED + N_REJECTED:
        sys.exit(f"Only {len(picks)} zones match the pick rules (need {N_ACCEPTED + N_REJECTED})")
    rnd.shuffle(picks)   # accepted and rejected mixed, so the order gives nothing away
    return picks


# ---------------------------------------------------------------------------
# Charts. Blind: every chart is drawn from the zone and the bars alone, the
# same way whatever the rules decided. Nothing a rule computed is drawn (no
# Z8 trap, no Z5 break, no "first touch"), and every chart ends before the
# bar where price first comes back to the near edge, so no outcome shows.
# ---------------------------------------------------------------------------

LEFT_BARS = 40          # bars before the zone candle
SPLIT_AFTER = 150       # return later than this many bars after the zone candle: two panels
LEFT_PANEL_AFTER = 90   # first panel: zone candle + this many bars
RIGHT_PANEL_BARS = 60   # second panel: this many bars up to the return
UNTOUCHED_BARS = 60     # price never came back: bars after the zone's last imbalance candle
Y_SLACK = 0.5           # y-axis: core price range +/- this share of it; imbalances beyond are counted


def spans(rec, n, high=None, low=None) -> tuple[list[tuple[int, int]], int | None]:
    """
    Bar ranges to draw and the bar where price first comes back to the near
    edge (the entry, or where it would have been). Nothing at or after that
    bar is drawn. The layout depends only on the zone and that bar, never
    on a rule result.
    """
    zone = rec["zone"]
    touch = rec["touch"]
    if touch is None and high is not None:
        start = max(zone.last + 1, (rec["valid_at"] or 0) + 1)
        touch, _ = zr.first_touch(zone, high, low, start)
    left = max(0, zone.candle - LEFT_BARS)
    if touch is None:
        return [(left, min(n, zone.last + UNTOUCHED_BARS))], None
    if touch - zone.candle > SPLIT_AFTER:
        cut = zone.candle + LEFT_PANEL_AFTER
        return [(left, cut), (max(cut + 1, touch - RIGHT_PANEL_BARS), touch)], touch
    return [(left, touch)], touch


def lookback_start(rec, z, h1_time, h1_protected_idx) -> int:
    """
    First bar whose imbalances are drawn: the H1 protected level when the
    zone candle closed (the Z8 rule's own lookback, the same for every chart),
    or the chart's left edge if that is earlier.
    """
    tm = z["time"]
    decided = int(tm[rec["zone"].candle]) + zs.TF_SECONDS[rec["tf"]]
    i1 = zs.htf_index(h1_time, zs.TF_SECONDS["H1"], decided)
    left = max(0, rec["zone"].candle - LEFT_BARS)
    if i1 < 0 or h1_protected_idx[i1] < 0:
        return left
    return min(left, int(np.searchsorted(tm, h1_time[h1_protected_idx[i1]], side="left")))


def chart_gaps(zone, gaps, since: int, sp: list[tuple[int, int]]) -> list:
    """
    Every imbalance, either direction, formed since `since` and still unfilled
    on some drawn bar; the zone's own imbalance candles are drawn separately.
    """
    out = []
    for g in gaps:
        if zone.first <= g.i <= zone.last or g.i < since:
            continue
        born = g.i + 1                      # formed by the close of candle i+1
        if any(max(a, born) < min(b, g.fill) for a, b in sp):
            out.append(g)
    return out


def chart_plan(rec, z, gaps, zst, spec, end: int | None) -> dict | None:
    """Stop and target as the order would be priced on the last drawn bar (as the scan does)."""
    if end is None:
        return None
    zone, k = rec["zone"], end - 1
    swing = zst.last_high[k] if zone.direction == UP else zst.last_low[k]
    return zs.price_plan(zone, zs.LiveGaps(gaps).at(k), k, swing, spec)


def chart_context(rec, z, spec, h1_time, h1_protected_idx, zst) -> dict:
    """Everything a chart draws besides the bars: computed the same way for every zone."""
    sp, end = spans(rec, len(z["close"]), z["high"], z["low"])
    gaps = zr.find_gaps(z["high"], z["low"])
    zone = rec["zone"]
    level = (zst.last_high if zone.direction == UP else zst.last_low)[zone.candle]
    level = None if level is None or (isinstance(level, float) and np.isnan(level)) else float(level)
    return {"spans": sp, "end": end, "level": level,
            "gaps": chart_gaps(zone, gaps, lookback_start(rec, z, h1_time, h1_protected_idx), sp),
            "plan": chart_plan(rec, z, gaps, zst, spec, end)}


GAP_STYLE = {"color": "#78909c", "alpha": 0.30, "linewidth": 0}


def draw(rec, z, spec, path: Path, ctx: dict) -> None:
    """Uses only the zone, the bars and ctx: never rec's reason, trap, valid_at, touch or plans."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    sp = ctx["spans"]
    fig, axes = plt.subplots(1, len(sp), figsize=(14, 6.5), dpi=100,
                             gridspec_kw={"width_ratios": [b - a for a, b in sp]})
    axes = np.atleast_1d(axes)
    for ax, (a, b) in zip(axes, sp):
        panel(ax, rec["zone"], z, spec, a, b, ctx)
    fig.suptitle(f"{rec['symbol']} {rec['tf']} {rec['dir']} zone  {zs.uk(rec['time'])} UK   "
                 f"height {rec['height_pips']:.1f} pips", fontsize=11, x=0.01, ha="left")
    handles = {}
    for ax in axes:                         # one legend for the whole figure
        for h, lab in zip(*ax.get_legend_handles_labels()):
            handles.setdefault(lab, h)
    fig.legend(handles.values(), handles.keys(), loc="lower center", ncol=len(handles), fontsize=8,
               frameon=False)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, metadata={"Software": None})
    plt.close(fig)


def panel(ax, zone, z, spec, a, b, ctx):
    from matplotlib.patches import Rectangle

    hi, lo, op, cl, tm = z["high"], z["low"], z["open"], z["close"], z["time"]
    end, plan, level = ctx["end"], ctx["plan"], ctx["level"]
    xs = np.arange(a, b)
    for k in xs:
        col = "#2e7d32" if cl[k] >= op[k] else "#c62828"
        ax.vlines(k, lo[k], hi[k], color=col, linewidth=0.8)
        ax.add_patch(Rectangle((k - 0.35, min(op[k], cl[k])), 0.7, max(abs(cl[k] - op[k]), spec["pip"] * 0.05),
                               color=col, linewidth=0))
    core = [lo[a:b].min(), hi[a:b].max()]

    # Every unfilled imbalance in one neutral style, from the bar it formed until filled.
    labelled = False
    for g in ctx["gaps"]:
        x0, x1 = max(a, g.i) - 0.5, min(b, g.fill) - 0.5
        if x1 <= x0:
            continue
        ax.add_patch(Rectangle((x0, g.lo), x1 - x0, g.hi - g.lo, **GAP_STYLE,
                               label=None if labelled else "unfilled imbalance"))
        labelled = True

    zcol = "#1565c0" if zone.direction == UP else "#ef6c00"
    x0, x1 = max(a, zone.candle) - 0.5, b + 0.5
    if x1 > x0:
        ax.add_patch(Rectangle((x0, min(zone.near, zone.far)), x1 - x0, zone.height, color=zcol, alpha=0.18,
                               linewidth=0))
        ax.hlines([zone.near], x0, x1, colors=zcol, linewidth=1.2, label="near edge (entry)")
        ax.hlines([zone.far], x0, x1, colors=zcol, linewidth=0.6, linestyles=":", label="far edge")
        core += [zone.near, zone.far]
    for k in range(zone.first, zone.last + 1):
        if a <= k < b:
            g_lo, g_hi = (hi[k - 1], lo[k + 1]) if zone.direction == UP else (hi[k + 1], lo[k - 1])
            ax.add_patch(Rectangle((k - 0.5, g_lo), 1, g_hi - g_lo, color="#fdd835", alpha=0.6, linewidth=0,
                                   label="zone imbalance"))
    if level is not None:
        ax.hlines(level, max(a, zone.candle) - 0.5, b + 0.5, colors="#455a64", linestyles="-",
                  linewidth=0.9, alpha=0.8, label="structure level before the zone")
    if end is not None and b == end:
        if plan:
            ax.hlines(plan["stop"], b - 8, b + 0.5, colors="#b71c1c", linestyles="--", linewidth=1, label="stop")
            core.append(plan["stop"])
            if plan["target"] is not None:
                ax.hlines(plan["target"], b - 8, b + 0.5, colors="#1b5e20", linestyles="--", linewidth=1,
                          label="target")
                core.append(plan["target"])
        ax.axvline(b - 0.5, color="#000", linestyle="-.", linewidth=1,
                   label="price back at the near edge (chart ends)")

    # Same y-axis rule on every chart; imbalances beyond it are counted, not hidden silently.
    c_lo, c_hi = min(core), max(core)
    pad = (c_hi - c_lo) * Y_SLACK
    y_lo, y_hi = c_lo - pad, c_hi + pad
    shown = [g for g in ctx["gaps"] if max(a, g.i) < min(b, g.fill)]
    below = sum(g.hi < y_lo for g in shown)
    above = sum(g.lo > y_hi for g in shown)
    v_lo = min([c_lo] + [g.lo for g in shown if g.hi >= y_lo])
    v_hi = max([c_hi] + [g.hi for g in shown if g.lo <= y_hi])
    m = (v_hi - v_lo) * 0.03
    ax.set_ylim(max(y_lo, v_lo - m), min(y_hi, v_hi + m))
    for n, where, y in ((below, "below", 0.01), (above, "above", 0.99)):
        if n:
            ax.text(0.01, y, f"{n} more unfilled imbalance{'s' if n > 1 else ''} {where} (off chart)",
                    transform=ax.transAxes, fontsize=8, color="#546e7a", va="bottom" if y < 0.5 else "top")
    step = max(1, (b - a) // 8)
    ax.set_xticks(xs[::step])
    ax.set_xticklabels([zs.uk(tm[k])[5:] for k in xs[::step]], rotation=30, fontsize=8)
    ax.set_xlim(a - 1, b + 1)
    ax.grid(alpha=0.2)



def item(rec, k: int, png: str) -> dict:
    plan = rec["plans"].get("ECN")
    plan_text = ""
    if plan and rec["touch"] is not None:
        rr = "no target" if plan["rr"] is None else f"{plan['rr']:.2f}R"
        plan_text = (f"Stop {plan['stop_pips']:.1f} pips ({'fits' if plan['fits'] else 'over'} 0.5%), "
                     f"target {rr}" + ("" if plan["tgt_ok"] else f" ({plan['tgt_why']})"))
    step = failed_step(rec["reason"])
    return {"n": k, "chart": png, "pair": rec["symbol"], "timeframe": rec["tf"],
            "direction": rec["dir"], "zone_time_uk": zs.uk(rec["time"]),
            "height_pips": round(rec["height_pips"], 1),
            "verdict": "accepted" if step is None else "rejected",
            "decided_by": decided_by(rec["reason"]), "plan": plan_text,
            "steps": step_results(rec["reason"])}


# ---------------------------------------------------------------------------
# build / redraw
# ---------------------------------------------------------------------------

def scan(args, end: datetime):
    """Read-only zone scan over the `args.months` before `end` (UTC)."""
    pairs = list(zs.BASELINE.pairs)
    costs, cost_label = zs.load_costs(args.account, args.assumed_cost, pairs)
    mt5, info = zs.connect(args.account)
    window_start_dt = end - timedelta(days=round(args.months * 30.44))
    fetch_start = window_start_dt - timedelta(days=zs.WARMUP_DAYS)
    cache, specs = {}, {}
    try:
        for sym in pairs:
            specs[sym] = zs.symbol_spec(mt5, sym)
            specs[sym]["spread_pips"] = costs[sym]["spread"]
            specs[sym]["allin_pips"] = costs[sym]["allin"]
            bars = {tf: zs.fetch(mt5, specs[sym]["name"], tf, fetch_start, end) for tf in ("H4", "H1", "M15", "M5")}
            cache[sym] = {"bars": bars,
                          "h4": zs.zr.structure(bars["H4"]["high"], bars["H4"]["low"], bars["H4"]["close"]),
                          "h1": zs.zr.structure(bars["H1"]["high"], bars["H1"]["low"], bars["H1"]["close"])}
            print(f"fetched {sym}", flush=True)
    finally:
        mt5.shutdown()   # read-only; nothing was sent
    _, _, all_recs, data = zs.run_scan(zs.BASELINE, cache, specs, int(window_start_dt.timestamp()))
    meta = {"made_uk": zs.uk(end.timestamp()), "end_utc": int(end.timestamp()),
            "account": f"{info.server} {info.login} (DEMO)",
            "window_uk": f"{zs.uk(window_start_dt.timestamp())} to {zs.uk(end.timestamp())}",
            "costs": cost_label, "seed": SEED, "agent_choices": zs.AGENT_CHOICES}
    return select(all_recs), data, cache, specs, meta


def png_name(k: int, rec) -> str:
    return f"review/{k:02d}_{rec['symbol']}_{rec['tf']}_{zs.uk(rec['time']).replace('-', '').replace(' ', '-').replace(':', '')}.png"


def draw_all(picks, data, cache, specs, out: Path) -> list:
    review_dir = out / "review"
    review_dir.mkdir(parents=True, exist_ok=True)
    for old in review_dir.glob("*.png"):
        old.unlink()
    items, zst_cache = [], {}
    for k, rec in enumerate(picks, 1):
        z, key = data[cell(rec)], cell(rec)
        if key not in zst_cache:
            zst_cache[key] = zr.structure(z["high"], z["low"], z["close"], zr.atr(z["high"], z["low"], z["close"]))
        c = cache[rec["symbol"]]
        ctx = chart_context(rec, z, specs[rec["symbol"]], c["bars"]["H1"]["time"], c["h1"].protected_idx,
                            zst_cache[key])
        check_plan(rec, ctx)
        png = png_name(k, rec)
        draw(rec, z, specs[rec["symbol"]], out / png, ctx)
        items.append(item(rec, k, png))
    return items


def check_plan(rec, ctx) -> None:
    """Where the scan priced an order, the chart's stop and target must be the scan's."""
    plan = rec["plans"].get("ECN")
    if plan and rec["touch"] is not None:
        if ctx["end"] != rec["touch"] or ctx["plan"]["stop"] != plan["stop"] or ctx["plan"]["target"] != plan["target"]:
            raise RuntimeError(f"chart stop/target differ from the scan for {rec['symbol']} {rec['tf']} {rec['time']}")


def build(args) -> None:
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    picks, data, cache, specs, meta = scan(args, end)
    meta["items"] = draw_all(picks, data, cache, specs, OUT)
    (OUT / "review_items.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    write_page(meta)
    summary(meta["items"])


def redraw(args) -> None:
    """Draw the same 40 again: re-scan with the first build's end time and check every pick matches."""
    old = json.loads((OUT / "review_items.json").read_text(encoding="utf-8"))
    if "end_utc" in old:
        end = datetime.fromtimestamp(old["end_utc"], timezone.utc)
    else:   # first build stored only the UK minute; it ended on a whole minute
        end = datetime.strptime(old["made_uk"], "%Y-%m-%d %H:%M").replace(tzinfo=zr.LONDON).astimezone(timezone.utc)
    picks, data, cache, specs, meta = scan(args, end)
    if meta["costs"] != old["costs"] or meta["window_uk"] != old["window_uk"]:
        sys.exit("Costs or window differ from the first build: give the same --account/--assumed-cost/--months")
    if [png_name(k, r) for k, r in enumerate(picks, 1)] != [it["chart"] for it in old["items"]]:
        sys.exit("The re-scan picked different zones (broker history changed?): nothing redrawn")
    staging = Path(tempfile.mkdtemp(prefix="redraw_", dir=str(OUT)))
    try:
        items = draw_all(picks, data, cache, specs, staging)
        if items != old["items"]:
            sys.exit("Verdicts or rule results differ from the first build: nothing redrawn")
        review_dir = OUT / "review"
        for f in review_dir.glob("*.png"):
            f.unlink()
        for f in (staging / "review").glob("*.png"):
            f.replace(review_dir / f.name)
    finally:
        for f in staging.rglob("*"):
            if f.is_file():
                f.unlink()
        for d in sorted(staging.rglob("*"), reverse=True):
            d.rmdir()
        staging.rmdir()
    meta["items"] = items
    (OUT / "review_items.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    write_page(meta)
    summary(items)



def summary(items: list) -> None:
    v = Counter(i["verdict"] for i in items)
    print(f"{len(items)} charts: {v['accepted']} accepted, {v['rejected']} rejected "
          f"({sum(i['decided_by'].startswith('Z8') for i in items)} by Z8)")
    print("per pair/timeframe:", dict(sorted(Counter(f"{i['pair']} {i['timeframe']}" for i in items).items())))
    print("rejected by:", dict(Counter(i["decided_by"] for i in items if i["verdict"] == "rejected")))


def chart_hash(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.exists() else "missing"


def write_page(meta: dict) -> None:
    # Each chart URL carries a hash of its file, so a browser can never show a cached older drawing.
    meta = dict(meta, items=[dict(it, v=chart_hash(OUT / it["chart"])) for it in meta["items"]])
    template = (Path(__file__).resolve().parent / "calibration_review.html").read_text(encoding="utf-8")
    data = json.dumps(meta).replace("</", "<\\/")
    (OUT / "review.html").write_text(template.replace("/*__DATA__*/null", data), encoding="utf-8")


# ---------------------------------------------------------------------------
# serve: page + answers CSV, on this PC only
# ---------------------------------------------------------------------------

def read_answers(path: Path | None = None) -> list[dict]:
    path = path or ANSWERS
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except FileNotFoundError:
        return []


def match(my_call: str, rules_verdict: str) -> str:
    """yes/no: does the owner's call agree with the rules; unsure when the call was unsure."""
    if my_call not in CALLS:
        return ""
    return "unsure" if my_call == "unsure" else "yes" if my_call == rules_verdict else "no"


def answer_row(r: dict) -> dict:
    """One CSV row; rules_verdict and match are derived here, so the CSV is always consistent."""
    out = {c: str(r.get(c, "") or "") for c in ANSWER_COLUMNS}
    if out["my_call"] not in CALLS:
        raise ValueError(f"my_call must be one of {CALLS}, got {out['my_call']!r} ({out['chart']})")
    if out["accepted_rejected"] not in ("accepted", "rejected"):
        raise ValueError(f"accepted_rejected must be accepted or rejected ({out['chart']})")
    out["rules_verdict"] = "yes" if out["accepted_rejected"] == "accepted" else "no"
    out["match"] = match(out["my_call"], out["rules_verdict"])
    return out


def set_aside_old_answers(path: Path | None = None) -> Path | None:
    """An answers CSV from before blind mode (no my_call column) is renamed, never overwritten."""
    path = path or ANSWERS
    if not path.exists():
        return None
    with open(path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f), [])
    if "my_call" in header:
        return None
    old = path.with_name(f"{path.stem}_before_blind_{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")
    path.replace(old)
    return old


def chart_no(chart: str) -> int:
    return int(chart.split("_")[0])


def compare_calls(old: list[dict], new: list[dict], charts: range) -> dict:
    """Round 1 (old charts) against round 2 (blind charts) for the redone charts."""
    old_by = {r["chart"]: r for r in old if chart_no(r["chart"]) in charts}
    new_by = {r["chart"]: r for r in new}
    rows, missing = [], []
    for chart in sorted(old_by):
        o, n = old_by[chart], new_by.get(chart)
        if not n or not n.get("my_call"):
            missing.append(chart)
            continue
        rules = "yes" if o["accepted_rejected"] == "accepted" else "no"
        rows.append({"chart": chart, "pair": o["pair"], "timeframe": o["timeframe"],
                     "rules_verdict": rules, "decided_by": o["decided_by"],
                     "old_call": o["my_call"], "new_call": n["my_call"],
                     "changed": o["my_call"] != n["my_call"],
                     "old_match": match(o["my_call"], rules), "new_match": match(n["my_call"], rules),
                     "old_note": o.get("note", ""), "new_note": n.get("note", "")})
    by_rule: dict[str, list] = defaultdict(list)
    for r in rows:
        by_rule[r["decided_by"]].append(r)
    return {"rows": rows, "missing": missing, "changed": sum(r["changed"] for r in rows),
            "by_rule": {k: (sum(r["changed"] for r in v), len(v)) for k, v in sorted(by_rule.items())},
            "old_matches": sum(r["old_match"] == "yes" for r in rows),
            "new_matches": sum(r["new_match"] == "yes" for r in rows)}


def compare_report(c: dict, charts: range) -> str:
    n = len(c["rows"])
    done = sorted(r["chart"].split("_")[0] for r in c["rows"]) + sorted(m.split("_")[0] for m in c["missing"])
    span = f"{min(done)}-{max(done)}" if done else "none"
    out = [f"# Calibration review: old vs blind calls ({len(done)} charts, {span})", "",
           f"Old calls: `{OLD_ANSWERS_NAME}` (charts that showed the Z8 trap, stop/target and"
           " end-line wording only for some verdicts). New calls: `review_answers.csv`, made on the"
           " redrawn verdict-blind charts. Note: the verdicts of these charts were seen after the old"
           " calls, so the new calls are not fully blind either.", ""]
    if c["missing"]:
        out += [f"**Not yet answered again ({len(c['missing'])}):** "
                + ", ".join(m.split("_")[0] for m in c["missing"]), ""]
    if not n:
        return "\n".join(out + ["Nothing to compare yet.", ""])
    out += [f"- Changed: **{c['changed']} of {n}**",
            f"- Agreed with the rules (yes/no only, unsure never counts): old {c['old_matches']} of {n},"
            f" new {c['new_matches']} of {n}", "",
            "## Changes by the rule that decided the chart", "",
            "| Decided by | Changed | Charts |", "|---|---|---|"]
    out += [f"| {k} | {ch} | {tot} |" for k, (ch, tot) in c["by_rule"].items()]
    out += ["", "## Every chart", "",
            "| Chart | Pair | Rules | Decided by | Old | New | Changed | Old note | New note |",
            "|---|---|---|---|---|---|---|---|---|"]
    cell_ = lambda t: str(t).replace("|", "/").replace("\n", " ")
    for r in c["rows"]:
        out.append(f"| {r['chart'].split('_')[0]} | {r['pair']} {r['timeframe']} | {r['rules_verdict']} | "
                   f"{cell_(r['decided_by'])} | {r['old_call']} | {r['new_call']} | "
                   f"{'**yes**' if r['changed'] else 'no'} | {cell_(r['old_note'])} | {cell_(r['new_note'])} |")
    return "\n".join(out) + "\n"


def compare(first: int = 1, last: int = 40) -> Path:
    charts = range(first, last + 1)
    old = read_answers(OUT / OLD_ANSWERS_NAME)
    if not old:
        sys.exit(f"{OUT / OLD_ANSWERS_NAME} not found or empty")
    c = compare_calls(old, read_answers(), charts)
    path = OUT / COMPARE_NAME
    path.write_text(compare_report(c, charts), encoding="utf-8")
    return path


def write_answers(rows: list[dict], path: Path | None = None) -> None:
    """All answers, one row per chart, written atomically (to ANSWERS as it is at call time)."""
    path = path or ANSWERS
    clean = [answer_row(r) for r in rows if r.get("chart")]
    clean.sort(key=lambda r: r["chart"])
    fd, tmp = tempfile.mkstemp(prefix="answers_", suffix=".csv", dir=str(path.parent))
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=ANSWER_COLUMNS)
        w.writeheader()
        w.writerows(clean)
    Path(tmp).replace(path)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(OUT), **kw)

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")   # always the current page and charts
        super().end_headers()

    def _json(self, code: int, body) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/answers":
            return self._json(200, read_answers())
        return super().do_GET()

    def do_POST(self):
        if self.path != "/answers":
            return self._json(404, {"error": "not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if not isinstance(body, dict) or body.get("round") != ROUND:
                return self._json(409, {"error": "this page is out of date: reload it"})
            rows = body.get("rows")
            if not isinstance(rows, list):
                raise ValueError("expected a list of rows")
            write_answers(rows)
            return self._json(200, {"saved": len(rows), "file": str(ANSWERS)})
        except (ValueError, OSError) as e:
            return self._json(400, {"error": str(e)})


def serve(args) -> None:
    if not (OUT / "review.html").exists():
        sys.exit(f"{OUT / 'review.html'} not found: run the build first")
    old = set_aside_old_answers()
    if old:
        print(f"Answers from before blind mode kept as {old}")
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/review.html"
    print(f"Review page: {url}\nAnswers: {ANSWERS}\nCtrl+C to stop.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--account", type=int, required=True)
    b.add_argument("--months", type=int, default=6)
    b.add_argument("--assumed-cost", type=float, default=None)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    r = sub.add_parser("redraw", help="draw the same 40 charts again (same end time, checked)")
    r.add_argument("--account", type=int, required=True)
    r.add_argument("--months", type=int, default=6)
    r.add_argument("--assumed-cost", type=float, default=None)
    p = sub.add_parser("page")
    c = sub.add_parser("compare", help=f"old vs new calls on the redone charts -> {COMPARE_NAME}")
    c.add_argument("--first", type=int, default=1)
    c.add_argument("--last", type=int, default=40)
    for q in (s, p, c):
        q.add_argument("--out", type=Path, default=None,
                       help="folder with review.html etc. (default logs/calibration); use a copy for checks")
    args = ap.parse_args()
    if getattr(args, "out", None):
        set_out(args.out)
    if args.cmd == "build":
        build(args)
    elif args.cmd == "redraw":
        redraw(args)
    elif args.cmd == "serve":
        serve(args)
    elif args.cmd == "compare":
        path = compare(args.first, args.last)
        print(path.read_text(encoding="utf-8"))
    else:
        write_page(json.loads((OUT / "review_items.json").read_text(encoding="utf-8")))
        print(f"wrote {OUT / 'review.html'}")


if __name__ == "__main__":
    main()
