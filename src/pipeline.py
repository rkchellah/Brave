"""
pipeline.py — Brave's trading pipeline, as plain functions (step 6c, no graph framework).

Pipeline:
    DETECT → NEWS → RISK_CHECK → EXECUTE

run_pipeline() calls the four steps in order and stops at the first one that
says no. No framework: each step takes the state dict and returns a new one.

DETECT:     The strategy evaluates the symbol on its latest closed M1 bar. Every
            evaluation is logged (stage + features), signal or not.
NEWS:       The calendar blackout (news_filter.py). Fails closed: a calendar
            that cannot be loaded, or a pair with no currency mapping, blocks.
            There is no AI in v1 (D24); headlines never gate a trade.
RISK_CHECK: Open-trade caps, demo-only, the guardrails (guardrails.py: daily
            loss, drawdown halt, loss-streak pause, trades per hour), the
            spread cap and TP >= 4x spread on a fresh quote, signal sanity.
EXECUTE:    Order placed through trade_executor (which re-checks the spread
            right before order_send), Firebase alert written.

Routing:
    DETECT     → no signal                  → END
    DETECT     → signal on a DISABLED pair  → END  (shadow signal, never traded)
    NEWS       → not CLEAR                  → END  (setup blocked, logged)
    RISK_CHECK → fail                       → END  (setup blocked, logged)
    RISK_CHECK → pass                       → EXECUTE

The news and guardrail gates run after DETECT, not before, so a setup that
formed and was blocked is recorded with its reason (D26).

Every node catches its own exceptions and routes safely to END — one bad symbol
never stops the loop in bot.py.
"""

import logging
import traceback
from datetime import datetime, timezone
from typing import Any, TypedDict

import MetaTrader5 as mt5

import activity

from config import MAX_OPEN_TOTAL
from guardrails import last_entry_from_mt5
from trade_executor import MAGIC_NUMBER
from guardrails import spread_check
from news_filter import CALENDAR_DOWN, CLEAR
from safety import account_mode, is_demo
import strategy as strategy_module
from strategy import STRATEGY_NAME, STRATEGY_VERSION, Strategy
from trade_executor import ExecutionError, place_limit, place_order, validate_signal
from trade_logger import log_evaluation, log_signal

log = logging.getLogger(__name__)

STRATEGY_TAG = f"{STRATEGY_NAME} {STRATEGY_VERSION}"


# ── State ─────────────────────────────────────────────────────────────
class BraveState(TypedDict):
    symbol:           str
    config:           dict
    pair_status:      str
    signal:           dict | None
    news_state:       str          # CLEAR | BLACKOUT | CALENDAR_DOWN | UNMAPPED
    news_reason:      str
    risk_ok:          bool
    risk_reason:      str
    spread_pips:      float | None
    abort:            bool
    abort_reason:     str
    executed:         bool
    mt5_ticket:       int
    fill_price:       float
    lot:              float
    firebase:         dict
    news_filter:      Any          # news_filter.NewsFilter
    guardrails:       Any          # guardrails.Guardrails
    orders:           Any          # orders.OrderBook (limit entries)
    send_result:      dict | None  # what trade_executor returned


def _abort(state: BraveState, reason: str) -> BraveState:
    return {**state, "abort": True, "abort_reason": reason}


# ── Node 1: DETECT ────────────────────────────────────────────────────
def node_detect(state: BraveState) -> BraveState:
    symbol = state["symbol"]
    strategy = Strategy(state["config"])

    try:
        signal = strategy.analyze(symbol)
    except Exception as e:
        log.error(f"[DETECT] {symbol}: Strategy error — {e}")
        traceback.print_exc()
        log_evaluation(symbol, {"stage": f"error: {e}"}, state["pair_status"])
        return _abort(state, f"Strategy error: {e}")

    log_evaluation(symbol, strategy.last_evaluation, state["pair_status"])

    if signal is None:
        return _abort(state, strategy.last_evaluation.get("stage", "no_signal"))

    if state["pair_status"] != "ACTIVE":
        log.info(f"[DETECT] {symbol}: {signal['direction']} signal on disabled pair — shadow only")
        return _abort(state, "pair_disabled")

    try:
        signal = validate_signal(symbol, signal)
    except ExecutionError as e:
        log.warning(f"[DETECT] {symbol}: Rejected malformed signal — {e}")
        return _abort(state, str(e))

    log.info(f"[DETECT] {symbol}: {signal['direction']} signal — Entry {signal['entry_price']}")
    return {**state, "signal": signal}


# ── Node 2: NEWS (calendar blackout) ──────────────────────────────────
def node_news(state: BraveState) -> BraveState:
    symbol = state["symbol"]
    nf = state.get("news_filter")
    try:
        if nf is None:
            news_state, reason = CALENDAR_DOWN, "News filter not available"
        else:
            news_state, reason = nf.blackout_status(symbol)
    except Exception as e:
        log.error(f"[NEWS] {symbol}: {e}")
        news_state, reason = CALENDAR_DOWN, f"News check failed: {e}"
    if news_state != CLEAR:
        log.info(f"[NEWS] {symbol}: {news_state} — {reason}")
    return {**state, "news_state": news_state, "news_reason": reason}


# ── Node 3: RISK_CHECK ────────────────────────────────────────────────
def node_risk_check(state: BraveState) -> BraveState:
    symbol = state["symbol"]
    config = state["config"]
    signal = state["signal"]

    try:
        guards = state.get("guardrails")
        if guards is None:
            return _risk_fail(state, "Guardrails not available")

        # D32: one position or pending order per pair, and a cooldown after an entry
        open_here = len(mt5.positions_get(symbol=symbol) or ()) + len(mt5.orders_get(symbol=symbol) or ())
        now = datetime.now(timezone.utc)
        entries = [guards.last_entry_from_log(symbol)]
        try:
            entries.append(last_entry_from_mt5(symbol, MAGIC_NUMBER, now, guards.limits.pair_cooldown_min))
        except Exception as e:
            log.warning(f"[RISK_CHECK] {symbol}: deal history unreadable ({e}) — cooldown from the trade log")
        entries = [t for t in entries if t is not None]
        verdict = guards.check_pair(symbol, open_here, max(entries) if entries else None, now)
        if not verdict.ok:
            return _risk_fail(state, f"{verdict.code}: {verdict.reason}")

        max_total  = int(config.get("max_open_total", MAX_OPEN_TOTAL) or MAX_OPEN_TOTAL)
        open_total = len(mt5.positions_get() or ()) + len(mt5.orders_get() or ())
        if open_total >= max_total:
            return _risk_fail(state, f"Max open trades across account ({max_total}) reached")

        account = mt5.account_info()
        if account is None:
            return _risk_fail(state, "No MT5 account info — terminal disconnected?")
        if not is_demo(account):
            return _risk_fail(state, f"Account is {account_mode(account)}, not DEMO — trading refused")
        if not account.trade_allowed:
            return _risk_fail(state, "Trading not allowed on this account")

        verdict = guards.check(account)
        if not verdict.ok:
            return _risk_fail(state, f"{verdict.code}: {verdict.reason}")

        signal = validate_signal(symbol, signal)

        info = mt5.symbol_info(symbol)
        tick = mt5.symbol_info_tick(symbol)
        if info is None:
            return _risk_fail(state, f"Symbol {symbol} not found in MT5")
        ok, reason, pips = spread_check(info, tick, signal["direction"], signal["suggested_tp"])
        state = {**state, "spread_pips": None if pips is None else round(pips, 2)}
        if not ok:
            return _risk_fail(state, reason)

        return {**state, "signal": signal, "risk_ok": True, "risk_reason": "All risk checks passed"}

    except ExecutionError as e:
        return _risk_fail(state, str(e))
    except Exception as e:
        log.error(f"[RISK_CHECK] Error: {e}")
        traceback.print_exc()
        return _risk_fail(state, f"Risk check error: {e}")


def _risk_fail(state: BraveState, reason: str) -> BraveState:
    return {**state, "risk_ok": False, "risk_reason": reason}


# ── Node 4: EXECUTE ───────────────────────────────────────────────────
def node_execute(state: BraveState) -> BraveState:
    symbol = state["symbol"]
    signal = state["signal"]
    log.info(f"[EXECUTE] Placing {signal['direction']} on {symbol}...")

    is_limit = signal.get("order_type") == "limit"
    if is_limit:
        book = state.get("orders")
        if book is None:
            result = {"ok": False, "ticket": 0, "price": None, "lot": None,
                      "error": "Order book not available — limit entry refused"}
        else:
            result = place_limit(symbol, signal, comment=f"Brave {signal.get('signal_id', '')}")
            if result["ok"]:
                zid = (signal.get("zone") or {}).get("id")
                if zid:
                    strategy_module.mark_zone_used(zid)   # Z9: one order per zone, ever
                book.add(result["ticket"], symbol,
                         {**signal, "spread_pips": state.get("spread_pips"),
                          "spread_pips_at_send": result.get("spread_pips_at_send"),
                          "news_state": state.get("news_state")},
                         result["lot"], result["digits"])
    else:
        result = place_order(symbol, signal, state["config"],
                             comment=f"Brave {signal.get('signal_id', '')}")

    if not result["ok"]:
        activity.emit("trade_failed", symbol=symbol, direction=signal["direction"],
                      signal_id=signal.get("signal_id", ""), reason=result["error"])

    return {
        **state,
        "send_result": result,
        "executed":   result["ok"],
        "mt5_ticket": int(result["ticket"] or 0) if result["ok"] else 0,
        "fill_price": float(result["price"] or 0.0) if result["ok"] else 0.0,
        "lot":        float(result["lot"] or 0.0) if result["ok"] else 0.0,
        "risk_reason": state.get("risk_reason") if result["ok"] else (result["error"] or ""),
    }


# ── Order of steps ────────────────────────────────────────────────────
def _steps(state: BraveState) -> BraveState:
    """DETECT → NEWS → RISK_CHECK → EXECUTE, stopping at the first refusal."""
    state = node_detect(state)
    if state.get("abort") or not state.get("signal"):
        return state
    state = node_news(state)
    if state.get("news_state") != CLEAR:
        return state
    state = node_risk_check(state)
    if not state.get("risk_ok"):
        log.info(f"[PIPELINE] {state['symbol']}: Risk failed — {state.get('risk_reason')}")
        return state
    return node_execute(state)


# ── Entry point ───────────────────────────────────────────────────────
def run_pipeline(symbol: str, config: dict, firebase: dict,
                    pair_status: str = "ACTIVE", news_filter=None,
                    guardrails=None, orders=None) -> BraveState:
    """Called by bot.py for each symbol on each new M1 bar. Never raises."""
    initial: BraveState = {
        "symbol":       symbol,
        "config":       config or {},
        "pair_status":  pair_status,
        "signal":       None,
        "news_state":   "",
        "news_reason":  "",
        "risk_ok":      False,
        "risk_reason":  "",
        "spread_pips":  None,
        "abort":        False,
        "abort_reason": "",
        "executed":     False,
        "mt5_ticket":   0,
        "fill_price":   0.0,
        "lot":          0.0,
        "firebase":     firebase or {},
        "news_filter":  news_filter,
        "guardrails":   guardrails,
        "orders":       orders,
        "send_result":  None,
    }

    try:
        result = _steps(initial)
    except Exception as e:
        log.error(f"[PIPELINE] {symbol}: Pipeline failed — {e}")
        traceback.print_exc()
        result = {**initial, "abort": True, "abort_reason": f"Pipeline error: {e}"}

    # One trade_log row per signal that left DETECT. Shadow signals on
    # disabled pairs stop at DETECT and live only in the evaluation log.
    # A zone stays a setup minute after minute while it is blocked: record it
    # again only when the outcome or the reason changes.
    if result.get("signal") and _is_new_outcome(result):
        _log_signal_row(result)
        if _outcome_label(result) in ("NEWS_BLOCKED", "RISK_FAIL"):
            _push_blocked(result)

    return result


_last_outcome: dict[str, tuple[str, str]] = {}


def _is_new_outcome(state: BraveState) -> bool:
    """False if this signal was already recorded with the same outcome and reason."""
    signal = state.get("signal") or {}
    sid = signal.get("signal_id")
    if not sid:
        return True
    outcome = _outcome_label(state)
    reason = state.get("news_reason") if outcome == "NEWS_BLOCKED" else state.get("risk_reason") or ""
    key = (outcome, reason or "")
    if _last_outcome.get(sid) == key:
        return False
    _last_outcome[sid] = key
    return True


def _push_blocked(state: BraveState) -> None:
    """D26: record a setup that was detected and then blocked, with the reason (activity)."""
    signal = state.get("signal") or {}
    news_blocked = state.get("news_state") != CLEAR
    activity.emit("setup_blocked", symbol=state.get("symbol", ""), direction=signal.get("direction", ""),
                  signal_id=signal.get("signal_id", ""), blocked_by="news" if news_blocked else "risk",
                  reason=state.get("news_reason") if news_blocked else state.get("risk_reason"),
                  spread_pips=state.get("spread_pips"))


def _log_signal_row(state: BraveState) -> None:
    signal = state.get("signal") or {}
    log_signal({
        "timestamp":         datetime.now(timezone.utc).isoformat(),
        "signal_id":         signal.get("signal_id", ""),
        "strategy":          STRATEGY_TAG,
        "symbol":            state.get("symbol", ""),
        "direction":         signal.get("direction", ""),
        "entry":             state.get("fill_price") or signal.get("entry_price", ""),
        "sl":                signal.get("suggested_sl", ""),
        "tp":                signal.get("suggested_tp", ""),
        "rr":                signal.get("risk_reward_ratio", ""),
        "lot":               state.get("lot") or "",
        "news_blackout":     state.get("news_state", ""),
        "news_reason":       state.get("news_reason", ""),
        "risk_check_result": _risk_result_label(state),
        "outcome":           _outcome_label(state),
        "mt5_ticket":        state.get("mt5_ticket") or "",
    })


def _risk_result_label(state: BraveState) -> str:
    if state.get("news_state") != CLEAR:
        return "SKIPPED"
    if state.get("risk_ok"):
        return "PASS"
    reason = state.get("risk_reason") or ""
    return f"FAIL: {reason}" if reason else "FAIL"


def _outcome_label(state: BraveState) -> str:
    if state.get("news_state") != CLEAR:
        return "NEWS_BLOCKED"
    if not state.get("risk_ok"):
        return "RISK_FAIL"
    if not state.get("executed"):
        return "EXECUTION_FAILED"
    # A limit entry is not a trade until it fills (orders.py updates the row then)
    return "ORDER_PLACED" if (state.get("signal") or {}).get("order_type") == "limit" else "EXECUTED"
