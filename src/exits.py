"""
exits.py — the exit manager (step 7, D30).

    stop-loss / take-profit   placed with the order (trade_executor, orders);
                              the broker closes the trade. The manager also
                              checks them every tick as a safety net in case
                              a level was not attached: a BUY's stop and
                              target trigger on the BID, a SELL's on the ASK
                              (bid/ask rule, AGENT #17).
    weekend close             every open trade is closed Friday 17:00 UK and
                              nothing is held over the weekend (D42); on
                              weekdays a trade runs to its stop or target.
    news exit                 open trades close NEWS_EXIT_MIN minutes before a
                              high-impact event for either currency.

The manager runs on every tick of the main loop, also while the bot is
STOPPED or a guardrail blocks new trades (D22): a stop only stops new trades.

Every close the bot makes is written to logs/<account>/exits.json with its
reason, so reconciliation can give the trade its exit_reason
(stop_loss, take_profit, session_close, news_exit, stop_out, manual, unknown).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from config import LOG_DIR
import sessions

log = logging.getLogger(__name__)

NEWS_EXIT_MIN = 10          # D30
EXITS_PATH = Path(LOG_DIR) / "exits.json"

STOP_LOSS, TAKE_PROFIT = "stop_loss", "take_profit"
SESSION_CLOSE, NEWS_EXIT = "session_close", "news_exit"
STOP_OUT, MANUAL, UNKNOWN = "stop_out", "manual", "unknown"
EXIT_REASONS = (STOP_LOSS, TAKE_PROFIT, SESSION_CLOSE, NEWS_EXIT, STOP_OUT, MANUAL, UNKNOWN)

# MT5 deal reasons (ENUM_DEAL_REASON)
_DEAL_CLIENT, _DEAL_MOBILE, _DEAL_WEB, _DEAL_EXPERT = 0, 1, 2, 3
_DEAL_SL, _DEAL_TP, _DEAL_SO = 4, 5, 6


# ── Pure rules ────────────────────────────────────────────────────────
def level_hit(direction: str, sl: float, tp: float, bid: float, ask: float) -> str | None:
    """
    Has the stop or the target been reached on this quote? A BUY closes by
    selling, at the BID; a SELL closes by buying, at the ASK. A level of 0 means
    none is attached.
    """
    price = bid if direction == "BUY" else ask
    if sl:
        if (direction == "BUY" and price <= sl) or (direction == "SELL" and price >= sl):
            return STOP_LOSS
    if tp:
        if (direction == "BUY" and price >= tp) or (direction == "SELL" and price <= tp):
            return TAKE_PROFIT
    return None


def news_exit_due(event_time: datetime | None, now: datetime, minutes: int = NEWS_EXIT_MIN) -> bool:
    """Inside the last `minutes` before a high-impact event (up to the event itself)."""
    return event_time is not None and event_time - timedelta(minutes=minutes) <= now <= event_time


def exit_reason(direction: str, sl: float, tp: float, bid: float, ask: float,
                now: datetime, news_event_time: datetime | None) -> str | None:
    """Why this open trade must close now, or None. Order: levels, weekend, news."""
    hit = level_hit(direction, sl, tp, bid, ask)
    if hit:
        return hit
    if not sessions.holding_allowed(now):
        return SESSION_CLOSE
    if news_exit_due(news_event_time, now):
        return NEWS_EXIT
    return None


def classify_close(deal_reason: int | None, bot_reason: str | None) -> str:
    """exit_reason for a closed trade from the closing deal and the bot's own record."""
    if deal_reason == _DEAL_SL:
        return STOP_LOSS
    if deal_reason == _DEAL_TP:
        return TAKE_PROFIT
    if deal_reason == _DEAL_SO:
        return STOP_OUT
    if bot_reason in EXIT_REASONS:
        return bot_reason
    if deal_reason in (_DEAL_CLIENT, _DEAL_MOBILE, _DEAL_WEB):
        return MANUAL
    return UNKNOWN


# ── Record of the bot's own closes ────────────────────────────────────
def load_exits(path: Path | None = None) -> dict:
    try:
        data = json.loads((path or EXITS_PATH).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def record_exit(ticket: int, reason: str, path: Path | None = None,
                now: datetime | None = None) -> None:
    path = path or EXITS_PATH
    data = load_exits(path)
    data[str(ticket)] = {"reason": reason, "at": (now or datetime.now(timezone.utc)).isoformat()}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="exits_", suffix=".json", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    Path(tmp).replace(path)


# ── The manager ───────────────────────────────────────────────────────
class ExitManager:
    """
    Closes the bot's open trades when D30 says so. `close` sends the closing
    order (trade_executor.close_position); `news_event` returns the time of the
    next high-impact event for a symbol's currencies, or None.
    """

    def __init__(self, mt5_module, close: Callable[..., dict],
                 news_event: Callable[[str, datetime], datetime | None],
                 magic: int, path: Path | None = None):
        self.mt5 = mt5_module
        self.close = close
        self.news_event = news_event
        self.magic = magic
        self.path = path or EXITS_PATH
        self._failed: dict[int, str] = {}     # ticket → last failure, logged once

    def run(self, now: datetime | None = None) -> list[dict]:
        """One pass over the bot's open positions. Returns the closes it sent."""
        now = now or datetime.now(timezone.utc)
        done = []
        for pos in self.mt5.positions_get() or ():
            if int(getattr(pos, "magic", 0) or 0) != self.magic:
                continue                       # not the bot's trade: leave it alone
            tick = self.mt5.symbol_info_tick(pos.symbol)
            if tick is None or not tick.bid or not tick.ask:
                continue
            direction = "BUY" if int(pos.type) == self.mt5.ORDER_TYPE_BUY else "SELL"
            try:
                event_time = self.news_event(pos.symbol, now)
            except Exception as e:
                log.error(f"[exit] {pos.symbol}: news check failed ({e}); stop/target still hold")
                event_time = None
            reason = exit_reason(direction, float(pos.sl or 0), float(pos.tp or 0),
                                 float(tick.bid), float(tick.ask), now, event_time)
            if reason is None:
                continue
            result = self.close(pos, reason)
            if result.get("ok"):
                record_exit(pos.ticket, reason, self.path, now)
                self._failed.pop(pos.ticket, None)
                log.warning(f"[exit] {pos.symbol} #{pos.ticket} {direction} closed — {reason} "
                            f"@ {result.get('price')}")
                done.append({"ticket": pos.ticket, "symbol": pos.symbol, "direction": direction,
                             "reason": reason, "price": result.get("price")})
            elif self._failed.get(pos.ticket) != result.get("error"):
                self._failed[pos.ticket] = result.get("error")
                log.error(f"[exit] {pos.symbol} #{pos.ticket}: close for {reason} failed — "
                          f"{result.get('error')} (retrying every tick)")
        return done


# ── Positions still open at 00:00 UTC (owner, 2026-12-14) ─────────────
# Since D42 the bot's own trades may run overnight, so only positions the bot
# did not open (placed by hand) are reported. One alert a UTC day.
MIDNIGHT_PATH = Path(LOG_DIR) / "midnight_check.json"


def open_at_midnight(positions, midnight: datetime, magic: int) -> list[dict]:
    """Positions opened before `midnight` (MT5 times are server time)."""
    from servertime import to_utc
    out = []
    for p in positions or ():
        opened = to_utc(p.time)
        if opened < midnight:
            out.append({"ticket": int(p.ticket), "symbol": p.symbol,
                        "direction": "BUY" if p.type == 0 else "SELL",
                        "opened_at": opened.isoformat(), "bot": getattr(p, "magic", None) == magic})
    return out


def check_midnight(positions, now: datetime, magic: int, emit: Callable,
                   path: Path = None) -> list[dict] | None:
    """Once per UTC day: emit OPEN_AT_MIDNIGHT if any position was open at 00:00. Returns them, or None
    if today was already checked."""
    path = path or MIDNIGHT_PATH
    today = now.astimezone(timezone.utc).date().isoformat()
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("date") == today:
            return None
    except (OSError, ValueError):
        pass
    midnight = datetime.fromisoformat(today).replace(tzinfo=timezone.utc)
    found = [p for p in open_at_midnight(positions, midnight, magic) if not p["bot"]]
    if found:
        names = ", ".join(f"{p['symbol']} #{p['ticket']}{'' if p['bot'] else ' (manual)'}" for p in found)
        emit("system", code="OPEN_AT_MIDNIGHT", positions=found,
             reason=f"{len(found)} position{'s' if len(found) > 1 else ''} open at 00:00 UTC: {names}")
        log.warning(f"OPEN AT 00:00 UTC: {names}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"date": today, "open": [p["ticket"] for p in found]}), encoding="utf-8")
    return found
