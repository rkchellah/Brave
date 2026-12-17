"""
orders.py — pending limit orders (step 4, strategy v1's entry method, D33).

A setup with `order_type: "limit"` is entered with a BUY LIMIT / SELL LIMIT at
the zone's near edge, with its stop and target attached (D30). The bot keeps
its own record of each order in logs/<account>/orders.json.

An order waits at the broker until price reaches it (owner, D42 and D43; the
way JeaFx leaves limits for days). Orders are sent ORDER_TIME_GTC. The bot
cancels one for two reasons only (D43):

    the daily loss limit is reached        "Guardrail: DAILY_LOSS"
    the drawdown halt ends the version     "Guardrail: DRAWDOWN_HALT"

A fill is a new trade, so these limits would not hold otherwise. Nothing else
cancels: not STOP, not the trend, not news, not the zone, not the weekend,
not the loss-streak pause or the hourly limit (those only stop new orders).
Instead the trade records, at the fill, the H4/H1 trend and the news state
(bot.py), so the 100-trade review can see what those cancels would have done.

An order that fills becomes a trade: it is written to the trade log and the
record removed. Each placement and cancellation is an activity event
(order_placed / order_cancelled with the reason) and a line in the bot log.

An order is only treated as gone when MT5 is reachable and connected to the
broker. On 2026-12-16 the internet dropped, MT5 answered with no orders, and
the bot stopped tracking three GTC orders that were still at the broker.
Now: no answer or no broker connection → the pass is skipped. And any order
at the broker with the bot's magic number that the book does not hold is
taken back under management ("adopted"), with its zone from the order_placed
event in the activity log when there is one.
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
from config import LOG_DIR

log = logging.getLogger(__name__)

ORDERS_PATH = Path(LOG_DIR) / "orders.json"

HARD_HALTS = ("DAILY_LOSS", "DRAWDOWN_HALT")   # guardrails.DAILY_LOSS / DRAWDOWN_HALT (D43)
NO_EXPIRY = "none: waits until filled (D43)"


# ── Pure rules ────────────────────────────────────────────────────────
TREND_UNKNOWN = "UNKNOWN"     # trend_of could not read the bars


def trend_agrees(direction: str, trend: str | None) -> bool | None:
    """Does the H4/H1 trend still point the order's way? None when it could not be read."""
    if trend == TREND_UNKNOWN:
        return None
    return trend == ("UP" if direction == "BUY" else "DOWN")


def limit_price_valid(direction: str, price: float, bid: float, ask: float) -> bool:
    """A buy limit must sit below the ask, a sell limit above the bid (else it is a market order)."""
    return price < ask if direction == "BUY" else price > bid


def cancel_reason(guard_code: str | None) -> str | None:
    """Why the bot's pending orders must go now, or None (D43: the two hard limits only)."""
    if guard_code in HARD_HALTS:
        return f"Guardrail: {guard_code}"
    return None


# ── The book ──────────────────────────────────────────────────────────
class OrderBook:
    def __init__(self, mt5_module, path: Path | None = None,
                 on_fill: Callable[[dict, object], None] | None = None,
                 activity_path: Path | None = None, magic: int | None = None):
        self.mt5 = mt5_module
        self.magic = magic              # None: no adoption of untracked broker orders
        self._unreachable_logged = False
        self.path = path or ORDERS_PATH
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
                      "the bot's orders still at the broker are adopted on the next pass")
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
        order = {
            "order_id": str(ticket), "symbol": symbol, "direction": signal["direction"],
            "type": "limit", "digits": digits, "lot": lot,
            "price": float(signal["entry_price"]),
            "sl": float(signal["suggested_sl"]), "tp": float(signal["suggested_tp"]),
            "zone": dict(signal["zone"]),
            "placed_at": now.isoformat(), "expires_at": None, "expires_reason": NO_EXPIRY,
            "signal": {k: v for k, v in signal.items() if isinstance(v, (str, int, float, bool, dict, type(None)))},
        }
        self.orders[str(ticket)] = order
        self._save()
        activity.emit("order_placed", self.activity_path, now, order_id=str(ticket), symbol=symbol,
                      direction=order["direction"], price=order["price"], digits=digits,
                      zone=order["zone"], expires_at=None)
        log.info(f"[orders] {symbol} {order['direction']} limit #{ticket} @ {order['price']} "
                 f"placed, waits until filled")
        return order

    def public(self) -> dict:
        """The contract's orders node: the record without the internal signal copy."""
        return {k: {f: v for f, v in o.items() if f != "signal"} for k, o in self.orders.items()}

    # every tick
    def manage(self, now: datetime | None = None, *, guard_code: str | None) -> list[dict]:
        """Detect fills, cancel on a hard limit (D43). Returns the events of this pass."""
        if not self.orders and self.magic is None:
            return []
        now = now or datetime.now(timezone.utc)
        broker = self.mt5.orders_get()
        if broker is None or not self._broker_connected():
            # No answer is not "no orders": never drop or cancel on a dead link (2026-12-16)
            if not self._unreachable_logged:
                log.warning("[orders] MT5 has no broker connection or gave no order list — "
                            "pending orders are left as they are until it answers")
                self._unreachable_logged = True
            return []
        if self._unreachable_logged:
            log.info("[orders] MT5 answers again — managing pending orders")
            self._unreachable_logged = False
        live = {str(o.ticket): o for o in broker}
        self._adopt(live, now)
        events = []
        reason = cancel_reason(guard_code)
        for oid, order in list(self.orders.items()):
            if oid not in live:
                events.append(self._resolve_gone(oid, order, now))
                continue
            if reason:
                ev = self.cancel(oid, reason, now)
                if ev:
                    events.append(ev)
        return events

    def _broker_connected(self) -> bool:
        """MT5's terminal is connected to the broker's server (False if it cannot say)."""
        try:
            info = self.mt5.terminal_info()
        except Exception:
            return False
        return bool(info is not None and getattr(info, "connected", False))

    def _adopt(self, live: dict, now: datetime) -> None:
        """Take back any of the bot's own orders at the broker that the book lost."""
        if self.magic is None:
            return
        lost = [o for oid, o in live.items()
                if oid not in self.orders and getattr(o, "magic", None) == self.magic]
        if not lost:
            return
        placed = {}
        try:
            for ev in activity.read_from(0, self.activity_path)[0]:
                if ev.get("type") == "order_placed":
                    placed[str(ev.get("order_id"))] = ev
        except Exception as e:
            log.warning(f"[orders] could not read the activity log to adopt orders ({e})")
        buy_limit = getattr(self.mt5, "ORDER_TYPE_BUY_LIMIT", 2)
        for o in lost:
            oid = str(o.ticket)
            ev = placed.get(oid) or {}
            direction = "BUY" if o.type == buy_limit else "SELL"
            info = self.mt5.symbol_info(o.symbol)
            zone = ev.get("zone") or {"timeframe": None, "near": float(o.price_open), "far": None}
            comment = str(getattr(o, "comment", "") or "")
            sid = comment[6:] if comment.startswith("Brave ") else ""
            self.orders[oid] = {
                "order_id": oid, "symbol": o.symbol, "direction": direction, "type": "limit",
                "digits": int(ev.get("digits") or (info.digits if info else 5)),
                "lot": float(getattr(o, "volume_current", 0) or getattr(o, "volume_initial", 0)),
                "price": float(o.price_open), "sl": float(o.sl), "tp": float(o.tp), "zone": dict(zone),
                "placed_at": ev.get("at") or now.isoformat(),
                "expires_at": None, "expires_reason": NO_EXPIRY,
                "adopted_at": now.isoformat(),
                "signal": {"signal_id": sid, "direction": direction},
            }
            log.warning(f"[orders] {o.symbol} {direction} limit #{oid} @ {o.price_open} was at the broker "
                        f"but not tracked — adopted ({'zone from the activity log' if ev else 'zone unknown'})")
        self._save()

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
