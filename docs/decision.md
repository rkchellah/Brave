# Decision log

Newest last. **Owner** marks a decision the project owner made. **Agent** marks
an implementation choice the AI agent made within those decisions; any of those
can be overruled. For the current state and next steps, see
[handover.md](handover.md).

---

## 2026-12-05

### D1 — Remember broker login for a session (Owner)
**Decision:** The owner was tired of typing MT5 credentials at every start,
including after Ctrl+C, and asked to log in once per session.
**Implementation (Agent):** an opt-in prompt, "Remember on this PC for 12
hours? [Y/n]", with Enter meaning yes. The credentials are encrypted with
Windows DPAPI (bound to the Windows user), stored in
`%LOCALAPPDATA%\Brave\mt5_session.bin` outside the repo, and expire on their
own. `MT5_SESSION_HOURS` sets the length (`0` = off) and `--logout` clears the
session. A session the broker rejects is deleted; one that fails only because
the terminal isn't running is kept.
**Trade-off accepted:** before this, the password never touched disk. Now,
while a session is active, any process running as the same Windows user can
decrypt it.

### D2 — Strip to a single new strategy (Owner)
**Decision:** Remove all existing strategies (Frost active, Flow retired) and
keep only one new strategy. The owner wants to build it using their data
skills.
**Why:** the owner wants data, not intuition, to decide what trades.

### D3 — Timeframes: analyse on M5/M15, execute on M1 (Owner)
**Decision:** Analysis on M5 and M15; execution on M1.
**Implementation (Agent):** M15 sets the trend, M5 the pullback, M1 the
trigger. Only closed bars are used (`copy_rates_from_pos` start=1), so live
behaviour matches backtests. The bot evaluates 2 s after each M1 bar closes.

### D4 — Framework plus a simple baseline; owner tunes from data (Owner)
**Options offered:** framework + baseline / framework only / owner describes
the rules. **Chosen:** framework + baseline.
**Implementation (Agent):** baseline = M15 EMA(50) slope ≥ 0.30 ATR over 8
bars; an M5 pullback to EMA(20) within 6 bars, ≤ 1 ATR deep; an M1 cross back
over EMA(9) with a directional body. The stop goes beyond the M5 extreme plus
0.5 M1-ATR and must be 0.5–2.5 M5-ATR wide. Target 1.5R. Spread must be ≤ 20%
of the stop. No entries 21:00–23:00 UTC. **These numbers are the agent's
choices, not derived from data.** Every evaluation logs its stage and
features so the owner can tune them.
Rule: bump `STRATEGY_VERSION` on any rule change; stats are scoped per version.

### D5 — News: automatic gate (Owner)
**Options offered:** gate trades / display only / remove. **Chosen:** gate.
**Implementation (Agent):** OPPOSE blocks; CONFIRM and UNCERTAIN pass. A
news-data outage is recorded as `UNAVAILABLE` and does **not** block, because
an outage isn't a judgment about the news and shouldn't silently halt data
collection. Verdicts are cached for 5 minutes per (symbol, direction),
matching the Finnhub feed cache. The ForexFactory ±30-minute high-impact
blackout stays.

### D6 — Trade every pair, auto-prune by thresholds (Owner)
**Decision:** Start on all pairs in the account and keep only what the data
proves. **Options offered:** auto with thresholds / report only, owner decides.
**Chosen:** auto with thresholds.
**Implementation (Agent):** `SYMBOLS=ALL` means every symbol with a forex
calc mode and full trading. After `PRUNE_MIN_TRADES` (30) closed trades, a
pair is disabled if expectancy < 0.0R or profit factor < 1.0. Stats are in R,
not money, because the lot cap makes dollar risk differ between pairs.
Disabled pairs are still evaluated and logged (shadow signals) but never
traded. Re-enabling is manual (`--enable`) and resets the pair's window.
**Caveat recorded:** 30 trades is a small sample. Pairs can be dropped on
noise.

### D7 — Phone app becomes monitor-only plus Start/Stop (Owner)
**Options offered:** keep Start/Stop / strictly read-only. **Chosen:** keep
Start/Stop as a kill switch. Signal confirm/reject, AUTO/MANUAL, the strategy
toggle and broker editing all go. The app shows news, executions and
performance.
**Consequence (Agent):** with no human confirmation, every signal that
passes the news gate and the risk checks executes. Added `MAX_OPEN_TOTAL`
(default 5) because many pairs share a currency.

### D8 — Demo first, Myfxbook, then live (Owner)
**Decision:** Run on demo, link the account to Myfxbook, and move to live
only once the data proves it.
**Note:** Myfxbook linking is account-level (investor password); no code is
involved. Whether Myfxbook supports this broker's demo server, and whether
trade comments appear there, is **unverified**.

### D9 — Fix lot sizing (Agent, reported to owner)
Found while reading the code: sizing treated quote-currency risk as account
currency, which undersized non-USD-quoted pairs. That matters now that every
pair trades. Switched to broker tick value. Verified with typed-in values.

### D10 — Owner will redesign the app UI; don't touch it (Owner)
**Decision:** Given mid-session, after the agent had rewritten `App.js`.
**Action:** `App.js` reverted to the committed version. Agents must not modify
`brave-app/`. The bot-side contract is the Firebase table in README.md.

### D11 — Delete the remaining old-strategy leftovers (Owner)
**Clarified as:** Frost/Flow leftovers, not the new baseline rules.
**Action:** deleted `logs/frost_attempts.csv` (unrecoverable). Removed the
Frost toggle rule from `firebase.database.rules.json` (not yet deployed).
Removed the Frost mention from the README. Left alone: `App.js` (per D10) and
the old `brave_bot.log` files, which rotate out within 7 days.

### D12 — No guessing, no faking (Owner)
**Decision:** Plans and docs must separate verified from unverified, and must
not invent numbers.
**Action:** invented sample numbers in `INSTALL.txt` were replaced with
placeholders. The plan in handover.md is written to this standard.

## 2026-12-06

### D13 — Commit, and keep handover/decision docs (Owner)
**Decision:** Commit the work and keep `docs/handover.md` and
`docs/decision.md` so the next agent knows what happened.
**Implementation (Agent):** committed on a new branch
`v4-single-strategy` rather than directly on `main`, so `main` stays a clean
rollback point until the first demo run passes. Merging is the owner's call.

## 2026-12-11

The owner's plan, `brave-plan.md` (Google Drive, Brain 🧠/projects), is now the
rulebook for v4. Where it conflicts with D5–D7 above, the plan wins.

### D14 — Fixed low-spread pairs; pruning off (Owner) — supersedes D6
**Decision:** a fixed `SYMBOLS` list. First measure the average spread of each
major on the RoboForex demo and propose the 3–4 lowest. Auto-disabling pairs
is turned off (it would change the rules mid-test); per-pair stats stay for the
dashboard. **Status:** built 2026-12-14 (step 10). `config.APPROVED_PAIRS` =
EURUSD, USDJPY, GBPUSD, USDCAD (owner, for now; final list after the levers
report); no metals or crosses unless the owner approves. `SYMBOLS=ALL` is gone
and any pair outside the approved list stops the bot at startup. Automatic
pruning and the `PRUNE_*` settings are removed; `--disable`/`--enable` by hand
remain.

### D15 — News: calendar blackout gates; DeepSeek is dashboard-only (Owner) — supersedes D5
**Decision:** trading uses the ForexFactory blackout only. If the calendar
cannot be loaded, skip trades. DeepSeek runs on a timer (every 15 min per
pair) for the dashboard, never blocks a trade, and its latest verdict is logged
on every trade row. **Status:** not built yet (step 6).

### D16 — Guardrail numbers (Owner)
Risk 0.5% per trade. Daily loss 3% → no new trades until the next UTC day,
baseline saved to disk. Max 6 trades per hour. 4 losses in a row → 60-minute
pause. Spread cap 1.5 pips. TP ≥ 4× spread. Overall drawdown 10% from peak
equity → halt that strategy version. **Status:** not built yet (step 5).

### D17 — Results in money after all costs, R alongside (Owner)
Stats include opening-deal commission, profit factor, average win/loss in
money and max drawdown. R is kept alongside. **Status:** not built yet (step 7).

### D18 — Version fingerprint (Owner)
The bot stores a fingerprint of the strategy parameters per
`STRATEGY_VERSION` and refuses to start if the parameters changed but the
version did not. **Status:** not built yet (step 7b).

### D19 — Strategy is the owner's (Owner)
No M5 layer by default. The agent does not code the strategy rules; the owner
defines them (step 10). The current baseline in `strategy.py` is not version 1.

### D20 — Demo-only guard (Owner approved, Agent implemented) — built
`src/safety.py`. Only `ACCOUNT_TRADE_MODE_DEMO` passes; contest, real,
unknown, missing account info or a missing MT5 constant are refused. Checked
at startup (`_init_mt5` raises `LiveAccountError`, no retry, exit code 2), at
the start of every cycle, in RISK_CHECK and in `place_order` immediately
before `order_send`. No setting can allow a live account.

### D21 — Emergency stop replaces Start/Stop (Owner) — supersedes D7 — built
**Decision:** the app's only control is STOP. No START, no human in the loop.
**Implementation (Agent):** `src/control.py`. A halt is saved to
`logs/control.json` and survives restarts; it blocks new trades only, while
status, health and exit reconciliation keep running. Resume is terminal-only:
`python src/bot.py --resume` (`--halt` also exists). Firebase replays the last
command on startup, so a STOP is acted on only if its timestamp is newer than
the last resume. Firebase rules now accept `{action: "stop"}` only.
**Bugs fixed with it:** (1) the bot restarted paused after every clean
shutdown, because it read its own `is_running=False` back from Firebase;
(2) the daily loss limit latched until an app START — it is now a per-bar gate
that lifts by itself (UTC day and on-disk baseline come in step 5);
(3) exits were not reconciled while paused.

## 2026-12-14

Answers given after reviewing the app designs in `brave-design-files/`. Where
they conflict with D5, D15 or D21, these win.

### D22 — App controls are STOP and START (Owner) — supersedes D21 in part
**Decision:** the app can send STOP and START. START cannot clear a guardrail
halt (the daily loss limit or the 10% drawdown halt); those lift only by their
own rule or from the bot PC. Every STOP and START is logged with its time and
shown in Activity. While the bot is stopped, the exit rules (D23) keep managing
open trades; only new entries stop.
**Kept from D21:** a halt survives restarts; a command replayed by Firebase on
startup is acted on only if it is newer than the last one handled.
**Changes needed:** `src/control.py` keeps the manual stop apart from guardrail
halts; the Firebase rules accept `{action: "start"}` again; `--resume` on the PC
stays. **Status:** built 2026-12-14 (step 4b); the Firebase rules file accepts
`start`, **not deployed**.

### D23 — Exit rules in code, part of the strategy fingerprint (Owner)
**Decision:** five exit rules, all in code:
1. stop-loss sized from ATR
2. fixed take-profit
3. time stop
4. close open trades before high-impact news
5. no holding over the weekend

Their values are part of the strategy fingerprint (D18), so changing one needs
a new `STRATEGY_VERSION`. Every closed trade logs an `exit_reason` (take-profit,
stop-loss, time stop, news exit, weekend exit, manual or unknown).
**Open:** the values (ATR multiple for the stop, the TP, the time-stop length,
how many minutes before news, the Friday close time). The owner's answer was a
blank template. Per D19 these are the owner's; the agent will not pick them.
The app design shows 10 minutes before news; that is a mockup, not a decision.
**Status:** not built.

### D24 — No AI in v1 (Owner) — supersedes D5 and D15 in part
**Decision:** remove DeepSeek entirely: the ANALYSE call in `graph.py`, the
`openai` dependency, `DEEPSEEK_API_KEY`, and `format_headlines_for_llm` in
`news_fetcher.py`. News is the ForexFactory calendar (the blackout gate, which
fails closed, stays as in D15) plus Finnhub headlines matched to each currency
by keywords and published for the app's News screen. Headlines never gate a
trade. **Status:** built 2026-12-14 (step 6). LangGraph stays until D28 is
answered.

### D25 — How costs are counted (Owner) — refines D17
**Decision:** profit after costs = MT5 deal profit + commission (opening and
closing deals) + swap. Spread and slippage are already in the fill price. They
are published as estimates only and are never subtracted a second time. Swap is
added to each trade's detail data. **Status:** not built (step 7).

### D26 — Activity feed: blocked setups only (Owner)
**Decision:** Activity publishes a setup only if it was detected and then
blocked, together with the reason (spread cap, news blackout, guardrail, risk
check and so on). Bars where no setup formed are not published; they stay in
the local CSV evaluation logs. Activity also shows trade opens and closes,
STOP/START (D22) and guardrail events. **Status:** not built.

### D27 — Test rules per strategy version (Owner, from brave-plan.md)
**Decision:**
- Each version is judged on 100 closed trades.
- It passes at profit factor ≥ 1.30 after costs (D25).
- Profit factor without the best trade is also checked, so that one outlier
  cannot carry the result.

**Source:** the owner states these come from `brave-plan.md`; the agent has not
re-read that file to confirm them.
**Open:** whether profit factor without the best trade has its own pass
threshold, or is only reported.

### D28 — Open: risk per trade and LangGraph (Owner to answer)
The owner's answer was a blank template for both.
- **Risk per trade:** 0.5% or 1%. D16 (0.5%) stands until answered.
- **LangGraph:** keep or replace. With ANALYSE removed (D24), the graph is
  DETECT → RISK_CHECK → EXECUTE in a straight line, so it no longer needs a
  graph library. This is the agent's observation, not a decision.

### D16 status — built 2026-12-14 (step 5)
`src/guardrails.py` (replaces `risk.py`), state in `logs/guardrails.json`.
Risk per trade defaults to 0.5% until D28 is answered.

### D29 — Implementation choices in steps 4b, 5 and 6 (Agent)
Made within D16, D22 and D24; each can be overruled.
- **Guardrails block in RISK_CHECK, not before DETECT.** The strategy keeps
  evaluating while a guardrail holds, so a blocked setup is recorded with its
  reason (D26). The same goes for the news blackout, which moved from before
  DETECT to a NEWS node after it. The evaluation stage `news_pause` is no
  longer written.
- **Daily baseline** = the first equity reading of the UTC day, saved to disk.
  If the bot is offline at 00:00 UTC, it is the first reading after it starts,
  so losses before that are not counted.
- **Trades per hour** is a rolling 60 minutes of filled trades (all versions).
- **Loss streak** counts closed trades of the current version only; a trade
  with P&L ≥ 0 ends it. The pause runs 60 minutes from the last loss; the count
  restarts after it.
- **Drawdown halt** is per version and is measured on equity (open trades
  included), with the peak tracked every second. Besides a new version, it can
  be lifted on the PC with `--clear-drawdown-halt`, which restarts the peak.
- **Spread:** a pip is 10 points on 5- and 3-digit quotes, 1 point otherwise.
  The TP distance is measured from the entry side of the quote (ask for BUY,
  bid for SELL).
- **Fail closed:** an unreadable `guardrails.json` or `trade_log.csv`, a
  calendar older than 2 hours (a failed refresh across the weekly rollover
  would otherwise keep last week's events), and a pair with no currency mapping
  all block new trades.
- **STOP/START ordering:** a command acts only if its timestamp is newer than
  the last command handled from either the app or the terminal. Known limit:
  app and PC clocks can differ. Every command is logged in `logs/events.csv`.
- **Headlines** match currency keywords as whole words; short all-capital
  codes (EUR, MAS…) must match in capitals.
- **trade_log.csv:** the column `news_verdict` became `news_blackout`. On the
  first write, an existing log is archived (`trade_log_archive_<time>.csv`)
  and a new one started; open trades in the old file are not reconciled.

## 2026-12-14 (later)

### D28 — answered (Owner)
- **Risk per trade: 0.5%** (as D16). Already the default since step 5.
- **LangGraph: replace** with plain functions, detect → risk check → execute.
  The news blackout stays a check between detect and risk check, as now.
  **Status:** not built (step 6b).

### D23 — exit values (Owner: the suggested defaults)
| Rule | Value |
|---|---|
| Stop-loss | 1.5 × M1 ATR from entry |
| Take-profit | 1.5 × the stop distance, and at least 4 × the spread (D16) |
| Time stop | close a trade open for 20 minutes |
| News exit | close open trades 10 minutes before a high-impact event on either currency |
| Weekend | no new entries after Friday 19:00 UTC; everything closed by Friday 20:30 UTC |

These values go into the strategy fingerprint (D18). The ATR period and how
an ATR stop combines with the entry rules are part of the owner's strategy
(D19, step 12). **Status:** not built (step 7).

### D29 — changes (Owner)
1. **Loss streak:** a trade below $0 after costs (D25) counts as a loss; only
   ≥ $0 resets the streak. The code already counts `pnl < 0` as a loss and
   `pnl ≥ 0` as a reset; "after costs" needs the opening-deal commission,
   which `pnl` lacks until step 8.
2. **Daily baseline:** if the bot was offline at 00:00 UTC, rebuild that day's
   starting equity from MT5 deal history rather than using the equity at
   startup. **Status:** built 2026-12-14 (`guardrails.rebuild_day_start`,
   `day_start_from_mt5`). Agent choice: positions open across 00:00 had
   floating P/L that deal history can't give, so the baseline is the 00:00
   balance and `guardrails.json` → `daily.source` names how many positions it
   leaves out. Unreadable history → first reading, also named in `source`.
3. **Drawdown halt:** remove `--clear-drawdown-halt`. A drawdown halt ends the
   version; only a new `STRATEGY_VERSION` clears it. **Status:** built
   2026-12-14 (flag and function removed).

### D10 — withdrawn (Owner)
The agent may now edit `brave-app/`. The new app is built from
`brave-design-files/` against `docs/firebase-contract.md`, mock data first.
Screens removed: Signals, Insights, Alerts, the broker login card,
AUTO/MANUAL, the Frost toggle.

## 2026-12-14 (strategy v1)

Source: the owner's Brain files `brave-strategy-v1.md`, `brave-plan.md` and
`brave-architecture.md` (Drive, Brain 🧠/projects, all dated 14 Dec 2026).
They replace earlier strategy and exit decisions.

### D30 — Exit rules replaced (Owner) — supersedes D23 and its values
**Decision:** no ATR stop, no 20-minute time stop, no Friday rule.
- **Stop-loss:** beyond the zone's far edge + max(1 pip, current spread);
  never inside an unfilled imbalance (if it would be, move it beyond the
  imbalance).
- **Take-profit:** the nearer of the last structural swing (buys: high,
  sells: low) on the zone timeframe or the next unfilled opposing
  zone/imbalance. Skip the trade if the target is < 1.5 × the stop distance
  or < 4 × the spread.
- **Session close:** every open trade is closed at 17:00 UK.
- **News exit stays:** close open trades 10 minutes before a high-impact event.
`exit_reason` values: stop-loss, take-profit, 17:00 UK close, news exit
(plus manual/unknown from reconciliation). **Status:** exits built 2026-12-14
(`src/exits.py`, step 7); the stop and target values come from the strategy
(step 12). Agent choices: the manager also checks the attached stop/target on
every tick as a safety net (BUY on the bid, SELL on the ask); "17:00 close"
means nothing is held 17:00–08:00 UK or at weekends, so a trade still open
after a restart in that time is closed at once; with the calendar down there
is no news exit (stop and target still hold); `stop_out` is kept as a reason
for broker stop-outs.

### D31 — Session hours in Europe/London time (Owner)
**Decision:** new entries only 08:00–12:00 and 13:00–17:00 UK
(`Europe/London`, so BST/GMT is handled). No entries 17:00–08:00 UK.
The guardrails' daily-loss day stays 00:00 UTC (brave-plan.md).
**Status:** built 2026-12-14 (`src/sessions.py`); outside the windows the bot
runs no entry cycle at all, so no setups are evaluated or published then.

### D32 — Guardrail spec approved as in brave-plan.md (Owner) — refines D16
Size = 0.5% × balance / (stop pips × broker pip value), rounded down to 0.01,
below 0.01 = skip ("min lot exceeds risk"); spread ≤ 1.5 pips at signal and
before sending, target ≥ 4 × spread; one position per pair; 15-minute cooldown
per pair after an entry; max 6 entries in any rolling 60 min; 4 trades in a
row below $0 after costs → 60-min pause (≥ $0 resets); daily loss 3% below the
00:00 UTC equity (rebuilt from MT5 history if offline); drawdown 10% from peak
halts the version; START cannot clear daily-loss or drawdown halts; every skip
logged with rule and numbers. **Status:** built (2026-12-14). One position or
pending order per pair (`PAIR_OPEN`, fixed at 1; `MAX_TRADES` config removed)
and the 15-minute cooldown after the bot's last entry on the pair
(`PAIR_COOLDOWN`, `PAIR_COOLDOWN_MIN`) are in `guardrails.check_pair`, run in
RISK_CHECK; the entry time is the later of MT5 deal history (bot's magic) and
the local trade log. The min-lot rule was wrong in code: the lot was rounded
to nearest and then raised to the broker minimum, so a small account risked
more than 0.5%. Now rounded down; below the minimum = skip
("MIN_LOT_EXCEEDS_RISK: min lot exceeds risk"). Both are in the contract
(`guardrails.max_positions_per_pair`, `guardrails.cooldown_min`).

### D33 — Strategy v1 = brave-strategy-v1.md (Owner) — supersedes D3, D4, D19 in part
**Decision:** JeaFx structure + supply/demand zones: H4/H1 trend (S1–S9),
zones on M15 or M5 (Z1–Z10), limit entry at the zone's near edge, exits as in
D30. Logged-only (never traded in v1), from its section 8: reversal setups
after S6 or Z10, Asia range sweep, equal highs/lows near a zone, counter-trend
trades toward a higher-timeframe imbalance.
**Before strategy code:** a read-only zone scan (`scripts/zone_scan.py`, no
orders, no Firebase) decides the zone timeframe; measured costs decide the
account type and pairs; the owner calibrates 30–50 drawn zones.
**Status:** zone scan built and run 2026-12-14 (scripts/zone_scan.py); waiting for the owner's review of the report and charts.

### D34 — The ECN demo is the test account (Owner) — decides the account question in D33
**Decision:** the RoboForex **ECN demo**, account **67322577** (leverage 1:100), is the test account.
If v1 passes, live is also ECN. The Pro demo is retired: nothing new runs on it.
`bot.py`, `scripts/zone_scan.py` and the tests point at the ECN account.
**Status:** code changes 2026-12-14; waiting for the ECN login/server to verify
symbol names, volume_min, volume_step, tick value and hedging/netting.

### D35 — One account, one data space (Owner)
**Decision:** Firebase data lives under `users/{uid}/accounts/{account}/...`
and the bot's files under a separate log folder per account, so a second
account later can never mix data with this one.
**Status:** built 2026-12-14 (D36); not yet run against the ECN account.

### D36 — How D35 is built (Agent)
- The account number is configured up front (`MT5_LOGIN`, required). Log
  files go to `logs/accounts/<MT5_LOGIN>/`; Firebase to
  `users/<uid>/accounts/<MT5_LOGIN>/`.
- After login the bot checks that MT5 reports that same account number and
  refuses to run otherwise (fail closed), so files and Firebase nodes can
  never be written under another account's number.
- Commands (STOP/START) are per account too; the rules file allows writes only
  to `users/{uid}/accounts/{account}/commands` (**not deployed**).
- Files already in `logs/` (Pro era) stay where they are; nothing is moved.

### D37 — Costs come from measurement (Owner)
**Decision:** the scan uses measured ECN costs, not the 0.56-pip assumption:
spread logged every minute in UK session hours for 5 trading days
(read-only `scripts/spread_log.py`), commission read from the deal history of
3 manual 0.01-lot trades placed by the owner (`scripts/costs_report.py`).
**Agent detail:** the stop buffer max(1 pip, spread) uses the measured median
spread; the "target ≥ 4 × spread" rule uses spread + round-trip commission in
pips (as the owner's 0.56 figure did). **Status:** scripts built; measuring
not started.

### D38 — Implementation choices in steps 4 (limit orders) to 9 (Agent)
Made within D30–D36 and the Firebase contract; each can be overruled.
- **Limit orders (step 4, `src/orders.py`).** A setup marked `order_type:
  "limit"` (strategy v1, D33) is entered with a BUY/SELL LIMIT at the zone's
  near edge, stop and target attached. The current strategy (`strategy.py`)
  still sends market orders: its rules are unchanged until step 12. The bot
  cancels a pending order when the bot is stopped, any guardrail blocks new
  trades, the UK window ends, a news blackout starts or the calendar is down,
  the zone fails (a closed bar on its timeframe beyond the far edge), or the
  trend changes. The trend check needs a trend source; none is wired until
  strategy v1 exists, so it is built and tested but inactive. Orders are sent
  `ORDER_TIME_DAY`, so the broker removes any order the bot failed to cancel
  at the end of the server day. Orders and fills are recorded in
  `logs/<account>/orders.json`; events in `activity.jsonl`.
- **Trade ledger (step 8, `src/ledger.py`).** `logs/<account>/trades.json`
  holds one record per trade in the contract's `trades/{trade_id}` shape. On
  close, the result comes from ALL the position's deals: net = profit +
  commission (opening and closing deals) + swap + fee (D25); the guardrails'
  trade-log `pnl` is now this net, so the loss streak counts after costs
  (D29.1). Estimates (spread, slippage) use the tick value stored at entry,
  never today's (fixes AGENT #21); a better-than-asked fill has slippage
  estimate $0. Session at entry = the UK window it opened in. An unreadable
  `trades.json` stops the bot from starting rather than being overwritten.
- **Stats.** Per version from the ledger: a win is net ≥ $0 (D29); PF is
  None while there is no loss; PF without the best trade removes the single
  largest net; max drawdown is of closed-trade equity from the version's
  start balance; verdict `passed` at 100 trades if PF ≥ 1.30 (the PF-without-
  best threshold is still the owner's open question, so it does not decide).
- **Fingerprint (8b, `src/version.py`).** 6 hex characters of a hash over the
  strategy's name and parameters, the exit values (17:00 UK close, news exit
  10 min), the UK entry windows, and — owner correction 2026-12-14 — risk
  per trade, the account cap and every guardrail value (D32), including the
  pair cooldown. `logs/<account>/versions.json`
  keeps each version's fingerprint, first start and balance at that start;
  a changed fingerprint under the same version stops the bot (exit code 3).
- **Publisher (step 9, `src/publisher.py`).** Builds each contract node from
  the bot's own state; a test reads the field tables in
  `docs/firebase-contract.md` and fails if a builder adds or misses a field.
  bot_status every 10 s and at once on STOP/START; the other nodes every
  10 s but only written when changed; activity pushed every tick from
  `activity.jsonl` (position kept in `activity.published`); entries older
  than 7 days pruned once a UTC day. `account.type` comes from the server
  name ("ECN" in RoboForex-ECN). `trading_active` also needs the UK window
  open. The app's command acknowledgement uses the app's timestamp string
  exactly as written (`control.json` → `last_command`). `trades` is written
  whole when it changes; fine at 100s of trades, to revisit if it grows.
- **Correction (owner, 2026-12-14): "Pair cooldown 15 min" is D32**, not an
  invented app value. The step 9 report was wrong to call it that.
- **Observe-only mode (owner, 2026-12-14).** `OBSERVE_ONLY` in config, default
  `true` until strategy v1 exists. The bot runs exits, order management,
  guardrail tracking and publishing, but calls no strategy and sends no new
  order (`bot_status.observe_only`, Home: "Observing · no new trades").
  Checked twice: the cycle returns before the pipeline, and
  `trade_executor` refuses any order_send while it is on.
- **1.0-baseline never trades on ECN (owner).** `safety.entry_refusal`: with
  `OBSERVE_ONLY=false`, the bot refuses to start (exit code 4) on an account
  whose server name contains "ECN" while `STRATEGY_VERSION` is
  `1.0-baseline`, and the same check refuses every order at the last gate.
- **Positions open at 00:00 UTC (owner).** Once a UTC day the bot checks for
  positions opened before 00:00 that are still open, and emits activity
  `system` / `OPEN_AT_MIDNIGHT` with the list (bot's or manual); the app shows
  it in red, also under Guards. Positions open at midnight but closed before a
  bot that was offline came back are not seen (the daily baseline's `source`
  still counts them).
- **MT5 server time (agent, found 2026-12-14).** MT5 deal and position times
  are the broker's clock (New York + 7 h: UTC+2 now), not UTC. The ledger's
  `closed_at`, limit fill times, the daily-baseline rebuild, the cooldown and
  the midnight check now convert with `src/servertime.py`. Without it every close
  time would have been 2 h late (the code had not run yet, so no stored data
  is affected). Verified for bar and tick times on both demos;
  **deal times are assumed to use the same clock** — the owner's manual ECN
  trades are the check. The bot logs a warning at startup if a fresh tick does
  not fit the model.
- **First observe-only run on ECN (2026-12-14), fixes.**
  - Daily baseline was 0.00: the rebuild subtracted the $100 deposit made
    today. Now only buy/sell deals (trading P/L incl. commission, swap, fee)
    are subtracted; no deals today → the current balance. A saved baseline
    ≤ 0 is recomputed once; a rebuilt one ≤ 0 falls back to current equity.
    It is saved with the date, so computed and logged once per UTC day (the
    0.00 value was being recomputed and logged every second).
  - No strategy version is registered in observe-only (`stats.version`
    then has `start_balance` and `max_drawdown_pct` = null). The run's
    `versions.json` entry for 1.0-baseline was left in place, not deleted.
  - Password fingerprint removed from the prompt, the log and the code.
  - Log file: `logs/accounts/<login>/brave_bot.log`, rotating at midnight,
    7 kept. It was written on the first run, but via `basicConfig`, which
    does nothing if anything configured logging first; the handlers are now
    attached directly and the startup log names the file.
  - `--cleanup-firebase` says "Deleted" only for a node that existed
    ("Not present" otherwise), and also clears the account path's old
    `alerts`, `market_status`, `pair_performance`.
  - Agent: market "open" check compared the server-time tick with the PC
    clock; it now uses server time.

### D39 — Owner decisions of 2026-12-14 (afternoon) (Owner, built by Agent)

- **Profit factor without the best trade ≥ 1.0** is part of the verdict
  (`ledger.PF_WITHOUT_BEST_TARGET`): a version passes only if PF ≥ 1.3
  **and** PF without its single best trade ≥ 1.0, so one outlier can't pass a
  version. Published as `stats.version.profit_factor_without_best_target`.
  Closes the open question.
- **Records as CSV.** Trades, setups and events must be exportable:
  `python src/bot.py --export-csv` writes `logs/accounts/<login>/export/`
  `trades.csv` (ledger), `setups.csv` (every detected setup, taken or
  blocked, from `trade_log.csv`) and `events.csv` (activity feed). The bot's
  state files stay JSON: `guardrails.json`, `versions.json`, `control.json`,
  `pair_state.json`, `midnight_check.json`, `account_check.json`,
  `orders.json`, `exits.json`, `costs/`. The ledger stays `trades.json` and
  the feed `activity.jsonl` (the bot updates them in place); the CSVs are
  rebuilt from them on demand.
- **Risk values keep their defaults** in `config.py` (risk per trade and the
  guardrail limits). They are the approved values, and the fingerprint
  covers them, so a change can't slip into a running version. This differs
  from brave-architecture.md's "no defaults" on purpose.
- **Live-approval file**: an open item, to be built before any live account.
  No live trading until it exists.
- Agent: `bot_status.markets_open` was 0 in observe-only: the market check
  ran only inside the entry cycle, which observe-only skips. It now runs when
  publishing too.
- Agent: v3 leftovers `users/<uid>/sentiment` and `users/<uid>/trades` added
  to `--cleanup-firebase`.
- **App on Firebase.** Email/password sign-in (the Firebase user the bot
  writes under, kept signed in via AsyncStorage). It reads
  `users/<uid>/accounts/<account>`, with the account taken from
  `app.json → expo.extra.braveAccount`. Mock data, the MOCK DATA tag and the
  Preview states card are removed. STOP/START write `commands` per the
  contract. Absent fields are read as null (`src/normalize.js`). "Now" uses
  the server clock offset (`.info/serverTimeOffset`).

### D40 — Z8 trap rule narrowed to the source (Owner, built by Agent)

Owner approved in writing on 2026-12-16 ("Approve, C1 = 2") after the Z8 deep
review of calibration round 2. Proposal, citations and measurements:
`docs/proposal-z8.md`. Replaces AGENT #14.

- **Lookback:** the start of the current leg on the zone's own timeframe
  (M15/M5) at the zone candle: its protected level when that trend is the
  zone's direction (Ep.4 21:38, 14:24; Ep.2 10:07, 27:35). Before D40 it was
  the H1 protected level (24 to 3,174 bars back on the review charts).
- **C1 = 2:** when the zone-timeframe trend is not the zone's direction, the
  leg starts at the last significant swing on that timeframe (swing low for
  demand, swing high for supply). Agent: no swing known yet = start of data.
- **What counts:** only an unfilled same-direction imbalance behind the far
  edge that belongs to another zone whose impulse broke structure (Z5) by the
  time our zone became valid (Ep.4 23:21–23:54, 25:14–25:23). Any size still
  counts (Ep.4 25:06). Before D40 any imbalance counted.
- Built: `zone_rules.leg_start`, `Structure.last_high_idx/last_low_idx`,
  `zone_scan.py` (Z5 for every zone first, then Z8; AGENT_CHOICES #14
  rewritten; lever 7 = Z8 as before D40), `calibration_review.py` (Z8 step
  text, chart lookback). Tests added in `tests/test_zone_rules.py`.
- 6-month scan (2026-12-16 09:02 UK, 4 majors, costs ASSUMED 0.2 pips,
  counts only, `logs/accounts/67322577/calibration/levers_report.md`):
  setups 28 before D40 (lever 7: M15 9, M5 19; 0.21/day) -> 152 with D40
  (M15 32, M5 120; 1.15/day). Valid zones 196 -> 2,392. Z8 still rejects
  about 4,000 zones (about 7,200 before). Lever 7 reproduces the old
  baseline's 28, so the old rule is intact for comparison.
- Effect on the 8 Z8 charts of review round 2: 02 and 05 now pass Z8; 12, 14,
  21, 23, 29, 35 stay rejected (another structure-breaking zone 2–50 bars
  behind). The bot (`src/`) does not use these rules yet: no trading change.
- The round-2 review set (`logs/calibration/review_items.json`) was built
  under the old Z8; `calibration_review.py redraw` will now refuse it (rule
  results differ), as designed.
- Owner to update `brave-strategy-v1.md` Z8 wording on Drive.
- Separate, not decided: Ep.3 37:21–40:07 (limit orders only at the extreme
  zone of the leg); S4 citation should be Ep.2 10:07–10:41, 27:35–27:40.

### D41 — Strategy v1 in the bot (Owner: "Build strategy v1", 2026-12-16; built by Agent)

`src/strategy.py` is now strategy v1 (`SD-Zones v1.0`); the 1.0-baseline
rules are gone from the bot. **`OBSERVE_ONLY` stays `true`**: nothing trades
until the owner sets `OBSERVE_ONLY=false`.

- **One copy of the rules.** The bot runs the scan's own code
  (`scripts/zone_rules.py`, `zone_scan.scan_pair_tf`, `trend_check`,
  `price_plan`) on its live closed bars: 60 days of M15/M5 (the scan's
  warm-up), ~4.5 months of H1, ~1 year of H4. A rule change shows up in the
  scan, the calibration review and the bot alike.
- **Each closed M1 bar, per pair:** candidates = zones that passed Z1–Z8 and
  that no closed bar has touched yet (zones rebuilt when an M5 bar closes).
  Checked now: S4/S7/S8/Z6 on the last closed H4/H1 bars, S9, stop and
  target (sections 5–6) with the current spread, ≥ 1.5R and ≥ 4× spread,
  stop within 0.5% of the balance at 0.01 lot, near edge on the right side
  of the market. The nearest passing zone becomes a BUY/SELL LIMIT at its
  near edge, stop and target attached; the pipeline's news and risk gates
  and `orders.py` then apply as before (D38).
- **Agent choices (live, published in `strategy.params`):** trend and S9
  are checked when the order is placed, and `orders.py` cancels it if
  H4/H1 stop agreeing (wired now: `trend_of`); the 4× rule uses the spread
  alone (commission is not known live; D37's measured all-in cost is not yet
  available); several candidates on one pair → the nearest; a zone gets one
  order at most, recorded in `logs/accounts/<login>/zones_used.json`
  (Z9), filled or cancelled.
- **Pipeline:** a placed limit marks its zone used; a setup blocked
  minute after minute is written to `trade_log.csv` and the activity feed
  once per outcome/reason, not every minute.
- **ECN guard unchanged:** 1.0-baseline still can never trade on ECN; v1 can
  (D34). Exit rules published as in the contract (D30).
- Dry run 2026-12-16 ~09:45 UTC, read-only on 67322577: USDCAD BUY LIMIT
  1.44245 (M5 zone 1.44208–1.44245, stop 4.7 p, target 38.3 p at an
  opposing imbalance, 8.1R); EURUSD and GBPUSD blocked by S7 (H1
  ranging), USDJPY by S8. ~0.7 s per pair when zones rebuild.
- **Not done before trading (D33's own list):** costs are not measured
  (D37); the calibration review judged the rules before D40; minimum zone
  height (#13/#15) and the #06 target are still open. The owner decides
  whether to set `OBSERVE_ONLY=false` before or after these.
- Fix (first live START, 2026-12-16 11:56 SAST): MT5 rejected the USDCAD
  limit with `Invalid "comment" argument`: the comment "Brave <zone id>" was
  31 characters. The signal id is now 12 hex characters derived from the
  zone id (comment "Brave <12 hex>", as before v1); the zone id stays in
  `signal.zone.id`. No order was placed before the fix.
- Fix (2026-12-16, shutdown): a bot that printed "Bot shut down cleanly"
  stayed alive: the Firebase command listener runs on a non-daemon thread
  that was never closed, so it kept handling the app's STOP/START next to
  the new bot, and both wrote `control.json` ([WinError 5] on the rename).
  Now: shutdown closes the listener (max 5 s wait) and ignores commands
  from then on; the process always exits (`os._exit` after logging is
  flushed, also when startup fails after Firebase connected); one bot per
  account (`logs/accounts/<login>/bot.lock`, an OS lock freed when the
  process ends; a second bot exits with code 5 naming the first one's
  process id); `control.json` writes retry for up to 1 s on a locked file.

### D42 — Pending orders wait for price; trades run to stop or target (Owner, 2026-12-16)
**Owner's words:** "lets not cancel orders that have not been executed",
"regardless of the session"; "17:00 UK does not mean the market is closed …
if the trade is executed in asian … we record that, that way by the end of
100 trades i will know which sessions and time are most effective. I'm
testing the bot and this is not the final version."
**Decision:** D31's windows limit when the bot *places* an order, not when it
fills. A pending order is no longer cancelled when a window ends (overrules
D38's window cancel), and the D30 17:00 UK close no longer applies on
weekdays: a filled trade runs to its stop or target.
**Built:**
- Orders are sent `ORDER_TIME_GTC` (was `ORDER_TIME_DAY`, which made the
  broker drop them at the end of the server day, 22:00 UK).
- `entry.session` is the window the trade filled in, or
  `"Outside UK windows"`; the fill time is recorded (`opened_at`), so the
  100-trade review can group by session and hour.
- The 00:00 UTC alert now reports only positions the bot did not open.
- Strategy version **v1.1** (the fingerprint covers the exit rules; no trade
  was filled under v1.0, so nothing is lost from the 100-trade count).
**Agent, interim, until the owner decides:** the weekend. Friday 17:00 UK
every pending order is cancelled and every open trade closed (D30's close kept
for Fridays only), so nothing is held while the market is shut.
**Unchanged, owner to confirm:** a pending order is still cancelled when the
owner presses STOP, a guardrail blocks, a high-impact news blackout starts or
the calendar is down, the zone fails, or the H4/H1 trend changes (D38). The
news exit (close 10 min before high-impact news, D30) also still applies.
- Fix (agent, 2026-12-17): on 2026-12-16 18:18 SAST the internet dropped and
  the bot stopped tracking its three GTC orders (EURUSD, GBPUSD, USDCAD) as
  "Expired or removed outside the bot" while they were still at the broker.
  The owner saw them in MT5 but not in the app, and they blocked their pairs
  (`PAIR_OPEN`). Now `orders.py` skips a pass when MT5 gives no order list or
  the terminal has no broker connection, and adopts any order at the broker
  with the bot's magic number that it does not hold, taking the zone from the
  `order_placed` event in the activity log (no record → no zone-fail check;
  every other cancel rule applies). Manual orders (other magic numbers) are
  never adopted.
- Fix (agent, 2026-12-17): `strategy.trend_of` returns `"UNKNOWN"` when MT5
  gives no H4/H1 bars, and `orders.py` skips the trend check on it. Before,
  a failed read returned None, the same as "no trend", and cancelled the
  order. Most likely cause of the USDJPY order cancelled 2 s after placement
  on 2026-12-17 (no error was logged, so not proven). The zone it used stays
  marked used (Z9); owner to decide whether technical cancels should free it.

### D43 — Pending orders are cancelled only by the two hard limits (Owner, 2026-12-18)
**Owner's words:** "I did not intend pending orders to be closed
automatically, the way jae trade he'd leave pending order execute themselves
even after two days and his strategy is built around that"; approved option A
with the agent's suggestions ("I approve A with those suggestions").
**Decision:** a pending limit waits at the broker until it fills. The bot
cancels it only when a guardrail hard limit is reached: `DAILY_LOSS` (3% on
the UTC day) or `DRAWDOWN_HALT` (10% from peak, ends the version), because a
fill is a new trade and those limits would not hold otherwise. Overrules D38's
other cancels and D42's interim Friday cancel: STOP, the loss-streak pause,
the hourly limit, a news blackout or calendar outage, the zone failing, a
H4/H1 trend change and the weekend no longer cancel. STOP now means "no new
orders"; to remove an order, delete it in MT5.
**Record instead of cancel:** each limit fill stores `entry.at_fill` =
`{checked_at, trend, trend_agrees, news_state, news_reason}` as seen when the
bot detects the fill, so the 100-trade review can measure what the removed
cancels would have done. `checked_at` much later than `opened_at` means the
bot was offline at the fill.
**Unchanged:** orders are placed only in the UK windows (D31); one order or
position per pair (D32); open trades still close Friday 17:00 UK (D42
interim) and 10 min before high-impact news (D30). Orders have no expiry
(`expires_at` null; the app shows "waits until filled").
**Agent:** strategy version **v1.2** (pending-order rule in the
fingerprint; no trade filled under v1.1).
**Owner checked (2026-12-18):** on RoboForex a pending order not filled by
Friday carries over to Monday. Still not observed: the fill price when the
market opens past the order (MT5 normally fills at the opening price); the
first such fill will show it (`fill_price` vs `asked_price`).
