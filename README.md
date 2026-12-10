# Brave — Data-Driven Forex Agent

One strategy, every pair, and the data decides what survives. Brave analyses on M15 and M5, executes on M1, checks each signal against the news, and disables pairs whose results don't hold up.

> **Demo accounts only.** The bot refuses to start, evaluate or send an order on any MT5 account that is not DEMO (`src/safety.py`). There is no setting to allow a live account: going live will be a reviewed code change, made only if the data proves an edge. Nothing here is financial advice.

## How it works

On every closed M1 bar, for every forex pair the MT5 account offers:

- **DETECT:** the strategy looks for a trend on M15, a pullback on M5 and a resumption trigger on M1. Every evaluation is logged with the stage it stopped at and every feature it computed, whether or not a signal fired.
- **ANALYSE:** DeepSeek reads recent Finnhub headlines and returns CONFIRM, OPPOSE or UNCERTAIN. **OPPOSE blocks the trade.** A news outage is recorded as UNAVAILABLE and does not block.
- **RISK_CHECK:** applies per-pair and account-wide open-trade caps, the daily loss limit (5%) and a sanity check on the signal.
- **EXECUTE:** places an MT5 market order with SL and TP. The order comment carries the signal id, so each trade can be traced in MT5 and on Myfxbook.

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
| `trade_log.csv` | signal that reached the news gate | News verdict, risk result, ticket, exit, P&L, **R multiple** |
| `trades/trades_YYYY-MM-DD.csv` | broker fill | Lot, fill price, balance at entry |
| `pair_state.json` | pair | ACTIVE/DISABLED, since when, why |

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

### Emergency stop

The phone app has one control: **STOP**. A halt blocks **new** trades only. Open positions keep their SL/TP, and the bot keeps reconciling exits and updating the dashboard.

- A halt is saved in `logs/control.json`, so it survives a restart.
- The app cannot resume. Resume on the MT5 machine:

```powershell
python src/bot.py --halt      # emergency stop from the terminal
python src/bot.py --resume    # clear a halt; earlier app STOPs are then ignored
```

A STOP pressed while the bot is offline takes effect when it starts. The daily loss limit is separate: it blocks new trades for the rest of the day and lifts by itself.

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
| `RISK_PER_TRADE_PCT` | 0.01 | Risk per trade before the ceiling |
| `MAX_TRADES` | 1 | Open trades per pair |
| `MAX_OPEN_TOTAL` | 5 | Open trades across the account. Many pairs share a currency |
| `DAILY_LOSS_LIMIT_PCT` | 0.05 | Pause for the day at this drawdown |
| `PRUNE_MIN_TRADES` / `PRUNE_MIN_EXPECTANCY_R` / `PRUNE_MIN_PROFIT_FACTOR` | 30 / 0.0 / 1.0 | Pair pruning |

## Firebase (for the mobile app)

The bot writes under `users/{USER_ID}/`. The app reads it, and writes only `commands`:

| Node | Content |
|---|---|
| `bot_status` | balance, equity, profit, open_positions, session_pnl(_pct), is_running (= not halted), halted, halt_reason, halted_at, bot_online, trading_active, paused_reason (DAILY_LOSS_LIMIT), active_strategy, last_cycle_at, last_cycle_secs |
| `pair_performance` | `pairs/{key}`: symbol, status, verdict (collecting / passing / disabled), trades, wins, win_rate, expectancy_r, profit_factor, total_r, pnl, reason, since |
| `news_analysis/{key}` | symbol, direction, verdict (CONFIRM / OPPOSE / UNCERTAIN / UNAVAILABLE), blocked, reason, headlines[], article_count |
| `alerts/{push_id}` | alert_type: TRADE_EXECUTED, TRADE_CLOSED (exit_reason, pnl, r_multiple), EXECUTION_FAILED, PAIR_DISABLED, DAILY_LOSS_LIMIT, AUTOTRADING_DISABLED, EMERGENCY_STOP, LIVE_ACCOUNT_REFUSED |
| `strategy` | name, version, params, pruning thresholds, risk limits |
| `health` | mt5_connected, terminal_autotrading_enabled, account_trade_allowed, account_mode (DEMO / CONTEST / REAL / UNKNOWN), halted, universe_size, active_pairs, status (HEALTHY needs DEMO) |
| `market_status` | per-symbol OPEN / CLOSED, open_count, total |
| `commands` | `{action: "stop", timestamp: ISO-8601}`. The only thing the app writes. There is no `start`; the database rules reject it |

`{key}` is the symbol with `. $ # [ ] /` replaced by `_` (Firebase key rules), so `EURUSD.r` becomes `EURUSD_r`.

The v3 nodes `pending_signals`, `brave_config`, `bot_config` and `mt5_config` are no longer used. `python src/bot.py --cleanup-firebase` deletes them, including the plaintext broker password `mt5_config` used to hold.

## Known limitations

- **Cycle time grows with the universe.** Every pair is evaluated each minute. The log warns if a cycle takes over 30 seconds. If that happens, restrict `SYMBOLS`.
- **Blocked signals have no outcome.** NEWS_BLOCKED and RISK_FAIL rows, and shadow signals on disabled pairs, record levels but not what would have happened. Measuring the news gate's value needs those resolved from price history.
- **Small samples.** 30 trades per pair is an early signal, not proof.
- **Python 3.14 + LangChain.** LangChain's Pydantic v1 warning is harmless today, but `graph.py` breaks at import if v1 support is dropped.
- **Windows only.** The MetaTrader5 package has no Linux or macOS build.

## Project structure

```
Brave/
├── src/
│   ├── bot.py            # Runtime: MT5/Firebase, universe, M1 loop, reconcile, CLI
│   ├── graph.py          # LangGraph: DETECT → ANALYSE → RISK_CHECK → EXECUTE
│   ├── strategy.py       # THE strategy — all trading rules and parameters
│   ├── pair_stats.py     # Per-pair stats (R-based) and pruning
│   ├── trade_logger.py   # Every CSV
│   ├── trade_executor.py # Validation, risk sizing, MT5 orders
│   ├── risk.py           # Daily loss limit
│   ├── news_fetcher.py   # Finnhub headlines
│   ├── news_filter.py    # ForexFactory high-impact event blackout
│   ├── safety.py         # Demo-only guard
│   ├── control.py        # Emergency stop (persistent halt)
│   └── credentials.py    # Broker prompt + DPAPI saved session
├── tests/                # pytest; MT5 is faked, no terminal needed
├── brave-app/            # React Native monitoring app
├── config.example.py     # Copy to config.py
└── .env.example          # Copy to .env
```
