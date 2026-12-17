"""
version.py — the strategy version fingerprint (step 8b, D18).

The fingerprint is a short hash of everything that decides which trades are
taken and how they end: the strategy's name and parameters, the exit rules
(D30: session close, news exit), the UK entry windows (D31), and (owner,
2026-12-14) the guardrail values and risk per trade (D32): a different risk or
limit changes the results, so it is a different version.

logs/<account>/versions.json remembers each STRATEGY_VERSION's fingerprint,
first start and balance at that start. If the rules change but the version
does not, the bot refuses to start (D18): bump STRATEGY_VERSION.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import exits
import sessions
from config import LOG_DIR, MAX_OPEN_TOTAL, MIN_TP_SPREAD_RATIO, RISK_PER_TRADE_PCT
from guardrails import Limits, limits_dict
from strategy import Strategy

VERSIONS_PATH = Path(LOG_DIR) / "versions.json"


class FingerprintMismatch(RuntimeError):
    pass


def exit_rules() -> dict:
    return {"stop": "zone far edge + max(1 pip, spread), beyond any unfilled imbalance",
            "target": "nearer of swing or opposing imbalance, >= 1.5R", "min_rr": 1.5,
            "min_tp_spread_ratio": MIN_TP_SPREAD_RATIO,
            "session_close_uk": "Fri " + sessions.SESSION_CLOSE.strftime("%H:%M"),
            "pending_orders": "kept until filled (GTC); cancelled only on DAILY_LOSS or DRAWDOWN_HALT",
            "news_exit_min": exits.NEWS_EXIT_MIN}


def risk_rules(limits: Limits | None = None) -> dict:
    """Risk per trade and every guardrail value (D32)."""
    return {"risk_per_trade_pct": RISK_PER_TRADE_PCT, "max_open_total": MAX_OPEN_TOTAL,
            **limits_dict(limits)}


def payload() -> dict:
    return {"strategy": Strategy.describe(),
            "exit_rules": exit_rules(),
            "entry_windows_uk": [[s.strftime("%H:%M"), e.strftime("%H:%M")] for s, e, _ in sessions.WINDOWS],
            "risk": risk_rules()}


def fingerprint(data: dict | None = None) -> str:
    raw = json.dumps(data if data is not None else payload(), sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]


def register(version: str, balance: float, path: Path | None = None,
             fp: str | None = None, now: datetime | None = None) -> dict:
    """Record a version on first start; refuse if its rules changed since."""
    path = path or VERSIONS_PATH
    fp = fp or fingerprint()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    entry = data.get(version)
    if entry is None:
        entry = {"fingerprint": fp, "first_start": (now or datetime.now(timezone.utc)).isoformat(),
                 "start_balance": float(balance)}
        data[version] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    elif entry["fingerprint"] != fp:
        raise FingerprintMismatch(
            f"Strategy {version} was started with fingerprint {entry['fingerprint']}, the rules now give "
            f"{fp}. A rule or value changed without a new STRATEGY_VERSION (D18) — bump the version.")
    return entry
