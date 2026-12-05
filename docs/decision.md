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
