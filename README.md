# Brave — Data-Driven Forex Agent

One strategy, every pair, and the data decides what survives. Brave analyses on M15 and M5, executes on M1, skips trades around high-impact news, enforces the owner's guardrails, and disables pairs whose results don't hold up.

> **Demo accounts only.** The bot refuses to start, evaluate or send an order on any MT5 account that is not DEMO (`src/safety.py`). There is no setting to allow a live account: going live will be a reviewed code change, made only if the data proves an edge. Nothing here is financial advice.

## How it works

On every closed M1 bar, for every forex pair the MT5 account offers:

- **DETECT:** the strategy looks for a trend on M15, a pullback on M5 and a resumption trigger on M1. Every evaluation is logged with the stage it stopped at and every feature it computed, whether or not a signal fired.
- **NEWS:** the ForexFactory calendar blackout: no new trade 30 minutes either side of a high-impact event on either currency of the pair. It fails closed: if the calendar can't be loaded (or the last good load is over 2 hours old), or the pair has no currency mapping, the trade is skipped. There is no AI in v1. Finnhub headlines are shown in the app and never gate a trade.
- **RISK_CHECK:** per-pair and account-wide open-trade caps, the demo-only check, the guardrails (below), the spread cap and TP ≥ 4× spread on a fresh quote, and a sanity check on the signal.
- **EXECUTE:** places an MT5 market order with SL and TP. The spread rules are checked again on the quote the order is priced from, right before it is sent. The order comment carries the signal id, so each trade can be traced in MT5 and on Myfxbook.

When a trade closes, the bot records the exit, the P&L and the **R multiple** (result in units of initial risk). The pair book then recomputes that pair's statistics.

## The strategy (baseline)

`src/strategy.py` is the only file holding trading rules. The shipped rules are a deliberately simple baseline, meant to be tuned from the logged data:

| Timeframe | Rule |
|---|---|
| M15 | EMA(50) slope ≥ 0.30 ATR over 8 bars, price on the trend side |
| M5 | Price touched EMA(20) within 6 bars, no deeper than 1 ATR through it |
| M1 | Last closed bar crosses back over EMA(9) with a body in the trend direction |
| Stop | Beyond the M5 pullback extreme + 0.5 M1-ATR; between 0.5 and 2.5 M5-ATR wide |
| Target | 1.5 R |
| Cost | Spread ≤ 20% of the stop, which keeps wide-spread pairs out automatically |
| Time | No entries 21:00–23:00 UTC (rollover spreads) |

All parameters are in the `Params` dataclass. **Bump `STRATEGY_VERSION` whenever you change a rule.** Pair statistics are scoped to a version, so trades taken under different rules are never pooled.

## Pair pruning

The bot starts on every forex pair in the account (`SYMBOLS=ALL`). Once a pair has `PRUNE_MIN_TRADES` closed trades (default 30), it is **disabled** if:

- expectancy (mean R per trade) < `PRUNE_MIN_EXPECTANCY_R` (default 0.0), or
- profit factor < `PRUNE_MIN_PROFIT_FACTOR` (default 1.0)

A disabled pair is still evaluated and logged with `pair_status=DISABLED`, but never traded. That way the data keeps showing whether it would have recovered. Re-enabling is manual and starts a fresh performance window:

```powershell
python src/bot.py --pairs            # performance table
python src/bot.py --enable EURJPY
python src/bot.py --disable GBPNZD
```

30 trades is a small sample. A pair can be disabled on noise as easily as on a real lack of edge. Raise the threshold if you would rather trade longer before judging.

## The data

All CSVs are written by `src/trade_logger.py` under `logs/`:

| File | One row per | Use it for |
|---|---|---|
| `evaluations/eval_YYYY-MM-DD.csv` | symbol × M1 bar | Which rule filters the most; feature distributions; near-misses; shadow signals on disabled pairs |
| `trade_log.csv` | signal that left DETECT | News blackout state, risk result, ticket, exit, P&L, **R multiple** |
| `events.csv` | STOP/START command or guardrail change | Who, when, what happened (including commands ignored as stale) |
| `trades/trades_YYYY-MM-DD.csv` | broker fill | Lot, fill price, balance at entry |
| `pair_state.json` | pair | ACTIVE/DISABLED, since when, why |
| `control.json` / `guardrails.json` | — | The manual stop; the guardrail state (day's starting equity, peak equity and drawdown halt per version, loss-streak pause) |

`signal_id` joins the trade log to the features at entry:

```python
import glob, pandas as pd
evals  = pd.concat(pd.read_csv(f) for f in glob.glob("logs/evaluations/*.csv"))
trades = pd.read_csv("logs/trade_log.csv").dropna(subset=["r_multiple"])
df = trades.merge(evals[evals.stage == "signal"], on=["signal_id", "symbol"])
df.groupby(pd.cut(df.m15_slope_atr, 5)).r_multiple.agg(["count", "mean"])
```

If a CSV's columns change (a new feature, for example), the old file is archived as `<name>_archive_<timestamp>.csv` rather than appended to under the wrong header. An older-format `trade_log.csv` is archived this way on the first run.

## Myfxbook (demo first)

Myfxbook connects at the account level, so it needs no code:

1. In MT5 or the RoboForex member area, get the account's **investor (read-only) password**. Never give Myfxbook the trading password.
2. On myfxbook.com: **Portfolio → Add Account → MetaTrader 5**, choose RoboForex and the demo server, then enter the login and investor password.
3. Myfxbook pulls trades from the broker's server. Each trade's comment is `Brave <signal_id>`, so a trade on Myfxbook maps directly to a row in `trade_log.csv`.

Myfxbook gives independent verification. The pair book and CSVs give the per-rule, per-pair detail Myfxbook can't.

## Running locally

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
Copy-Item config.example.py config.py
Copy-Item .env.example .env      # fill in API keys, Firebase URL, USER_ID
python src/bot.py
```

MT5 must be running with Algo Trading enabled, on the account the bot logs into. If that account is not DEMO, the bot logs `REFUSING TO TRADE` and exits with code 2. The account is checked again before every cycle and every order, so switching the terminal to another account mid-run stops the bot.

### STOP and START

The app has two controls: **STOP** and **START** (D22). The terminal has the same: `--halt` and `--resume`. A stop blocks **new** trades only. Open positions keep their SL/TP, and the bot keeps reconciling exits and updating the dashboard.

- The stop is saved in `logs/control.json`, so it survives a restart.
- Firebase replays the last command at every start. A command is acted on only if its timestamp is newer than the last command handled from the app or the terminal, so an old STOP or START can't undo a later one. A STOP pressed while the bot is offline takes effect when it starts.
- Every command, acted on or ignored, is written to `logs/events.csv`.
- **START never clears a guardrail.** If a guardrail is blocking, START clears the manual stop and the alert says which guardrail still blocks.

```powershell
python src/bot.py --halt                  # stop new trades
python src/bot.py --resume                # start again
python src/bot.py --clear-drawdown-halt   # lift this version's drawdown halt (PC only)
```

### Guardrails (D16)

Kept in `logs/guardrails.json`, separate from the manual stop. A guardrail does not stop the bot from evaluating: setups are still detected, then refused in RISK_CHECK with the reason, so the app can show what was blocked.

| Guardrail | Rule | Lifts |
|---|---|---|
| Daily loss | Equity 3% below the UTC day's starting equity (saved to disk) | At 00:00 UTC |
| Drawdown | Equity 10% below this strategy version's peak equity | Only with a new `STRATEGY_VERSION` or `--clear-drawdown-halt` on the PC |
| Loss streak | 4 losing trades in a row (this version) | 60 minutes after the last loss; the count then restarts |
| Trades per hour | 6 filled trades in the last rolling 60 minutes | When the oldest leaves the window |
| Spread | Spread ≤ 1.5 pips, and TP distance ≥ 4× the spread | Checked per setup, at signal and at send |

An unreadable `guardrails.json` or `trade_log.csv` blocks new trades until someone looks at it. Agent choices within D16: a breakeven trade ends a losing streak; a pip is 10 points on 5- and 3-digit quotes.

### Broker credentials

The bot prompts for login, server and password (hidden) at startup. After the prompt you can choose to remember them on this PC for 12 hours, so a restart or Ctrl+C doesn't ask again. The saved session is encrypted with Windows DPAPI, which ties it to your Windows user account, and stored in `%LOCALAPPDATA%\Brave\mt5_session.bin`, outside the repo. It is deleted automatically if a login with it fails.

- `python src/bot.py --logout` clears it.
- `MT5_SESSION_HOURS` changes the length (`0` disables saving).
- For an unattended run, set `MT5_LOGIN`, `MT5_PASSWORD` and `MT5_SERVER` as real environment variables.

Credentials are never stored in Firebase. They are resolved once per process, so changing account means a restart.

## Configuration

Resolution order: environment variable → `.env` → `config.py` default.

| Setting | Default | Meaning |
|---|---|---|
| `SYMBOLS` | `ALL` | Every forex pair on the account, or a comma list |
| `LOT_SIZE` | 0.01 | Absolute lot ceiling per order. Risk-based sizing is clamped to it, so on a small account most trades are 0.01 lots and risk less than 1% |
| `RISK_PER_TRADE_PCT` | 0.005 | Risk per trade before the ceiling (D16) |
| `MAX_TRADES` | 1 | Open trades per pair |
| `MAX_OPEN_TOTAL` | 5 | Open trades across the account. Many pairs share a currency |
| `DAILY_LOSS_LIMIT_PCT` / `MAX_DRAWDOWN_PCT` | 0.03 / 0.10 | Guardrails, see above |
| `MAX_TRADES_PER_HOUR` / `LOSS_STREAK_LIMIT` / `LOSS_STREAK_PAUSE_MIN` | 6 / 4 / 60 | Guardrails |
| `MAX_SPREAD_PIPS` / `MIN_TP_SPREAD_RATIO` | 1.5 / 4 | Spread guardrails |
| `PRUNE_MIN_TRADES` / `PRUNE_MIN_EXPECTANCY_R` / `PRUNE_MIN_PROFIT_FACTOR` | 30 / 0.0 / 1.0 | Pair pruning |

## Firebase (for the mobile app)

The bot writes under `users/{USER_ID}/`. The app reads it, and writes only `commands`:

| Node | Content |
|---|---|
| `bot_status` | balance, equity, profit, open_positions, session_pnl(_pct), is_running (= not halted), halted, halt_reason, halted_at, bot_online, trading_active, paused_reason (the blocking guardrail code, or null), guardrails (live counters and limits: daily_loss_pct, drawdown_pct, trades_this_hour, losses_in_a_row, loss_pause_until, blocked_code, blocked_reason …), active_strategy, last_cycle_at, last_cycle_secs |
| `pair_performance` | `pairs/{key}`: symbol, status, verdict (collecting / passing / disabled), trades, wins, win_rate, expectancy_r, profit_factor, total_r, pnl, reason, since |
| `news` | `calendar`: ok, events_today[] (time, currency, title, window_start, window_end, in_blackout, done), next_blackout, pause_before_min, pause_after_min. `headlines`: ok, source, by_currency/{CCY}: keywords[], count_today, headlines[] (headline, source, url, datetime). Updated every 5 minutes |
| `alerts/{push_id}` | alert_type: TRADE_EXECUTED, TRADE_CLOSED (exit_reason, pnl, r_multiple), EXECUTION_FAILED, SETUP_BLOCKED (blocked_by news/risk, reason), PAIR_DISABLED, GUARDRAIL (code, reason), GUARDRAIL_CLEARED, AUTOTRADING_DISABLED, EMERGENCY_STOP, APP_START, LIVE_ACCOUNT_REFUSED |
| `strategy` | name, version, params, pruning thresholds, risk and guardrail limits |
| `health` | mt5_connected, terminal_autotrading_enabled, account_trade_allowed, account_mode (DEMO / CONTEST / REAL / UNKNOWN), halted, universe_size, active_pairs, status (HEALTHY needs DEMO) |
| `market_status` | per-symbol OPEN / CLOSED, open_count, total |
| `commands` | `{action: "stop" \| "start", timestamp: ISO-8601}`. The only thing the app writes; the database rules reject anything else |

`{key}` is the symbol with `. $ # [ ] /` replaced by `_` (Firebase key rules), so `EURUSD.r` becomes `EURUSD_r`.

The v3 nodes `pending_signals`, `brave_config`, `bot_config` and `mt5_config`, and v4's `news_analysis` (DeepSeek verdicts, removed in D24), are no longer used. `python src/bot.py --cleanup-firebase` deletes them, including the plaintext broker password `mt5_config` used to hold.

This table is the current state, not the final contract. Step 9 of the build order defines the contract for the redesigned app.

## Known limitations

- **Cycle time grows with the universe.** Every pair is evaluated each minute. The log warns if a cycle takes over 30 seconds. If that happens, restrict `SYMBOLS`.
- **Blocked signals have no outcome.** NEWS_BLOCKED and RISK_FAIL rows, and shadow signals on disabled pairs, record levels but not what would have happened. Measuring a gate's value needs those resolved from price history.
- **App and PC clocks.** STOP/START are ordered by timestamp. App commands carry the phone's clock, terminal ones the PC's; if they disagree by more than the gap between two commands, the later one can be ignored as stale. `logs/events.csv` shows it when that happens.
- **Small samples.** 30 trades per pair is an early signal, not proof.
- **Python 3.14 + LangChain.** LangChain's Pydantic v1 warning is harmless today, but `graph.py` breaks at import if v1 support is dropped.
- **Windows only.** The MetaTrader5 package has no Linux or macOS build.

## Project structure

```
Brave/
├── src/
│   ├── bot.py            # Runtime: MT5/Firebase, universe, M1 loop, reconcile, CLI
│   ├── graph.py          # LangGraph: DETECT → NEWS → RISK_CHECK → EXECUTE
│   ├── strategy.py       # THE strategy — all trading rules and parameters
│   ├── pair_stats.py     # Per-pair stats (R-based) and pruning
│   ├── trade_logger.py   # Every CSV
│   ├── trade_executor.py # Validation, risk sizing, MT5 orders
│   ├── guardrails.py     # Daily loss, drawdown halt, loss streak, trades/hour, spread
│   ├── news_fetcher.py   # Finnhub headlines by currency (for the app only)
│   ├── news_filter.py    # ForexFactory high-impact event blackout
│   ├── safety.py         # Demo-only guard
│   ├── control.py        # Manual STOP/START (persistent)
│   └── credentials.py    # Broker prompt + DPAPI saved session
├── tests/                # pytest; MT5 is faked, no terminal needed
├── brave-app/            # React Native monitoring app
├── config.example.py     # Copy to config.py
└── .env.example          # Copy to .env
```
