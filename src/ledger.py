"""
ledger.py — one record per trade, and the version statistics (steps 8, D17/D25/D27).

logs/<account>/trades.json holds every trade of every version, keyed by the MT5
position ticket, in the shape of the Firebase contract's trades/{trade_id}.

Costs (D25): net = MT5 deal profit + commission on the opening AND closing
deals + swap (+ fee). `costs` = what commission, swap and fee took, as a
positive number. Spread and slippage are already in the fill price; their
money value is published as `estimates` only and never subtracted again.

Pip value (fixes AGENT #21): each trade stores the symbol's tick value and
tick size at its entry; its estimates use those, never today's value. Money
results come from MT5 deals in the account currency, so they need no pip
value at all.

Stats are computed from the ledger alone (pure functions), per strategy
version: profit factor, PF without the best trade, average win/loss, max
drawdown of closed-trade equity, expectancy in R, progress to 100 trades.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from config import LOG_DIR
from servertime import to_utc

log = logging.getLogger(__name__)

LEDGER_PATH = Path(LOG_DIR) / "trades.json"
TRADES_TARGET = 100            # D27
PROFIT_FACTOR_TARGET = 1.30    # D27
PF_WITHOUT_BEST_TARGET = 1.0   # D27, brave-plan.md: PF without the single best trade >= 1.0

DEAL_ENTRY_IN = 0


# ── Pure helpers ──────────────────────────────────────────────────────
def pip_size(point: float, digits: int) -> float:
    return point * 10 if digits in (5, 3) else point


def pip_value_per_lot(tick_value: float, tick_size: float, pip: float) -> float | None:
    """Account-currency value of one pip for 1.0 lot, from the values at entry."""
    if not tick_value or not tick_size:
        return None
    return tick_value * pip / tick_size


def slippage_pips(direction: str, asked: float, filled: float, pip: float) -> float:
    """Fill vs asked; positive = worse for us."""
    diff = filled - asked if direction == "BUY" else asked - filled
    return round(diff / pip, 2)


def estimates(spread_pips: float | None, slip_pips: float | None,
              pip_value: float | None, lot: float) -> dict:
    """Money value of spread and slippage at entry — shown as 'included in price' (D25)."""
    def money(pips):
        if pips is None or pip_value is None:
            return None
        return round(pips * pip_value * lot, 2)
    return {"spread": money(spread_pips), "slippage": money(max(slip_pips, 0.0) if slip_pips is not None else None)}


def close_from_deals(deals) -> dict | None:
    """
    Totals for one closed position from ALL its deals (opening and closing).
    None while the position has no closing deal.
    """
    deals = sorted(deals or (), key=lambda d: int(getattr(d, "time", 0) or 0))
    outs = [d for d in deals if int(getattr(d, "entry", -1)) != DEAL_ENTRY_IN]
    if not outs:
        return None
    total = lambda field, ds: round(sum(float(getattr(d, field, 0.0) or 0.0) for d in ds), 2)
    last = outs[-1]
    profit = total("profit", deals)
    commission = total("commission", deals)
    swap = total("swap", deals)
    fee = total("fee", deals)
    net = round(profit + commission + swap + fee, 2)
    return {
        "exit_price": float(last.price),
        "closed_at": to_utc(last.time).isoformat(),          # MT5 deal time is server time
        "deal_reason": int(getattr(last, "reason", -1)),
        "profit": profit, "commission": commission, "swap": swap, "fee": fee,
        "net": net, "costs": round(-(commission + swap + fee), 2),
    }


def r_multiple(direction: str, entry: float, sl: float, exit_price: float) -> float | None:
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    move = exit_price - entry if direction == "BUY" else entry - exit_price
    return round(move / risk, 3)


def profit_factor(nets: list[float]) -> float | None:
    """Gross wins ÷ gross losses after costs; None while there is no loss."""
    wins = sum(n for n in nets if n >= 0)
    losses = -sum(n for n in nets if n < 0)
    return None if losses == 0 else round(wins / losses, 2)


def max_drawdown_pct(start_balance: float | None, nets: list[float]) -> float | None:
    """Worst peak-to-trough of closed-trade equity, as a fraction of the peak.
    None when the version has no start balance (not registered: observe-only)."""
    if start_balance is None:
        return None
    equity = peak = float(start_balance)
    worst = 0.0
    for n in nets:
        equity += n
        peak = max(peak, equity)
        if peak > 0:
            worst = max(worst, (peak - equity) / peak)
    return round(worst, 4)


def version_stats(trades: list[dict], version: str, fingerprint: str, start_balance: float,
                  started_at: str | None, halted: bool = False) -> dict:
    """The contract's stats.version. A loss is net < $0, a win net >= $0 (D29)."""
    closed = sorted((t for t in trades if t.get("strategy_version") == version
                     and t.get("status") == "closed" and t.get("net") is not None),
                    key=lambda t: t["closed_at"])
    nets = [float(t["net"]) for t in closed]
    wins = [n for n in nets if n >= 0]
    losses = [n for n in nets if n < 0]
    without_best = list(nets)
    if without_best:
        without_best.remove(max(without_best))
    rs = [float(t["r_multiple"]) for t in closed if t.get("r_multiple") is not None]
    n = len(closed)
    pf = profit_factor(nets)
    if halted:
        verdict = "halted"
    elif n < TRADES_TARGET:
        verdict = "collecting"
    else:
        pf_wb = profit_factor(without_best) if without_best else None
        # Both must hold (D27): one outlier cannot carry the result. None = no losses = passes that check.
        passed = (pf is None or pf >= PROFIT_FACTOR_TARGET) and (pf_wb is None or pf_wb >= PF_WITHOUT_BEST_TARGET)
        verdict = "passed" if passed and n else "failed"
    first = min((t["opened_at"] for t in trades if t.get("strategy_version") == version), default=None)
    return {
        "strategy_version": version, "fingerprint": fingerprint,
        "started_at": first or started_at, "start_balance": start_balance,
        "trades_closed": n, "trades_target": TRADES_TARGET,
        "wins": len(wins), "losses": len(losses), "net": round(sum(nets), 2),
        "profit_factor": pf, "profit_factor_target": PROFIT_FACTOR_TARGET,
        "profit_factor_without_best": profit_factor(without_best) if without_best else None,
        "profit_factor_without_best_target": PF_WITHOUT_BEST_TARGET,
        "avg_win": round(sum(wins) / len(wins), 2) if wins else None,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else None,
        "max_drawdown_pct": max_drawdown_pct(start_balance, nets),
        "expectancy_r": round(sum(rs) / len(rs), 3) if rs else None,
        "verdict": verdict,
    }


def today_stats(trades: list[dict], now: datetime) -> dict:
    """The contract's stats.today: closed trades of the UTC day, all versions."""
    day = now.astimezone(timezone.utc).date().isoformat()
    closed = [t for t in trades if t.get("status") == "closed" and t.get("net") is not None
              and str(t.get("closed_at", ""))[:10] == day]
    return {"date": day, "trades_closed": len(closed),
            "wins": sum(1 for t in closed if float(t["net"]) >= 0),
            "net": round(sum(float(t["net"]) for t in closed), 2)}


# ── The ledger file ───────────────────────────────────────────────────
class Ledger:
    def __init__(self, path: Path | None = None):
        self.path = path or LEDGER_PATH
        self.trades: dict[str, dict] = self._load()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            # Refuse to overwrite a ledger we can't read: that would lose trades.
            raise RuntimeError(f"{self.path} is unreadable ({e}) — fix or move it before starting") from e

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="trades_", suffix=".json", dir=str(self.path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.trades, f, indent=2, sort_keys=True)
        Path(tmp).replace(self.path)

    def all(self) -> list[dict]:
        return list(self.trades.values())

    def open_trades(self) -> list[dict]:
        return [t for t in self.trades.values() if t.get("status") == "open"]

    def open_trade(self, *, trade_id, version: str, fingerprint: str, symbol: str, direction: str,
                   digits: int, point: float, lot: float, opened_at: str, asked_price: float,
                   fill_price: float, sl: float, tp: float, tick_value: float, tick_size: float,
                   spread_pips: float | None, spread_pips_at_send: float | None,
                   session: str | None, news_state: str, zone: dict | None = None,
                   order_id: str | None = None, signal_id: str = "",
                   at_fill: dict | None = None) -> dict:
        tid = str(trade_id)
        if tid in self.trades:
            return self.trades[tid]
        same_version = [t for t in self.trades.values() if t.get("strategy_version") == version]
        pip = pip_size(point, digits)
        pv = pip_value_per_lot(tick_value, tick_size, pip)
        slip = slippage_pips(direction, asked_price, fill_price, pip)
        trade = {
            "trade_id": tid, "status": "open", "strategy_version": version, "fingerprint": fingerprint,
            "number": len(same_version) + 1,
            "pair_number": sum(1 for t in same_version if t.get("symbol") == symbol) + 1,
            "symbol": symbol, "direction": direction, "digits": digits, "lot": lot,
            "opened_at": opened_at, "closed_at": None, "order_id": order_id,
            "asked_price": asked_price, "fill_price": fill_price, "slippage_pips": slip,
            "sl": sl, "tp": tp, "exit_price": None, "exit_reason": None,
            "profit": None, "commission": None, "swap": None, "fee": None, "net": None, "costs": None,
            "estimates": estimates(spread_pips, slip, pv, lot),
            "r_multiple": None,
            "entry": {"session": session, "spread_pips": spread_pips,
                      "spread_pips_at_send": spread_pips_at_send, "zone": zone, "news_state": news_state,
                      # D43: trend and news when the fill was seen (limit orders only)
                      "at_fill": at_fill},
            "signal_id": signal_id,
            # values at entry (AGENT #21): never replaced by later quotes
            "at_entry": {"tick_value": tick_value, "tick_size": tick_size, "pip": pip,
                         "pip_value_per_lot": pv},
        }
        self.trades[tid] = trade
        self._save()
        return trade

    def close_trade(self, trade_id, closed: dict, exit_reason: str) -> dict | None:
        t = self.trades.get(str(trade_id))
        if t is None or t.get("status") == "closed":
            return None
        t.update({k: closed[k] for k in ("exit_price", "closed_at", "profit", "commission",
                                         "swap", "fee", "net", "costs")})
        t["status"] = "closed"
        t["exit_reason"] = exit_reason
        t["r_multiple"] = r_multiple(t["direction"], float(t["fill_price"]), float(t["sl"]),
                                     float(closed["exit_price"]))
        self._save()
        return t

    def public(self, trade: dict) -> dict:
        """The contract's trades/{trade_id}: the record without the internal at_entry block."""
        return {k: v for k, v in trade.items() if k != "at_entry"}
