"""
bot.py — Brave v4 runtime.

Owns everything around the trading pipeline (pipeline.py): MT5 and Firebase connections,
the trading universe, health checks and the main loop. The
trading decision lives in pipeline.py and strategy.py; order placement in
trade_executor.py.

The bot trades a fixed list of approved majors (config.APPROVED_PAIRS, D14 /
step 10) and evaluates each one on every closed M1 bar. Pruning is off: no
pair is disabled automatically (pair_stats.py keeps per-pair stats). The phone app monitors, and can STOP and START new
trades (control.py, D22). START never clears a guardrail halt (guardrails.py).

DEMO accounts only: the bot refuses to start, to evaluate and to send an
order on any other account type (safety.py).

Main loop:
    every second   fast status (balance/equity/positions) for the app;
                   guardrails track the day's start and the peak equity
    every 15 s     back-fill exits of closed trades → ledger, per-pair stats
    each new M1    (2 s after the bar closes) guardrail status, then the pipeline
                   on every open pair — skipped while STOPPED. A guardrail
                   block does not skip it: setups are still detected and
                   recorded as blocked (D26), RISK_CHECK refuses the trade.
    every 5 min    news for the app: today's calendar, headlines by currency
    every 10 min   health check
    every hour     re-discover the universe (new symbols, trade-mode changes)

A stop blocks new trades only. Status, health and exit reconciliation keep
running so open positions are still tracked to their close.

CLI:
    python src/bot.py                    run
    python src/bot.py --halt             stop new trades (same as STOP in the app)
    python src/bot.py --resume           start again (same as START in the app)
    python src/bot.py --pairs            per-pair performance table
    python src/bot.py --enable EURJPY    put a disabled pair back in play
    python src/bot.py --disable EURJPY   take a pair out by hand
    python src/bot.py --logout           forget the saved broker session
    python src/bot.py --export-csv       trades, setups, events → logs/accounts/<login>/export/*.csv
    python src/bot.py --cleanup-firebase delete obsolete nodes (incl. v3's mt5_config)
"""

import logging
import logging.handlers
import os
import sys
import time as time_module
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5
import firebase_admin
from firebase_admin import credentials, db

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import (  # noqa: E402
    APPROVED_PAIRS,
    FIREBASE_CREDENTIALS,
    FIREBASE_DATABASE_URL,
    LOG_DIR,
    LOT_SIZE,
    MAX_OPEN_TOTAL,
    MT5_LOGIN,
    MT5_PASSWORD,
    MT5_SERVER,
    OBSERVE_ONLY,
    RISK_PER_TRADE_PCT,
    SYMBOLS,
    USER_ID,
    ConfigError,
    validate_config,
)
import control  # noqa: E402
import credentials as mt5_credentials  # noqa: E402
import news_fetcher  # noqa: E402
import news_filter  # noqa: E402
from pipeline import STRATEGY_TAG, run_pipeline  # noqa: E402
import activity  # noqa: E402
import exits  # noqa: E402
import orders as orders_module  # noqa: E402
import publisher as pub  # noqa: E402
import version as version_module  # noqa: E402
from ledger import Ledger, close_from_deals, today_stats, version_stats  # noqa: E402
import sessions  # noqa: E402
from servertime import clock_matches, to_server_epoch, to_utc  # noqa: E402
from trade_executor import MAGIC_NUMBER, close_position  # noqa: E402
from guardrails import HALT_CODES, Guardrails, day_start_from_mt5, limits_dict  # noqa: E402
from news_filter import NewsFilter  # noqa: E402
from pair_stats import PairBook  # noqa: E402
from safety import LiveAccountError, account_mode, account_type, entry_refusal, require_demo  # noqa: E402
from strategy import STRATEGY_VERSION, Strategy  # noqa: E402
import strategy as strategy_module  # noqa: E402
import instance_lock  # noqa: E402
from trade_logger import list_open_fills, log_event, update_row, update_trade_outcome  # noqa: E402

BOT_VERSION = "Brave v4.0"

# Firebase nodes the v3 app used for trading from the phone. v4 never reads
# them; --cleanup-firebase removes them (mt5_config held a plaintext password).
# news_analysis held DeepSeek verdicts, removed in D24; `news` replaces it.
OBSOLETE_FIREBASE_NODES = ("pending_signals", "brave_config", "bot_config", "mt5_config",
                           "news_analysis",
                           # v3 leftovers still found 2026-12-14 after the first cleanup
                           "sentiment", "trades",
                           # D35: v4 nodes that used to sit directly under users/<uid>;
                           # they now live under users/<uid>/accounts/<MT5_LOGIN>.
                           "bot_status", "commands", "health", "alerts", "news",
                           "market_status", "pair_performance", "strategy")


# Pre-contract nodes that step 9 stopped writing under the account path.
OBSOLETE_ACCOUNT_NODES = ("alerts", "market_status", "pair_performance")


def cleanup_obsolete_nodes(ref) -> list[str]:
    """
    Delete the obsolete nodes that exist; report each one. "Deleted" only for a
    node that was there (a shallow read, so no node is downloaded whole).
    """
    paths = ([(f"users/{USER_ID}/{n}", f"users/<uid>/{n}") for n in OBSOLETE_FIREBASE_NODES]
             + [(f"{firebase_base()}/{n}", f"users/<uid>/accounts/{MT5_LOGIN}/{n}")
                for n in OBSOLETE_ACCOUNT_NODES])
    lines = []
    for path, shown in paths:
        node = ref(path)
        if node.get(shallow=True) is None:
            lines.append(f"Not present: {shown}")
            continue
        node.delete()
        lines.append(f"Deleted {shown}")
    return lines


def firebase_base() -> str:
    """D35: every node the bot writes or reads lives under the account's own path."""
    return f"users/{USER_ID}/accounts/{MT5_LOGIN}"

# ── Logging — rotating daily, keep 7 days ─────────────────────────────
os.makedirs(LOG_DIR, exist_ok=True)
_log_handler = logging.handlers.TimedRotatingFileHandler(
    filename=os.path.join(LOG_DIR, "brave_bot.log"),
    when="midnight",
    backupCount=7,
    encoding="utf-8",
)
_log_handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))

_console = logging.StreamHandler()
_console.setLevel(logging.INFO)
_console.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))

# Attached to the root logger directly: basicConfig() silently does nothing if
# anything imported earlier already configured logging, which would leave the
# bot with no log file (owner, 2026-12-14: the file must always be written).
_root = logging.getLogger()
_root.setLevel(logging.INFO)
for _h in (_log_handler, _console):
    _root.addHandler(_h)
log = logging.getLogger(__name__)
log.info(f"Log file: {_log_handler.baseFilename} (rotates at midnight, 7 days kept)")


def _find_symbol(pair: str):
    """The broker's symbol for a pair: exact name, else the one symbol with those currencies."""
    info = mt5.symbol_info(pair)
    if info is not None:
        return info
    matches = [s for s in (mt5.symbols_get(f"*{pair}*") or ())
               if f"{s.currency_base}{s.currency_profit}" == pair]
    return matches[0] if len(matches) == 1 else None


class BaselineOnEcnRefused(RuntimeError):
    """The 1.0-baseline strategy must never trade on the ECN account."""


class BraveBot:
    BAR_SECONDS            = 60     # M1 — the execution timeframe
    BAR_CLOSE_DELAY        = 2      # seconds after the bar closes before evaluating
    HEALTH_CHECK_INTERVAL  = 60     # contract: health every 60 s
    HEARTBEAT_INTERVAL     = 10     # contract: bot_status every 10 s
    UNIVERSE_REFRESH       = 3600
    MARKET_CACHE_SECONDS   = 60
    MT5_RETRY_ATTEMPTS     = 3
    RECONCILE_INTERVAL     = 15
    CONTROL_RELOAD         = 5      # seconds between re-reads of control.json (CLI --halt/--resume)
    NEWS_PUBLISH_INTERVAL  = 300    # matches the Finnhub and calendar caches

    def __init__(self):
        # One bot per account: refuse before touching Firebase, MT5 or any file
        self._instance_lock = instance_lock.acquire(Path(LOG_DIR) / "bot.lock")
        # firebase_enabled MUST be set first — the Firebase listener thread
        # can fire before __init__ completes and call _update_status.
        self.firebase_enabled     = False
        self._stopping            = False
        self._command_listener    = None
        self.publisher            = None
        self._status_local: dict  = {}       # what bot_status is built from (step 9)
        self._force_status        = True     # publish bot_status at the next tick
        self._last_heartbeat      = 0.0
        self.last_cycle_at        = None
        # Halt state lives in logs/control.json, not in Firebase: the bot's own
        # shutdown write must never be mistaken for the operator's intent.
        self.halted               = control.is_halted()
        self._control_checked_at  = time_module.time()
        self._guard_code          = None   # last guardrail block seen, to alert on changes only
        self._last_news_publish   = 0.0
        self.last_health_check    = datetime.now()
        self.last_market_check    = None
        self.last_universe_check  = 0.0
        self.market_status_cache  = {}
        self.universe: list[str]  = []
        self._mt5_credentials     = None
        self._last_health         = None
        self._last_reconcile_at   = 0.0

        self.news_filter = NewsFilter()
        self.pairs       = PairBook()
        self.guardrails  = Guardrails(STRATEGY_TAG, day_start=day_start_from_mt5)
        self.ledger      = Ledger()
        self.orders      = orders_module.OrderBook(mt5, on_fill=self._on_limit_fill, magic=MAGIC_NUMBER)
        self.exits       = exits.ExitManager(mt5, close_position, self.news_filter.next_event_time,
                                             MAGIC_NUMBER)

        log.info("=" * 60)
        log.info(f"INITIALIZING {BOT_VERSION} — strategy {Strategy.NAME} {Strategy.VERSION}")
        log.info("=" * 60)

        for warning in validate_config():
            log.warning(f"Config: {warning}")

        self.firebase_enabled = self._init_firebase()
        if not self.firebase_enabled:
            log.warning("Firebase disabled — running in LOCAL MODE (no app monitoring)")

        if not self._init_mt5():
            raise RuntimeError("MT5 initialization failed — see log for details")

        self._register_version(mt5.account_info())
        if OBSERVE_ONLY:
            log.warning("OBSERVE-ONLY: exits, order management and publishing run; no strategy is "
                        "called and no new orders are sent (OBSERVE_ONLY=false to trade)")

        self._refresh_universe(force=True)
        self._check_server_clock()
        log.info("Brave bot ready")

    # ═══════════════════════════════════════════════════════════════
    # BROKER CREDENTIALS
    # ═══════════════════════════════════════════════════════════════

    def _resolve_mt5_credentials(self) -> tuple[int, str, str, str]:
        """
        Broker credentials, resolved once per process and cached.

        A mid-run reconnect must reuse the same account — silently switching
        brokers while positions are open would leave them unmonitored.
        """
        if self._mt5_credentials is None:
            self._mt5_credentials = self._read_mt5_credentials()
        return self._mt5_credentials

    def _read_mt5_credentials(self) -> tuple[int, str, str, str]:
        """Environment, then saved session, then terminal prompt. Never Firebase."""
        from_env = mt5_credentials.env_credentials()
        if from_env is not None:
            return from_env

        saved = mt5_credentials.load_session()
        if saved is not None:
            creds, expires_at = saved
            log.info(
                "Using saved broker session (expires "
                f"{datetime.fromtimestamp(expires_at).strftime('%Y-%m-%d %H:%M')}) "
                "— run with --logout to clear it"
            )
            return creds

        if mt5_credentials.can_prompt():
            return mt5_credentials.prompt_credentials(
                default_login=MT5_LOGIN,
                default_server=MT5_SERVER,
            )

        # Headless with nothing configured: the empty password fails closed
        return MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, "local configuration"

    def _init_mt5(self) -> bool:
        """Connect to MT5, retrying briefly — the terminal is often still booting."""
        login, password, server, source = self._resolve_mt5_credentials()
        if login <= 0 or not password or not server:
            log.error(
                f"Broker credentials incomplete (source: {source}) — set MT5_LOGIN, "
                "MT5_PASSWORD and MT5_SERVER, or run the bot from a terminal so it can prompt"
            )
            return False

        log.info(f"MT5 credentials source: {source} | Login: {login} | Server: {server}")

        login_rejected = False
        for attempt in range(1, self.MT5_RETRY_ATTEMPTS + 1):
            try:
                if not mt5.initialize():
                    log.error(f"MT5 initialize failed (attempt {attempt}): {mt5.last_error()}")
                elif not mt5.login(login, password=password, server=server):
                    log.error(f"MT5 login failed (attempt {attempt}): {mt5.last_error()}")
                    login_rejected = True
                    mt5.shutdown()
                else:
                    info = mt5.account_info()
                    if info is None:
                        log.error(f"MT5 connected but account info unavailable (attempt {attempt})")
                    else:
                        log.info(
                            f"MT5 connected — Account: {info.login} "
                            f"({account_mode(info)}) | Balance: ${info.balance:.2f}"
                        )
                        try:
                            require_demo(info)
                        except LiveAccountError:
                            # Not a retryable failure: disconnect and stop for good
                            mt5.shutdown()
                            raise
                        if not info.trade_allowed:
                            log.warning("Account reports trading NOT allowed — orders will be rejected")
                        return True
            except LiveAccountError:
                raise
            except Exception as e:
                log.error(f"MT5 connection error (attempt {attempt}): {e}")

            if attempt < self.MT5_RETRY_ATTEMPTS:
                time_module.sleep(5)

        if (login_rejected and source == mt5_credentials.SESSION_SOURCE
                and mt5_credentials.clear_session()):
            # A changed broker password would otherwise fail every restart
            # until expiry; dropping the session brings the prompt back.
            log.warning("Saved broker session did not log in — cleared; you will be prompted next run")
        return False

    def _reconnect_mt5(self) -> bool:
        log.warning("MT5 connection lost — attempting to reconnect...")
        try:
            mt5.shutdown()
        except Exception:
            pass
        return self._init_mt5()

    # ═══════════════════════════════════════════════════════════════
    # FIREBASE
    # ═══════════════════════════════════════════════════════════════

    def _init_firebase(self) -> bool:
        if not os.path.exists(FIREBASE_CREDENTIALS):
            log.error(f"Firebase credentials '{FIREBASE_CREDENTIALS}' not found")
            return False

        try:
            if not firebase_admin._apps:
                cred = credentials.Certificate(FIREBASE_CREDENTIALS)
                firebase_admin.initialize_app(cred, {"databaseURL": FIREBASE_DATABASE_URL})

            base = firebase_base()
            self.command_ref = db.reference(f"{base}/commands")
            self.publisher   = pub.Publisher(lambda node: db.reference(f"{base}/{node}"))
            db.reference(f"{base}/bot_status").get()   # connection test — fails fast on a bad URL/key

            # The listener replays the current `commands` value on attach;
            # control.handle_app_command ignores commands older than the last one handled.
            self._command_listener = self.command_ref.listen(self._handle_command)

            log.info("Firebase connected — command listener active")
            return True

        except Exception as e:
            log.error(f"Firebase init failed: {e}")
            traceback.print_exc()
            return False

    def _handle_command(self, event) -> None:
        """STOP / START from the app (D22). START clears only the manual stop."""
        if self._stopping:
            return      # shutting down: the next bot handles commands
        try:
            command = event.data if isinstance(event.data, dict) else {}
            outcome = control.handle_app_command(event.data)
            if outcome == "halted":
                log.warning("STOP from app — no new orders. Pending orders stay at the broker (D43); open trades keep their stop and target.")
            elif outcome == "started":
                still = self._guard_code if self._guard_code in HALT_CODES else None
                log.warning("START from app — trading resumes at the next bar." if not still else
                            f"START from app accepted, but the {still} guardrail still blocks new trades.")
            elif outcome == "ignored_stale":
                log.info("App command predates the last command handled — ignored")
            if outcome in ("halted", "started", "already_halted", "already_running"):
                activity.emit("control", action=command.get("action"), source="app", outcome=outcome,
                              issued_at=command.get("timestamp"))
            self._apply_control_state(force=True, from_app=True)
        except Exception as e:
            log.error(f"Error handling command: {e}")

    def _apply_control_state(self, force: bool = False, from_app: bool = False) -> None:
        """Re-read control.json (CLI --halt/--resume reach a running bot) and publish it."""
        now_ts = time_module.time()
        if not force and now_ts - self._control_checked_at < self.CONTROL_RELOAD:
            return
        self._control_checked_at = now_ts
        state  = control.load()
        halted = bool(state.get("halted"))
        if halted != self.halted or force:
            if halted != self.halted:
                log.warning(f"STOPPED — {state.get('reason', '')}" if halted
                            else "Stop cleared — trading resumes at the next bar")
                if not from_app:     # --halt / --resume on the PC
                    activity.emit("control", action="stop" if halted else "start", source="terminal",
                                  outcome="halted" if halted else "started")
            self.halted = halted
            self._force_status = True
            self._update_status({
                "is_running":  not halted,
                "halted":      halted,
                "halt_reason": state.get("reason") if halted else None,
                "halted_at":   state.get("halted_at") if halted else None,
            })

    # ═══════════════════════════════════════════════════════════════
    # UNIVERSE — every forex pair the account can trade
    # ═══════════════════════════════════════════════════════════════

    def _refresh_universe(self, force: bool = False) -> None:
        if not force and time_module.time() - self.last_universe_check < self.UNIVERSE_REFRESH:
            return
        self.last_universe_check = time_module.time()

        try:
            universe = self._discover_symbols()
        except Exception as e:
            log.error(f"Universe discovery failed: {e}")
            return
        if not universe:
            log.error("No tradable forex symbols found on this account")
            return

        if universe != self.universe:
            log.info(f"Universe: {len(universe)} symbols — {', '.join(universe)}")
        self.universe = universe
        self.pairs.reload()
        self.pairs.sync_universe(universe)
        self.pairs.refresh()
        self._publish_pair_performance()

        unmapped = news_filter.unmapped_symbols(universe)
        if unmapped:
            log.warning(
                f"News filter has no currency mapping for {', '.join(unmapped)} — "
                "these symbols will not trade"
            )

    def _discover_symbols(self) -> list[str]:
        """
        The configured SYMBOLS (approved majors only, checked by validate_config),
        minus anything not tradable. A broker name with a suffix (EURUSD.r) is
        found by its base/profit currencies; it must still be the approved pair.
        Each symbol is registered with the news filter by its real currencies.
        """
        candidates, missing = [], []
        for name in SYMBOLS:
            info = _find_symbol(name)
            if info is None:
                missing.append(name)
            else:
                candidates.append(info)
        if missing:
            log.warning(f"Configured symbols not on this account: {', '.join(missing)}")

        universe = []
        for info in candidates:
            if f"{info.currency_base}{info.currency_profit}" not in APPROVED_PAIRS:
                log.error(f"{info.name} is {info.currency_base}{info.currency_profit}, not an approved pair — skipped")
                continue
            if info.trade_mode != mt5.SYMBOL_TRADE_MODE_FULL:
                continue
            if not info.visible and not mt5.symbol_select(info.name, True):
                continue  # Not in Market Watch and can't be added — no rates
            base, quote = info.currency_base, info.currency_profit
            news_filter.register_symbol(info.name, [base, quote])
            universe.append(info.name)
        return sorted(universe)

    # ═══════════════════════════════════════════════════════════════
    # MARKET STATUS
    # ═══════════════════════════════════════════════════════════════

    def _refresh_market_status(self, force: bool = False) -> dict:
        now = datetime.now()
        stale = (self.last_market_check is None
                 or (now - self.last_market_check).total_seconds() >= self.MARKET_CACHE_SECONDS)
        if not (force or stale):
            return self.market_status_cache

        status = {}
        for symbol in self.universe:
            try:
                info = mt5.symbol_info(symbol)
                if info is None:
                    status[symbol] = "UNAVAILABLE"
                elif info.trade_mode == mt5.SYMBOL_TRADE_MODE_FULL:
                    tick = mt5.symbol_info_tick(symbol)
                    # tick.time is server time (New York + 7 h), not UTC
                    fresh = tick and (to_server_epoch(datetime.now(timezone.utc)) - tick.time) < 300
                    status[symbol] = "OPEN" if fresh else "CLOSED"
                else:
                    status[symbol] = "CLOSED"
            except Exception as e:
                log.debug(f"[{symbol}] Market status check failed: {e}")
                status[symbol] = "UNAVAILABLE"

        self.market_status_cache = status
        self.last_market_check   = now

        return status

    def _open_markets(self) -> list[str]:
        return [s for s, v in self._refresh_market_status().items() if v == "OPEN"]

    # ═══════════════════════════════════════════════════════════════
    # HEALTH CHECK
    # ═══════════════════════════════════════════════════════════════

    def _health_check(self) -> bool:
        health: dict = {
            "timestamp":                    datetime.now(timezone.utc).isoformat(),
            "mt5_connected":                False,
            "firebase_connected":           False,
            "account_trade_allowed":        False,
            "terminal_autotrading_enabled": False,
            "account_mode":                 "UNKNOWN",
            "universe_size":                len(self.universe),
            "active_pairs":                 sum(self.pairs.is_active(s) for s in self.universe),
            "bot_version":                  BOT_VERSION,
            "status":                       "UNKNOWN",
        }

        try:
            terminal = mt5.terminal_info()
            if not terminal and self._reconnect_mt5():
                terminal = mt5.terminal_info()
            if terminal:
                health["mt5_connected"]                = True
                health["mt5_connected_to_broker"]      = terminal.connected
                health["terminal_autotrading_enabled"] = bool(terminal.trade_allowed)
            else:
                log.error("Health check: MT5 unreachable and reconnect failed")

            if self.firebase_enabled:
                try:
                    db.reference(f"{firebase_base()}/health").get()
                    health["firebase_connected"] = True
                except Exception as e:
                    log.warning(f"Health check: Firebase unreachable — {e}")

            account = mt5.account_info()
            if account:
                health["account_trade_allowed"] = account.trade_allowed
                health["account_mode"] = account_mode(account)
                health["balance"] = account.balance
                health["equity"]  = account.equity
        except LiveAccountError:
            raise   # a reconnect landed on a non-demo account — stop the bot
        except Exception as e:
            log.error(f"Health check error: {e}")

        health["halted"] = self.halted
        healthy = all((health["mt5_connected"], health["account_trade_allowed"],
                       health["terminal_autotrading_enabled"],
                       health["account_mode"] == "DEMO",
                       health["firebase_connected"] or not self.firebase_enabled))
        health["status"] = "HEALTHY" if healthy else "DEGRADED"
        log.info("Health check PASSED" if healthy else "Health check DEGRADED — review logs")
        if not health["terminal_autotrading_enabled"]:
            log.warning("MT5 terminal AutoTrading is OFF (toolbar toggle) — orders will be rejected")

        prev = self._last_health or {}
        if prev.get("terminal_autotrading_enabled") is True and not health["terminal_autotrading_enabled"]:
            self._push_alert({
                "alert_type": "AUTOTRADING_DISABLED",
                "symbol":     "SYSTEM",
                "error":      "MT5 AutoTrading disabled at terminal — no trades will execute until re-enabled.",
            })

        if self.firebase_enabled:
            try:
                self.publisher.set("health", pub.health_node(health, datetime.now(timezone.utc)))
            except Exception as e:
                log.debug(f"Failed to push health: {e}")

        self._last_health = health
        self.last_health_check = datetime.now()
        return healthy

    # ═══════════════════════════════════════════════════════════════
    # EVALUATION CYCLE — once per closed M1 bar
    # ═══════════════════════════════════════════════════════════════

    def _run_cycle(self) -> None:
        # The account can be switched in the terminal while the bot runs.
        # LiveAccountError propagates out of run() and stops the process.
        require_demo(mt5.account_info())

        if OBSERVE_ONLY:
            # Observe-only: exits, orders and publishing run in _tick; no strategy is called
            self._update_status({"trading_active": False})
            return

        if not sessions.in_entry_window(datetime.now(timezone.utc)):
            # D31: no new entries outside 08:00–12:00 / 13:00–17:00 UK
            self._update_status({"trading_active": False})
            return

        open_markets = self._open_markets()
        if not open_markets:
            self._update_status({"trading_active": False, "paused_reason": None})
            return

        config = {
            "lot_size":       LOT_SIZE,
            "max_open_total": MAX_OPEN_TOTAL,
        }
        firebase_refs = {}

        self.pairs.reload()
        started = time_module.time()
        signals = executed = blocked = 0

        for symbol in open_markets:
            try:
                result = run_pipeline(symbol, config, firebase_refs, orders=self.orders,
                                         pair_status=self.pairs.status(symbol),
                                         news_filter=self.news_filter,
                                         guardrails=self.guardrails)
                if result.get("signal"):
                    signals += 1
                    if result.get("executed"):
                        executed += 1
                        if (result["signal"].get("order_type") != "limit"
                                and result.get("send_result")):
                            self._record_market_fill(symbol, result)
                    elif not result.get("risk_ok"):
                        blocked += 1
            except Exception as e:
                log.error(f"[{symbol}] Error during evaluation: {e}")
                traceback.print_exc()

        elapsed = time_module.time() - started
        log.info(
            f"Cycle: {len(open_markets)} pairs in {elapsed:.1f}s — {signals} signal(s), "
            f"{executed} executed, {blocked} blocked"
        )
        if elapsed > self.BAR_SECONDS * 0.5:
            log.warning("Cycle took over half a bar — entries are executing late; "
                        "consider restricting SYMBOLS")

        account = mt5.account_info()
        self._update_status({
            "trading_active":   self._guard_code is None,
            "open_markets":     len(open_markets),
            "last_cycle_at":    datetime.now(timezone.utc).isoformat(),
            "last_cycle_secs":  round(elapsed, 2),
            "balance":          account.balance if account else None,
            "equity":           account.equity  if account else None,
            "profit":           account.profit  if account else None,
            "open_positions":   self._count_positions(),
        })

    def _watch_guardrails(self) -> None:
        """
        Publish the guardrail counters and record changes in what blocks trading.
        Runs every bar, stopped or not. The trade itself is refused in RISK_CHECK.
        """
        account = mt5.account_info()
        if account is None:
            return
        status  = self.guardrails.status(account)
        code    = status["blocked_code"]
        if code != self._guard_code:
            if code:
                reason = status["blocked_reason"]
                log.warning(f"GUARDRAIL {code}: {reason}")
                log_event("guardrail", code, "bot", "triggered", reason)
                self._push_alert({"alert_type": "GUARDRAIL", "symbol": "SYSTEM",
                                  "code": code, "error": reason, "until": status.get("blocked_until")})
            if self._guard_code:
                log.info(f"Guardrail {self._guard_code} cleared")
                log_event("guardrail", self._guard_code, "bot", "cleared")
                if not code:
                    self._push_alert({"alert_type": "GUARDRAIL_CLEARED", "symbol": "SYSTEM",
                                      "code": self._guard_code})
            self._guard_code = code
            self._force_status = True
        self._update_status({"paused_reason": code})

    def _manage_orders(self) -> None:
        try:
            for ev in self.orders.manage(guard_code=self._guard_code):
                if ev.get("type") == "order_cancelled":
                    update_row(ev["order_id"], outcome="ORDER_CANCELLED", risk_check_result=ev["reason"])
        except LiveAccountError:
            raise
        except Exception as e:
            log.error(f"Order manager error: {e}")

    def _run_exits(self) -> None:
        try:
            for done in self.exits.run():
                log_event("exit", done["reason"], "bot", "closed",
                          f"{done['symbol']} #{done['ticket']} {done['direction']} @ {done['price']}")
        except LiveAccountError:
            raise
        except Exception as e:
            log.error(f"Exit manager error: {e}")

    def _register_version(self, account) -> None:
        """Refuse 1.0-baseline on ECN; register the strategy version unless observe-only."""
        refusal = entry_refusal(account, STRATEGY_VERSION, OBSERVE_ONLY) if account else None
        if refusal and not OBSERVE_ONLY:
            raise BaselineOnEcnRefused(f"{refusal}. Set OBSERVE_ONLY=true in .env, or deploy strategy v1.")

        # D18: a version's rules may not change without a new STRATEGY_VERSION.
        # Observe-only trades nothing, so no version is registered (owner, 2026-12-14):
        # a version's start balance and first start are set by its first trading run.
        self.fingerprint = version_module.fingerprint()
        if OBSERVE_ONLY:
            self.version_info = {"start_balance": None, "first_start": None, "registered": False}
            log.info(f"Strategy {STRATEGY_VERSION} fingerprint {self.fingerprint} — not registered "
                     "(observe-only)")
        else:
            self.version_info = version_module.register(STRATEGY_VERSION,
                                                        account.balance if account else 0.0,
                                                        fp=self.fingerprint)
            log.info(f"Strategy {STRATEGY_VERSION} fingerprint {self.fingerprint} "
                     f"(first started {self.version_info['first_start']})")

    def _check_server_clock(self) -> None:
        """servertime assumes server time = New York + 7 h; warn if a fresh tick disagrees."""
        now = datetime.now(timezone.utc)
        for symbol in list(self.universe)[:3]:
            tick = mt5.symbol_info_tick(symbol)
            if tick is None or not getattr(tick, "time", 0):
                continue
            if clock_matches(int(tick.time), now):
                log.info(f"Server clock fits New York + 7 h ({symbol} tick)")
            elif sessions.holding_allowed(now) or now.weekday() < 5 and 1 <= now.hour <= 20:
                log.warning(f"SERVER CLOCK: {symbol} tick time does not fit New York + 7 h "
                            f"(off by {(int(tick.time) - int(now.timestamp())) / 3600:+.1f} h from UTC). "
                            "Deal and position times may be converted wrongly — check servertime.py")
            return

    def _check_midnight(self) -> None:
        try:
            positions = mt5.positions_get()
            if positions is None:
                return       # unreadable: try again next tick, do not mark the day checked
            exits.check_midnight(positions, datetime.now(timezone.utc), MAGIC_NUMBER, activity.emit)
        except Exception as e:
            log.error(f"Midnight check error: {e}")

    def _observe_equity(self) -> None:
        """Every tick: day start and peak equity. A new drawdown halt is reported at once."""
        try:
            account = mt5.account_info()
        except Exception:
            return
        if account is None:
            return
        if self.guardrails.observe(account):
            self._watch_guardrails()

    # ═══════════════════════════════════════════════════════════════
    # CLOSED TRADES → PAIR PERFORMANCE
    # ═══════════════════════════════════════════════════════════════

    def _reconcile_closed_trades(self) -> None:
        now_ts = time_module.time()
        if now_ts - self._last_reconcile_at < self.RECONCILE_INTERVAL:
            return
        self._last_reconcile_at = now_ts
        try:
            if self._backfill_closed_fills():
                self.pairs.reload()
                self.pairs.refresh()
                self._publish_pair_performance()
        except Exception as e:
            log.debug(f"Reconcile failed: {e}")

    # ── Trade ledger (step 8) ─────────────────────────────────────────
    def _open_in_ledger(self, symbol: str, ticket, direction: str, asked: float, fill: float,
                        lot: float, sl: float, tp: float, spread_signal, spread_send, news_state: str,
                        opened_at: str, zone=None, order_id=None, signal_id: str = "",
                        at_fill: dict | None = None) -> dict | None:
        info = mt5.symbol_info(symbol)
        if info is None:
            log.error(f"[ledger] {symbol} #{ticket}: no symbol info — trade not recorded in trades.json")
            return None
        trade = self.ledger.open_trade(
            trade_id=ticket, version=STRATEGY_VERSION, fingerprint=self.fingerprint, symbol=symbol,
            direction=direction, digits=info.digits, point=info.point, lot=lot, opened_at=opened_at,
            asked_price=asked, fill_price=fill, sl=sl, tp=tp,
            tick_value=info.trade_tick_value, tick_size=info.trade_tick_size,
            spread_pips=spread_signal, spread_pips_at_send=spread_send,
            session=sessions.session_label(datetime.fromisoformat(opened_at)), news_state=news_state, zone=zone,
            order_id=order_id, signal_id=signal_id, at_fill=at_fill)
        activity.emit("trade_opened", symbol=symbol, direction=direction, trade_id=str(ticket),
                      trade_number=trade["number"], lot=lot, asked_price=asked, fill_price=fill,
                      spread_pips=spread_signal)
        return trade

    def _record_market_fill(self, symbol: str, result: dict) -> None:
        sent, signal = result["send_result"], result["signal"]
        self._open_in_ledger(symbol, sent["ticket"], signal["direction"], sent.get("asked") or sent["price"],
                             sent["price"], sent["lot"], sent["sl"], sent["tp"], result.get("spread_pips"),
                             sent.get("spread_pips_at_send"), result.get("news_state", ""),
                             datetime.now(timezone.utc).isoformat(), signal_id=signal.get("signal_id", ""))

    def _on_limit_fill(self, order: dict, position) -> None:
        """A pending limit filled: trade log row → EXECUTED, and the trade enters the ledger."""
        opened = to_utc(position.time).isoformat()          # MT5 position time is server time
        update_row(order["order_id"], outcome="EXECUTED", entry=position.price_open, timestamp=opened)
        sig = order.get("signal") or {}
        self._open_in_ledger(order["symbol"], position.ticket, order["direction"], order["price"],
                             float(position.price_open), float(position.volume), order["sl"], order["tp"],
                             sig.get("spread_pips"), sig.get("spread_pips_at_send"),
                             sig.get("news_state", "CLEAR"), opened, zone=order.get("zone"),
                             order_id=order["order_id"], signal_id=sig.get("signal_id", ""),
                             at_fill=self._fill_conditions(order["symbol"], order["direction"]))

    def _fill_conditions(self, symbol: str, direction: str) -> dict:
        """
        D43: nothing cancels a pending order for trend or news any more; instead the
        trade records both as they are when the bot sees the fill. `checked_at` is
        that moment: if the bot was offline when the order filled, compare it with
        `opened_at` before reading these values.
        """
        try:
            trend = strategy_module.trend_of(symbol)
        except Exception as e:
            log.warning(f"[{symbol}] trend at fill not read: {e}")
            trend = orders_module.TREND_UNKNOWN
        try:
            news_state, news_reason = self.news_filter.blackout_status(symbol)
        except Exception as e:
            news_state, news_reason = "CALENDAR_DOWN", f"News check failed: {e}"
        return {"checked_at": datetime.now(timezone.utc).isoformat(),
                "trend": trend or "NONE",
                "trend_agrees": orders_module.trend_agrees(direction, trend),
                "news_state": news_state, "news_reason": news_reason or None}

    def _backfill_closed_fills(self) -> int:
        """
        Close trades whose position is gone, from ALL their MT5 deals (D25: commission on
        the opening and closing deals, swap, fee). Returns how many closed.
        """
        open_ids = {t["trade_id"] for t in self.ledger.open_trades()}
        open_ids |= {f["ticket"] for f in list_open_fills() if f["ticket"].isdigit()}
        if not open_ids:
            return 0
        still_open = {str(p.ticket) for p in (mt5.positions_get() or ()) if getattr(p, "ticket", None)}
        bot_closes = exits.load_exits()
        closed = 0
        for tid in sorted(open_ids - still_open):
            deals = mt5.history_deals_get(position=int(tid))
            totals = close_from_deals(deals)
            if totals is None:
                continue                    # history not synced yet; next pass
            reason = exits.classify_close(totals["deal_reason"], (bot_closes.get(tid) or {}).get("reason"))
            trade = self.ledger.close_trade(tid, totals, reason)
            row = update_trade_outcome(tid, exit_price=totals["exit_price"], exit_reason=reason,
                                       pnl=f"{totals['net']:.2f}", exit_time=totals["closed_at"])
            if trade is None and row is None:
                continue
            closed += 1
            symbol = (trade or row).get("symbol", "")
            log.info(f"[reconcile] {symbol} #{tid} closed — {reason} @ {totals['exit_price']} "
                     f"net {totals['net']:+.2f} (costs {totals['costs']:.2f})")
            activity.emit("trade_closed", now=datetime.fromisoformat(totals["closed_at"]),
                          symbol=symbol, direction=(trade or row).get("direction", ""), trade_id=tid,
                          trade_number=(trade or {}).get("number"), exit_reason=reason,
                          net=totals["net"], costs=totals["costs"])
        return closed

    def _publish_pair_performance(self) -> None:
        """pair_performance is not in the contract (removed nodes); per-pair results come from trades."""
        return

    def _publish_news(self, force: bool = False) -> None:
        """Today's high-impact events and headlines by currency, for the app (D24)."""
        if not self.firebase_enabled:
            return
        now_ts = time_module.time()
        if not force and now_ts - self._last_news_publish < self.NEWS_PUBLISH_INTERVAL:
            return
        self._last_news_publish = now_ts
        try:
            currencies = sorted({c for s in self.universe
                                 for c in news_filter.SYMBOL_CURRENCIES.get(s.upper(), [])})
            headlines, feed_ok = news_fetcher.headlines_by_currency(currencies)
            self.publisher.set("news", pub.news_node(
                calendar_ok=self.news_filter.calendar_ok,
                events_today=self.news_filter.high_impact_today(currencies),
                next_blackout=self.news_filter.next_blackout(currencies),
                pause_before_min=news_filter.PAUSE_BEFORE_MIN,
                pause_after_min=news_filter.PAUSE_AFTER_MIN,
                headlines_ok=feed_ok, by_currency=headlines, now=datetime.now(timezone.utc)))
        except Exception as e:
            log.debug(f"Failed to publish news: {e}")

    def _update_fast_status(self) -> None:
        """Step 9: every tick push new activity; every 10 s (or on a control change) the rest."""
        if not self.firebase_enabled or self.publisher is None:
            return
        now = datetime.now(timezone.utc)
        try:
            self.publisher.flush_activity()
            self.publisher.prune_activity(now)
        except Exception as e:
            log.debug(f"Activity publish failed (will retry): {e}")
        now_ts = time_module.time()
        if not self._force_status and now_ts - self._last_heartbeat < self.HEARTBEAT_INTERVAL:
            return
        self._last_heartbeat, self._force_status = now_ts, False
        try:
            self._publish_state(now)
        except Exception as e:
            log.debug(f"State publish failed (will retry): {e}")

    def _publish_state(self, now: datetime, online: bool = True) -> None:
        account = mt5.account_info()
        positions = mt5.positions_get() or ()
        session = sessions.session_status(now)
        # Refreshed here too: in observe-only (and outside the UK windows) no entry cycle runs,
        # and the cycle was the only caller, so markets_open stayed 0 (first ECN run, 2026-12-14)
        markets_open = sum(v == "OPEN" for v in self._refresh_market_status().values())
        acct = None
        if account is not None:
            acct = pub.account_node(account, MT5_LOGIN, getattr(account, "server", MT5_SERVER),
                                    account_type(getattr(account, "server", MT5_SERVER)),
                                    account_mode(account), len(positions), len(self.orders.orders))
        trading = (online and not OBSERVE_ONLY and not self.halted and not self._guard_code
                   and markets_open > 0 and session["open"])
        self.publisher.set("bot_status", pub.bot_status_node(
            online=online, bot_version=BOT_VERSION, observe_only=OBSERVE_ONLY, control_state=control.load(),
            trading_active=trading, markets_open=markets_open, session=session, account=acct,
            last_cycle_at=self._status_local.get("last_cycle_at")), force=True)
        if account is not None:
            self.publisher.set("guardrails", pub.guardrails_node(self.guardrails.status(account, now), now))
        trades = self.ledger.all()
        v = self.version_info
        halted_version = bool(self.guardrails._version().get("halted"))
        self.publisher.set("stats", {
            "version": version_stats(trades, STRATEGY_VERSION, self.fingerprint, v["start_balance"],
                                     v["first_start"], halted=halted_version),
            "today": today_stats(trades, now)})
        self.publisher.set("trades", {t["trade_id"]: self.ledger.public(t) for t in trades})
        self.publisher.set("orders", self.orders.public())

    def _publish_strategy(self) -> None:
        if not self.firebase_enabled or self.publisher is None:
            return
        try:
            self.publisher.set("strategy", pub.strategy_node(
                Strategy.describe(), self.fingerprint, version_module.exit_rules(),
                {"risk_per_trade_pct": RISK_PER_TRADE_PCT,
                 "max_open_total": MAX_OPEN_TOTAL, **limits_dict(self.guardrails.limits)},
                list(self.universe)))
        except Exception as e:
            log.debug(f"Strategy publish failed: {e}")

    def _push_alert(self, payload: dict) -> None:
        """Old alert calls → contract activity events (D26)."""
        kind = payload.get("alert_type")
        reason = payload.get("error") or payload.get("reason")
        if kind == "GUARDRAIL":
            activity.emit("guardrail_on", code=payload.get("code"), reason=reason,
                          until=payload.get("until"))
        elif kind == "GUARDRAIL_CLEARED":
            activity.emit("guardrail_off", code=payload.get("code"),
                          reason=f"{payload.get('code')} lifted")
        elif kind == "AUTOTRADING_DISABLED":
            activity.emit("system", code="AUTOTRADING_OFF", reason=reason)
        elif kind == "LIVE_ACCOUNT_REFUSED":
            activity.emit("system", code="LIVE_ACCOUNT_REFUSED", reason=reason)
        elif kind == "PAIR_DISABLED":
            activity.emit("system", code="PAIR_DISABLED", reason=f"{payload.get('symbol')}: {reason}")
        else:
            activity.emit("system", code=str(kind), reason=reason)

    def _count_positions(self, symbol: str | None = None) -> int:
        """Open positions AND pending orders — pending ones still consume risk."""
        try:
            positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
            orders    = mt5.orders_get(symbol=symbol)    if symbol else mt5.orders_get()
            return len(positions or ()) + len(orders or ())
        except Exception as e:
            log.debug(f"Position count failed: {e}")
            return 0

    def _update_status(self, data: dict) -> None:
        """Local status; bot_status is built from it by _publish_state (step 9)."""
        self._status_local.update(data)

    # ═══════════════════════════════════════════════════════════════
    # MAIN LOOP
    # ═══════════════════════════════════════════════════════════════

    def _next_bar_at(self, now_ts: float) -> float:
        return (now_ts // self.BAR_SECONDS + 1) * self.BAR_SECONDS + self.BAR_CLOSE_DELAY

    def _tick(self, now_ts: float, next_bar: float) -> float:
        """
        One pass of the main loop. Returns when the next bar is due.

        Monitoring runs on every tick, halted or not: open positions must be
        reconciled to their close and the dashboard kept current. Only the
        evaluation cycle — the one place new trades come from — is skipped.
        """
        self._apply_control_state()
        self._run_exits()            # D30 exits: every tick, also while STOPPED (D22)
        self._check_midnight()       # alert once a UTC day if a position was open at 00:00
        self._manage_orders()        # pending limits: fills; cancels only on daily loss / drawdown (D43)
        self._observe_equity()
        self._update_fast_status()
        self._reconcile_closed_trades()

        if now_ts < next_bar:
            return next_bar

        try:
            if (datetime.now() - self.last_health_check).total_seconds() >= self.HEALTH_CHECK_INTERVAL:
                self._health_check()
            self._refresh_universe()
            self._publish_news()
            self._watch_guardrails()
            if self.halted:
                self._update_status({"trading_active": False})
            else:
                self._run_cycle()
        except LiveAccountError:
            raise
        except Exception as e:
            log.error(f"Cycle error: {e}")
            traceback.print_exc()
        # Schedule from *now*: if a cycle overran, skip the bars it missed
        # rather than firing a burst of stale evaluations
        return self._next_bar_at(time_module.time())

    def run(self) -> None:
        log.info("=" * 60)
        log.info(f"{BOT_VERSION} | {Strategy.NAME} {Strategy.VERSION} | zones M15+M5, trend H4+H1, limit entries")
        log.info(f"Universe: {len(self.universe)} pairs | "
                 f"active: {sum(self.pairs.is_active(s) for s in self.universe)}")
        lim = self.guardrails.limits
        log.info(f"Risk: {RISK_PER_TRADE_PCT:.1%}/trade, 1/pair + {lim.pair_cooldown_min}-min cooldown, "
                 f"{MAX_OPEN_TOTAL} total")
        log.info(f"Guardrails: daily loss {lim.daily_loss_pct:.0%}, drawdown {lim.max_drawdown_pct:.0%}, "
                 f"{lim.max_trades_per_hour} trades/h, {lim.loss_streak_limit} losses → "
                 f"{lim.loss_streak_pause_min} min pause, spread ≤ {lim.max_spread_pips} pips, "
                 f"TP ≥ {lim.min_tp_spread_ratio:g}x spread")
        if self.halted:
            state = control.load()
            log.warning(f"Starting STOPPED ({state.get('reason', 'unknown reason')}) — monitoring only. "
                        "START from the app, or: python src/bot.py --resume")
        log.info("=" * 60)

        self._update_status({"bot_version": BOT_VERSION, "bot_online": True})
        activity.emit("system", code="BOT_STARTED",
                      reason=f"{BOT_VERSION} on account ••••{str(MT5_LOGIN)[-4:]}, strategy "
                             f"{STRATEGY_VERSION} ({self.fingerprint})")
        self._publish_strategy()
        self._apply_control_state(force=True)
        self._health_check()

        next_bar = self._next_bar_at(time_module.time())

        try:
            while True:
                next_bar = self._tick(time_module.time(), next_bar)
                time_module.sleep(1)

        except KeyboardInterrupt:
            log.info("Bot stopped (Ctrl+C)")
        except LiveAccountError as e:
            log.critical(f"STOPPING — {e}")
            self._push_alert({"alert_type": "LIVE_ACCOUNT_REFUSED", "symbol": "SYSTEM", "error": str(e)})
        except Exception as e:
            log.error(f"Critical error: {e}")
            traceback.print_exc()
        finally:
            # bot_online, not is_running: a shutdown is not an operator's STOP,
            # and nothing reads this back at startup.
            self._update_status({"bot_online": False, "trading_active": False})
            activity.emit("system", code="BOT_STOPPED", reason="Bot shut down")
            if self.firebase_enabled and self.publisher is not None:
                try:
                    self.publisher.flush_activity()
                    self._publish_state(datetime.now(timezone.utc), online=False)
                except Exception as e:
                    log.debug(f"Final publish failed: {e}")
            try:
                mt5.shutdown()
            except Exception:
                pass
            self.close()
            log.info("Bot shut down cleanly")

    def close(self) -> None:
        """
        Stop listening for app commands and release the one-bot lock. Without
        this the Firebase listener thread kept the process alive after
        "shut down cleanly" and it went on handling STOP/START (2026-12-16).
        """
        self._stopping = True
        listener, self._command_listener = self._command_listener, None
        if listener is not None:
            # close() joins the listener thread; never let a stuck connection block the exit
            t = threading.Thread(target=listener.close, daemon=True)
            t.start()
            t.join(5)
        if getattr(self, "_instance_lock", None) is not None:
            instance_lock.release(self._instance_lock)
            self._instance_lock = None


# ── CLI ───────────────────────────────────────────────────────────────
def _cli(argv: list[str]) -> bool:
    """Handle maintenance flags that don't need the bot running. True if handled."""
    if "--halt" in argv:
        state = control.terminal_halt()
        print(f"STOPPED — {state.get('reason')} (since {state.get('halted_at')}). "
              "A running bot stops opening trades within a few seconds.")
        return True

    if "--resume" in argv:
        before = control.load()
        control.terminal_resume()   # stamps last_command_at, so older app commands are ignored
        if before.get("halted"):
            print(f"Started. Cleared stop: {before.get('reason')} "
                  f"(by {before.get('source')}, since {before.get('halted_at')}).")
        else:
            print("Was not stopped.")
        print("Guardrail halts are separate and unchanged. A drawdown halt ends the version (D29).")
        return True

    if "--logout" in argv:
        print("Saved broker session cleared — you will be prompted next run."
              if mt5_credentials.clear_session() else "No saved broker session.")
        return True

    if "--pairs" in argv:
        print(PairBook().summary_table())
        return True

    if "--export-csv" in argv:
        import export_csv
        for name, n in export_csv.export().items():
            print(f"{export_csv.EXPORT_DIR / name}: {n} rows")
        return True

    for flag in ("--enable", "--disable"):
        if flag in argv:
            i = argv.index(flag)
            if i + 1 >= len(argv):
                print(f"Usage: python src/bot.py {flag} SYMBOL")
                return True
            book, symbol = PairBook(), argv[i + 1]
            match = next((s for s in book.state if s.upper() == symbol.upper()), None)
            if match is None:
                print(f"{symbol} is not in the pair book. Known: {', '.join(sorted(book.state))}")
                return True
            if flag == "--enable":
                book.enable(match)
                print(f"{match} enabled — its performance window starts now.")
            else:
                book.disable(match, "disabled manually")
                print(f"{match} disabled.")
            print("Takes effect at the bot's next cycle if it is running.")
            return True

    if "--cleanup-firebase" in argv:
        if not os.path.exists(FIREBASE_CREDENTIALS):
            print(f"Firebase credentials not found: {FIREBASE_CREDENTIALS}")
            return True
        if not firebase_admin._apps:
            firebase_admin.initialize_app(credentials.Certificate(FIREBASE_CREDENTIALS),
                                          {"databaseURL": FIREBASE_DATABASE_URL})
        for line in cleanup_obsolete_nodes(db.reference):
            print(line)
        return True

    return False


def _exit(code: int) -> None:
    """
    Leave the process for certain. A Firebase listener thread that is still
    attached (for example when startup fails after Firebase connected) would
    otherwise keep Python running after sys.exit.
    """
    logging.shutdown()
    os._exit(code)


def main() -> int:
    if _cli(sys.argv[1:]):
        return 0
    bot = None
    try:
        bot = BraveBot()
        bot.run()
        return 0
    except instance_lock.AlreadyRunning as e:
        log.critical(f"REFUSING TO START — {e}")
        return 5
    except ConfigError as e:
        log.error(str(e))
        return 1
    except LiveAccountError as e:
        log.critical(f"REFUSING TO TRADE — {e}")
        return 2
    except version_module.FingerprintMismatch as e:
        log.critical(f"REFUSING TO START — {e}")
        return 3
    except BaselineOnEcnRefused as e:
        log.critical(f"REFUSING TO START — {e}")
        return 4
    except KeyboardInterrupt:
        log.info("Stopped during startup (Ctrl+C)")
        return 0
    except Exception as e:
        log.error(f"Failed to start: {e}")
        traceback.print_exc()
        return 1
    finally:
        if bot is not None:
            bot.close()


if __name__ == "__main__":
    _exit(main())
