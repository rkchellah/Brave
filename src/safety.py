"""
safety.py — Brave trades DEMO accounts only.

The v4 plan runs one strategy on a demo account until 100+ trades decide
whether it has an edge. There is deliberately no setting that allows a live
account: going live must be a reviewed code change, not a config flip.

The check is applied at three points, so no single bug can place a real order:

    1. startup       bot._init_mt5 refuses to run on a non-demo account
    2. every cycle   bot._run_cycle stops the bot if the account changed
    3. every order   trade_executor.place_order refuses to send

MT5 reports the account type in account_info().trade_mode:
ACCOUNT_TRADE_MODE_DEMO (0), _CONTEST (1), _REAL (2). Anything other than
DEMO — including contest accounts, a missing constant or no account info —
is refused (fail closed).
"""

from __future__ import annotations

import MetaTrader5 as mt5

_MODE_NAMES = {
    "ACCOUNT_TRADE_MODE_DEMO":    "DEMO",
    "ACCOUNT_TRADE_MODE_CONTEST": "CONTEST",
    "ACCOUNT_TRADE_MODE_REAL":    "REAL",
}


class LiveAccountError(RuntimeError):
    """The connected MT5 account is not a demo account. The bot must stop."""


def account_mode(account) -> str:
    """DEMO / CONTEST / REAL / UNKNOWN for an mt5 account_info() result."""
    if account is None:
        return "UNKNOWN"
    mode = getattr(account, "trade_mode", None)
    for const, name in _MODE_NAMES.items():
        value = getattr(mt5, const, None)
        if value is not None and mode == value:
            return name
    return "UNKNOWN"


def is_demo(account) -> bool:
    # The constant is looked up, never defaulted: a missing constant must not
    # turn an unknown account type into "demo".
    demo = getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
    if account is None or demo is None:
        return False
    return getattr(account, "trade_mode", None) == demo


def require_demo(account) -> None:
    """Raise LiveAccountError unless `account` is a demo account."""
    if is_demo(account):
        return
    login = getattr(account, "login", "?") if account is not None else "?"
    raise LiveAccountError(
        f"Account {login} is {account_mode(account)}, not DEMO — Brave v4 trades demo accounts only. "
        "Log the MT5 terminal into the demo account and restart."
    )
