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
dashboard. **Status:** not built yet (build step 8).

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
