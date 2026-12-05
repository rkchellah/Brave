"""
pair_stats.py — per-pair performance and the rule that prunes losing pairs.

The bot starts on every forex pair the account can trade. Each closed trade adds
an R multiple to its pair's record; once a pair has PRUNE_MIN_TRADES closed
trades, it is disabled if its expectancy or profit factor is below threshold:

    expectancy_r   = mean R per trade               (must be >= PRUNE_MIN_EXPECTANCY_R)
    profit_factor  = sum of winning R / |sum losing R|   (must be >= PRUNE_MIN_PROFIT_FACTOR)

Disabled pairs are still evaluated and logged (pair_status=DISABLED in the
evaluation log) but never traded, so the data keeps showing what they would
have offered. Re-enabling is a deliberate act:

    python src/bot.py --enable EURJPY

Re-enabling resets the pair's window: only trades taken after that moment
count, so a pair is not judged again on the record that disabled it.

Stats are also scoped to the current strategy version — trades taken under
different rules are different experiments and are never pooled.

State lives in logs/pair_state.json (status, reset time, reason). Stats are
recomputed from logs/trade_log.csv, which stays the single source of truth.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from config import (
    LOG_DIR,
    PRUNE_MIN_EXPECTANCY_R,
    PRUNE_MIN_PROFIT_FACTOR,
    PRUNE_MIN_TRADES,
)
from strategy import STRATEGY_NAME, STRATEGY_VERSION
from trade_logger import closed_trades

log = logging.getLogger(__name__)

STATE_PATH = Path(LOG_DIR) / "pair_state.json"
STRATEGY_TAG = f"{STRATEGY_NAME} {STRATEGY_VERSION}"

ACTIVE   = "ACTIVE"
DISABLED = "DISABLED"


def compute_stats(rows: list[dict]) -> dict:
    """Summary statistics for a list of closed trade_log rows."""
    rs, pnl = [], 0.0
    for row in rows:
        try:
            rs.append(float(row["r_multiple"]))
        except (KeyError, TypeError, ValueError):
            continue
        try:
            pnl += float(row.get("pnl") or 0)
        except (TypeError, ValueError):
            pass

    n = len(rs)
    if n == 0:
        return {"trades": 0, "wins": 0, "win_rate": None, "expectancy_r": None,
                "profit_factor": None, "total_r": 0.0, "pnl": round(pnl, 2)}

    gains  = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r < 0)
    wins   = sum(1 for r in rs if r > 0)
    return {
        "trades":        n,
        "wins":          wins,
        "win_rate":      round(wins / n, 3),
        "expectancy_r":  round(sum(rs) / n, 3),
        # No losses yet: report None rather than infinity — JSON and Firebase
        # cannot carry inf, and "no losses in 4 trades" is not a real PF.
        "profit_factor": round(gains / losses, 3) if losses > 0 else None,
        "total_r":       round(sum(rs), 3),
        "pnl":           round(pnl, 2),
    }


def fails_threshold(stats: dict) -> str | None:
    """The reason a pair with enough trades should be disabled, or None."""
    if stats["trades"] < PRUNE_MIN_TRADES:
        return None
    if stats["expectancy_r"] is not None and stats["expectancy_r"] < PRUNE_MIN_EXPECTANCY_R:
        return (f"expectancy {stats['expectancy_r']:+.3f}R < {PRUNE_MIN_EXPECTANCY_R:+.3f}R "
                f"over {stats['trades']} trades")
    pf = stats["profit_factor"]
    if pf is not None and pf < PRUNE_MIN_PROFIT_FACTOR:
        return f"profit factor {pf:.2f} < {PRUNE_MIN_PROFIT_FACTOR:.2f} over {stats['trades']} trades"
    return None


class PairBook:
    """Status and performance of every pair in the trading universe."""

    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        self.state: dict[str, dict] = self._load()
        self.stats: dict[str, dict] = {}

    # ── Status ────────────────────────────────────────────────────────
    def reload(self) -> None:
        """Re-read state from disk so CLI --enable/--disable reach a running bot."""
        self.state = self._load()

    def sync_universe(self, symbols: list[str]) -> None:
        """New symbols join as ACTIVE; known ones keep their status."""
        now = _now()
        added = [s for s in symbols if s not in self.state]
        for s in added:
            self.state[s] = {"status": ACTIVE, "since": now, "reason": ""}
        if added:
            log.info(f"Pair book: {len(added)} new pair(s) active — {', '.join(added)}")
            self._save()

    def is_active(self, symbol: str) -> bool:
        return self.state.get(symbol, {}).get("status", ACTIVE) == ACTIVE

    def status(self, symbol: str) -> str:
        return self.state.get(symbol, {}).get("status", ACTIVE)

    def enable(self, symbol: str) -> None:
        self.state[symbol] = {"status": ACTIVE, "since": _now(), "reason": "re-enabled manually"}
        self._save()

    def disable(self, symbol: str, reason: str) -> None:
        self.state[symbol] = {**self.state.get(symbol, {}), "status": DISABLED,
                              "disabled_at": _now(), "reason": reason}
        self._save()

    # ── Performance ───────────────────────────────────────────────────
    def refresh(self) -> list[tuple[str, str]]:
        """
        Recompute stats from trade_log.csv and disable pairs that fail.
        Returns [(symbol, reason)] for pairs disabled by this call.
        """
        rows = [r for r in closed_trades() if r.get("strategy") == STRATEGY_TAG]
        by_symbol: dict[str, list[dict]] = {}
        for row in rows:
            sym = row.get("symbol", "")
            since = self.state.get(sym, {}).get("since", "")
            if since and str(row.get("timestamp", "")) < since:
                continue  # Before the current window (e.g. before a re-enable)
            by_symbol.setdefault(sym, []).append(row)

        self.stats = {sym: compute_stats(by_symbol.get(sym, [])) for sym in self.state}

        disabled: list[tuple[str, str]] = []
        for sym, stats in self.stats.items():
            if not self.is_active(sym):
                continue
            reason = fails_threshold(stats)
            if reason:
                self.disable(sym, reason)
                disabled.append((sym, reason))
                log.warning(f"Pair book: {sym} DISABLED — {reason}")
        return disabled

    def verdict(self, symbol: str) -> str:
        """collecting / passing / disabled — what the app shows per pair."""
        if not self.is_active(symbol):
            return "disabled"
        stats = self.stats.get(symbol) or {"trades": 0}
        return "passing" if stats["trades"] >= PRUNE_MIN_TRADES else "collecting"

    def snapshot(self) -> dict:
        """Everything the app needs, keyed by symbol (Firebase-safe keys)."""
        out = {}
        for sym, st in self.state.items():
            out[_fb_key(sym)] = {
                "symbol":  sym,
                "status":  st.get("status", ACTIVE),
                "verdict": self.verdict(sym),
                "reason":  st.get("reason", ""),
                "since":   st.get("since", ""),
                **(self.stats.get(sym) or compute_stats([])),
            }
        return out

    def summary_table(self) -> str:
        """Plain-text table for `python src/bot.py --pairs`."""
        if not self.stats:
            self.refresh()
        header = f"{'PAIR':<12}{'STATUS':<10}{'TRADES':>7}{'WIN%':>7}{'EXP R':>8}{'PF':>7}{'PNL':>10}  REASON"
        lines = [f"Strategy {STRATEGY_TAG} — prune after {PRUNE_MIN_TRADES} trades if "
                 f"expectancy < {PRUNE_MIN_EXPECTANCY_R}R or PF < {PRUNE_MIN_PROFIT_FACTOR}", header]

        def key(item):
            s = self.stats.get(item[0]) or {}
            return (item[1].get("status") != ACTIVE, -(s.get("trades") or 0))

        for sym, st in sorted(self.state.items(), key=key):
            s = self.stats.get(sym) or compute_stats([])
            win = f"{s['win_rate'] * 100:.0f}" if s["win_rate"] is not None else "-"
            exp = f"{s['expectancy_r']:+.2f}" if s["expectancy_r"] is not None else "-"
            pf  = f"{s['profit_factor']:.2f}" if s["profit_factor"] is not None else "-"
            lines.append(f"{sym:<12}{st.get('status', ACTIVE):<10}{s['trades']:>7}{win:>7}"
                         f"{exp:>8}{pf:>7}{s['pnl']:>10.2f}  {st.get('reason', '')}")
        return "\n".join(lines)

    # ── Persistence ───────────────────────────────────────────────────
    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.error(f"Pair book: could not read {self.path.name} ({e}) — starting empty")
            return {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix="pair_state_", suffix=".json", dir=str(self.path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=2, sort_keys=True)
            Path(tmp).replace(self.path)
        except OSError as e:
            log.error(f"Pair book: could not save {self.path.name} ({e})")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fb_key(symbol: str) -> str:
    """Firebase keys cannot contain . $ # [ ] / — broker suffixes like EURUSD.r can."""
    return "".join("_" if c in ".$#[]/" else c for c in symbol)
