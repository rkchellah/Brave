"""
trade_executor.py — MT5 order placement, validated and logged.

Single execution path for the whole bot: the pipeline's EXECUTE step is the
only caller of place_order(), so risk sizing, price rounding and error
handling live in one place.

Guarantees:
    * Orders are refused on any account that is not DEMO (safety.py)
    * Signal fields are validated before anything is sent to the broker
    * Lot size is risk-based (RISK_PER_TRADE_PCT of balance), clamped to the
      symbol's volume_min/volume_max/volume_step and to LOT_SIZE as a ceiling
    * Prices, SL and TP are rounded to the symbol's digits and checked against
      the broker's stops level — no more silently dropped stops on XAUUSD
    * An order is never placed without both SL and TP
    * The spread cap and the TP >= 4x spread rule (guardrails.spread_check)
      are re-checked on the tick the order is priced from, right before
      order_send — the spread at signal time is not enough
    * Unsupported filling modes are retried instead of failing the trade

Fills are recorded through trade_logger.log_execution — every CSV Brave writes
goes through that one module so path anchoring and failure handling are shared.
"""

import logging
import math

import MetaTrader5 as mt5

from config import LOT_SIZE, OBSERVE_ONLY, RISK_PER_TRADE_PCT
from guardrails import spread_check
from safety import LiveAccountError, entry_refusal, require_demo
from trade_logger import log_execution

log = logging.getLogger(__name__)

MAGIC_NUMBER = 234000

# Retcodes worth one retry — transient broker/price conditions
RETRYABLE_RETCODES = {
    mt5.TRADE_RETCODE_REQUOTE,
    mt5.TRADE_RETCODE_PRICE_CHANGED,
    mt5.TRADE_RETCODE_PRICE_OFF,
    mt5.TRADE_RETCODE_TIMEOUT,
    mt5.TRADE_RETCODE_CONNECTION,
}

REQUIRED_SIGNAL_FIELDS = ("direction", "entry_price", "suggested_sl", "suggested_tp")


class ExecutionError(Exception):
    """Raised when a signal cannot be turned into a valid broker order."""


# ── Validation ────────────────────────────────────────────────────────
def validate_signal(symbol: str, signal: dict) -> dict:
    """
    Check a strategy signal is structurally sound and internally consistent.

    Returns the signal with numeric fields coerced to float.
    Raises ExecutionError with a human-readable reason otherwise.
    """
    if not isinstance(signal, dict):
        raise ExecutionError(f"[{symbol}] Signal is not a dict: {type(signal).__name__}")

    missing = [f for f in REQUIRED_SIGNAL_FIELDS if signal.get(f) is None]
    if missing:
        raise ExecutionError(f"[{symbol}] Signal missing fields: {', '.join(missing)}")

    direction = str(signal["direction"]).upper()
    if direction not in ("BUY", "SELL"):
        raise ExecutionError(f"[{symbol}] Invalid direction: {signal['direction']}")

    try:
        entry = float(signal["entry_price"])
        sl    = float(signal["suggested_sl"])
        tp    = float(signal["suggested_tp"])
    except (TypeError, ValueError) as e:
        raise ExecutionError(f"[{symbol}] Non-numeric price in signal: {e}") from e

    if not all(v > 0 for v in (entry, sl, tp)):
        raise ExecutionError(f"[{symbol}] Prices must be positive (entry={entry}, sl={sl}, tp={tp})")

    # SL and TP must sit on the correct side of entry, or the broker rejects
    # the order — and a flipped SL would be an unprotected trade.
    if direction == "BUY" and not (sl < entry < tp):
        raise ExecutionError(f"[{symbol}] BUY needs sl < entry < tp (got {sl} / {entry} / {tp})")
    if direction == "SELL" and not (tp < entry < sl):
        raise ExecutionError(f"[{symbol}] SELL needs tp < entry < sl (got {tp} / {entry} / {sl})")

    return {**signal, "direction": direction, "entry_price": entry, "suggested_sl": sl, "suggested_tp": tp}


# ── Lot sizing ────────────────────────────────────────────────────────
def calculate_lot(symbol: str, entry: float, sl: float, info, account) -> float:
    """
    Risk-based position size: RISK_PER_TRADE_PCT of balance across the
    entry→SL distance, clamped to the symbol's volume constraints and to
    LOT_SIZE as an absolute ceiling.
    """
    price_risk = abs(entry - sl)
    if price_risk <= 0:
        raise ExecutionError(f"[{symbol}] Entry equals SL — cannot size position")

    risk_amount = max(account.balance, 0) * RISK_PER_TRADE_PCT
    if risk_amount <= 0:
        raise ExecutionError(f"[{symbol}] Account balance is {account.balance} — cannot size position")

    # Loss per lot in ACCOUNT currency. tick_value is what one tick is worth for
    # one lot, already converted by the broker. The old price_risk × contract_size
    # was in the QUOTE currency — right for EURUSD, but it read USDJPY's yen as
    # dollars and undersized every non-USD-quoted pair by orders of magnitude.
    tick_size  = getattr(info, "trade_tick_size", 0) or 0
    tick_value = getattr(info, "trade_tick_value_loss", 0) or getattr(info, "trade_tick_value", 0) or 0
    if tick_size <= 0 or tick_value <= 0:
        raise ExecutionError(f"[{symbol}] Broker reports no tick value — cannot size position")

    loss_per_lot = price_risk / tick_size * tick_value
    lot = risk_amount / loss_per_lot

    step = getattr(info, "volume_step", 0.01) or 0.01
    vmin = getattr(info, "volume_min", 0.01) or 0.01
    vmax = getattr(info, "volume_max", 100.0) or 100.0

    # D32: round DOWN to the volume step (a small epsilon absorbs float error such as
    # 0.03/0.01 = 2.9999999); never round up past the risk budget.
    lot = math.floor(lot / step + 1e-9) * step
    lot = round(min(lot, vmax, LOT_SIZE), 8)
    lot = round(math.floor(lot / step + 1e-9) * step, 8)

    if lot < vmin:
        # D32: "below 0.01 = skip" — the broker's minimum would risk more than the budget
        raise ExecutionError(f"[{symbol}] MIN_LOT_EXCEEDS_RISK: min lot exceeds risk — "
                             f"{RISK_PER_TRADE_PCT:.1%} risk sizes {risk_amount / loss_per_lot:.4f} lots, "
                             f"broker minimum is {vmin}")

    return lot


def _respect_stops_level(symbol: str, price: float, sl: float, tp: float, info) -> None:
    """Reject orders whose stops are inside the broker's minimum distance."""
    stops_points = getattr(info, "trade_stops_level", 0) or 0
    if stops_points <= 0:
        return

    min_distance = stops_points * info.point
    if abs(price - sl) < min_distance or abs(price - tp) < min_distance:
        raise ExecutionError(
            f"[{symbol}] SL/TP inside broker stops level "
            f"({stops_points} points = {min_distance:.5f}) — order would be rejected"
        )


# ── Order placement ───────────────────────────────────────────────────
def _filling_modes(info) -> list[int]:
    """Broker-supported filling modes, most likely first."""
    supported = getattr(info, "filling_mode", 0) or 0
    modes = []
    if supported & 2:  # SYMBOL_FILLING_IOC
        modes.append(mt5.ORDER_FILLING_IOC)
    if supported & 1:  # SYMBOL_FILLING_FOK
        modes.append(mt5.ORDER_FILLING_FOK)
    modes.append(mt5.ORDER_FILLING_RETURN)
    # Always keep IOC/FOK as fallbacks even if the mask was empty or unreadable
    for fallback in (mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_FOK):
        if fallback not in modes:
            modes.append(fallback)
    return modes


def _refuse_entry(symbol: str, account) -> None:
    """Observe-only mode and the 1.0-baseline-on-ECN rule, at the last gate before order_send."""
    from strategy import STRATEGY_VERSION   # local: strategy imports this module
    reason = entry_refusal(account, STRATEGY_VERSION, OBSERVE_ONLY)
    if reason:
        raise ExecutionError(f"[{symbol}] ORDER REFUSED — {reason}")


def place_order(symbol: str, signal: dict, config: dict, comment: str = "Brave") -> dict:
    """
    Place a market order for a validated signal.

    Returns {"ok": bool, "ticket": int, "price": float, "lot": float,
             "retcode": int | None, "error": str | None}.
    Never raises — callers get a structured result they can log and push.
    """
    try:
        signal = validate_signal(symbol, signal)

        info = mt5.symbol_info(symbol)
        if info is None:
            raise ExecutionError(f"[{symbol}] Symbol not found in MT5")
        if not info.visible and not mt5.symbol_select(symbol, True):
            raise ExecutionError(f"[{symbol}] Symbol could not be selected in Market Watch")
        if info.trade_mode != mt5.SYMBOL_TRADE_MODE_FULL:
            raise ExecutionError(f"[{symbol}] Trading disabled for this symbol (mode {info.trade_mode})")

        account = mt5.account_info()
        if account is None:
            raise ExecutionError(f"[{symbol}] No MT5 account info — terminal disconnected?")
        # Last line of defence: the account is re-read here, immediately before
        # order_send, because the terminal can be switched to another account
        # while the bot runs.
        try:
            require_demo(account)
        except LiveAccountError as e:
            raise ExecutionError(f"[{symbol}] ORDER REFUSED — {e}") from e
        _refuse_entry(symbol, account)
        if not account.trade_allowed:
            raise ExecutionError(f"[{symbol}] Trading not allowed on this account")

        tick = mt5.symbol_info_tick(symbol)
        if tick is None or tick.ask <= 0 or tick.bid <= 0:
            raise ExecutionError(f"[{symbol}] No valid tick — market data unavailable")

        direction = signal["direction"]
        lot       = calculate_lot(symbol, signal["entry_price"], signal["suggested_sl"], info, account)

        price = round(tick.ask if direction == "BUY" else tick.bid, info.digits)
        sl    = round(signal["suggested_sl"], info.digits)
        tp    = round(signal["suggested_tp"], info.digits)

        # Re-validate against the live fill price, not the stale signal price
        if direction == "BUY" and not (sl < price < tp):
            raise ExecutionError(f"[{symbol}] Price moved past SL/TP (sl={sl}, price={price}, tp={tp})")
        if direction == "SELL" and not (tp < price < sl):
            raise ExecutionError(f"[{symbol}] Price moved past SL/TP (tp={tp}, price={price}, sl={sl})")

        spread_ok, spread_reason, spread_at_send = spread_check(info, tick, direction, tp)
        if not spread_ok:
            raise ExecutionError(f"[{symbol}] At send: {spread_reason}")

        _respect_stops_level(symbol, price, sl, tp, info)

        request = {
            "action":     mt5.TRADE_ACTION_DEAL,
            "symbol":     symbol,
            "volume":     lot,
            "type":       mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL,
            "price":      price,
            "sl":         sl,
            "tp":         tp,
            "deviation":  int(config.get("deviation", 20)),
            "magic":      MAGIC_NUMBER,
            "comment":    comment[:31],           # MT5 truncates past 31 chars
            "type_time":  mt5.ORDER_TIME_GTC,
        }

        log.info(
            f"[{symbol}] Sending {direction} {lot} lots @ {price} "
            f"(SL {sl} / TP {tp}, risk {RISK_PER_TRADE_PCT:.1%} of ${account.balance:.2f})"
        )

        result = _send_with_fallbacks(request, info, symbol)

        if result is None:
            return _failure(symbol, None, f"order_send returned nothing ({mt5.last_error()})")

        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return _failure(symbol, result.retcode, getattr(result, "comment", "") or "Order rejected")

        ticket     = getattr(result, "order", 0)
        fill_price = getattr(result, "price", price) or price
        log.info(f"[{symbol}] Order placed — ticket {ticket} @ {fill_price}")

        log_execution(symbol, signal, lot, ticket, fill_price, sl, tp, account)

        return {"ok": True, "ticket": ticket, "price": fill_price, "lot": lot,
                "sl": sl, "tp": tp, "asked": price, "digits": info.digits,
                "spread_pips_at_send": None if spread_at_send is None else round(spread_at_send, 2),
                "retcode": result.retcode, "error": None}

    except ExecutionError as e:
        log.error(str(e))
        return _failure(symbol, None, str(e))
    except Exception as e:                                   # broker/API surprises
        log.exception(f"[{symbol}] Unexpected execution error: {e}")
        return _failure(symbol, None, f"Unexpected error: {e}")


def place_limit(symbol: str, signal: dict, comment: str = "Brave") -> dict:
    """
    Place a BUY LIMIT / SELL LIMIT at the signal's entry price, stop and target
    attached (D30, D33). Same checks as place_order: demo account, trading
    allowed, spread cap and TP >= 4x spread on a fresh quote, stops level.
    ORDER_TIME_GTC: it stays at the broker until it fills or the bot cancels
    it, whatever the session (D42). Never raises.
    """
    try:
        signal = validate_signal(symbol, signal)
        zone = signal.get("zone") or {}
        if not all(k in zone for k in ("timeframe", "near", "far")):
            raise ExecutionError(f"[{symbol}] Limit order needs zone {{timeframe, near, far}}")

        info = mt5.symbol_info(symbol)
        if info is None:
            raise ExecutionError(f"[{symbol}] Symbol not found in MT5")
        if info.trade_mode != mt5.SYMBOL_TRADE_MODE_FULL:
            raise ExecutionError(f"[{symbol}] Trading disabled for this symbol (mode {info.trade_mode})")
        account = mt5.account_info()
        if account is None:
            raise ExecutionError(f"[{symbol}] No MT5 account info — terminal disconnected?")
        try:
            require_demo(account)
        except LiveAccountError as e:
            raise ExecutionError(f"[{symbol}] ORDER REFUSED — {e}") from e
        _refuse_entry(symbol, account)
        if not account.trade_allowed:
            raise ExecutionError(f"[{symbol}] Trading not allowed on this account")
        tick = mt5.symbol_info_tick(symbol)
        if tick is None or tick.ask <= 0 or tick.bid <= 0:
            raise ExecutionError(f"[{symbol}] No valid tick — market data unavailable")

        direction = signal["direction"]
        price = round(signal["entry_price"], info.digits)
        sl    = round(signal["suggested_sl"], info.digits)
        tp    = round(signal["suggested_tp"], info.digits)
        # A buy limit must sit below the ask, a sell limit above the bid
        if (direction == "BUY" and not price < tick.ask) or (direction == "SELL" and not price > tick.bid):
            raise ExecutionError(f"[{symbol}] Limit {price} is on the wrong side of the market "
                                 f"(bid {tick.bid}, ask {tick.ask})")
        spread_ok, spread_reason, spread_at_send = spread_check(info, tick, direction, tp)
        if not spread_ok:
            raise ExecutionError(f"[{symbol}] At send: {spread_reason}")
        _respect_stops_level(symbol, price, sl, tp, info)
        lot = calculate_lot(symbol, price, sl, info, account)

        request = {
            "action":    mt5.TRADE_ACTION_PENDING,
            "symbol":    symbol,
            "volume":    lot,
            "type":      mt5.ORDER_TYPE_BUY_LIMIT if direction == "BUY" else mt5.ORDER_TYPE_SELL_LIMIT,
            "price":     price,
            "sl":        sl,
            "tp":        tp,
            "magic":     MAGIC_NUMBER,
            "comment":   comment[:31],
            "type_time": mt5.ORDER_TIME_GTC,
        }
        log.info(f"[{symbol}] Sending {direction} LIMIT {lot} lots @ {price} (SL {sl} / TP {tp})")
        result = _send_with_fallbacks(request, info, symbol)
        if result is None:
            return _failure(symbol, None, f"order_send returned nothing ({mt5.last_error()})")
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return _failure(symbol, result.retcode, getattr(result, "comment", "") or "Order rejected")
        ticket = getattr(result, "order", 0)
        return {"ok": True, "ticket": ticket, "price": price, "lot": lot, "sl": sl, "tp": tp,
                "asked": price, "digits": info.digits,
                "spread_pips_at_send": None if spread_at_send is None else round(spread_at_send, 2),
                "retcode": result.retcode, "error": None}
    except ExecutionError as e:
        log.error(str(e))
        return _failure(symbol, None, str(e))
    except Exception as e:
        log.exception(f"[{symbol}] Unexpected limit-order error: {e}")
        return _failure(symbol, None, f"Unexpected error: {e}")


def close_position(position, reason: str, deviation: int = 20) -> dict:
    """
    Close one open position at market (exit manager, D30). A BUY is closed by a
    SELL at the bid, a SELL by a BUY at the ask. Never raises.
    """
    symbol = position.symbol
    try:
        info = mt5.symbol_info(symbol)
        tick = mt5.symbol_info_tick(symbol)
        if info is None or tick is None or tick.bid <= 0 or tick.ask <= 0:
            return _failure(symbol, None, "No quote to close at")
        is_buy = int(position.type) == mt5.ORDER_TYPE_BUY
        price = round(tick.bid if is_buy else tick.ask, info.digits)
        request = {
            "action":    mt5.TRADE_ACTION_DEAL,
            "symbol":    symbol,
            "position":  int(position.ticket),
            "volume":    float(position.volume),
            "type":      mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY,
            "price":     price,
            "deviation": deviation,
            "magic":     MAGIC_NUMBER,
            "comment":   f"Brave {reason}"[:31],
            "type_time": mt5.ORDER_TIME_GTC,
        }
        result = _send_with_fallbacks(request, info, symbol)
        if result is None:
            return _failure(symbol, None, f"order_send returned nothing ({mt5.last_error()})")
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return _failure(symbol, result.retcode, getattr(result, "comment", "") or "Close rejected")
        return {"ok": True, "ticket": int(position.ticket), "price": getattr(result, "price", price) or price,
                "lot": float(position.volume), "retcode": result.retcode, "error": None}
    except Exception as e:
        log.exception(f"[{symbol}] Unexpected close error: {e}")
        return _failure(symbol, None, f"Unexpected error: {e}")


def _send_with_fallbacks(request: dict, info, symbol: str):
    """Send the order, retrying on unsupported filling mode and transient errors."""
    result = None
    for filling in _filling_modes(info):
        request["type_filling"] = filling
        result = mt5.order_send(request)

        if result is None:
            log.warning(f"[{symbol}] order_send returned None ({mt5.last_error()}) — retrying")
            continue

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            return result

        if result.retcode == mt5.TRADE_RETCODE_INVALID_FILL:
            log.warning(f"[{symbol}] Filling mode {filling} unsupported — trying next")
            continue

        if result.retcode in RETRYABLE_RETCODES:
            log.warning(f"[{symbol}] Retcode {result.retcode} ({result.comment}) — retrying once")
            # Refresh the price before the retry; a stale price re-triggers a requote
            tick = mt5.symbol_info_tick(symbol)
            if tick:
                is_buy = request["type"] == mt5.ORDER_TYPE_BUY
                request["price"] = round(tick.ask if is_buy else tick.bid, info.digits)
            result = mt5.order_send(request)
            if result and result.retcode == mt5.TRADE_RETCODE_DONE:
                return result

        break  # Non-retryable rejection — stop trying

    return result


def _failure(symbol: str, retcode, error: str) -> dict:
    log.error(f"[{symbol}] Order failed — {error}")
    return {"ok": False, "ticket": 0, "price": 0.0, "lot": 0.0,
            "sl": 0.0, "tp": 0.0, "retcode": retcode, "error": error}
