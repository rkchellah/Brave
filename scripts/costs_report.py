"""
Measured ECN costs (D37), read-only.

1. Spread: summarises logs/accounts/<account>/costs/spreads.csv written by
   spread_log.py (per pair: samples, days, median, mean, p90, max; median by
   UK hour).
2. Commission: reads the account's MT5 deal history (the owner's manual
   0.01-lot trades) and shows, per closed position, the commission and fee
   on the opening and closing deals, and the rate per USD 1 million of
   notional.
3. Writes logs/accounts/<account>/costs/costs.json, which zone_scan.py uses:
   per pair the median spread (pips), round-trip commission (pips) and the
   two added together.

For a pair with its own measured trade, its own commission is used. For the
others the median measured rate per million is applied to that pair's
notional (base currency in USD at today's price) and marked "derived".

READ-ONLY: history and prices only; no orders, no Firebase.

    .venv\\Scripts\\python.exe scripts\\costs_report.py --account 12345678 --since 2026-12-15
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zone_rules as zr  # noqa: E402
from account_check import PAIRS, find_symbol  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def spread_summary(path: Path) -> dict:
    rows = defaultdict(list)
    by_hour = defaultdict(lambda: defaultdict(list))
    days = defaultdict(set)
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["stale"] != "0" or not r["spread_pips"]:
                continue
            v = float(r["spread_pips"])
            rows[r["pair"]].append(v)
            by_hour[r["pair"]][r["uk_time"][11:13]].append(v)
            days[r["pair"]].add(r["uk_time"][:10])
    out = {}
    for pair, v in rows.items():
        a = np.array(v)
        out[pair] = {"samples": len(v), "days": len(days[pair]), "median": float(np.median(a)),
                     "mean": float(a.mean()), "p90": float(np.percentile(a, 90)), "max": float(a.max()),
                     "median_by_uk_hour": {h: float(np.median(x)) for h, x in sorted(by_hour[pair].items())}}
    return out


def usd_per_base(mt5, base: str) -> float | None:
    if base == "USD":
        return 1.0
    for name, invert in ((f"{base}USD", False), (f"USD{base}", True)):
        s = find_symbol(mt5, name)
        if s is not None:
            t = mt5.symbol_info_tick(s.name)
            if t and t.bid > 0:
                return 1 / t.bid if invert else t.bid
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", type=int, required=True)
    ap.add_argument("--since", required=True, help="first day of deal history to read (YYYY-MM-DD, UTC)")
    args = ap.parse_args()

    import MetaTrader5 as mt5
    if not mt5.initialize():
        sys.exit(f"MT5 initialize failed: {mt5.last_error()}")
    info = mt5.account_info()
    if info is None or info.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO or info.login != args.account:
        mt5.shutdown()
        sys.exit(f"Refusing: terminal is not logged in to demo account {args.account}")
    if info.currency != "USD":
        print(f"WARNING: account currency is {info.currency}; commissions are in {info.currency}")

    costs_dir = ROOT / "logs" / "accounts" / str(args.account) / "costs"
    spreads = spread_summary(costs_dir / "spreads.csv")

    since = datetime.strptime(args.since, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    deals = mt5.history_deals_get(since - timedelta(days=1), datetime.now(timezone.utc) + timedelta(days=1)) or []
    positions = defaultdict(list)
    for d in deals:
        if d.type in (mt5.DEAL_TYPE_BUY, mt5.DEAL_TYPE_SELL):
            positions[d.position_id].append(d)

    specs, measured = {}, []
    try:
        for pair in PAIRS:
            s = find_symbol(mt5, pair)
            if s is None:
                continue
            pip = s.point * 10 if s.digits in (3, 5) else s.point
            specs[pair] = {"name": s.name, "pip_value_per_lot": s.trade_tick_value * pip / s.trade_tick_size,
                           "contract": s.trade_contract_size, "usd_per_base": usd_per_base(mt5, s.currency_base)}
        name_to_pair = {v["name"]: k for k, v in specs.items()}
        for pid, ds in positions.items():
            ins = [d for d in ds if d.entry == mt5.DEAL_ENTRY_IN]
            outs = [d for d in ds if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY)]
            if not ins or not outs:
                continue
            pair = name_to_pair.get(ins[0].symbol)
            vol = sum(d.volume for d in ins)
            c_in = sum(d.commission + d.fee for d in ins)
            c_out = sum(d.commission + d.fee for d in outs)
            usd_base = specs[pair]["usd_per_base"] if pair else None
            notional = vol * specs[pair]["contract"] * usd_base if pair and usd_base else None
            rt = -(c_in + c_out)
            measured.append({
                "position": pid, "symbol": ins[0].symbol, "pair": pair, "volume": vol,
                "open_utc": datetime.fromtimestamp(zr.server_to_utc(ins[0].time), timezone.utc).isoformat(),
                "commission_open": c_in, "commission_close": c_out, "swap": sum(d.swap for d in outs),
                "roundtrip_per_lot": rt / vol,
                "rate_per_million_per_side": (rt / 2) / notional * 1e6 if notional else None,
            })
    finally:
        mt5.shutdown()

    rates = [m["rate_per_million_per_side"] for m in measured if m["rate_per_million_per_side"] is not None]
    rate = statistics.median(rates) if rates else None
    costs = {"account": args.account, "server": info.server,
             "made_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "commission_rate_per_million_per_side": rate, "trades": measured, "pairs": {}}
    print(f"Account {info.login} on {info.server}\n")
    print("Closed positions found:")
    for m in measured:
        r = m["rate_per_million_per_side"]
        print(f"  {m['symbol']} {m['volume']} lot: commission open {m['commission_open']:.4f}, close "
              f"{m['commission_close']:.4f} -> {m['roundtrip_per_lot']:.2f} per lot round trip"
              + (f", {r:.2f} per million per side" if r is not None else ""))
    if not measured:
        print("  none - place the manual trades, close them, then run this again")
    if len(rates) > 1 and (max(rates) - min(rates)) > 0.05 * statistics.median(rates):
        print("WARNING: the measured rates differ by more than 5%; check the trades before using them")

    print(f"\n{'pair':8} {'spread median':>13} {'p90':>6} {'days':>5} {'commission RT':>14} {'all-in':>7}  source")
    for pair, sp in specs.items():
        sp_sum = spreads.get(pair)
        own = [m for m in measured if m["pair"] == pair]
        if own:
            c_lot, src = statistics.median(m["roundtrip_per_lot"] for m in own), "measured"
        elif rate is not None and sp["usd_per_base"]:
            c_lot, src = 2 * rate * sp["contract"] * sp["usd_per_base"] / 1e6, "derived from rate"
        else:
            c_lot, src = None, "none"
        c_pips = c_lot / sp["pip_value_per_lot"] if c_lot is not None else None
        spread = sp_sum["median"] if sp_sum else None
        allin = spread + c_pips if spread is not None and c_pips is not None else None
        costs["pairs"][pair] = {"symbol": sp["name"], "spread_median_pips": spread,
                                "spread": sp_sum, "commission_rt_per_lot": c_lot,
                                "commission_rt_pips": c_pips, "commission_source": src,
                                "allin_pips": allin}
        fmt = lambda x, n=2: "-" if x is None else f"{x:.{n}f}"
        print(f"{pair:8} {fmt(spread):>13} {fmt(sp_sum['p90'] if sp_sum else None):>6} "
              f"{(sp_sum['days'] if sp_sum else 0):>5} {fmt(c_pips):>14} {fmt(allin):>7}  {src}")

    costs_dir.mkdir(parents=True, exist_ok=True)
    (costs_dir / "costs.json").write_text(json.dumps(costs, indent=2), encoding="utf-8")
    print(f"\nsaved {costs_dir / 'costs.json'}")


if __name__ == "__main__":
    main()
