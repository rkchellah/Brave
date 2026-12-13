"""
guardrails.py — the owner's account-level limits (D16). Replaces risk.py.

    daily loss      equity down DAILY_LOSS_LIMIT_PCT from the UTC day's
                    starting equity → no new trades until the next UTC day.
                    The baseline is saved, so a restart cannot reset it.
    drawdown        equity down MAX_DRAWDOWN_PCT from the strategy version's
                    peak equity → that version is HALTED. Persistent. Only a
                    new STRATEGY_VERSION or `bot.py --clear-drawdown-halt`
                    (on the PC) lifts it. START from the app does not (D22).
    loss streak     LOSS_STREAK_LIMIT losing trades in a row (this version)
                    → no new trades for LOSS_STREAK_PAUSE_MIN minutes from the
                    last loss. The count starts again after each pause.
    trades/hour     MAX_TRADES_PER_HOUR filled trades in the last rolling
                    60 minutes → no new trades until the oldest drops out.
    spread          at signal and again right before order_send: spread
                    <= MAX_SPREAD_PIPS, and the TP distance >= MIN_TP_SPREAD_RATIO
                    × the spread. See spread_check().

State lives in logs/guardrails.json, apart from control.json: the manual
STOP/START never touches it. An unreadable state file or trade log blocks
new trades (fail closed) until the operator looks at it.

Agent choices within D16, open to the owner: the daily baseline is the first
equity reading of the UTC day (if the bot is offline at 00:00 UTC, the first
reading after it starts); "in a row" ends at any trade with P&L >= 0; the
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
from typing import Callable

from config import (
    DAILY_LOSS_LIMIT_PCT,
    LOG_DIR,
    LOSS_STREAK_LIMIT,
    LOSS_STREAK_PAUSE_MIN,
    MAX_DRAWDOWN_PCT,
    MAX_SPREAD_PIPS,
    MAX_TRADES_PER_HOUR,
    MIN_TP_SPREAD_RATIO,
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


class Guardrails:
    def __init__(self, strategy_tag: str, limits: Limits | None = None,
                 path: Path | None = None,
                 trade_rows: Callable[[], list[dict] | None] = trade_log_rows):
        self.tag        = strategy_tag
        self.limits     = limits or Limits()
        self.path       = path or STATE_PATH
        self.trade_rows = trade_rows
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
        if daily.get("date") != today or not daily.get("start_equity"):
            self.state["daily"] = {"date": today, "start_equity": equity, "set_at": now.isoformat()}
            log.info(f"guardrails: UTC day {today} starts at equity {equity:.2f}")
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
        return {
            "blocked":               not verdict.ok,
            "blocked_code":          verdict.code or None,
            "blocked_reason":        verdict.reason or None,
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
            "strategy":              self.tag,
        }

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


def clear_drawdown_halt(strategy_tag: str, path: Path | None = None) -> dict | None:
    """
    PC-only (D22): lift a version's drawdown halt and restart its peak from the
    next equity reading. Returns the cleared halt, or None if there was none.
    """
    g = Guardrails(strategy_tag, path=path, trade_rows=lambda: [])
    if g.unreadable:
        raise RuntimeError(f"{g.path} is unreadable — fix or remove it by hand")
    v = g._version()
    if not v.get("halted"):
        return None
    cleared = {k: v.get(k) for k in ("reason", "halted_at", "peak_equity")}
    g.state["versions"][strategy_tag] = {"cleared_at": _utcnow().isoformat(), "last_halt": cleared}
    g._save()
    return cleared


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
