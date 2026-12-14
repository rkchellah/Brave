# Firebase contract — data contract v1

**Status:** draft for the owner's review, 2026-12-14. Nothing is built against it yet.
**Sources:** the screens in `brave-design-files/`, and decisions D16 and D22–D29 in
[decision.md](decision.md). Where a PNG differs from a decision, the decision wins (noted inline).

The bot writes to `users/{uid}/accounts/{account}/` (D35: `{account}` = the MT5
account number, `MT5_LOGIN`) in the Firebase Realtime Database using the Admin SDK,
which bypasses the rules. Every node below lives under that account path, so a
second account never mixes data with the first. The app signs in with Firebase
Auth (email and password), can read only its own `users/{uid}`, and writes
exactly one node per account: `accounts/{account}/commands`.

---

## Conventions

| Thing | Rule |
|---|---|
| Times | ISO-8601 UTC strings (`2026-12-13T14:32:05+00:00`). One exception: `bot_status.heartbeat_at`, see below |
| Heartbeat | `heartbeat_at` is a Firebase **server** timestamp in ms (`{".sv": "timestamp"}`). The app compares it with server time (its clock plus `.info/serverTimeOffset`), so a wrong phone or PC clock can't fake an "offline" |
| Money | Numbers in the account currency, signed (a loss is negative). `account.currency` names the currency |
| Percentages | Fractions: `0.038` means 3.8% |
| Prices | Numbers as MT5 reports them. `digits` on each trade tells the app how many decimals to show |
| Pips | Numbers. A pip is 10 points on 5- and 3-digit quotes, 1 point otherwise (D29) |
| Missing data | `null`, never `0`, when a value is unknown (`atr_pips: null` ≠ `atr_pips: 0`) |
| Keys | `{trade_id}` = the MT5 position ticket as a string. `{CCY}` = 3-letter currency code |
| Who computes | **The bot computes every number.** The app formats and groups; it never derives P&L, profit factor or guardrail state itself |

**Column "Ready":** ✅ the bot writes it today (perhaps under another name, which step 9 fixes);
**7** = needs step 7 (exit manager); **8** = needs step 8 (trade log and stats); **9** = new in step 9.

---

## Nodes

### `bot_status`: bot state, written by the bot

Written every **10 s** (heartbeat), and immediately when the control state changes.

| Field | Type | Meaning | Ready |
|---|---|---|---|
| `heartbeat_at` | server ms | Last sign of life. **Offline** when older than 120 s | 9 (today: `last_updated`, PC clock) |
| `bot_online` | bool | `false` is written on a clean shutdown, so the app shows offline at once | ✅ |
| `bot_version` | string | `"Brave v4.0"` | ✅ |
| `contract_version` | string | `"1"`. The app shows a warning if it doesn't match the version it was built for | 9 |
| `control.state` | `"running"` \| `"stopped"` | The manual stop only (D22). Guardrails are separate | ✅ (`halted`) |
| `control.stopped_by` | `"app"` \| `"terminal"` \| null | | 9 (in `control.json`, not published) |
| `control.stopped_at` | ISO \| null | | ✅ |
| `control.last_command` | object \| null | `{action, issued_at, outcome, handled_at}`: the last app command the bot handled. `outcome` is one of `halted`, `started`, `already_halted`, `already_running`, `ignored_stale`, `ignored_invalid`, `ignored_unknown` | 9 |
| `trading_active` | bool | `control.state == running`, no guardrail blocking, and at least one market open | ✅ |
| `markets_open` | int | Pairs with a fresh tick | ✅ (`open_markets`) |
| `account.mode` | `"DEMO"` | Always DEMO; the bot refuses anything else | ✅ (`health`) |
| `account.currency` | string | e.g. `"USD"` | 9 |
| `account.balance` / `equity` / `floating` | number | `floating` = MT5 `profit` on open positions | ✅ |
| `account.open_trades` | int | Positions plus pending orders | ✅ |
| `last_cycle_at` | ISO | Last M1 evaluation | ✅ |

**The app's command acknowledgement:** after writing `commands`, the app shows the button as
*sending…* until `control.last_command.issued_at` equals the timestamp it wrote. Then it shows
`outcome`, or "not confirmed" after 30 s.

### `guardrails`: D16 counters, written by the bot

Written every M1 bar (also while stopped) and immediately on any change. Today this is
`bot_status.guardrails`; step 9 moves it to its own node.

| Field | Type | Meaning | Ready |
|---|---|---|---|
| `blocked` | bool | A guardrail blocks new trades right now | ✅ |
| `blocked_code` | string \| null | `DAILY_LOSS`, `DRAWDOWN_HALT`, `LOSS_STREAK_PAUSE`, `HOURLY_LIMIT`, `STATE_UNREADABLE`, `TRADE_LOG_UNREADABLE`, `NO_ACCOUNT` | ✅ |
| `blocked_reason` | string \| null | A sentence for people, e.g. "4 losses in a row — paused until 14:50 UTC" | ✅ |
| `blocked_until` | ISO \| null | When it lifts by itself: the next 00:00 UTC for `DAILY_LOSS`, the pause end, the hourly window. `null` for `DRAWDOWN_HALT` and the unreadable states | 9 |
| `halt` | bool | `true` for codes that only something outside the app can clear: `DAILY_LOSS` (time), `DRAWDOWN_HALT` (a new version, D29), `STATE_UNREADABLE` and `TRADE_LOG_UNREADABLE` (someone at the PC) | 9 |
| `daily_loss_pct` / `daily_loss_limit_pct` | fraction | 0.009 / 0.03 | ✅ |
| `day_start_equity` | number | Baseline for the UTC day | ✅ |
| `drawdown_pct` / `drawdown_limit_pct` | fraction | From this version's peak equity / 0.10 | ✅ |
| `peak_equity` | number | | ✅ |
| `trades_this_hour` / `max_trades_per_hour` | int | Rolling 60 min / 6 | ✅ |
| `losses_in_a_row` / `loss_streak_limit` | int | / 4 | ✅ |
| `loss_pause_until` | ISO \| null | | ✅ |
| `max_spread_pips` / `min_tp_spread_ratio` | number | 1.5 / 4 | ✅ |
| `updated_at` | ISO | | 9 |

### `stats`: version test and today, written by the bot

Written when a trade closes and at 00:00 UTC. Every money figure is **after costs**: profit +
commission (opening and closing deal) + swap (D25).

`stats.version`: the current version's test (D27):

| Field | Type | Meaning | Ready |
|---|---|---|---|
| `strategy_version` | string | e.g. `"1"` | 8 |
| `fingerprint` | string | Short hash, e.g. `"a3f9c2"` (D18) | 8b |
| `started_at` | ISO | First trade of this version | 8 |
| `start_balance` | number | Balance when the version started. Home shows "since start" from this | 8 |
| `trades_closed` / `trades_target` | int | 63 / 100 | 8 |
| `wins` / `losses` | int | A loss is net < $0; a win is net ≥ $0 (D29) | 8 |
| `net` | number | Sum of net P&L | 8 |
| `profit_factor` | number \| null | Gross wins ÷ gross losses, after costs; null while there are no losses | 8 |
| `profit_factor_target` | number | 1.30 | 8 |
| `profit_factor_without_best` | number \| null | D27 check | 8 |
| `avg_win` / `avg_loss` | number \| null | Mean net of wins / of losses (avg_loss is negative) | 8 |
| `max_drawdown_pct` | fraction | Worst peak-to-trough of closed-trade equity for this version | 8 |
| `expectancy_r` | number \| null | R kept alongside money (D17) | ✅ (per pair today) |
| `verdict` | string | `collecting` (< 100 trades), `passed`, `failed`, `halted` (drawdown halt ends the version, D29) | 8 |

`stats.today`: the UTC day:

| Field | Type | Meaning | Ready |
|---|---|---|---|
| `date` | `YYYY-MM-DD` | UTC | 8 |
| `trades_closed` / `wins` | int | Closed today | 8 |
| `net` | number | After costs | 8 |

### `trades/{trade_id}`: one per trade, written by the bot

Written when the order fills (status `open`) and completed when it closes. Every trade of every
version is kept; the app filters on `strategy_version`.

| Field | Type | Meaning | Ready |
|---|---|---|---|
| `trade_id` | string | MT5 position ticket | ✅ |
| `status` | `"open"` \| `"closed"` | | ✅ |
| `strategy_version` / `fingerprint` | string | | 8 / 8b |
| `number` | int | Trade number within the version ("Trade 63 of 100") | 8 |
| `pair_number` | int | Trade number within the version and pair (D17) | 8 |
| `symbol` / `direction` / `digits` | string / `"BUY"`\|`"SELL"` / int | | ✅ |
| `lot` | number | | ✅ |
| `opened_at` / `closed_at` | ISO / ISO \| null | | ✅ |
| `asked_price` | number | Price requested at send | 8 |
| `fill_price` | number | | ✅ |
| `slippage_pips` | number | Fill vs asked, positive = worse | 8 |
| `sl` / `tp` | number | | ✅ |
| `exit_price` | number \| null | | ✅ |
| `exit_reason` | string \| null | `take_profit`, `stop_loss`, `time_stop`, `news_exit`, `weekend_exit`, `stop_out`, `manual`, `unknown` | ✅ partly; 7 |
| `profit` | number \| null | MT5 deal profit (prices already include spread and slippage) | 8 |
| `commission` | number \| null | Opening plus closing deal, negative | 8 |
| `swap` | number \| null | | 8 |
| `net` | number \| null | `profit + commission + swap`. The only "result" figure the app shows | 8 |
| `costs` | number \| null | `commission + swap`, as a positive number ("costs $0.11") | 8 |
| `estimates.spread` | number \| null | Money value of the spread at entry. **Shown as "included in price", never subtracted again** (D25) | 8 |
| `estimates.slippage` | number \| null | Money value of `slippage_pips`. Same rule | 8 |
| `r_multiple` | number \| null | | ✅ |
| `entry.session` | string | `Sydney`, `Tokyo`, `London`, `New York`, or an overlap such as `London/New York`; see open question 4 | 8 |
| `entry.spread_pips` / `entry.spread_pips_at_send` | number | At signal / on the tick the order was priced from | 8 (at signal: in the evaluation log and the `SETUP_BLOCKED` alert only) |
| `entry.atr_pips` | number \| null | M1 ATR at entry (D23's stop basis) | 8 |
| `entry.news_state` | string | `CLEAR` for every executed trade; kept for the record | ✅ |
| `signal_id` | string | Joins to the evaluation log | ✅ |

**Trade detail, the costs card (D25, replaces the PNG's version). Layout only; the numbers are illustrative:**
```
Costs                         Commission       $0.03
                              Swap             $0.00
                              Total            $0.03 (2% of gain)
Included in price (estimates) Spread           $0.06
                              Slippage         $0.02
```

### `activity/{push_id}`: the event feed, written by the bot

Pushed as events happen. The bot deletes entries older than 7 days (once a day). The full record
stays in the CSV logs on the PC. This replaces `alerts`.

Common fields: `type`, `at` (ISO), and `symbol`, `direction`, `trade_id`, `trade_number` where
they apply.

| `type` | Extra fields | Shown as (Activity filter) | Ready |
|---|---|---|---|
| `trade_opened` | `lot`, `asked_price`, `fill_price`, `spread_pips` | "Opened EURUSD buy · 0.01 lot" (Trades) | ✅ (`TRADE_EXECUTED`) |
| `trade_closed` | `exit_reason`, `net`, `costs` | "Closed EURUSD buy +$1.24" (Trades) | ✅ partly; 8 |
| `trade_failed` | `reason` | Broker rejected the order (Trades) | ✅ (`EXECUTION_FAILED`) |
| `setup_blocked` | `blocked_by` (`news`\|`risk`), `reason`, `spread_pips` | "Skipped USDJPY · Spread 2.1 pips…" (Skipped) | ✅ (`SETUP_BLOCKED`) |
| `guardrail_on` | `code`, `reason`, `until` | "Paused 60 minutes · 4 losses in a row" (Guards) | ✅ (`GUARDRAIL`) |
| `guardrail_off` | `code` | "Daily loss limit lifted" (Guards) | ✅ (`GUARDRAIL_CLEARED`) |
| `control` | `action` (`stop`\|`start`), `source` (`app`\|`terminal`), `outcome`, `issued_at` | "Stopped from app · STOP pressed by you" (All only) | 9 (`EMERGENCY_STOP`, `APP_START`; terminal commands not pushed yet) |
| `system` | `code` (`BOT_STARTED`, `BOT_STOPPED`, `AUTOTRADING_OFF`, `LIVE_ACCOUNT_REFUSED`), `reason` | (All only) | ✅ partly |

Only setups that formed and were then blocked are published (D26); bars with no setup are not.

### `news`: calendar and headlines, written by the bot

Written every 5 minutes. ✅ already written in step 6, apart from the fields marked.

| Field | Type | Meaning | Ready |
|---|---|---|---|
| `calendar.ok` | bool | Calendar loaded within 2 h. When `false`, the bot isn't trading (D15) | ✅ |
| `calendar.events_today[]` | list | `{time, currency, title, window_start, window_end, in_blackout, done}`, high impact only, for the traded pairs' currencies, UTC day | ✅ |
| `calendar.next_blackout` | object \| null | `{time, currency, title, window_start, window_end}` (Home card) | ✅ |
| `calendar.pause_before_min` / `pause_after_min` | int | 30 / 30 | ✅ |
| `calendar.news_exit_min` | int | 10: open trades close this long before (D23) | 7 |
| `headlines.ok` / `source` | bool / string | `"Finnhub"` | ✅ |
| `headlines.by_currency/{CCY}` | object | `{keywords[], count_today, headlines[]}`; each headline is `{headline, source, url, datetime}` (unix seconds) | ✅ |
| `updated_at` | ISO | "Updated 6 min ago" | ✅ |

Step 9 change: `headlines[]` holds **all** of today's matches (capped at 30), not 5, so
"Show all 14" works without another fetch.

### `health`: written by the bot

Written every **60 s** (today every 10 min; step 9 shortens it).

| Field | Type | Ready |
|---|---|---|
| `status` | `"HEALTHY"` \| `"DEGRADED"` | ✅ |
| `mt5_connected` / `mt5_connected_to_broker` | bool | ✅ |
| `terminal_autotrading_enabled` | bool | ✅ |
| `account_trade_allowed` | bool | ✅ |
| `account_mode` | `DEMO` \| `CONTEST` \| `REAL` \| `UNKNOWN` | ✅ |
| `checked_at` | ISO | ✅ (`timestamp`) |

### `strategy`: what is running, written by the bot at startup

| Field | Type | Ready |
|---|---|---|
| `name` / `version` / `fingerprint` | string | ✅ / ✅ / 8b |
| `params` | object | ✅ |
| `exit_rules` | object: `{stop_atr_mult: 1.5, tp_stop_mult: 1.5, time_stop_min: 20, news_exit_min: 10, friday_no_entry_after: "19:00", friday_close_all: "20:30"}` | 7 |
| `risk` | object: risk per trade, open-trade caps, all D16 limits | ✅ |
| `symbols` | list | 10 |

### `commands`: written by the app

The only node the app writes. The database rules reject anything else.

| Field | Type | Meaning |
|---|---|---|
| `action` | `"stop"` \| `"start"` | |
| `timestamp` | ISO string | When the button was confirmed. The bot acts only if it is newer than the last command handled (D22) |

---

## Screens: what each one reads

### Home
| Element | Source |
|---|---|
| DEMO badge | `bot_status.account.mode` |
| "Running · updated 12s ago" | `bot_status.control.state`, `bot_status.heartbeat_at` |
| Version test card: "Version 1 test", "Trade 63 of 100", progress, "Decision at 100" | `stats.version.strategy_version`, `trades_closed`, `trades_target` |
| Net after costs / Profit factor (target) / Drawdown (limit) | `stats.version.net`, `profit_factor`, `profit_factor_target`; `guardrails.drawdown_pct`, `drawdown_limit_pct` |
| Balance, "+6.6% since start" | `bot_status.account.balance`; `stats.version.start_balance` |
| Equity, "0 open trades" | `bot_status.account.equity`, `account.open_trades` |
| Today: trades, won x of y, net | `stats.today` |
| Next news blackout | `news.calendar.next_blackout` (hidden when null) |
| **The one control** | see below |
| Offline banner | `bot_status.heartbeat_at` older than 120 s, or `bot_online == false`. Everything below it is dimmed and labelled with the heartbeat time |

**The one control:**
| State | Shows |
|---|---|
| `control.state == running` | **Stop bot** → confirm sheet → writes `{action: "stop"}` |
| stopped, `guardrails.halt == true` | No button. The halt instead: e.g. "Daily loss limit — trading resumes 00:00 UTC", "Drawdown limit — version 1 has ended", "Guardrail file unreadable — check the bot PC" |
| stopped, no halt | **Start bot** → writes `{action: "start"}` (no confirm sheet in the designs) |
| offline | No button (a command can't be acknowledged); "Bot offline" |

A non-halt guardrail (`LOSS_STREAK_PAUSE`, `HOURLY_LIMIT`) shows under the control as a note with
`blocked_until`; Start/Stop work as normal.

### Trades
| Element | Source |
|---|---|
| Header: trades, avg win, avg loss | `stats.version.trades_closed`, `avg_win`, `avg_loss` |
| Chips: All, Wins, Losses, then one per pair (scroll sideways) | app-side filters over `trades`; pairs = `strategy.symbols`, or the distinct `trades/*/symbol` |
| Day groups with day net | app groups closed trades of `strategy_version` by `closed_at` date and sums `net` |
| Row: "EURUSD Buy", "#63 · 14:32 · take-profit", net, "costs $0.11" | `symbol`, `direction`, `number`, `closed_at`, `exit_reason`, `net`, `costs` |
| Open trades | shown at the top with no net yet (not in the PNG; see open question 5) |

### Trade detail
| Card | Source |
|---|---|
| Header: "Trade 63 of 100", exit tag, symbol/direction, net, "after $x costs · 13 Dec, 14:05 to 14:32" | `number`, `stats.version.trades_target`, `exit_reason`, `net`, `costs`, `opened_at`, `closed_at` |
| Prices: asked, filled, slippage, stop/target, lot | `asked_price`, `fill_price`, `slippage_pips`, `sl`, `tp`, `lot` |
| Costs (D25 layout above) | `commission`, `swap`, `costs`; `estimates.spread`, `estimates.slippage` |
| At entry: session, spread, ATR, news, strategy | `entry.*`, `strategy_version`, `fingerprint` |

### News
| Element | Source |
|---|---|
| "Updated 6 min ago" | `news.updated_at` |
| Today · high impact: time, currency, title, Done / In 1h 20m / Later, blackout row highlighted | `news.calendar.events_today[]`. The app computes the countdown from `time`. "Later" = not the next one |
| Footnote: "no new trades 30 min either side, and closes open trades 10 min before" | `calendar.pause_before_min`, `pause_after_min`, `news_exit_min` |
| Per currency: count "14 today", three headlines, "Show all 14", "Matched by: …" | `news.headlines.by_currency/{CCY}` |
| Calendar down | `calendar.ok == false` → banner: "Calendar unavailable — Brave is not opening trades" |

### Activity
| Element | Source |
|---|---|
| "Last 7 days" | `activity` (the bot prunes older entries) |
| Filters: All, Trades, Skipped, Guards | by `type`, as in the activity table |
| Rows grouped by day, newest first | `at` |

### Status
| Element | Source |
|---|---|
| Health: overall | `health.status` and the heartbeat (offline beats healthy) |
| Heartbeat | `bot_status.heartbeat_at` |
| MT5 connected / AutoTrading | `health.mt5_connected_to_broker`, `health.terminal_autotrading_enabled` |
| Firebase connected | The **app's** own connection, `.info/connected`. The bot's connection shows in the heartbeat |
| Guardrails: daily loss, trades this hour, losses in a row, drawdown, spread cap | `guardrails.*` (value / limit) |
| Versions: strategy (+fingerprint), bot, data contract, app | `strategy.version`, `strategy.fingerprint`, `bot_status.bot_version`, `bot_status.contract_version`, the app's own version |

---

## Removed nodes

Deleted by `python src/bot.py --cleanup-firebase` once the new app ships. No screen reads them.

| Node | Why |
|---|---|
| `pending_signals`, `brave_config`, `bot_config`, `mt5_config` | v3 (manual trading, broker password in plain text) |
| `news_analysis` | DeepSeek verdicts, removed in D24 |
| `alerts` | Replaced by `activity` |
| `pair_performance` | Pruning is off (D14). Per-pair results come from `trades` |
| `market_status` | Not on any screen; `bot_status.markets_open` keeps the count |

## Database rules (v1)

As written in `firebase.database.rules.json` (not yet deployed): read `users/{uid}` only as that
user; write only `users/{uid}/accounts/{account}/commands`, only with `action` of `stop` or
`start` and a string `timestamp`. Changed 2026-12-14 for D35 (per-account paths).

---

## Open questions for the owner

1. **Time zone in the app.** The bot's day is UTC (daily loss, "Today", stats). Should the app show
   **all times in UTC** (consistent with the guardrails and the News screen), or in the phone's
   local time, with the day boundary still at 00:00 UTC? The PNGs mix the two ("15:30 UTC" in News,
   bare "14:32" elsewhere). Recommendation: UTC everywhere, labelled once per screen.
2. **Halt display.** The contract treats `DAILY_LOSS`, `DRAWDOWN_HALT` and the two "unreadable"
   states as halts that replace the Start button. The loss-streak pause and the hourly limit are
   only notes. Is that the split you want?
3. **Start confirmation.** The designs have a confirm sheet for Stop only. Should Start go straight
   through?
4. **Sessions.** "Session: London" needs hour ranges. Proposal (UTC): Sydney 21–06, Tokyo 00–09,
   London 07–16, New York 12–21; an overlap shows both ("London/New York"). These are the agent's
   ranges, not data.
5. **Open trades on the Trades screen.** The PNG shows only closed trades. Show open ones at the
   top, or only on Home?
6. **Profit factor without the best trade** (D27): show it on Home next to the profit factor, or
   only on Trades? (Its pass threshold is still open.)
