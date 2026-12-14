"""
publisher.py — writes exactly docs/firebase-contract.md (data contract v1, step 9).

Every node lives under users/{uid}/accounts/{MT5_LOGIN}/ (D35). The builders
below are pure: they turn the bot's own state into the contract's shapes, so
tests can check every field without Firebase. Publisher writes them through a
`ref(path)` factory (firebase_admin.db.reference in the bot) and skips a node
whose content has not changed since the last write.

    bot_status   every 10 s (heartbeat) and on a control change
    guardrails   when it changes (checked every tick)
    stats        when a trade closes, and when the UTC day changes
    trades       when a trade opens or closes
    orders       when an order is placed, filled or cancelled
    activity     new local events pushed as they appear; >7 days pruned daily
    news         every 5 min
    health       every 60 s
    strategy     at startup
The app writes only `commands`; the bot listens to it (control.py).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Callable

import activity
import exits
import guardrails as gr

log = logging.getLogger(__name__)

CONTRACT_VERSION = "1"
SERVER_TIMESTAMP = {".sv": "timestamp"}
ACTIVITY_KEEP_DAYS = 7

# Codes that only something outside the app can clear (contract: guardrails.halt)
HALT_CODES = frozenset({gr.DAILY_LOSS, gr.DRAWDOWN_HALT, gr.STATE_UNREADABLE, gr.TRADE_LOG_UNREADABLE})


# ── Builders (pure) ───────────────────────────────────────────────────
def control_node(state: dict) -> dict:
    halted = bool(state.get("halted"))
    return {
        "state":        "stopped" if halted else "running",
        "stopped_by":   state.get("source") if halted else None,
        "stopped_at":   state.get("halted_at") if halted else None,
        "last_command": state.get("last_command"),
    }


def account_node(account, login: int, server: str, account_type: str, mode: str,
                 open_trades: int, pending_orders: int) -> dict:
    return {
        "mode": mode, "login": int(login), "server": server, "type": account_type,
        "leverage": int(getattr(account, "leverage", 0) or 0),
        "currency": getattr(account, "currency", None),
        "balance": float(account.balance), "equity": float(account.equity),
        "floating": float(getattr(account, "profit", 0.0) or 0.0),
        "open_trades": open_trades, "pending_orders": pending_orders,
    }


def bot_status_node(*, online: bool, bot_version: str, observe_only: bool, control_state: dict,
                    trading_active: bool,
                    markets_open: int, session: dict, account: dict | None,
                    last_cycle_at: str | None) -> dict:
    return {
        "heartbeat_at": SERVER_TIMESTAMP, "bot_online": online, "bot_version": bot_version,
        "contract_version": CONTRACT_VERSION, "observe_only": observe_only,
        "control": control_node(control_state),
        "trading_active": trading_active, "markets_open": markets_open, "session": session,
        "account": account, "last_cycle_at": last_cycle_at,
    }


def guardrails_node(status: dict, now: datetime) -> dict:
    code = status.get("blocked_code")
    return {
        "blocked": bool(status.get("blocked")), "blocked_code": code,
        "blocked_reason": status.get("blocked_reason"), "blocked_until": status.get("blocked_until"),
        "halt": code in HALT_CODES,
        "daily_loss_pct": status.get("daily_loss_pct"),
        "daily_loss_limit_pct": status.get("daily_loss_limit_pct"),
        "day_start_equity": status.get("day_start_equity"),
        "drawdown_pct": status.get("drawdown_pct"),
        "drawdown_limit_pct": status.get("drawdown_limit_pct"),
        "peak_equity": status.get("peak_equity"),
        "trades_this_hour": status.get("trades_this_hour"),
        "max_trades_per_hour": status.get("max_trades_per_hour"),
        "losses_in_a_row": status.get("losses_in_a_row"),
        "loss_streak_limit": status.get("loss_streak_limit"),
        "loss_pause_until": status.get("loss_pause_until"),
        "max_spread_pips": status.get("max_spread_pips"),
        "min_tp_spread_ratio": status.get("min_tp_spread_ratio"),
        "max_positions_per_pair": status.get("max_positions_per_pair"),
        "cooldown_min": status.get("cooldown_min"),
        "updated_at": now.isoformat(),
    }


def health_node(h: dict, now: datetime) -> dict:
    return {
        "status": h.get("status", "DEGRADED"),
        "mt5_connected": bool(h.get("mt5_connected")),
        "mt5_connected_to_broker": bool(h.get("mt5_connected_to_broker")),
        "terminal_autotrading_enabled": bool(h.get("terminal_autotrading_enabled")),
        "account_trade_allowed": bool(h.get("account_trade_allowed")),
        "account_mode": h.get("account_mode", "UNKNOWN"),
        "checked_at": now.isoformat(),
    }


def news_node(*, calendar_ok: bool, events_today: list, next_blackout: dict | None,
              pause_before_min: int, pause_after_min: int, headlines_ok: bool,
              by_currency: dict, now: datetime) -> dict:
    return {
        "calendar": {"ok": calendar_ok, "events_today": events_today, "next_blackout": next_blackout,
                     "pause_before_min": pause_before_min, "pause_after_min": pause_after_min,
                     "news_exit_min": exits.NEWS_EXIT_MIN},
        "headlines": {"ok": headlines_ok, "source": "Finnhub", "by_currency": by_currency},
        "updated_at": now.isoformat(),
    }


def strategy_node(describe: dict, fingerprint: str, exit_rules: dict, risk: dict,
                  symbols: list[str]) -> dict:
    return {"name": describe["name"], "version": describe["version"], "fingerprint": fingerprint,
            "params": describe.get("params", {}), "exit_rules": exit_rules, "risk": risk,
            "symbols": symbols}


def activity_item(event: dict) -> dict:
    """An activity.jsonl line as the contract's activity/{push_id} (already that shape)."""
    return {k: v for k, v in event.items() if v is not None}


def _clean(value):
    """Firebase rejects NaN and keys with . $ # [ ] /; keep values JSON-plain."""
    return json.loads(json.dumps(value, default=str, allow_nan=False))


# ── Writer ────────────────────────────────────────────────────────────
class Publisher:
    def __init__(self, ref: Callable[[str], object], activity_path=None, offset_path=None):
        self.ref = ref
        self.activity_path = activity_path or activity.ACTIVITY_PATH
        # How far activity.jsonl has been pushed; kept on disk so events written while
        # Firebase was down are sent later, and a restart sends nothing twice.
        self.offset_path = offset_path or self.activity_path.with_suffix(".published")
        self._last: dict[str, str] = {}
        self._pruned_on = None

    def set(self, node: str, value, force: bool = False) -> bool:
        """Write a whole node unless unchanged. Returns True if written."""
        value = _clean(value)
        key = json.dumps(value, sort_keys=True)
        if not force and self._last.get(node) == key:
            return False
        self.ref(node).set(value)
        self._last[node] = key
        return True

    def _offset(self) -> int:
        try:
            return int(self.offset_path.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            return 0

    def flush_activity(self) -> int:
        """Push activity events not sent yet. Returns how many. A failed push is retried next time."""
        offset = self._offset()
        events, new_offset = activity.read_from(offset, self.activity_path)
        if not events:
            return 0
        ref = self.ref("activity")
        sent_upto = offset
        for ev in events:
            ref.push(_clean(activity_item(ev)))
            sent_upto += len(json.dumps(ev, default=str).encode("utf-8")) + 1
            self.offset_path.write_text(str(sent_upto), encoding="utf-8")
        self.offset_path.write_text(str(new_offset), encoding="utf-8")
        return len(events)

    def prune_activity(self, now: datetime) -> int:
        """Once a UTC day: delete activity entries older than 7 days."""
        if self._pruned_on == now.date():
            return 0
        self._pruned_on = now.date()
        cutoff = (now - timedelta(days=ACTIVITY_KEEP_DAYS)).isoformat()
        ref = self.ref("activity")
        old = ref.order_by_child("at").end_at(cutoff).get() or {}
        for key in old:
            ref.child(key).delete()
        return len(old)

