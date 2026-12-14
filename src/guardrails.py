"""
guardrails.py — the owner's account-level limits (D16). Replaces risk.py.

    daily loss      equity down DAILY_LOSS_LIMIT_PCT from the UTC day's
                    starting equity → no new trades until the next UTC day.
                    The baseline is saved, so a restart cannot reset it.
    drawdown        equity down MAX_DRAWDOWN_PCT from the strategy version's
                    peak equity → that version is HALTED. Persistent. Only a
                    new STRATEGY_VERSION lifts it (D29): a drawdown halt ends
                    the version. START from the app does not (D22).
    loss streak     LOSS_STREAK_LIMIT losing trades in a row (this version)
                    → no new trades for LOSS_STREAK_PAUSE_MIN minutes from the
                    last loss. The count starts again after each pause.
    trades/hour     MAX_TRADES_PER_HOUR filled trades in the last rolling
                    60 minutes → no new trades until the oldest drops out.
    one per pair    D32: no new entry while the pair has an open position or
                    a pending order (MAX_POSITIONS_PER_PAIR = 1, fixed).
    pair cooldown   D32: no new entry on a pair for PAIR_COOLDOWN_MIN minutes
                    after the bot's last entry there (a fill, market or limit).
                    Entry times come from MT5 deal history (bot's magic) and
                    the local trade log, whichever is later. See check_pair().
    spread          at signal and again right before order_send: spread
                    <= MAX_SPREAD_PIPS, and the TP distance >= MIN_TP_SPREAD_RATIO
                    × the spread. See spread_check().

State lives in logs/guardrails.json, apart from control.json: the manual
STOP/START never touches it. An unreadable state file or trade log blocks
new trades (fail closed) until the operator looks at it.

Daily baseline (D29.2): the equity at 00:00 UTC. When the bot's first reading
of the day comes later than DAY_START_GRACE after midnight (it was offline at
00:00), the baseline is rebuilt from MT5 deal history: balance now minus
today's closed trading P/L (profit + commission + swap + fee of buy/sell
deals). Deposits, withdrawals and other balance operations are not trading
P/L and are not subtracted (owner, 2026-12-14: a $100 deposit today made the
old rebuild 0.00). No deals today → the current balance. The result is saved
with the date, so it is computed and logged once per UTC day. Agent choice: positions open across 00:00 had floating P/L that deal
history cannot give, so the rebuilt baseline is that balance and the saved
`source` says how many positions it leaves out. If the history can't be read,
the first reading is used and `source` says so.

Agent choices within D16, open to the owner: "in a row" ends at any trade with P&L >= 0; the
hourly window is rolling, not the clock hour; pips are 10 points on 5- and
3-digit quotes, 1 point otherwise.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

from config import (
    DAILY_LOSS_LIMIT_PCT,
    LOG_DIR,
    LOSS_STREAK_LIMIT,
    LOSS_STREAK_PAUSE_MIN,
    MAX_DRAWDOWN_PCT,
    MAX_SPREAD_PIPS,
    MAX_TRADES_PER_HOUR,
    MIN_TP_SPREAD_RATIO,
    PAIR_COOLDOWN_MIN,
)
from trade_logger import trade_log_rows

log = logging.getLogger(__name__)

STATE_PATH = Path(LOG_DIR) / "guardrails.json"

# Codes. HALT_CODES are the ones D22 says START cannot clear.
DRAWDOWN_HALT       = "DRAWDOWN_HALT"
DAILY_LOSS          = "DAILY_LOSS"
LOSS_STREAK_PAUSE   = "LOSS_STREAK_PAUSE"
HOURLY_LIMIT        = "HOURLY_LIMIT"
STATE_UNREADABLE    = "STATE_UNREADABLE"
TRADE_LOG_UNREADABLE = "TRADE_LOG_UNREADABLE"
PAIR_OPEN           = "PAIR_OPEN"
PAIR_COOLDOWN       = "PAIR_COOLDOWN"
MIN_LOT_EXCEEDS_RISK = "MIN_LOT_EXCEEDS_RISK"
MAX_POSITIONS_PER_PAIR = 1   # D32, not configurable
NO_ACCOUNT          = "NO_ACCOUNT"
HALT_CODES = frozenset({DRAWDOWN_HALT, DAILY_LOSS})


@dataclass(frozen=True)
class Limits:
    daily_loss_pct:        float = DAILY_LOSS_LIMIT_PCT
    max_drawdown_pct:      float = MAX_DRAWDOWN_PCT
    max_trades_per_hour:   int   = MAX_TRADES_PER_HOUR
    loss_streak_limit:     int   = LOSS_STREAK_LIMIT
    loss_streak_pause_min: int   = LOSS_STREAK_PAUSE_MIN
    max_spread_pips:       float = MAX_SPREAD_PIPS
    min_tp_spread_ratio:   float = MIN_TP_SPREAD_RATIO
    max_positions_per_pair: int  = MAX_POSITIONS_PER_PAIR
    pair_cooldown_min:     int   = PAIR_COOLDOWN_MIN


@dataclass(frozen=True)
class Verdict:
    ok:     bool
    code:   str = ""
    reason: str = ""


OK = Verdict(True)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


DAY_START_GRACE = timedelta(minutes=2)


TRADE_DEAL_TYPES = (0, 1)   # MT5 DEAL_TYPE_BUY, DEAL_TYPE_SELL; 2+ are balance/credit/bonus operations


def rebuild_day_start(balance_now: float, deals_since_midnight: Iterable,
                      positions_open_at_midnight: int) -> tuple[float, str]:
    """
    The account balance at 00:00 UTC (D29.2): balance now minus today's closed
    trading P/L (profit + commission + swap + fee of buy/sell deals). Balance
    operations (deposits, withdrawals, credit) are not P/L. Pure function.
    """
    moved = 0.0
    for d in deals_since_midnight:
        if getattr(d, "type", 0) not in TRADE_DEAL_TYPES:
            continue
        moved += sum(float(getattr(d, k, 0.0) or 0.0) for k in ("profit", "commission", "swap", "fee"))
    balance = float(balance_now) - moved
    source = "deal_history"
    if positions_open_at_midnight:
        source += (f" (balance at 00:00; floating P/L of {positions_open_at_midnight} "
                   "position(s) open at 00:00 not included)")
    return balance, source


def day_start_from_mt5(midnight: datetime, now: datetime) -> tuple[float, str] | None:
    """Read today's deals and open positions from MT5 and rebuild the 00:00 balance."""
    import MetaTrader5 as mt5   # local: guardrails' pure logic stays importable without MT5
    from servertime import to_utc
    account = mt5.account_info()
    # MT5 deal times are server time: ask for a wide window, then filter in UTC
    deals = mt5.history_deals_get(midnight - timedelta(days=1), now + timedelta(days=1))
    if account is None or deals is None:
        return None
    deals = [d for d in deals if midnight <= to_utc(d.time) <= now]
    opened_today = {d.position_id for d in deals if d.entry == mt5.DEAL_ENTRY_IN}
    crossing = {d.position_id for d in deals
                if d.entry != mt5.DEAL_ENTRY_IN and d.position_id and d.position_id not in opened_today}
    for p in mt5.positions_get() or ():
        if to_utc(p.time) < midnight:
            crossing.add(p.ticket)
    return rebuild_day_start(account.balance, deals, len(crossing))


class Guardrails:
    def __init__(self, strategy_tag: str, limits: Limits | None = None,
                 path: Path | None = None,
                 trade_rows: Callable[[], list[dict] | None] = trade_log_rows,
                 day_start: Callable[[datetime, datetime], tuple[float, str] | None] | None = None):
        self.tag        = strategy_tag
        self.limits     = limits or Limits()
        self.path       = path or STATE_PATH
        self.trade_rows = trade_rows
        self.day_start  = day_start     # rebuilds a missed 00:00 baseline (bot passes day_start_from_mt5)
        self.state, self.unreadable = self._load()

    # ── Persistence ───────────────────────────────────────────────────
    def _load(self) -> tuple[dict, bool]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data, False
            log.error(f"guardrails: {self.path.name} is not an object")
        except FileNotFoundError:
            return {}, False
        except (OSError, ValueError) as e:
            log.error(f"guardrails: could not read {self.path.name} ({e})")
        # Fail closed and leave the file alone: it may hold a drawdown halt.
        return {}, True

    def _save(self) -> None:
        if self.unreadable:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="guardrails_", suffix=".json", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=2, sort_keys=True)
            Path(tmp).replace(self.path)
        except Exception as e:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            log.error(f"guardrails: could not save {self.path.name} ({e})")

    def _version(self) -> dict:
        return self.state.setdefault("versions", {}).setdefault(self.tag, {})

    # ── Observation: every tick, halted or not ────────────────────────
    def observe(self, account, now: datetime | None = None) -> list[Verdict]:
        """
        Track the day's starting equity and the version's peak equity.
        Returns the guardrails this reading newly triggered (the drawdown halt).
        """
        if account is None or self.unreadable:
            return []
        now     = now or _utcnow()
        equity  = float(account.equity)
        changed = False
        events: list[Verdict] = []

        today = now.date().isoformat()
        daily = self.state.get("daily") or {}
        saved = _float(daily.get("start_equity"))
        # A saved baseline <= 0 is never valid (the 2026-12-14 deposit bug wrote 0.00): recompute it
        if daily.get("date") != today or saved is None or saved <= 0:
            start, source = equity, "first reading of the day"
            midnight = datetime.combine(now.date(), datetime.min.time(), timezone.utc)
            if now - midnight > DAY_START_GRACE:
                rebuilt = None
                if self.day_start is not None:
                    try:
                        rebuilt = self.day_start(midnight, now)
                    except Exception as e:
                        log.error(f"guardrails: deal history unreadable ({e})")
                if rebuilt is not None and rebuilt[0] > 0:
                    start, source = rebuilt
                elif rebuilt is not None:
                    log.error(f"guardrails: rebuilt baseline {rebuilt[0]:.2f} is not positive — "
                              "using the current equity")
                    source = "first reading after start (rebuilt baseline was not positive)"
                else:
                    source = "first reading after start (deal history unavailable)"
            self.state["daily"] = {"date": today, "start_equity": start, "set_at": now.isoformat(),
                                   "source": source}
            log.info(f"guardrails: UTC day {today} starts at {start:.2f} ({source})")
            changed = True

        v = self._version()
        peak = _float(v.get("peak_equity"))
        if peak is None or equity > peak:
            v["peak_equity"], v["peak_at"] = equity, now.isoformat()
            peak, changed = equity, True

        if not v.get("halted") and peak > 0:
            dd = (peak - equity) / peak
            if dd >= self.limits.max_drawdown_pct:
                reason = (f"Drawdown {dd:.1%} from peak equity {peak:.2f} reached the "
                          f"{self.limits.max_drawdown_pct:.0%} limit — {self.tag} halted")
                v.update(halted=True, halted_at=now.isoformat(), reason=reason)
                log.critical(f"guardrails: {reason}")
                events.append(Verdict(False, DRAWDOWN_HALT, reason))
                changed = True

        if changed:
            self._save()
        return events

    # ── The entry gate ────────────────────────────────────────────────
    def check(self, account, now: datetime | None = None) -> Verdict:
        """May a new trade open now? Checked per bar and again in RISK_CHECK."""
        if self.unreadable:
            return Verdict(False, STATE_UNREADABLE,
                           f"{self.path.name} is unreadable — no new trades until it is checked")
        if account is None:
            return Verdict(False, NO_ACCOUNT, "No MT5 account info")
        now = now or _utcnow()
        self.observe(account, now)

        v = self._version()
        if v.get("halted"):
            return Verdict(False, DRAWDOWN_HALT, v.get("reason") or f"{self.tag} halted on drawdown")

        loss_pct = self._daily_loss_pct(account)
        if loss_pct is not None and loss_pct >= self.limits.daily_loss_pct:
            start = self.state["daily"]["start_equity"]
            return Verdict(False, DAILY_LOSS,
                           f"Daily loss {loss_pct:.1%} of {start:.2f} reached the "
                           f"{self.limits.daily_loss_pct:.0%} limit — no new trades until 00:00 UTC")

        rows = self.trade_rows()
        if rows is None:
            return Verdict(False, TRADE_LOG_UNREADABLE, "trade_log.csv is unreadable")

        pause = self._loss_pause(rows, now)
        if pause:
            return pause

        recent = self._trades_last_hour(rows, now)
        if len(recent) >= self.limits.max_trades_per_hour:
            oldest = min(recent)
            return Verdict(False, HOURLY_LIMIT,
                           f"{len(recent)} trades in the last 60 minutes (limit "
                           f"{self.limits.max_trades_per_hour}) — next allowed after "
                           f"{(oldest + timedelta(hours=1)).strftime('%H:%M')} UTC")
        return OK

    # ── Dashboard ─────────────────────────────────────────────────────
    def status(self, account, now: datetime | None = None) -> dict:
        """Live counters for the app's Status screen."""
        now     = now or _utcnow()
        verdict = self.check(account, now)
        rows    = self.trade_rows() or []
        v       = self._version()
        peak    = _float(v.get("peak_equity"))
        equity  = float(account.equity) if account is not None else None
        pause   = (self.state.get("loss_streak") or {}).get("pause_until")
        until   = None
        if verdict.code == DAILY_LOSS:
            until = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), timezone.utc)
        elif verdict.code == LOSS_STREAK_PAUSE:
            until = _parse_ts(pause)
        elif verdict.code == HOURLY_LIMIT:
            recent = self._trades_last_hour(rows, now)
            until = min(recent) + timedelta(hours=1) if recent else None
        return {
            "blocked":               not verdict.ok,
            "blocked_code":          verdict.code or None,
            "blocked_reason":        verdict.reason or None,
            "blocked_until":         until.isoformat() if until else None,
            "daily_loss_pct":        self._daily_loss_pct(account),
            "daily_loss_limit_pct":  self.limits.daily_loss_pct,
            "day_start_equity":      (self.state.get("daily") or {}).get("start_equity"),
            "drawdown_pct":          ((peak - equity) / peak) if peak and equity is not None else None,
            "drawdown_limit_pct":    self.limits.max_drawdown_pct,
            "peak_equity":           peak,
            "version_halted":        bool(v.get("halted")),
            "trades_this_hour":      len(self._trades_last_hour(rows, now)),
            "max_trades_per_hour":   self.limits.max_trades_per_hour,
            "losses_in_a_row":       self._streak(rows)[0],
            "loss_streak_limit":     self.limits.loss_streak_limit,
            "loss_pause_until":      pause if pause and _parse_ts(pause) > now else None,
            "max_spread_pips":       self.limits.max_spread_pips,
            "min_tp_spread_ratio":   self.limits.min_tp_spread_ratio,
            "max_positions_per_pair": self.limits.max_positions_per_pair,
            "cooldown_min":          self.limits.pair_cooldown_min,
            "strategy":              self.tag,
        }

    # ── Per pair (D32) ────────────────────────────────────────────────
    def last_entry_from_log(self, symbol: str) -> datetime | None:
        """The latest filled entry on `symbol` in the local trade log."""
        latest = None
        for r in self.trade_rows() or []:
            if str(r.get("symbol", "")).strip() != symbol:
                continue
            if str(r.get("outcome", "")).strip() != "EXECUTED":   # a limit fill rewrites timestamp
                continue
            t = _parse_ts(r.get("timestamp"))
            if t is not None and (latest is None or t > latest):
                latest = t
        return latest

    def check_pair(self, symbol: str, open_on_pair: int, last_entry: datetime | None,
                   now: datetime | None = None) -> Verdict:
        """D32: one position or pending order per pair; cooldown after an entry."""
        now = now or _utcnow()
        if open_on_pair >= self.limits.max_positions_per_pair:
            return Verdict(False, PAIR_OPEN,
                           f"{symbol} already has {open_on_pair} open position/order "
                           f"(limit {self.limits.max_positions_per_pair} per pair)")
        until = cooldown_until(last_entry, self.limits.pair_cooldown_min)
        if until is not None and now < until:
            return Verdict(False, PAIR_COOLDOWN,
                           f"{symbol} entered at {last_entry.strftime('%H:%M')} UTC — "
                           f"{self.limits.pair_cooldown_min}-min cooldown until "
                           f"{until.strftime('%H:%M')} UTC")
        return OK

    # ── Internals ─────────────────────────────────────────────────────
    def _daily_loss_pct(self, account) -> float | None:
        start = _float((self.state.get("daily") or {}).get("start_equity"))
        if account is None or not start:
            return None
        return (start - float(account.equity)) / start

    def _streak(self, rows: list[dict]) -> tuple[int, datetime | None]:
        """Losing trades in a row for this version, since the last pause."""
        since  = _parse_ts((self.state.get("loss_streak") or {}).get("since"))
        closed = []
        for r in rows:
            if str(r.get("strategy", "")).strip() != self.tag:
                continue
            t, pnl = _parse_ts(r.get("exit_time")), _float(r.get("pnl"))
            if t is None or pnl is None or (since is not None and t <= since):
                continue
            closed.append((t, pnl))
        closed.sort()
        count, last = 0, None
        for t, pnl in reversed(closed):
            if pnl >= 0:
                break
            count += 1
            last = last or t
        return count, last

    def _loss_pause(self, rows: list[dict], now: datetime) -> Verdict | None:
        ls    = self.state.setdefault("loss_streak", {})
        until = _parse_ts(ls.get("pause_until"))
        if until is None or until <= now:
            count, last = self._streak(rows)
            if count >= self.limits.loss_streak_limit and last is not None:
                until = last + timedelta(minutes=self.limits.loss_streak_pause_min)
                ls.update(pause_until=until.isoformat(), since=last.isoformat(),
                          triggered_at=now.isoformat(), losses=count)
                self._save()
                log.warning(f"guardrails: {count} losses in a row — no new trades until "
                            f"{until.strftime('%H:%M')} UTC")
        if until is not None and until > now:
            return Verdict(False, LOSS_STREAK_PAUSE,
                           f"{ls.get('losses', self.limits.loss_streak_limit)} losses in a row — "
                           f"paused until {until.strftime('%H:%M')} UTC")
        return None

    @staticmethod
    def _trades_last_hour(rows: list[dict], now: datetime) -> list[datetime]:
        start = now - timedelta(hours=1)
        times = []
        for r in rows:
            if str(r.get("outcome", "")).strip() != "EXECUTED":
                continue
            t = _parse_ts(r.get("timestamp"))
            if t is not None and start < t <= now:
                times.append(t)
        return times


def cooldown_until(last_entry: datetime | None, minutes: int) -> datetime | None:
    return None if last_entry is None or minutes <= 0 else last_entry + timedelta(minutes=minutes)


def last_entry_from_mt5(symbol: str, magic: int, now: datetime, minutes: int) -> datetime | None:
    """The bot's latest entry deal on `symbol` within the cooldown window (MT5 times are server time)."""
    import MetaTrader5 as mt5   # local: pure logic stays importable without MT5
    from servertime import to_utc
    deals = mt5.history_deals_get(now - timedelta(days=1), now + timedelta(days=1), group=f"*{symbol}*")
    latest = None
    for d in deals or ():
        if getattr(d, "symbol", "") != symbol or getattr(d, "magic", None) != magic:
            continue
        if getattr(d, "entry", None) != getattr(mt5, "DEAL_ENTRY_IN", 0):
            continue
        t = to_utc(d.time)
        if t <= now and (latest is None or t > latest):
            latest = t
    return latest


# ── Spread ────────────────────────────────────────────────────────────
def pip_size(info) -> float:
    """A pip is 10 points on 5- and 3-digit quotes, 1 point otherwise."""
    return info.point * 10 if info.digits in (5, 3) else info.point


def spread_check(info, tick, direction: str, tp: float,
                 limits: Limits | None = None) -> tuple[bool, str, float | None]:
    """
    (ok, reason, spread_pips) for a trade entered at this tick.
    The spread must be <= max_spread_pips and the TP distance from the entry
    side of the quote must be >= min_tp_spread_ratio × spread.
    """
    limits = limits or Limits()
    if tick is None or tick.bid <= 0 or tick.ask <= 0 or not getattr(info, "point", 0):
        return False, "No valid quote to measure the spread", None
    spread = tick.ask - tick.bid
    pips   = spread / pip_size(info)
    if pips > limits.max_spread_pips + 1e-9:
        return False, f"Spread {pips:.1f} pips, above the {limits.max_spread_pips} cap", pips
    entry   = tick.ask if str(direction).upper() == "BUY" else tick.bid
    tp_dist = abs(float(tp) - entry)
    if tp_dist < limits.min_tp_spread_ratio * spread - 1e-12:
        return False, (f"Target {tp_dist / pip_size(info):.1f} pips away is less than "
                       f"{limits.min_tp_spread_ratio:g}x the {pips:.1f}-pip spread"), pips
    return True, "", pips


def limits_dict(limits: Limits | None = None) -> dict:
    return asdict(limits or Limits())
