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

from config import MT5_LOGIN

_MODE_NAMES = {
    "ACCOUNT_TRADE_MODE_DEMO":    "DEMO",
    "ACCOUNT_TRADE_MODE_CONTEST": "CONTEST",
    "ACCOUNT_TRADE_MODE_REAL":    "REAL",
}


class LiveAccountError(RuntimeError):
    """The connected MT5 account is not a demo account. The bot must stop."""


class WrongAccountError(LiveAccountError):
    """
    MT5 is logged in to an account other than MT5_LOGIN (D35). Its files and
    Firebase nodes live under MT5_LOGIN, so the bot must stop rather than mix
    two accounts' data. A subclass, so every LiveAccountError handler stops.
    """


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


def require_demo(account, expected_login: int | None = None) -> None:
    """
    Raise LiveAccountError unless `account` is a demo account, and
    WrongAccountError unless it is the configured account (MT5_LOGIN).
    """
    expected = MT5_LOGIN if expected_login is None else expected_login
    login = getattr(account, "login", "?") if account is not None else "?"
    if is_demo(account):
        if login != expected:
            raise WrongAccountError(
                f"MT5 is logged in to account {login}, but this bot is configured for {expected} "
                "(MT5_LOGIN). Log the terminal into the configured account, or change MT5_LOGIN."
            )
        return
    raise LiveAccountError(
        f"Account {login} is {account_mode(account)}, not DEMO — Brave v4 trades demo accounts only. "
        "Log the MT5 terminal into the demo account and restart."
    )


BASELINE_VERSION = "1.0-baseline"


def account_type(server: str) -> str:
    """'ECN' or 'PRO' from the broker server name (RoboForex-ECN, RoboForex-Pro), else the name."""
    up = (server or "").upper()
    return "ECN" if "ECN" in up else "PRO" if "PRO" in up else (server or "UNKNOWN")


def entry_refusal(account, strategy_version: str, observe_only: bool) -> str | None:
    """
    Why no new order may be sent, or None. Checked at startup and again right
    before every order_send: observe-only mode sends nothing, and the old
    1.0-baseline strategy never trades on an ECN account (owner, 2026-12-14).
    """
    if observe_only:
        return "observe-only mode (OBSERVE_ONLY=true): no new orders"
    if strategy_version == BASELINE_VERSION and account_type(getattr(account, "server", "")) == "ECN":
        return f"strategy {BASELINE_VERSION} may not trade on an ECN account"
    return None
