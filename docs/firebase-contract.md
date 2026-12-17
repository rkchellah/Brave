# Firebase contract — data contract v1

**Status:** approved by the owner 2026-12-14, with the changes below (strategy v1, D30–D36).
The app in `brave-app/` is built against it and runs on **mock data** (`brave-app/src/mock.js`,
same shapes) until Firebase is connected. **The bot publishes every node below since step 9
(2026-12-14, `src/publisher.py`)**; `tests/test_publisher.py` checks the builders against the
field tables in this file, so a field added here without code (or the reverse) fails a test.
The Ready column is kept as history. Not yet run against Firebase.
**Sources:** the screens in `brave-design-files/` (built screens in `brave-design-files/built/`),
and decisions D16, D22–D29 and D30–D36 in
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
| Times | **Stored** as ISO-8601 UTC strings (`2026-12-13T14:32:05+00:00`). One exception: `bot_status.heartbeat_at`, see below. **Shown** in the phone's local time; session times (entry window, order expiry) also show UK time when the phone isn't on UK time, e.g. "19:00 (17:00 UK)". The guardrail day stays 00:00 UTC (D31) |
| Heartbeat | `heartbeat_at` is a Firebase **server** timestamp in ms (`{".sv": "timestamp"}`). The app compares it with server time (its clock plus `.info/serverTimeOffset`), so a wrong phone or PC clock can't fake an "offline" |
| Money | Numbers in the account currency, signed (a loss is negative). `account.currency` names the currency |
| Percentages | Fractions: `0.038` means 3.8% |
| Prices | Numbers as MT5 reports them. `digits` on each trade tells the app how many decimals to show |
| Pips | Numbers. A pip is 10 points on 5- and 3-digit quotes, 1 point otherwise (D29) |
| Missing data | `null`, never `0`, when a value is unknown (`swap: null` ≠ `swap: 0`) |
| Absent = null | Firebase stores no nulls and no empty objects or lists: a null field is **absent**, and so is an empty node (`trades`, `orders` before the first one, `events_today: []`). Readers treat absent as null / `{}` / `[]`. The app does this in `brave-app/src/normalize.js` |
| Keys | `{trade_id}` = the MT5 position ticket as a string. `{order_id}` = the MT5 order ticket as a string. `{CCY}` = 3-letter currency code |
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
| `observe_only` | bool | `true`: the bot runs exits, order management and publishing but calls no strategy and sends no new orders (config `OBSERVE_ONLY`, default on until strategy v1). Home shows "Observing · no new trades" | 9 |
| `control.state` | `"running"` \| `"stopped"` | The manual stop only (D22). Guardrails are separate | ✅ (`halted`) |
| `control.stopped_by` | `"app"` \| `"terminal"` \| null | | 9 (in `control.json`, not published) |
| `control.stopped_at` | ISO \| null | | ✅ |
| `control.last_command` | object \| null | `{action, issued_at, outcome, handled_at}`: the last app command the bot handled. `outcome` is one of `halted`, `started`, `already_halted`, `already_running`, `ignored_stale`, `ignored_invalid`, `ignored_unknown` | 9 |
| `trading_active` | bool | `control.state == running`, not `observe_only`, no guardrail blocking, the UK entry window open, and at least one market open | ✅ |
| `markets_open` | int | Pairs with a fresh tick | ✅ (`open_markets`) |
| `account.mode` | `"DEMO"` | Always DEMO; the bot refuses anything else | ✅ (`health`) |
| `account.login` | int | MT5 account number (D35). The app shows it **masked**: "••••2577" | 9 |
| `account.server` | string | e.g. `"RoboForex-ECN"` | 9 |
| `account.type` | `"ECN"` \| `"PRO"` | Account type (D34: ECN). Status shows "••••2577 · ECN · DEMO" | 9 |
| `account.leverage` | int | `100` = 1:100 | 9 |
| `account.currency` | string | e.g. `"USD"` | 9 |
| `account.balance` / `equity` / `floating` | number | `floating` = MT5 `profit` on open positions | ✅ |
| `account.open_trades` | int | Open positions only (changed: pending orders are counted separately) | ✅ (counts both today) |
| `account.pending_orders` | int | Pending limit orders, = the number of entries in `orders` | 9 |
| `session.open` | bool | Inside the UK entry window now (D31: 08:00–12:00 and 13:00–17:00 Europe/London) | 9 |
| `session.name` | `"UK morning"` \| `"UK afternoon"` \| null | Which window is open | 9 |
| `session.until` | ISO \| null | When the open window ends (12:00 or 17:00 UK, as UTC) | 9 |
| `session.next_open` | ISO \| null | When the next window opens, while closed | 9 |
| `session.hours_uk` | string | `"08:00–12:00 and 13:00–17:00"`, shown as written | 9 |
| `last_cycle_at` | ISO | Last M1 evaluation | ✅ |

**The app's command acknowledgement:** after writing `commands`, the app shows the button as
*sending…* until `control.last_command.issued_at` equals the timestamp it wrote. Then it shows
the new state, or after 30 s "Not confirmed" with the button back so the owner can retry.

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
| `max_positions_per_pair` | int | D32: 1. A pair with an open position or a pending order takes no new entry (skip reason `PAIR_OPEN`) | 9 |
| `cooldown_min` | int | D32: 15. No new entry on a pair for this many minutes after the bot's last entry there (skip reason `PAIR_COOLDOWN`). Status shows "Pair cooldown 15 min after an entry" | 9 |
| `updated_at` | ISO | | 9 |

### `stats`: version test and today, written by the bot

Written when a trade closes and at 00:00 UTC. Every money figure is **after costs**: profit +
commission (opening and closing deal) + swap (D25).

`stats.version`: the current version's test (D27):

| Field | Type | Meaning | Ready |
|---|---|---|---|
| `strategy_version` | string | e.g. `"1"` | 8 |
| `fingerprint` | string | Short hash, e.g. `"a3f9c2"` (D18) | 8b |
| `started_at` | ISO \| null | First trade of this version; `null` before it | 8 |
| `start_balance` | number \| null | Balance when the version started. Home shows "since start" from this. `null` while `bot_status.observe_only` (no version is registered in observe-only) | 8 |
| `trades_closed` / `trades_target` | int | 63 / 100 | 8 |
| `wins` / `losses` | int | A loss is net < $0; a win is net ≥ $0 (D29) | 8 |
| `net` | number | Sum of net P&L | 8 |
| `profit_factor` | number \| null | Gross wins ÷ gross losses, after costs; null while there are no losses | 8 |
| `profit_factor_target` | number | 1.30 | 8 |
| `profit_factor_without_best` | number \| null | PF with the single best trade removed | 8 |
| `profit_factor_without_best_target` | number | 1.0. The verdict at 100 trades is `passed` only if `profit_factor ≥ profit_factor_target` **and** `profit_factor_without_best ≥` this (D27) | 8 |
| `avg_win` / `avg_loss` | number \| null | Mean net of wins / of losses (avg_loss is negative) | 8 |
| `max_drawdown_pct` | fraction \| null | Worst peak-to-trough of closed-trade equity for this version; `null` without a `start_balance` | 8 |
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
| `opened_at` / `closed_at` | ISO / ISO \| null | `opened_at` = when the limit order filled | ✅ |
| `order_id` | string \| null | The `orders/{order_id}` that filled into this trade | 9 |
| `asked_price` | number | The limit price of the order | 8 |
| `fill_price` | number | | ✅ |
| `slippage_pips` | number | Fill vs asked, positive = worse | 8 |
| `sl` / `tp` | number | | ✅ |
| `exit_price` | number \| null | | ✅ |
| `exit_reason` | string \| null | D30: `stop_loss` ("stop-loss"), `take_profit` ("take-profit"), `session_close` ("17:00 UK close"), `news_exit` ("news exit"); from reconciliation: `manual`, `unknown`; and `stop_out` (broker stop-out, kept from v1 of this contract). `time_stop` and `weekend_exit` are gone (D30) | ✅ partly; 7 |
| `profit` | number \| null | MT5 deal profit (prices already include spread and slippage) | 8 |
| `commission` | number \| null | Opening plus closing deal, negative | 8 |
| `swap` | number \| null | | 8 |
| `fee` | number \| null | MT5 deal fee, if the broker charges one (0 on RoboForex so far) | 8 |
| `net` | number \| null | `profit + commission + swap + fee`. The only "result" figure the app shows | 8 |
| `costs` | number \| null | `commission + swap + fee`, as a positive number ("costs $0.11") | 8 |
| `estimates.spread` | number \| null | Money value of the spread at entry. **Shown as "included in price", never subtracted again** (D25) | 8 |
| `estimates.slippage` | number \| null | Money value of `slippage_pips`. Same rule | 8 |
| `r_multiple` | number \| null | | ✅ |
| `entry.session` | `"UK morning"` \| `"UK afternoon"` \| `"Outside UK windows"` | The D31 window the order filled in; since D42 a pending order can fill at any time, so `"Outside UK windows"` (the fill time is `opened_at`) | 8 |
| `entry.spread_pips` / `entry.spread_pips_at_send` | number | At signal / on the tick the order was priced from | 8 (at signal: in the evaluation log and the `SETUP_BLOCKED` alert only) |
| `entry.zone` | object | `{timeframe, near, far}`: the zone the entry came from (`near` = entry edge, `far` = the edge the stop sits beyond). Replaces `entry.atr_pips` (D23's ATR stop is gone, D30) | 8 |
| `entry.news_state` | string | `CLEAR` for every executed trade (news state when the order was placed); kept for the record | ✅ |
| `entry.at_fill` | object \| null | Limit fills only (D43): `{checked_at, trend, trend_agrees, news_state, news_reason}` as the bot saw them when it detected the fill. `trend` = `"UP"` \| `"DOWN"` \| `"NONE"` \| `"UNKNOWN"`; `trend_agrees` = bool \| null (null when the bars could not be read). If `checked_at` is much later than `opened_at` the bot was offline at the fill | 8 |
| `signal_id` | string | Joins to the evaluation log | ✅ |

**Trade detail, the costs card (D25, replaces the PNG's version). Layout only; the numbers are illustrative:**
```
Costs                         Commission       $0.03
                              Swap             $0.00
                              Total            $0.03 (2% of gain)
Included in price (estimates) Spread           $0.06
                              Slippage         $0.02
```

### `orders/{order_id}`: pending limit orders, written by the bot

Strategy v1 enters with a limit order at the zone's near edge (D33). The bot writes an entry when
it places the order and **deletes** it when the order fills (it becomes a trade) or is cancelled.
So this node holds only the orders waiting right now. Home shows them under "Pending orders", and
Trades shows them at the top.

| Field | Type | Meaning | Ready |
|---|---|---|---|
| `order_id` | string | MT5 order ticket | 9 |
| `symbol` / `direction` / `digits` | string / `"BUY"`\|`"SELL"` / int | | 9 |
| `type` | `"limit"` | | 9 |
| `lot` | number | | 9 |
| `price` | number | The limit price (zone near edge) | 9 |
| `sl` / `tp` | number | As D30 | 9 |
| `zone` | object | `{timeframe, near, far}` | 9 |
| `placed_at` | ISO | | 9 |
| `expires_at` | ISO \| null | Since D43 always null: an order waits until it fills. It is cancelled only on `DAILY_LOSS` or `DRAWDOWN_HALT` | 9 |
| `expires_reason` | string | "none: waits until filled (D43)" | 9 |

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
| `order_placed` | `order_id`, `price`, `digits`, `zone` `{timeframe, near, far}`, `expires_at` | "Order placed USDJPY buy 161.120 · Limit at the zone · zone M5 161.080–161.120 · expires 19:00" (Trades) | 9 |
| `order_cancelled` | `order_id`, `price`, `digits`, `reason` | "Order cancelled AUDUSD buy 0.65040 · Entry window ended (12:00 UK)". `reason` is a sentence for people: entry window ended, zone failed (price closed beyond its far edge), news blackout began, bot stopped, guardrail halt (Trades) | 9 |
| `setup_blocked` | `blocked_by` (`news`\|`risk`), `reason`, `spread_pips` | "Skipped USDJPY · Spread 2.1 pips…" (Skipped) | ✅ (`SETUP_BLOCKED`) |
| `guardrail_on` | `code`, `reason`, `until` | "Paused 60 minutes · 4 losses in a row" (Guards) | ✅ (`GUARDRAIL`) |
| `guardrail_off` | `code` | "Daily loss limit lifted" (Guards) | ✅ (`GUARDRAIL_CLEARED`) |
| `control` | `action` (`stop`\|`start`), `source` (`app`\|`terminal`), `outcome`, `issued_at` | "Stopped from app · STOP pressed by you" (All only) | 9 (`EMERGENCY_STOP`, `APP_START`; terminal commands not pushed yet) |
| `system` | `code` (`BOT_STARTED`, `BOT_STOPPED`, `AUTOTRADING_OFF`, `LIVE_ACCOUNT_REFUSED`, `OPEN_AT_MIDNIGHT`), `reason`; `OPEN_AT_MIDNIGHT` also has `positions` (`[{ticket, symbol, direction, opened_at, bot}]`) | (All only; `OPEN_AT_MIDNIGHT` in red, also under Guards) | ✅ partly |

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
| `exit_rules` | object (D30): `{stop: "zone far edge + max(1 pip, spread)", target: "nearer of swing or opposing zone, >= 1.5R", min_rr: 1.5, min_tp_spread_ratio: 4, session_close_uk: "17:00", news_exit_min: 10}` | 7 |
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
| MOCK DATA tag | App-side: shown **only in mock mode**, gone once Firebase is connected |
| "Running · updated 12s ago" (also Stopped, Paused, Halted, "Sending stop…", "Offline since 13:37") | `bot_status.control.state`, `bot_status.heartbeat_at`, `guardrails`, the app's pending command |
| Version test card: "Version 1 test", "Trade 63 of 100", progress, "Decision at 100" | `stats.version.strategy_version`, `trades_closed`, `trades_target` |
| Net after costs / Profit factor (target) / Drawdown (limit) | `stats.version.net`, `profit_factor`, `profit_factor_target`; `guardrails.drawdown_pct`, `drawdown_limit_pct` |
| Balance, "+6.6% since start" | `bot_status.account.balance`; `stats.version.start_balance` |
| Equity, "1 open · 2 pending" | `bot_status.account.equity`, `account.open_trades`, `account.pending_orders` |
| Today: trades, won x of y, net | `stats.today` |
| Pending orders: "GBPUSD Sell limit 1.29120", zone, expires | `orders/*` (hidden when empty) |
| Entry window: "Open · UK afternoon", "New entries until 19:00 (17:00 UK)" | `bot_status.session` |
| Next news blackout | `news.calendar.next_blackout` (hidden when null) |
| **The one control** | see below |
| Offline banner | `bot_status.heartbeat_at` older than 120 s, or `bot_online == false`. Everything below it is dimmed and labelled with the heartbeat time |

**The one control:**
| State | Shows |
|---|---|
| offline (checked first) | No button (a command can't be acknowledged); "Bot offline · no controls until it reports again" |
| `guardrails.halt == true` | No button. A card names the guardrail (`blocked_code`), gives `blocked_reason`, and the resume time: `blocked_until` in local time with UTC, e.g. "Trading resumes 02:00 (00:00 UTC)"; for `DRAWDOWN_HALT` "Version 1 has ended"; for the unreadable states "No automatic resume: check the bot PC" |
| command sent, not yet acknowledged | Disabled "Sending stop…" / "Sending start…" pill, "Waiting for the bot to confirm…"; after 30 s "Not confirmed" and the button returns |
| `control.state == running` | **Stop bot** → confirm sheet over the dimmed Home → writes `{action: "stop"}` |
| `control.state == stopped`, no halt | **Start bot** → confirm sheet (owner decision 2026-12-14) → writes `{action: "start"}` |

A non-halt guardrail (`LOSS_STREAK_PAUSE`, `HOURLY_LIMIT`) shows under the control as a note with
`blocked_until`; Start/Stop work as normal.

### Trades
| Element | Source |
|---|---|
| Header: trades, avg win, avg loss | `stats.version.trades_closed`, `avg_win`, `avg_loss` |
| Profit factor (target) and "Without best trade" (must stay ≥ 1.00) | `stats.version.profit_factor`, `profit_factor_target`, `profit_factor_without_best`. **Trades screen only** (owner decision) |
| Pending orders, at the top | `orders/*`, filtered by the pair chip |
| Chips: All, Wins, Losses, then one per pair (scroll sideways) | app-side filters over `trades`; pairs = `strategy.symbols`, or the distinct `trades/*/symbol` |
| Day groups with day net | app groups closed trades of `strategy_version` by `closed_at` date and sums `net` |
| Row: "EURUSD Buy", "#63 · 14:32 · take-profit", net, "costs $0.11" | `symbol`, `direction`, `number`, `closed_at`, `exit_reason`, `net`, `costs` |
| Open trades | below pending orders, with no net yet; tap opens Trade detail |

### Trade detail
| Card | Source |
|---|---|
| Header: "Trade 63 of 100", exit tag, symbol/direction, net, "after $x costs · 13 Dec, 14:05 to 14:32" | `number`, `stats.version.trades_target`, `exit_reason`, `net`, `costs`, `opened_at`, `closed_at` |
| Prices: asked, filled, slippage, stop/target, lot | `asked_price`, `fill_price`, `slippage_pips`, `sl`, `tp`, `lot` |
| Costs (D25 layout above) | `commission`, `swap`, `costs`; `estimates.spread`, `estimates.slippage` |
| At entry: session, spread, zone, news, strategy | `entry.session`, `entry.spread_pips` / `spread_pips_at_send`, `entry.zone`, `entry.news_state`, `strategy_version`, `fingerprint` |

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
| Filters: All, Trades, Skipped, Guards | by `type`, as in the activity table. `order_placed` and `order_cancelled` count as Trades |
| Rows grouped by day, newest first | `at` |

### Status
| Element | Source |
|---|---|
| Health: overall | `health.status` and the heartbeat (offline beats healthy) |
| Heartbeat | `bot_status.heartbeat_at` |
| MT5 connected / AutoTrading | `health.mt5_connected_to_broker`, `health.terminal_autotrading_enabled` |
| Firebase connected | The **app's** own connection, `.info/connected`. The bot's connection shows in the heartbeat |
| Guardrails: daily loss, trades this hour, losses in a row, drawdown, spread cap | `guardrails.*` (value / limit) |
| Account: "••••2577 · ECN · DEMO", leverage, currency | `bot_status.account.login` (masked), `type`, `mode`, `leverage`, `currency` |
| Versions: strategy (+fingerprint), bot, data contract, app | `strategy.version`, `strategy.fingerprint`, `bot_status.bot_version`, `bot_status.contract_version`, the app's own version |
| Preview states (mock data) | App-side, **mock mode only**: a switch that cycles through every state in `src/mock.js`. Gone once Firebase is connected |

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
`start` and a string `timestamp`. Changed 2026-12-14 for D35 (per-account paths), and for
step 9: an index on `activity/at`, which the bot's daily 7-day prune queries.

---

## Owner decisions (2026-12-14), replacing the open questions

1. **Time zone:** stored in UTC, shown in the phone's local time. Session times also show UK time.
2. **Halt display:** as built in the approved screenshots. `DAILY_LOSS`, `DRAWDOWN_HALT` and the two unreadable states
   replace the button; the loss-streak pause and the hourly limit are notes.
3. **Start confirmation:** Start has a confirm sheet too.
4. **Sessions:** strategy v1's UK windows, Europe/London time (D31), via `bot_status.session` and
   `entry.session`. The agent's Sydney/Tokyo/London/New York proposal is dropped.
5. **Open trades:** shown at the top of Trades, below pending orders.
6. **Profit factor without the best trade:** on Trades only.
