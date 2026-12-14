"""
Read-only account check (D34): what the logged-in MT5 demo account offers.

Reports the account (server, login, demo/real, hedging/netting, leverage,
currency) and, per pair, the broker's symbol name, digits, volume_min,
volume_step, trade_tick_value/size, contract size and commission-relevant
currencies. Saves a JSON snapshot in logs/accounts/<login>/account_check.json
and, with --compare, lists every difference from another snapshot.

READ-ONLY: no orders, no Firebase. Attaches to the running terminal.

    .venv\\Scripts\\python.exe scripts\\account_check.py --account 12345678
    .venv\\Scripts\\python.exe scripts\\account_check.py --account 12345678 --compare logs\\accounts\\<pro>\\account_check.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAIRS = ["EURUSD", "USDJPY", "GBPUSD", "USDCAD", "AUDUSD", "NZDUSD", "USDCHF", "EURGBP"]
MARGIN_MODES = {0: "netting (retail)", 1: "exchange", 2: "hedging (retail)"}


def connect(expected_login: int | None):
    import MetaTrader5 as mt5
    if not mt5.initialize():
        sys.exit(f"MT5 initialize failed: {mt5.last_error()}")
    info = mt5.account_info()
    if info is None or info.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
        mt5.shutdown()
        sys.exit("Refusing: the terminal is not logged in to a DEMO account")
    if expected_login is not None and info.login != expected_login:
        mt5.shutdown()
        sys.exit(f"Refusing: the terminal is logged in to {info.login}, not {expected_login}")
    return mt5, info


def find_symbol(mt5, pair: str):
    """The broker's name for a pair: exact match, else one with a suffix/prefix."""
    s = mt5.symbol_info(pair)
    if s is not None:
        return s
    matches = [x for x in (mt5.symbols_get(f"*{pair}*") or [])
               if x.currency_base + x.currency_profit == pair]
    return matches[0] if len(matches) == 1 else None


def snapshot(mt5, info) -> dict:
    out = {
        "taken_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "account": {
            "login": info.login, "server": info.server, "company": info.company,
            "trade_mode": info.trade_mode, "margin_mode": MARGIN_MODES.get(info.margin_mode, info.margin_mode),
            "leverage": info.leverage, "currency": info.currency, "balance": info.balance,
            "limit_orders": info.limit_orders,
        },
        "symbols": {},
    }
    for pair in PAIRS:
        s = find_symbol(mt5, pair)
        if s is None:
            out["symbols"][pair] = None
            continue
        mt5.symbol_select(s.name, True)
        s = mt5.symbol_info(s.name)
        for _ in range(10):   # a newly selected symbol has no quote for a moment
            if s.trade_tick_value > 0 and mt5.symbol_info_tick(s.name) is not None:
                break
            time.sleep(1)
            s = mt5.symbol_info(s.name)
        pip = s.point * 10 if s.digits in (3, 5) else s.point
        out["symbols"][pair] = {
            "name": s.name, "digits": s.digits, "point": s.point,
            "volume_min": s.volume_min, "volume_step": s.volume_step, "volume_max": s.volume_max,
            "trade_tick_value": round(s.trade_tick_value, 6), "trade_tick_size": s.trade_tick_size,
            "contract_size": s.trade_contract_size,
            "pip_value_per_lot": round(s.trade_tick_value * pip / s.trade_tick_size, 4),
            "spread_points_now": s.spread, "trade_mode": s.trade_mode,
            "filling_mode": s.filling_mode, "order_mode": s.order_mode,
            "stops_level": s.trade_stops_level, "freeze_level": s.trade_freeze_level,
            "currency_base": s.currency_base, "currency_profit": s.currency_profit,
            "currency_margin": s.currency_margin,
        }
    return out


# Values that move with the market; a difference there is not a spec change.
MARKET_FIELDS = {"trade_tick_value", "pip_value_per_lot", "spread_points_now", "balance"}


def compare(new: dict, old: dict) -> list[str]:
    lines = []
    for k, v in new["account"].items():
        ov = old["account"].get(k)
        if ov != v and k not in MARKET_FIELDS | {"login"}:
            lines.append(f"account.{k}: {ov} -> {v}")
    for pair, s in new["symbols"].items():
        o = old["symbols"].get(pair)
        if s is None or o is None:
            if s != o:
                lines.append(f"{pair}: {'missing' if s is None else 'present'} (was {'missing' if o is None else 'present'})")
            continue
        for k, v in s.items():
            if o.get(k) != v:
                tag = " (moves with price/market)" if k in MARKET_FIELDS else ""
                lines.append(f"{pair}.{k}: {o.get(k)} -> {v}{tag}")
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", type=int, help="refuse unless the terminal is logged in to this account")
    ap.add_argument("--compare", type=Path, help="another account_check.json to diff against")
    args = ap.parse_args()

    mt5, info = connect(args.account)
    try:
        snap = snapshot(mt5, info)
    finally:
        mt5.shutdown()
    out = ROOT / "logs" / "accounts" / str(info.login) / "account_check.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snap, indent=2), encoding="utf-8")

    a = snap["account"]
    print(f"Account {a['login']} on {a['server']} ({a['company']}): DEMO, {a['margin_mode']}, "
          f"leverage 1:{a['leverage']}, {a['currency']}")
    print(f"{'pair':8} {'name':12} {'digits':>6} {'vol_min':>8} {'vol_step':>8} {'tick_value':>11} {'pip/lot':>8}")
    for pair, s in snap["symbols"].items():
        if s is None:
            print(f"{pair:8} NOT OFFERED")
            continue
        print(f"{pair:8} {s['name']:12} {s['digits']:>6} {s['volume_min']:>8} {s['volume_step']:>8} "
              f"{s['trade_tick_value']:>11.5f} {s['pip_value_per_lot']:>8.4f}")
    print(f"saved {out}")
    if args.compare:
        diffs = compare(snap, json.loads(args.compare.read_text(encoding="utf-8")))
        print(f"\nDifferences vs {args.compare}:")
        print("\n".join("  " + d for d in diffs) if diffs else "  none")


if __name__ == "__main__":
    main()
