"""
Read-only ECN spread logger (D37).

Every minute during UK session hours (08:00-12:00 and 13:00-17:00
Europe/London, weekdays) it reads bid/ask for each pair from the running
MT5 terminal and appends one row per pair to
logs/accounts/<account>/costs/spreads.csv. It stops by itself once it has
samples from --days distinct UK trading days (default 5). Safe to stop and
restart: it appends and counts the days already in the file.

READ-ONLY: no orders, no Firebase. Refuses anything but the given demo account.

    .venv\\Scripts\\python.exe scripts\\spread_log.py --account 12345678
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zone_rules as zr  # noqa: E402
from account_check import PAIRS, find_symbol  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
COLUMNS = ["utc", "uk_time", "pair", "symbol", "bid", "ask", "spread_pips", "tick_age_s", "stale"]
STALE_SECONDS = 120


def connect(mt5, account: int) -> bool:
    if not mt5.initialize():
        print(f"{now_uk()} MT5 initialize failed: {mt5.last_error()}", flush=True)
        return False
    info = mt5.account_info()
    if info is None or info.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO or info.login != account:
        mt5.shutdown()
        sys.exit(f"Refusing: terminal is not logged in to demo account {account}")
    return True


def now_uk() -> str:
    return datetime.now(timezone.utc).astimezone(zr.LONDON).strftime("%Y-%m-%d %H:%M:%S")


def days_logged(path: Path) -> set[str]:
    if not path.exists() or path.stat().st_size == 0:
        return set()
    with path.open(encoding="utf-8") as f:
        return {row["uk_time"][:10] for row in csv.DictReader(f) if row["stale"] == "0"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", type=int, required=True)
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--sample-now", action="store_true",
                    help="print one sample now (any hour) and exit; writes nothing")
    args = ap.parse_args()

    import MetaTrader5 as mt5
    if not connect(mt5, args.account):
        sys.exit(1)
    names = {}
    for pair in PAIRS:
        s = find_symbol(mt5, pair)
        if s is None:
            print(f"{pair}: not offered on this account, skipped")
            continue
        mt5.symbol_select(s.name, True)
        pip = s.point * 10 if s.digits in (3, 5) else s.point
        names[pair] = (s.name, pip)

    if args.sample_now:
        now = time.time()
        for pair, (name, pip) in names.items():
            t = mt5.symbol_info_tick(name)
            age = now - zr.server_to_utc(int(t.time)) if t else None
            print(f"{pair:7} {name:8} bid {t.bid if t else '-'} ask {t.ask if t else '-'} "
                  f"spread {((t.ask - t.bid) / pip) if t else float('nan'):.2f} pips, tick age {age:.0f}s"
                  f"{' STALE' if age is not None and age > STALE_SECONDS else ''}")
        mt5.shutdown()
        return

    out = ROOT / "logs" / "accounts" / str(args.account) / "costs" / "spreads.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    new_file = not out.exists() or out.stat().st_size == 0
    days = days_logged(out)
    print(f"Logging {', '.join(names)} to {out}; {len(days)} of {args.days} days already logged", flush=True)

    with out.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(COLUMNS)
            f.flush()   # header on disk at once, so a stop before the first sample leaves a valid file
        connected = True
        while len(days) < args.days:
            time.sleep(60 - time.time() % 60 + 0.5)   # just after each minute boundary
            now = time.time()
            if not zr.in_uk_session(int(now)):
                continue
            if not connected:
                connected = connect(mt5, args.account)
                if not connected:
                    continue
            info = mt5.account_info()
            if info is None:
                print(f"{now_uk()} lost the terminal, reconnecting", flush=True)
                mt5.shutdown()
                connected = False
                continue
            if info.login != args.account:
                sys.exit(f"Terminal switched to account {info.login}; stopping")
            uk = datetime.fromtimestamp(now, timezone.utc).astimezone(zr.LONDON).strftime("%Y-%m-%d %H:%M:%S")
            fresh = 0
            for pair, (name, pip) in names.items():
                t = mt5.symbol_info_tick(name)
                if t is None:
                    w.writerow([int(now), uk, pair, name, "", "", "", "", 1])
                    continue
                age = now - zr.server_to_utc(int(t.time))     # tick time is server clock
                stale = int(age > STALE_SECONDS)
                fresh += 1 - stale
                w.writerow([int(now), uk, pair, name, t.bid, t.ask, round((t.ask - t.bid) / pip, 3),
                            round(age, 1), stale])
            f.flush()
            if fresh:
                days.add(uk[:10])
            if uk[14:16] == "00":
                print(f"{uk} logged; days so far: {len(days)}/{args.days}", flush=True)
    mt5.shutdown()
    print(f"Done: {len(days)} trading days in {out}")


if __name__ == "__main__":
    main()
