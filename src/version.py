"""
version.py — the strategy version fingerprint (step 8b, D18).

The fingerprint is a short hash of everything that decides which trades are
taken and how they end: the strategy's name and parameters, the exit rules
(D30: session close, news exit) and the UK entry windows (D31). Guardrails and
risk per trade are not in it: they protect the account, they don't define the
strategy.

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
from config import LOG_DIR
from strategy import Strategy

VERSIONS_PATH = Path(LOG_DIR) / "versions.json"


class FingerprintMismatch(RuntimeError):
    pass


def exit_rules() -> dict:
    return {"stop": "set by the strategy, attached to the order",
            "target": "set by the strategy, attached to the order",
            "session_close_uk": sessions.SESSION_CLOSE.strftime("%H:%M"),
            "news_exit_min": exits.NEWS_EXIT_MIN}


def payload() -> dict:
    return {"strategy": Strategy.describe(),
            "exit_rules": exit_rules(),
            "entry_windows_uk": [[s.strftime("%H:%M"), e.strftime("%H:%M")] for s, e, _ in sessions.WINDOWS]}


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
