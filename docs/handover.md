# Handover — read this first

## Current state (2026-12-14) — read before the older notes below

**2026-12-17: the bot is trading on the ECN demo** (`OBSERVE_ONLY=false`
since 2026-12-16 11:56 SAST), strategy **v1.2** (2026-12-18). No order
has filled yet.
- D42/D43 (owner): orders are placed only in the UK windows, sent GTC, and
  wait until filled. Only `DAILY_LOSS` / `DRAWDOWN_HALT` cancel them; STOP,
  news, trend, zone and weekend do not (STOP = no new orders). Each fill
  records trend and news in `entry.at_fill` instead. A filled trade runs to
  its stop or target; open trades close Friday 17:00 UK (interim) and before
  high-impact news. `entry.session` can be "Outside UK windows".
- One bot per account (`bot.lock`, exit code 5); shutdown always exits.
- Fixed 2026-12-17: a lost connection made the bot stop tracking its GTC
  orders while they stayed at the broker (in MT5, not in the app, pairs
  blocked). It now skips passes without a broker connection and adopts the
  bot's own untracked orders (see D42's fix note). A missing H4/H1 read no
  longer counts as a trend change (a USDJPY order was cancelled 2 s after
  placement that way, most likely; not proven).
- Owner confirmed: v1's far targets (26R–167R) follow JeaFx on purpose.
- App text updated (orders wait, STOP sheet, Friday close for open trades); needs a new build to reach the phone.
- Open: zones marked used by technical cancels (6 in `zones_used.json`,
  none filled) stay used: owner to decide whether to release them.

**2026-12-16: strategy v1 is in the bot (D41).** `src/strategy.py` runs
the scan's rule code live (M15/M5 zones, H4/H1 trend, limit at the near
edge). Dry run found a USDCAD setup; see D41 for what is still open before
trading (costs, calibration after D40, zone height).

**2026-12-16: Z8 changed (D40).** Calibration round 2 pointed at Z8; the
owner checked JeaFx Ep.2/3/4 transcripts and approved the narrowed rule:
lookback = current leg on the zone timeframe (C1 = 2: last swing if the trend
is against the zone), and only imbalances of zones that broke structure
count. See `docs/proposal-z8.md` and D40. Still parked: #06 (0.2-pip target,
Section 6), #13/#15 (minimum zone height), costs ASSUMED until the ECN spread
logging, Ep.3 extreme-zone-only limits (not decided).

**Where things stand (2026-12-14, afternoon).** Bot steps 6b–9 plus the
owner's D38/D39 decisions are built and tested (245 tests). **Real
observe-only runs on the ECN demo 67322577 have happened** (from 09:08 SAST
on the fixed code): the log said "UTC day 2026-12-14 starts at 100.00"
once, universe = the 4 majors, no version registered, Health check PASSED;
every contract node was in Firebase with the right fields (`trades`/`orders`
absent because they are empty; nulls absent, see the contract's "Absent =
null"). Found then and fixed: `markets_open` stayed 0 in observe-only.
**The app now reads Firebase** (sign-in, no mock data; D39). Branch `v4`,
pushed.

The bot starts in **observe-only mode** (`OBSERVE_ONLY`, default true): it
manages exits, pending orders, guardrails and publishing, calls no strategy
and sends no orders. The old 1.0-baseline strategy can never trade on the ECN
account: with observe-only off, the bot refuses to start there (exit code 4),
and every order_send is checked again.

Built:
- 6b: daily baseline rebuilt from deal history if offline at 00:00 UTC;
  `--clear-drawdown-halt` removed (D29).
- 6c: LangGraph gone; `src/pipeline.py` runs DETECT → NEWS → RISK_CHECK →
  EXECUTE as plain functions.
- 7: `src/exits.py`: 17:00 UK close, news exit 10 min before, and a stop/target
  check on bid/ask, every tick, also while stopped. `src/sessions.py`: UK
  windows, no entry cycle outside them. Exit reasons use the D30 names.
- Limit orders: `src/orders.py` + `trade_executor.place_limit`, used for
  `order_type: "limit"` signals (strategy v1). Trend-change cancel waits for v1.
- 8/8b: `src/ledger.py` (trades.json, D25 costs from all deals, stats,
  entry-time pip value = AGENT #21 fix); `src/version.py` fingerprint over
  strategy, exits, windows, **risk per trade and all guardrail values**;
  a changed fingerprint under the same version stops the bot (exit code 3).
- 9: `src/publisher.py` writes the contract under
  `users/<uid>/accounts/<MT5_LOGIN>/`; a test checks every node against
  `docs/firebase-contract.md`. `alerts`, `market_status`, `pair_performance`
  are no longer written.
- D32 per pair: one position or pending order per pair, 15-min cooldown after
  the bot's entry (`guardrails.check_pair`). Min-lot fix: lots round down, and
  below the broker minimum the setup is skipped (it used to round up to 0.01).
- Alert: `system`/`OPEN_AT_MIDNIGHT` if a position is open at 00:00 UTC.
- MT5 times converted from server time (New York + 7 h) to UTC
  (`src/servertime.py`).
- Choices and corrections: D38 in decision.md.

First observe-only run on ECN (67322577, $100), 2026-12-14: started, Firebase
connected, server clock fit the model. Fixed after it (D38): daily baseline
0.00 (deposit counted), 31 pairs instead of the approved 4, pruning banner,
password fingerprint in the log, version registered while observing,
cleanup output. The terminal's AutoTrading was off (health DEGRADED); that
does not matter in observe-only.

Pairs (step 10): EURUSD, USDJPY, GBPUSD, USDCAD only, pruning off (D14).

Open items, in order:
1. Owner: `.env` has `MT5_LOGIN=67322577` (the data path depends on it).
2. ✅ DONE: rules deployed and `--cleanup-firebase` run. Run
   `--cleanup-firebase` once more to remove the v3 leftovers
   `users/<uid>/sentiment` and `users/<uid>/trades` (added 2026-12-14).
3. ✅ DONE: second observe-only run verified (above). Still to see with a
   manual ECN trade: that it is left alone (exits only touch the bot's magic
   number). Optional: delete the 1.0-baseline entry in
   `logs/accounts/67322577/versions.json` from the first run (harmless).
4. Check deal times: compare an MT5 deal time from a manual ECN trade with
   when it was placed. `servertime.py` assumes deals use the same clock as
   bars and ticks (not yet verified).
5. ✅ App on Firebase (D39). Install the versionCode 5 preview build on the
   phone and sign in with the Firebase user the bot writes under; try STOP
   and START once while the bot runs.
6. ✅ Strategy v1 built (D41). Owner: set `OBSERVE_ONLY=false` when ready.
7. ✅ PF without best ≥ 1.0 decided and in the verdict (D39).
8. **Live-approval file: build before any live account** (D39). No live
   trading until it exists.
9. CSV: `python src/bot.py --export-csv` (trades, setups, events).


**ECN account (2026-12-14, latest — D34–D37):** the ECN demo (1:100) is the
test account; the Pro demo (68343238) is retired. Built, not yet run on ECN:
- Per-account data (D35/D36): `MT5_LOGIN` required; logs in
  `logs/accounts/<MT5_LOGIN>/`; Firebase under `users/<uid>/accounts/<MT5_LOGIN>/`;
  `safety.require_demo` stops the bot if MT5 is on another account
  (`WrongAccountError`). Rules file updated (not deployed). Old `logs/` files
  stay. `--cleanup-firebase` now also deletes the old flat v4 nodes.
- Read-only scripts: `account_check.py` (specs, hedging/netting, `--compare`;
  Pro snapshot saved in `logs/accounts/68343238/account_check.json`),
  `spread_log.py` (5 UK session days), `costs_report.py` (spread summary +
  commission from deal history → `costs.json`), `zone_scan.py` now needs
  `--account` and measured costs (or `--assumed-cost`, labelled ASSUMED),
  checks the server clock model on the server it connects to, and writes to
  `logs/accounts/<account>/calibration/`.
- ECN account **67322577** on RoboForex-ECN, checked 2026-12-14: hedging,
  1:100, plain symbol names, volume_min/step 0.01; same as Pro apart from
  server and leverage (`logs/accounts/67322577/account_check.json`).
- Execution on bid/ask (was AGENT #17): `zone_rules.limit_filled`,
  `stop_hit`, `target_hit`; a buy limit fills on the ask, a sell limit on the
  bid, buy SL/TP on the bid, sell SL/TP on the ask. The scan requires the ask
  to reach the entry on the first-touch bar (else the zone is used unfilled).
- **Next (owner):** set `.env` MT5_LOGIN=67322577, MT5_SERVER=RoboForex-ECN;
  run `scripts\spread_log.py --account 67322577` in its own terminal for
  5 UK session days; place 3 manual 0.01 trades (EURUSD, USDJPY, EURGBP) and
  close them. **Then (agent):** `costs_report.py --account 67322577 --since
  <first trade date>` → `zone_scan.py --account 67322577 --levers`.

**Strategy v1 (2026-12-14, later):** the owner's Brain files
`brave-strategy-v1.md`, `brave-plan.md`, `brave-architecture.md` replace the
earlier strategy and exit decisions (recorded as D30–D33). D23's ATR stop, time
stop and Friday rule are gone; build step 7 and step 12 below follow D30/D33.
- Built (read-only, no trading code changed): `scripts/zone_rules.py` (S1–S9,
  Z1–Z10, stop/target, UK sessions as pure functions, 23 tests in
  `tests/test_zone_rules.py`) and `scripts/zone_scan.py` (MT5 demo history →
  `logs/calibration/zone_scan_report.md`, `zones_M15.csv`, `zones_M5.csv`,
  40 chart PNGs). Run: `.venv\Scripts\python.exe scripts\zone_scan.py`.
- `requirements-dev.txt` gains matplotlib and tzdata (tzdata will also be
  needed by the bot once session hours are in `src/`).
- Calibration review (2026-12-14): `scripts/calibration_review.py` picks 40
  zones (20 accepted, 20 rejected, 8 by Z8, spread over the 4 pairs and
  M15/M5), draws them ending before the entry bar, and writes
  `logs/calibration/review.html` + `review/`. Serve with
  `.venv\Scripts\python.exe scripts\calibration_review.py serve`; answers
  save to `logs/calibration/review_answers.csv`. Verified end to end in
  headless Chrome (keys, notes, save/reload); 25 tests in
  `tests/test_calibration_review.py`.
- Calibration review is blind (2026-12-16, owner's request): each chart first
  shows only the image and asks "Would JeaFx take this zone?" (Y/N/U). The
  call is final; then the verdict, deciding rule and rule list appear, with a
  note box for the rule the owner thinks is wrong. CSV columns: chart, pair,
  timeframe, accepted_rejected, decided_by, my_call, rules_verdict (yes =
  accepted), match (yes/no, unsure when my_call is unsure), note. The old
  `answer` column is gone; an old-format CSV is renamed, not overwritten, on
  serve. `calibration_review.py page` rewrites review.html without MT5.
  Verified in headless Chrome on a copy; 35 tests.
- Charts made verdict-blind (2026-12-16): the old PNGs gave the verdict away
  (purple "Z8 trap" band and panel, "first touch" vs "price back" end label,
  stop/target and "Z5 break" lines only on zones that got that far). All 40
  redrawn with `redraw` (same end time 2026-12-14 13:48 UK, picks and rule
  results checked identical): every unfilled imbalance since the H1 protected
  level in one grey style, y-axis capped the same way on every chart with an
  "N more ... (off chart)" count, stop/target on every chart (equal to the
  scan's where it priced one), one legend below. Tests use a temp folder
  (autouse fixture; `serve`/`page --out DIR` for checks on a copy); 38 tests.
  Round 1 (all 40 calls) was made partly on the old PNGs, partly on the new
  ones, possibly with cached old images: no per-chart record of which.
- Calibration review round 2 (2026-12-16, owner's choice): round 1 calls kept
  as `logs/calibration/review_answers_old_unblind.csv` (renamed, unchanged);
  all 40 charts reset (new browser-storage key, ROUND = 2; the server refuses
  saves from a round-1 page with 409). Order: 18-40, then 01-17. Chart URLs
  carry a hash of each PNG; the server sends no-store. After round 2:
  `calibration_review.py compare` writes `logs/calibration/rerun_compare.md`
  (old vs new call per chart, changes by deciding rule, agreement with the
  rules). Waiting on the owner: round 2, then the compare report.
- Waiting on the owner: the 40 charts in blind mode, and the AGENT choices
  listed in the report header.

**Rulebook:** the owner's `brave-plan.md` in Google Drive (Brain 🧠/projects).
Where it conflicts with the 2026-12-06 notes below, the plan wins (see D14–D29).

**Branches:** `v4` (work branch, from `v4-single-strategy`), both pushed to
GitHub on 2026-12-11. `main` is still v3 and untouched.

**Done on `v4` (steps 2–4, committed in c029e0b):**
- `tests/` with pytest (`python -m pytest`). MT5 is faked, logs go to a temp
  folder, config comes from `config.example.py`. CI workflow `tests.yml`
  runs on Windows. `requirements-dev.txt` adds pytest.
- Demo-only guard, `src/safety.py` (D20).
- Emergency stop, `src/control.py`; Start removed; Firebase rules STOP-only (D21).

**Done 2026-12-14 (steps 4b, 5, 6) — not committed yet:**
- 4b: START from the app (`control.py`), every command in `logs/events.csv`,
  rules file accepts `start`.
- 5: `src/guardrails.py` replaces `risk.py`; spread re-checked in
  `trade_executor.place_order` right before `order_send`; config defaults
  0.5% risk, 3% daily, 10% drawdown, 6/h, 4 losses → 60 min, 1.5 pips, TP ≥ 4×.
- 6: DeepSeek, `openai` and the LLM formatter removed; NEWS node (calendar
  blackout, fails closed) after DETECT; `news` node in Firebase (calendar +
  headlines by currency) every 5 min.
- README, ARCHITECTURE, INSTALL updated; choices recorded as D29.

**Verified:** `pytest` (90 tests) passes locally on Python 3.14. Mutation
check, 2026-12-14: 13 deliberate breaks (each guardrail, the spread checks at
signal and at send, the news gate, unmapped and stale-calendar refusal, command
ordering, undated START) each made a test fail. Earlier: breaking `is_demo` or
the halt check makes tests fail.
**Not verified:** the bot has not been run against MT5 or Firebase since these
changes (no `news` or `guardrails` write has reached Firebase; the ForexFactory
and Finnhub calls were not made in tests); the CI workflow has not run yet; the
rules file is not deployed.

**Owner notes from this session:** your `.env` may still have
`DEEPSEEK_API_KEY`; nothing reads it now and it can go. `openai` is still
installed in `.venv`; it is no longer in `requirements.txt`.

**v4 build order** (from the 2026-12-11 audit; revised 2026-12-14 after the
app designs in `brave-design-files/` and decisions D22–D28):
1. ✅ Branch `v4`, push both branches.
2. ✅ Tests.
3. ✅ Demo-only guard.
4. ✅ Emergency stop / control (D21). Owner deploys rules and runs
   `--cleanup-firebase`. **Partly superseded by D22**, see 4b.
   **4b.** ✅ START from the app (D22): keep a manual stop separate from
   guardrail halts; START clears only the manual stop. Log every STOP/START
   with its time. The Firebase rules accept `start` again. Tests.
5. ✅ Guardrails (D16): daily loss 3% on a UTC day with the baseline
   on disk; 6 trades/hour; 4 losses in a row → 60 min pause; spread cap
   1.5 pips re-checked at send; TP ≥ 4× spread; **overall drawdown 10% from
   peak equity → halt the version**. Daily loss and drawdown are guardrail
   halts that START cannot clear. Risk per trade: 0.5% (D16) unless D28
   changes it. **Blocked on:** the owner's answer to D28 (risk per trade) only
   for that one value; the rest can be built.
6. ✅ News (D24): remove DeepSeek, `openai`, `DEEPSEEK_API_KEY` and the
   ANALYSE node; keep the calendar blackout (fails closed); refuse a pair
   with no currency mapping (built, D29); publish the calendar and
   currency-matched headlines for the News screen.
   **6b.** Replace LangGraph with plain functions detect → news → risk
   check → execute (D28 answered); drop `langgraph` from requirements.
   **6c.** D29 changes: rebuild a missed day's starting equity from MT5 deal
   history; remove `--clear-drawdown-halt` (a drawdown halt ends the version).
7. Exit manager (D23): ATR stop, fixed TP, time stop, close before
   high-impact news, no weekend holding. Runs every cycle, also while
   stopped (D22). `exit_reason` per trade. Values decided in D23: stop
   1.5 × M1 ATR, TP 1.5 × stop (≥ 4× spread), time stop 20 min, news exit
   10 min before, no entries after Fri 19:00 UTC, all closed by 20:30 UTC.
8. Trade log + stats (D17, D25): strategy_version, trade number per version
   and per pair, session, spread at signal and at send, asked/fill price,
   slippage (estimate), ATR, blackout state, exit_reason, commission on the
   opening and closing deals, swap. Profit after costs = profit + commission +
   swap; spread and slippage are estimates only. Stats: PF, PF without the best
   trade, avg win/loss, max drawdown, R alongside. Test progress toward 100
   trades and PF ≥ 1.30 (D27).
   **8b.** Version fingerprint (D18), including the exit rule values (D23).
9. Firebase contract: **drafted** in `docs/firebase-contract.md` (2026-12-14),
   waiting for the owner's review and its six open questions. Then the bot
   publishes it and the app switches from mock data to Firebase.
10. Pairs (D14): measure average spread per major on the demo, propose the
   3–4 lowest; fixed `SYMBOLS`; pruning off; stats kept. The spread
   guardrail (1.5 pips, pip = 10 points on 5/3 digits) is meant for majors.
11. Clean-up: delete `scripts/recolor_logo.py`, fix the `pip-audit` CI job if
   MetaTrader5 breaks it on Ubuntu, finish README/ARCHITECTURE/INSTALL.
12. Strategy: the **owner** defines the entry rules and exit values (no M5
   layer by default, D19); the agent codes them, sets a new
   `STRATEGY_VERSION`, freezes it.
13. First demo run end to end, then hands off until 100 trades (D27).
14. App (agent, D10 withdrawn): after the contract is approved, build
   `brave-app/` from `brave-design-files/` on a mock data file: tabs Home,
   Trades (+ detail), News, Activity, Status; remove Signals, Insights,
   Alerts, the broker card, AUTO/MANUAL, Frost. The owner set the order:
   contract → app on mock data → step 9.

**Open owner questions:** whether PF without the best trade has its own
pass threshold (D27); the six questions at the end of
`docs/firebase-contract.md`.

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
