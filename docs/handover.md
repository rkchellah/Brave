# Handover — read this first

## Current state (2026-12-11) — read before the older notes below

**Rulebook:** the owner's `brave-plan.md` in Google Drive (Brain 🧠/projects).
Where it conflicts with the 2026-12-06 notes below, the plan wins (see D14–D21).

**Branches:** `v4` (work branch, from `v4-single-strategy`), both pushed to
GitHub on 2026-12-11. `main` is still v3 and untouched.

**Done on `v4` (steps 2–4):**
- `tests/` with pytest (`python -m pytest`). MT5 is faked, logs go to a temp
  folder, config comes from `config.example.py`. CI workflow `tests.yml`
  runs on Windows. `requirements-dev.txt` adds pytest.
- Demo-only guard, `src/safety.py` (D20).
- Emergency stop, `src/control.py`; Start removed; Firebase rules STOP-only (D21).

**Verified:** `pytest` (37 tests) passes locally on Python 3.14. Mutation
check: breaking `is_demo` or the halt check makes tests fail.
**Not verified:** the bot has not been run against MT5 or Firebase since these
changes; the CI workflow has not run yet; the rules file is not deployed.

**v4 build order** (from the 2026-12-11 audit, with the owner's answers):
1. ✅ Branch `v4`, push both branches.
2. ✅ Tests.
3. ✅ Demo-only guard.
4. ✅ Emergency stop / control; fix restart-paused, latching loss limit,
   no reconcile while paused; STOP-only rules. Owner deploys rules and runs
   `--cleanup-firebase`.
5. Guardrails (D16): risk 0.5%; daily loss 3% on a UTC day with the baseline
   on disk; 6 trades/hour; 4 losses in a row → 60 min pause; spread cap
   1.5 pips re-checked at send; TP ≥ 4× spread; **overall drawdown 10% from
   peak equity → halt the version** (persistent, like the emergency stop).
6. News (D15): ForexFactory blackout gates, calendar failure → skip;
   DeepSeek on a 15-min timer per pair, dashboard-only; remove the per-signal
   ANALYSE call.
7. Trade log + stats (D17): strategy_version column, session, spread at
   signal and at send, signal/requested/fill price + slippage, ATRs, news
   verdict + blackout state, commission (incl. opening deal) and swap,
   trade number per version and per pair. Money stats after all costs: PF,
   avg win/loss, max drawdown; R alongside. Publish to Firebase.
   **7b.** Version fingerprint check (D18).
8. Pairs (D14): measure average spread per major on the demo, propose the
   3–4 lowest; fixed `SYMBOLS`; pruning off; stats kept.
9. Clean-up: delete `scripts/recolor_logo.py`, fix the `pip-audit` CI job if
   MetaTrader5 breaks it on Ubuntu, finish README/ARCHITECTURE/INSTALL,
   publish the Firebase contract for the owner's app.
10. Strategy: the **owner** defines the rules (no M5 layer by default, D19);
    the agent codes them, sets a new `STRATEGY_VERSION`, freezes it.
11. First demo run end to end, then hands off until 100 trades.
12. App (owner only): remove everything listed in the audit (Signals screen,
    AUTO/MANUAL, START, Frost settings, dead broker-credentials block).

Leave `projects.md` in Drive alone until v4 runs (owner).

---

Last updated: 2026-12-06. Covers the session of 2026-12-05 → 2026-12-06.
Decisions and their reasons are in [decision.md](decision.md). Architecture is in
[../ARCHITECTURE.md](../ARCHITECTURE.md); setup is in [../README.md](../README.md) and [../INSTALL.txt](../INSTALL.txt).

## Ground rules from the owner

- **No guessing, no faking.** Say what was verified and what wasn't. Never put an
  invented number or result in a doc or a reply. (Sample output in INSTALL.txt
  once had made-up numbers; they were replaced with placeholders.)
- **Do not touch `brave-app/`.** The owner is redesigning the app UI themselves.
  The bot only publishes data to Firebase; the app's contract is the Firebase
  table in README.md.
- Run on a **demo** account. Live only when the data proves an edge, by
  criteria the owner sets in advance.

## What Brave is now (v4)

One strategy (`src/strategy.py`, "MTF-M1 1.0-baseline"), analysing on M15 + M5
and executing on M1. It runs on every forex pair the MT5 account offers. Each
signal goes through a DeepSeek/Finnhub news gate (OPPOSE blocks), then risk
checks, then a market order. Every evaluation is logged with its features.
Pairs are auto-disabled after N closed trades if expectancy or profit factor
fall below thresholds. The phone app is monitor-only plus Start/Stop.

## What was done in this session

1. **Docs review.** Read all docs and checked their claims against the code.
   Found and listed inconsistencies (credential flow, disabled seed script,
   Python version, missing SECURITY_OPERATIONS.md, etc.). These were later made
   moot by the v4 rewrite of the docs.
2. **Saved broker session** (`src/credentials.py`, `src/bot.py`). The login can
   be remembered for `MT5_SESSION_HOURS` (default 12), encrypted with Windows
   DPAPI at `%LOCALAPPDATA%\Brave\mt5_session.bin`. `--logout` clears it. A
   saved session the broker rejects is deleted. Tested: round trip, no
   plaintext in the file, tamper/expiry rejection, disable switch.
3. **v4 pivot** (the big change):
   - Deleted `src/frost.py`, `src/flow.py`, `src/seed_mt5_config.py`,
     `backtest/backtest_flow.py`, `scripts/clear_pending_signals.py`.
   - New `src/strategy.py`: baseline rules, the `Params` dataclass,
     `FEATURE_NAMES`, `STAGES`, closed bars only.
   - New `src/pair_stats.py`: R-based per-pair stats and pruning, state in
     `logs/pair_state.json`.
   - `src/graph.py`: DETECT → ANALYSE → RISK_CHECK → EXECUTE. HITL and
     AUTO/MANUAL removed. 5-minute verdict cache. `MAX_OPEN_TOTAL` check.
   - `src/trade_logger.py`: daily evaluation logs, new trade_log schema
     (signal_id, strategy, lot, exit_time, r_multiple), archives a file when its
     header changes.
   - `src/bot.py`: universe discovery (`SYMBOLS=ALL`), aligned M1 loop,
     reconcile → R → prune → Firebase `pair_performance`, new alerts
     (TRADE_CLOSED, PAIR_DISABLED, DAILY_LOSS_LIMIT). CLI: `--pairs`,
     `--enable`, `--disable`, `--logout`, `--cleanup-firebase`. Startup logs
     DEMO/LIVE.
   - `src/trade_executor.py`: **bug fix.** Lot sizing used
     `price_risk × contract_size`, which is in the quote currency. That
     undersized every non-USD-quoted pair (USDJPY by about 150×). It now uses
     `trade_tick_value(_loss) / trade_tick_size`. Verified with typed-in
     broker-style values for USDJPY and EURUSD.
   - `src/news_filter.py`, `src/news_fetcher.py`: `register_symbol()`, so
     pairs discovered at runtime (crosses, broker suffixes) get news-filter
     currencies and headline keywords from MT5's base/profit currency.
   - `config.example.py` **and** the local `config.py` (they were identical)
     updated: removed EXECUTION_MODE and SIGNAL_EXPIRY_SECONDS; added
     SYMBOLS=ALL, MAX_OPEN_TOTAL, PRUNE_*.
   - README, ARCHITECTURE, INSTALL and .env.example rewritten for v4.
4. **App:** an attempted monitor-only rewrite of `App.js` was **reverted** at
   the owner's request. `App.js` is exactly as committed before this session.
5. **Leftovers removed:** `logs/frost_attempts.csv` deleted (local data, not in
   git, unrecoverable). The Frost toggle rule was removed from
   `firebase.database.rules.json` (only edited locally, **not deployed**).

## Verification status

**Verified (ran it):**
- All Python files compile, and the graph builds with nodes
  detect/analyse/risk_check/execute.
- On synthetic data: no-trend rejection, BUY signal with exact 1.5R geometry,
  blocked hour, R-multiples, pruning after N trades, broker-suffix Firebase
  keys, re-enable window reset, old-schema log archived. Test script:
  `C:\Users\Chella\AppData\Local\Temp\claude\s\422767955105\scratchpad\test_pipeline.py`.
  It lives in a temp folder and may be gone; it's worth recreating as a real
  test file under `tests/`.
- Lot sizing math; the saved session; `--pairs` and `--enable`.

**Not verified (never run against real MT5 or Firebase):**
- Universe discovery on the real account: the `trade_calc_mode` filter, the
  pair count, `symbol_select`.
- Cycle duration across all pairs.
- Order placement on the broker: filling mode, stops level, the comment
  `Brave <signal_id>` (the broker may strip or alter it).
- Reading exits back from `history_deals_get`.
- Firebase writes from the new code. Whether the **old** app copes with the
  changed data.
- Myfxbook: whether it supports the RoboForex demo server with an investor
  password, and whether trade comments appear there. These were stated earlier
  without confirmation.

**Unknown by nature:**
- Whether the baseline strategy has any edge. Its parameters were chosen by the
  agent, not derived from data, and nothing has been backtested.
- Whether 30 trades is enough to judge a pair. Illustration only: at a 40% win
  rate with +1.5R/−1R outcomes, the standard deviation is ≈1.22R, so the
  standard error after 30 trades is ≈0.22R.

## Next steps (2026-12-06 plan — superseded by the v4 build order at the top)

**Phase 0, first demo run:** the owner runs `python src/bot.py`; the agent fixes
what breaks. Exit when one trade is correct end to end in MT5, `trade_log.csv`
(exit, pnl, r_multiple) and Firebase alerts. Ask the owner for the startup
universe line and the cycle-time line.

**Phase 1, Myfxbook:** the owner links the demo with the investor password and
checks whether comments show. If they don't, match trades by ticket instead.

**Phase 2, collect data:** the bot runs unattended. Measure in closed trades,
not days. Don't change rules mid-run. The owner fixes the pruning threshold
before looking at results.

**Phase 3, tools (not built yet).** The agent recommends building them in this order:
1. Outcome resolver for signals that weren't executed (NEWS_BLOCKED,
   RISK_FAIL, shadow signals on disabled pairs): check M1 history to see
   whether SL or TP would have hit first. Needed to measure the news gate and
   the pruning.
2. Backtester that reuses `Strategy.analyze(provided_rates=...)` on MT5 M1
   history. Resample M5/M15 from M1 to avoid lookahead; use the bar `spread`
   field for costs.
3. Analysis notebook: stage funnel, R by feature bucket, per-pair confidence
   intervals.

**Phase 4:** the owner changes the rules from the data, bumping
`STRATEGY_VERSION`, and validates on data the rules weren't tuned on.

**Phase 5:** live, by criteria the owner writes down beforehand. Minimum lot,
and only the pairs the data supports.

**Pending owner actions:**
- Deploy `firebase.database.rules.json`.
- Run `python src/bot.py --cleanup-firebase` once the new app no longer needs
  the v3 nodes. `mt5_config` still holds the broker password in plaintext in
  Firebase.
- The app redesign.

## Gotchas for the next agent

- `config.py` is gitignored and was identical to `config.example.py`. If you
  change config, update **both**, and check `.env` for overrides first. As of
  this session `.env` sets only API keys, Firebase, USER_ID, MT5_LOGIN and
  MT5_SERVER.
- `LOT_SIZE=0.01` is a hard ceiling, so on a small account most trades are
  0.01 lots and risk less than 1%. That's fine because stats are R-based.
- Pair stats count only trades whose `strategy` column equals
  `"<STRATEGY_NAME> <STRATEGY_VERSION>"` and that are newer than the pair's
  `since`.
- The bot reloads `pair_state.json` each cycle, so CLI `--enable/--disable`
  reach a running bot.
- Firebase keys replace `. $ # [ ] /` with `_`.
- News outages give verdict `UNAVAILABLE`, which does **not** block a trade
  (owner decision: news is a gate on OPPOSE only).
- Windows Git Bash plus PowerShell environment. Use `.venv/Scripts/python.exe`.
- The project rule in ARCHITECTURE.md: one PowerShell command per line.
