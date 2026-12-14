# Brave — Architecture Document
> Read this before touching any file. For AI agents and developers.

---

## What Brave Is

Brave is a forex trading agent built to let data decide. It runs **one** strategy (analysis on M15 + M5, execution on M1) across every forex pair the MT5 account offers. It gates each signal on news, logs every evaluation with its features, and disables pairs whose closed-trade results fail a threshold. The phone app is monitoring-only; its one control is an emergency STOP. Demo accounts only: the bot refuses any other account type at startup, every cycle and every order (`safety.py`).

Demo first, verified on Myfxbook. Live only once the data proves an edge.

---

## Project Rules

- Python only. Type hints enforced.
- No credentials hardcoded, and none in Firebase: environment variable, saved DPAPI session or terminal prompt
- Comments explain *why*, never *what*
- Every trade action is logged; every strategy evaluation is logged
- No order without SL and TP
- No order on a non-DEMO account; no setting may allow one
- The app can STOP and START new trades (D22); START never clears a guardrail halt (`guardrails.py`)
- Tests in `tests/` must pass: `python -m pytest`
- Trading rules live only in `strategy.py`; bump `STRATEGY_VERSION` on any rule change
- Measure in R, not money: the lot ceiling makes dollar risk differ between pairs
- Update `README.md` when code changes
- Always run one PowerShell command per line

---

## Data Flow

```
   bot.py — universe discovery (SYMBOLS=ALL → every FULL-trade forex symbol)
        │   registers each symbol's base/profit currency with news_filter
        ▼
   each closed M1 bar (+2 s): guardrail status → bot_status/guardrails;
   unless STOPPED, for each OPEN pair:
        ▼
   pipeline.py ── DETECT ──── strategy.analyze() → log_evaluation()  (every call)
        │        no signal → END
        │        signal on DISABLED pair → END (shadow signal, evaluation log only)
        ▼
            NEWS ────── news_filter.blackout_status(): CLEAR / BLACKOUT /
        │           CALENDAR_DOWN / UNMAPPED.  Not CLEAR → END (SETUP_BLOCKED alert)
        ▼
            RISK_CHECK  per-pair open, account-wide open, demo, guardrails.check()
        │           (daily loss, drawdown halt, loss streak, trades/hour),
        │           spread ≤ 1.5 pips and TP ≥ 4× spread, signal sanity
        │        fail → END (SETUP_BLOCKED alert)
        ▼
            EXECUTE ─── trade_executor.place_order(): spread re-checked at send
                        → MT5 (comment "Brave <signal_id>")
                              └→ alerts/ TRADE_EXECUTED, logs/trades/*.csv
        │
   trade_log.csv row for every signal that left DETECT
        │
   every 15 s: bot reconciles closed tickets from history_deals_get
        → exit_time, exit_price, exit_reason, pnl, r_multiple
        → pair_stats.refresh() → disable failing pairs → alerts/ PAIR_DISABLED
        → Firebase pair_performance/
   every 5 min: news/ ← calendar (today, next blackout) + Finnhub headlines by currency
   every tick:  guardrails.observe(): UTC-day start equity, peak equity → drawdown halt
```

---

## Strategy Contract (`src/strategy.py`)

```python
class Strategy:
    NAME, VERSION
    def __init__(self, config: dict | None = None, params: Params = PARAMS): ...
    def analyze(self, symbol: str, provided_rates: dict | None = None) -> dict | None: ...
    last_evaluation: dict   # {"stage", "direction", "signal_id"?, "features": {...}}
```

- Live: `provided_rates=None`. It fetches **closed bars only** (`copy_rates_from_pos(..., start_pos=1, ...)`).
- Backtest: `provided_rates = {mt5.TIMEFRAME_M15: [...], mt5.TIMEFRAME_M5: [...], mt5.TIMEFRAME_M1: [...], "tick": {"bid", "ask"}?}`. Without a tick, the last M1 close is used as bid and its `spread` field (in points) is added for the ask.
- `FEATURE_NAMES` fixes the evaluation-log columns. Append new features at the end.
- `STAGES` lists every stop reason, in pipeline order: `news_pause`, `no_data`, `blocked_hour`, `m15_no_trend`, `m5_no_pullback`, `m5_pullback_too_deep`, `m1_no_trigger`, `beyond_extreme`, `sl_too_tight`, `sl_too_wide`, `spread_too_wide`, `signal`.

Signal dict:

```python
{
    "symbol": str, "signal_id": str, "direction": "BUY" | "SELL",
    "strategy_name": str, "strategy_version": str, "order_type": "MARKET",
    "entry_price": float, "suggested_sl": float, "suggested_tp": float,
    "risk_reward_ratio": float, "probability": str, "structure": dict,  # features
}
```

`trade_executor.validate_signal()` checks it in DETECT and again in RISK_CHECK.

Candle shape: `{time, open, high, low, close, volume, spread}`.

---

## Pipeline (`src/pipeline.py`, plain functions)

| Node | Responsibility | Failure behaviour |
|---|---|---|
| `detect` | Run the strategy, log the evaluation, validate the signal | No signal / disabled pair / malformed → END |
| `news` | Calendar blackout ±30 min around high-impact events | Calendar down, stale (> 2 h) or pair unmapped → END (fail closed) |
| `risk_check` | one position/order per pair + 15-min pair cooldown (D32), `MAX_OPEN_TOTAL` across account, demo, guardrails, spread, sanity | Any failure → END; guardrails missing → END |
| `execute` | `place_order()`, push alert | Structured failure → `EXECUTION_FAILED` alert |

trade_log `outcome`: `EXECUTED`, `EXECUTION_FAILED`, `NEWS_BLOCKED`, `RISK_FAIL`.

---

## Execution Layer (`src/trade_executor.py`)

- Signal validated first; SL/TP on the correct side of entry
- **Risk-based sizing in account currency:** `loss_per_lot = |entry − sl| / tick_size × tick_value_loss`, so it is correct for every quote currency. It is clamped to the symbol's volume limits and to `LOT_SIZE`
- Prices rounded to `symbol_info.digits`; broker stops level respected
- SL/TP re-validated against the live price; never sent without both
- Filling mode fallback IOC → FOK → RETURN; one retry on transient retcodes
- Never raises: returns `{ok, ticket, price, lot, retcode, error}`

---

## Pair Pruning (`src/pair_stats.py`)

- State: `logs/pair_state.json`, `{symbol: {status, since, reason, disabled_at?}}`
- Stats are recomputed from `trade_log.csv` closed rows with `strategy == "<NAME> <VERSION>"` and `timestamp >= since`
- Disable when `trades >= PRUNE_MIN_TRADES` and (`expectancy_r < PRUNE_MIN_EXPECTANCY_R` or `profit_factor < PRUNE_MIN_PROFIT_FACTOR`). `profit_factor` is `None` until there is a loss
- Re-enable only via CLI (`--enable`), which resets `since`
- The bot reloads state from disk each cycle, so CLI edits reach a running bot

---

## Logs (`src/trade_logger.py`)

| File | Columns |
|---|---|
| `logs/evaluations/eval_YYYY-MM-DD.csv` | timestamp, symbol, pair_status, stage, direction, signal_id, *FEATURE_NAMES |
| `logs/trade_log.csv` | timestamp, signal_id, strategy, symbol, direction, entry, sl, tp, rr, lot, news_verdict, news_reason, risk_check_result, outcome, mt5_ticket, exit_time, exit_price, exit_reason, pnl, r_multiple |
| `logs/trades/trades_YYYY-MM-DD.csv` | timestamp, signal_id, symbol, strategy, direction, entry_price, sl, tp, lot, risk_reward, ticket, account_balance, account_equity |

A header mismatch archives the old file (`<name>_archive_<timestamp>.csv`) instead of appending under it. All paths are anchored to `config.LOG_DIR`.

---

## Broker Credentials (`src/credentials.py`)

Resolution: `MT5_LOGIN/PASSWORD/SERVER` env (all three) → saved DPAPI session (opt-in, `MT5_SESSION_HOURS`, default 12) → terminal prompt → fail closed. They are resolved once per process; a reconnect reuses them so a running bot never switches account. A saved session that the broker rejects is deleted. Never stored in Firebase.

---

## Firebase Data Structure

Bot writes, app reads. The app writes only `commands`.

```
users/{USER_ID}/
  bot_status/         balance, equity, profit, open_positions, session_pnl(_pct),
                      is_running, paused_reason, active_strategy, last_cycle_at, last_cycle_secs
  commands/           action: stop | start, timestamp          ← app writes
  health/             mt5_connected, terminal_autotrading_enabled, account_trade_allowed,
                      account_mode DEMO|CONTEST|REAL|UNKNOWN, halted, universe_size, active_pairs, status
  strategy/           name, version, params{}, pruning{}, risk{} (incl. guardrail limits)
  pair_performance/   pairs/{key}: symbol, status, verdict, trades, wins, win_rate,
                      expectancy_r, profit_factor, total_r, pnl, reason, since; updated_at
  news/               calendar{ok, events_today[], next_blackout, ...}, headlines{ok, by_currency{CCY}}
  alerts/{push_id}    TRADE_EXECUTED | TRADE_CLOSED | EXECUTION_FAILED | SETUP_BLOCKED |
                      PAIR_DISABLED | GUARDRAIL | GUARDRAIL_CLEARED | AUTOTRADING_DISABLED |
                      EMERGENCY_STOP | APP_START | LIVE_ACCOUNT_REFUSED
  market_status/      status{key: OPEN|CLOSED|UNAVAILABLE}, open_count, total
```

`{key}` is the symbol with `. $ # [ ] /` replaced by `_`. Obsolete nodes (v3's `pending_signals`, `brave_config`, `bot_config`, `mt5_config`; v4's `news_analysis`) are removed by `python src/bot.py --cleanup-firebase`.

---

## Configuration

Environment variable → `.env` → `config.py` default. `validate_config()` raises `ConfigError` on unsafe values.

```
FINNHUB_API_KEY (headlines for the app only)
FIREBASE_DATABASE_URL, FIREBASE_CREDENTIALS, USER_ID
MT5_LOGIN, MT5_SERVER (prompt defaults), MT5_PASSWORD (unattended only), MT5_SESSION_HOURS
SYMBOLS (ALL | comma list), LOT_SIZE, MAX_OPEN_TOTAL, PAIR_COOLDOWN_MIN, OBSERVE_ONLY
RISK_PER_TRADE_PCT
DAILY_LOSS_LIMIT_PCT, MAX_DRAWDOWN_PCT, MAX_TRADES_PER_HOUR, LOSS_STREAK_LIMIT,
LOSS_STREAK_PAUSE_MIN, MAX_SPREAD_PIPS, MIN_TP_SPREAD_RATIO
PRUNE_MIN_TRADES, PRUNE_MIN_EXPECTANCY_R, PRUNE_MIN_PROFIT_FACTOR
LOG_DIR
```

---

## Known Constraints

- Cycle time scales with universe size; the bot warns above half a bar.
- NEWS_BLOCKED / RISK_FAIL / shadow signals have no simulated outcome yet.
- LangChain's Pydantic v1 warning on Python 3.14 (non-blocking).
- MT5 terminal must be running with Algo Trading enabled. Windows only.
