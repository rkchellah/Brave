"""
export_csv.py — trades, setups and events as CSV (owner, 2026-12-14).

    python src/bot.py --export-csv

writes logs/accounts/<MT5_LOGIN>/export/:

    trades.csv   one row per trade, from the ledger (trades.json); nested
                 fields (zone, at_entry) are flattened to zone_timeframe etc.
    setups.csv   every setup the strategy detected, taken or blocked, with
                 the reason (the trade log, trade_log.csv)
    events.csv   the activity feed (activity.jsonl): trades opened/closed,
                 orders placed/cancelled, setups blocked, guardrails, STOP /
                 START, system events. Fields a type doesn't have stay empty;
                 lists (positions at 00:00) are written as JSON text.

Read-only on the bot's files; safe while the bot runs. Each run overwrites
the export folder. State files (guardrails, versions, control, orders, exits)
stay JSON: they are the bot's memory, not records to analyse.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from config import LOG_DIR

EXPORT_DIR = Path(LOG_DIR) / "export"


def _flatten(row: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in row.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flatten(v, f"{key}_"))
        elif isinstance(v, list):
            out[key] = json.dumps(v, default=str)
        else:
            out[key] = v
    return out


def _write(path: Path, rows: list[dict], first: list[str]) -> int:
    columns = list(first)
    for r in rows:
        columns += [k for k in r if k not in columns]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def trades_rows(ledger_path: Path) -> list[dict]:
    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    items = data.values() if isinstance(data, dict) else data
    rows = [_flatten(t) for t in items]
    return sorted(rows, key=lambda r: str(r.get("opened_at", "")))


def events_rows(activity_path: Path) -> list[dict]:
    rows = []
    try:
        with open(activity_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(_flatten(json.loads(line)))
                except ValueError:
                    continue      # a torn last line while the bot writes
    except FileNotFoundError:
        pass
    return rows


def setups_rows(trade_log_path: Path) -> list[dict]:
    try:
        with open(trade_log_path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except FileNotFoundError:
        return []


def export(log_dir: Path | None = None, out_dir: Path | None = None) -> dict[str, int]:
    log_dir = Path(log_dir or LOG_DIR)
    out_dir = Path(out_dir or log_dir / "export")
    return {
        "trades.csv": _write(out_dir / "trades.csv", trades_rows(log_dir / "trades.json"),
                             ["trade_id", "strategy_version", "symbol", "direction", "status",
                              "opened_at", "closed_at", "exit_reason", "net"]),
        "setups.csv": _write(out_dir / "setups.csv", setups_rows(log_dir / "trade_log.csv"),
                             ["timestamp", "symbol", "direction", "outcome", "risk_check_result"]),
        "events.csv": _write(out_dir / "events.csv", events_rows(log_dir / "activity.jsonl"),
                             ["at", "type", "symbol", "code", "reason"]),
    }
