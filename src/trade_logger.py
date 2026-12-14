"""
trade_logger.py — Append-only CSV logs. Every CSV Brave writes lives here.

log_evaluation()  → logs/evaluations/eval_YYYY-MM-DD.csv  every strategy evaluation,
                                                          per symbol per M1 bar, with
                                                          the stage it stopped at and
                                                          every feature computed
log_signal()      → logs/trade_log.csv                    every signal that left DETECT:
                                                          news blackout state, risk result,
                                                          ticket, and — once closed —
                                                          exit, P&L and R multiple
log_execution()   → logs/trades/trades_YYYY-MM-DD.csv     broker fills, per day
log_event()       → logs/events.csv                       STOP/START commands and guardrail
                                                          halts/pauses, with their time

`signal_id` joins trade_log rows to the evaluation row that produced them, so
the features at entry can be compared against the R the trade returned:

    evals  = pd.concat(pd.read_csv(f) for f in glob("logs/evaluations/*.csv"))
    trades = pd.read_csv("logs/trade_log.csv")
    df     = trades.merge(evals[evals.stage == "signal"], on="signal_id")

If a CSV's columns change (a new feature, a new field), the existing file is
renamed to <name>_archive_<timestamp>.csv and a fresh one started — rows are
never appended under the wrong header.

Paths are anchored to the project root through config.LOG_DIR.
"""

from __future__ import annotations

import csv
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from config import LOG_DIR as _LOG_DIR
from strategy import FEATURE_NAMES

log = logging.getLogger(__name__)

LOG_DIR      = Path(_LOG_DIR)
LOG_PATH     = LOG_DIR / "trade_log.csv"
EVAL_DIR     = LOG_DIR / "evaluations"
TRADES_DIR   = LOG_DIR / "trades"
EVENTS_PATH  = LOG_DIR / "events.csv"

COLUMNS = [
    "timestamp",
    "signal_id",
    "strategy",
    "symbol",
    "direction",
    "entry",
    "sl",
    "tp",
    "rr",
    "lot",
    "news_blackout",     # CLEAR | BLACKOUT | CALENDAR_DOWN | UNMAPPED
    "news_reason",
    "risk_check_result",
    "outcome",
    "mt5_ticket",
    "exit_time",
    "exit_price",
    "exit_reason",
    "pnl",
    "r_multiple",
]

EVALUATION_COLUMNS = [
    "timestamp",
    "symbol",
    "pair_status",
    "stage",
    "direction",
    "signal_id",
    *FEATURE_NAMES,
]

EXECUTION_COLUMNS = [
    "timestamp",
    "signal_id",
    "symbol",
    "strategy",
    "direction",
    "entry_price",
    "sl",
    "tp",
    "lot",
    "risk_reward",
    "ticket",
    "account_balance",
    "account_equity",
]

EVENT_COLUMNS = [
    "timestamp",
    "kind",        # control | guardrail
    "action",      # stop/start, or the guardrail code
    "source",      # app | terminal | bot
    "outcome",     # what happened: halted, started, ignored_stale, triggered, cleared ...
    "issued_at",   # the command's own timestamp, for app commands
    "detail",
]

_checked_headers: set[Path] = set()


def log_evaluation(symbol: str, evaluation: dict, pair_status: str = "") -> None:
    """One row per strategy evaluation — the raw material for tuning the rules."""
    features = evaluation.get("features") or {}
    row = {
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "symbol":      symbol,
        "pair_status": pair_status,
        "stage":       evaluation.get("stage", ""),
        "direction":   evaluation.get("direction", ""),
        "signal_id":   evaluation.get("signal_id", ""),
        **{name: features.get(name) for name in FEATURE_NAMES},
    }
    path = EVAL_DIR / f"eval_{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.csv"
    _append_row(path, EVALUATION_COLUMNS, row, label="evaluation log")


def log_signal(row: dict) -> None:
    """Append one signal row to logs/trade_log.csv. Never raises."""
    _append_row(LOG_PATH, COLUMNS, row, label="signal log")


def log_execution(symbol: str, signal: dict, lot: float, ticket: int,
                  price: float, sl: float, tp: float, account) -> None:
    """Append a broker fill to logs/trades/trades_YYYY-MM-DD.csv. Never raises."""
    path = TRADES_DIR / f"trades_{datetime.now().strftime('%Y-%m-%d')}.csv"
    _append_row(path, EXECUTION_COLUMNS, {
        "timestamp":       datetime.now(timezone.utc).isoformat(),
        "signal_id":       signal.get("signal_id", ""),
        "symbol":          symbol,
        # No default: a fill that doesn't name its strategy is a bug worth seeing
        "strategy":        signal.get("strategy_name", "unknown"),
        "direction":       signal.get("direction", ""),
        "entry_price":     price,
        "sl":              sl,
        "tp":              tp,
        "lot":             lot,
        "risk_reward":     signal.get("risk_reward_ratio"),
        "ticket":          ticket,
        "account_balance": getattr(account, "balance", None),
        "account_equity":  getattr(account, "equity", None),
    }, label="execution log")


def log_event(kind: str, action: str, source: str, outcome: str,
              detail: str = "", issued_at: str = "") -> None:
    """Append a control or guardrail event to logs/events.csv. Never raises."""
    _append_row(EVENTS_PATH, EVENT_COLUMNS, {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "kind":      kind,
        "action":    action,
        "source":    source,
        "outcome":   outcome,
        "issued_at": issued_at,
        "detail":    detail,
    }, label="event log")


def r_multiple(direction: str, entry, sl, exit_price) -> float | None:
    """
    Result in units of initial risk: +1.5 is a full 1.5R target, -1 a full stop.

    R, not money, is what makes pairs comparable — the lot cap means a dollar
    risked on USDJPY and on EURUSD are rarely the same dollar.
    """
    try:
        entry, sl, exit_price = float(entry), float(sl), float(exit_price)
    except (TypeError, ValueError):
        return None
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    move = exit_price - entry if str(direction).upper() == "BUY" else entry - exit_price
    return round(move / risk, 3)


def update_trade_outcome(
    mt5_ticket: int | str,
    exit_price: float | str = "",
    exit_reason: str = "",
    pnl: float | str = "",
    exit_time: str = "",
) -> dict | None:
    """
    Patch exit fields on the row matching mt5_ticket. Returns the updated row,
    or None if no row matched or the rewrite failed.
    """
    ticket = str(mt5_ticket).strip()
    if not ticket or ticket in ("0", "None"):
        return None

    rows = _read_rows(LOG_PATH)
    if not rows:
        return None

    target = next((r for r in rows if str(r.get("mt5_ticket", "")).strip() == ticket), None)
    if target is None:
        return None

    target["exit_time"]   = _cell(exit_time) or datetime.now(timezone.utc).isoformat()
    target["exit_price"]  = _cell(exit_price)
    target["exit_reason"] = _cell(exit_reason)
    target["pnl"]         = _cell(pnl)
    r = r_multiple(target.get("direction"), target.get("entry"), target.get("sl"), exit_price)
    target["r_multiple"]  = "" if r is None else str(r)

    try:
        _rewrite(rows, LOG_PATH, COLUMNS)
        return target
    except (OSError, csv.Error) as e:
        log.error(f"[trade_logger] Could not update ticket {ticket}: {e}")
        return None


def update_row(mt5_ticket: int | str, **fields) -> dict | None:
    """Set fields on the row with this ticket (a limit order filling or being cancelled)."""
    ticket = str(mt5_ticket).strip()
    rows = _read_rows(LOG_PATH) or []
    target = next((r for r in rows if str(r.get("mt5_ticket", "")).strip() == ticket), None)
    if target is None:
        return None
    for k, v in fields.items():
        if k in COLUMNS:
            target[k] = _cell(v)
    try:
        _rewrite(rows, LOG_PATH, COLUMNS)
        return target
    except (OSError, csv.Error) as e:
        log.error(f"[trade_logger] Could not update ticket {ticket}: {e}")
        return None


def list_open_fills() -> list[dict]:
    """Filled trades (not pending orders) with no exit yet — waiting for SL/TP/close."""
    rows = [r for r in (_read_rows(LOG_PATH) or [])
            if str(r.get("outcome", "")).strip() in ("EXECUTED", "")]
    return [
        {
            "ticket": str(row.get("mt5_ticket", "")).strip(),
            "sl":     str(row.get("sl", "")).strip(),
            "tp":     str(row.get("tp", "")).strip(),
        }
        for row in rows
        if str(row.get("mt5_ticket", "")).strip() not in ("", "0", "None")
        and not str(row.get("exit_price", "")).strip()
    ]


def trade_log_rows() -> list[dict] | None:
    """
    All trade_log rows: [] when there is no log yet, None when it exists but
    cannot be read. Guardrails need the difference — an unreadable log must
    block trading, an empty one must not.
    """
    if not LOG_PATH.exists():
        return []
    return _read_rows(LOG_PATH)


def closed_trades() -> list[dict]:
    """Every trade_log row with a recorded exit — the input to pair statistics."""
    rows = _read_rows(LOG_PATH) or []
    return [r for r in rows if str(r.get("exit_price", "")).strip()]


# ── File handling ─────────────────────────────────────────────────────
def _ensure_header(path: Path, columns: list[str]) -> None:
    """Archive a file whose header no longer matches, once per path per process."""
    if path in _checked_headers:
        return
    _checked_headers.add(path)
    if not path.exists() or path.stat().st_size == 0:
        return
    try:
        with path.open("r", newline="", encoding="utf-8") as f:
            header = next(csv.reader(f), [])
    except (OSError, csv.Error, UnicodeDecodeError):
        header = []
    if header == columns:
        return
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive = path.with_name(f"{path.stem}_archive_{stamp}{path.suffix}")
    path.replace(archive)
    log.warning(f"[trade_logger] {path.name} columns changed — old file archived as {archive.name}")


def _append_row(path: Path, columns: list[str], row: dict, *, label: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _ensure_header(path, columns)
        is_new = not path.exists() or path.stat().st_size == 0
        payload = {col: _cell(row.get(col)) for col in columns}

        with path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=columns)
            if is_new:
                writer.writeheader()
            writer.writerow(payload)
    except (OSError, csv.Error) as e:
        log.error(f"[trade_logger] Could not write {label}: {e}")


def _read_rows(path: Path) -> list[dict] | None:
    """Parsed CSV rows, or None if the file is missing or unreadable."""
    try:
        if not path.exists():
            return None
        if path == LOG_PATH:
            # An old-schema trade_log is archived rather than misread
            _ensure_header(path, COLUMNS)
            if not path.exists():
                return None
        with path.open("r", newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except (OSError, csv.Error, UnicodeDecodeError) as e:
        log.error(f"[trade_logger] Could not read {path.name}: {e}")
        return None


def _rewrite(rows: list[dict], path: Path, columns: list[str]) -> None:
    """Atomic rewrite so a crash mid-write doesn't truncate the log."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f"{path.stem}_", suffix=".csv", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({col: _cell(row.get(col)) for col in columns})
        Path(tmp_name).replace(path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _cell(value) -> str:
    if value is None:
        return ""
    return str(value)
