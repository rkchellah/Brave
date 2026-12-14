"""
orders.py — pending limit orders (step 4, strategy v1's entry method, D33).

A setup with `order_type: "limit"` is entered with a BUY LIMIT / SELL LIMIT at
the zone's near edge, with its stop and target attached (D30). The bot keeps
its own record of each order in logs/<account>/orders.json and, on every
tick, cancels an order when:

    the bot is stopped                     "Bot stopped"
    a guardrail blocks new trades          "Guardrail: <code>"
    the UK entry window ends               "Entry window ended (17:00 UK)"
    a news blackout starts (or the         the news filter's reason
      calendar is down: fails closed)
    the zone fails: a closed bar on the    "Zone failed: price closed beyond its far edge"
      zone's timeframe closes beyond the
      far edge
    the trend changes                      "Trend changed: no longer UP"

An order that fills becomes a trade: it is written to the trade log and the
record removed. Each placement and cancellation is an activity event
(order_placed / order_cancelled with the reason) and a line in the bot log.

Broker-side backstop: orders are sent with ORDER_TIME_DAY, so the broker
removes any the bot failed to cancel at the end of the server day.

The checks needing strategy data take callables: `closed_close(symbol, tf)`
(close of the last closed bar) and `trend_of(symbol)` ("UP"/"DOWN"/None).
Without `trend_of` the trend check is skipped (the current strategy has no
zone trend; strategy v1 provides one, step 12).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import activity
import sessions
from config import LOG_DIR

log = logging.getLogger(__name__)

ORDERS_PATH = Path(LOG_DIR) / "orders.json"

BOT_STOPPED = "Bot stopped"
ZONE_FAILED = "Zone failed: price closed beyond its far edge"


# ── Pure rules ────────────────────────────────────────────────────────
def zone_failed(direction: str, far: float, last_close: float | None) -> bool:
    """A demand zone (BUY) fails on a close below its far edge, a supply zone (SELL) above it."""
    if last_close is None:
        return False
    return last_close < far if direction == "BUY" else last_close > far


def trend_changed(direction: str, trend: str | None) -> bool:
    return trend != ("UP" if direction == "BUY" else "DOWN")


def limit_price_valid(direction: str, price: float, bid: float, ask: float) -> bool:
    """A buy limit must sit below the ask, a sell limit above the bid (else it is a market order)."""
    return price < ask if direction == "BUY" else price > bid


def cancel_reason(order: dict, now: datetime, *, halted: bool, guard_code: str | None,
                  news: tuple[str, str], last_close: float | None,
                  trend: str | None, check_trend: bool) -> str | None:
    """Why this pending order must go now, or None. Pure."""
    if halted:
        return BOT_STOPPED
    if guard_code:
        return f"Guardrail: {guard_code}"
    expires = datetime.fromisoformat(order["expires_at"])
    if now >= expires or not sessions.in_entry_window(now):
        return f"Entry window ended ({sessions.uk(expires).strftime('%H:%M')} UK)"
    state, reason = news
    if state != "CLEAR":
        return reason or f"News: {state}"
    if zone_failed(order["direction"], float(order["zone"]["far"]), last_close):
        return ZONE_FAILED
    if check_trend and trend_changed(order["direction"], trend):
        return f"Trend changed: no longer {'UP' if order['direction'] == 'BUY' else 'DOWN'}"
    return None


# ── The book ──────────────────────────────────────────────────────────
class OrderBook:
    def __init__(self, mt5_module, path: Path | None = None,
                 closed_close: Callable[[str, str], float | None] | None = None,
                 trend_of: Callable[[str], str | None] | None = None,
                 on_fill: Callable[[dict, object], None] | None = None,
                 activity_path: Path | None = None):
        self.mt5 = mt5_module
        self.path = path or ORDERS_PATH
        self.closed_close = closed_close
        self.trend_of = trend_of
        self.on_fill = on_fill
        self.activity_path = activity_path
        self.orders: dict[str, dict] = self._load()

    # persistence
    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.error(f"orders: could not read {self.path.name} ({e}) — starting empty; "
                      "orders still at the broker are cancelled by ORDER_TIME_DAY")
            return {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="orders_", suffix=".json", dir=str(self.path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.orders, f, indent=2, sort_keys=True)
        Path(tmp).replace(self.path)

    # placement (called from the pipeline's EXECUTE step)
    def add(self, ticket: int, symbol: str, signal: dict, lot: float, digits: int,
            now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        win = sessions.current_window(now)
        expires = win[1] if win else now
        order = {
            "order_id": str(ticket), "symbol": symbol, "direction": signal["direction"],
            "type": "limit", "digits": digits, "lot": lot,
            "price": float(signal["entry_price"]),
            "sl": float(signal["suggested_sl"]), "tp": float(signal["suggested_tp"]),
            "zone": dict(signal["zone"]),
            "placed_at": now.isoformat(), "expires_at": expires.isoformat(),
            "expires_reason": f"entry window ends {sessions.uk(expires).strftime('%H:%M')} UK",
            "signal": {k: v for k, v in signal.items() if isinstance(v, (str, int, float, bool, dict, type(None)))},
        }
        self.orders[str(ticket)] = order
        self._save()
        activity.emit("order_placed", self.activity_path, now, order_id=str(ticket), symbol=symbol,
                      direction=order["direction"], price=order["price"], digits=digits,
                      zone=order["zone"], expires_at=order["expires_at"])
        log.info(f"[orders] {symbol} {order['direction']} limit #{ticket} @ {order['price']} "
                 f"placed, expires {order['expires_at']}")
        return order

    def public(self) -> dict:
        """The contract's orders node: the record without the internal signal copy."""
        return {k: {f: v for f, v in o.items() if f != "signal"} for k, o in self.orders.items()}

    # every tick
    def manage(self, now: datetime | None = None, *, halted: bool, guard_code: str | None,
               news_status: Callable[[str], tuple[str, str]]) -> list[dict]:
        """Detect fills, cancel what must go. Returns the events of this pass."""
        if not self.orders:
            return []
        now = now or datetime.now(timezone.utc)
        live = {str(o.ticket) for o in (self.mt5.orders_get() or ())}
        events = []
        for oid, order in list(self.orders.items()):
            if oid not in live:
                events.append(self._resolve_gone(oid, order, now))
                continue
            try:
                last_close = (self.closed_close(order["symbol"], order["zone"]["timeframe"])
                              if self.closed_close else None)
                trend = self.trend_of(order["symbol"]) if self.trend_of else None
                reason = cancel_reason(order, now, halted=halted, guard_code=guard_code,
                                       news=news_status(order["symbol"]), last_close=last_close,
                                       trend=trend, check_trend=self.trend_of is not None)
            except Exception as e:
                reason = f"Order check failed: {e}"       # fail closed
            if reason:
                ev = self.cancel(oid, reason, now)
                if ev:
                    events.append(ev)
        return events

    def cancel(self, oid: str, reason: str, now: datetime | None = None) -> dict | None:
        now = now or datetime.now(timezone.utc)
        order = self.orders.get(oid)
        if order is None:
            return None
        result = self.mt5.order_send({"action": self.mt5.TRADE_ACTION_REMOVE, "order": int(oid)})
        done = getattr(self.mt5, "TRADE_RETCODE_DONE", 10009)
        if result is None or result.retcode != done:
            log.error(f"[orders] cancel #{oid} ({reason}) failed: "
                      f"{getattr(result, 'comment', None) or self.mt5.last_error()} — retrying next tick")
            return None
        return self._drop(oid, order, reason, now)

    def _drop(self, oid: str, order: dict, reason: str, now: datetime) -> dict:
        del self.orders[oid]
        self._save()
        log.info(f"[orders] {order['symbol']} {order['direction']} limit #{oid} cancelled — {reason}")
        return activity.emit("order_cancelled", self.activity_path, now, order_id=oid,
                             symbol=order["symbol"], direction=order["direction"],
                             price=order["price"], digits=order["digits"], reason=reason)

    def _resolve_gone(self, oid: str, order: dict, now: datetime) -> dict:
        """The order left the broker's list: it filled, or something else removed it."""
        positions = [p for p in (self.mt5.positions_get(symbol=order["symbol"]) or ())
                     if str(getattr(p, "identifier", getattr(p, "ticket", ""))) == oid
                     or str(getattr(p, "ticket", "")) == oid]
        if positions:
            pos = positions[0]
            del self.orders[oid]
            self._save()
            log.info(f"[orders] {order['symbol']} limit #{oid} filled @ {pos.price_open}")
            if self.on_fill:
                self.on_fill(order, pos)
            return {"type": "order_filled", "order_id": oid, "position": int(pos.ticket)}
        return self._drop(oid, order, "Expired or removed outside the bot", now)
