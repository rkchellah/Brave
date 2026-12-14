# news_filter.py — Economic Calendar News Filter
# ─────────────────────────────────────────────────────────────────────
# Fetches ForexFactory's weekly calendar (unofficial JSON endpoint).
# blackout_status() says whether a symbol may trade right now: not within
# PAUSE_BEFORE_MIN / PAUSE_AFTER_MIN of a high-impact event on one of its
# currencies. This is the only news gate (D15, D24).
#
# Fails closed (D15): no trade when the calendar cannot be loaded, when the
# last good load is older than MAX_CALENDAR_AGE_MIN (a failed refresh across
# the weekly rollover would otherwise leave last week's events in force), or
# when the symbol has no currency mapping.
#
# The calendar is cached for CACHE_TTL_SECONDS.
# ─────────────────────────────────────────────────────────────────────

import logging
import requests
from datetime import datetime, timezone, timedelta

log = logging.getLogger(__name__)

# ── Config ─────────────────────────────────────────────────────────────
FOREXFACTORY_URL    = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
PAUSE_BEFORE_MIN    = 30          # Pause this many minutes BEFORE event
PAUSE_AFTER_MIN     = 30          # Pause this many minutes AFTER event
CACHE_TTL_SECONDS   = 300         # Re-fetch calendar every 5 minutes
REQUEST_TIMEOUT     = 10          # Seconds before giving up on the request
MAX_CALENDAR_AGE_MIN = 120        # Older than this since the last good load → fail closed

# blackout_status() states
CLEAR         = "CLEAR"
BLACKOUT      = "BLACKOUT"
CALENDAR_DOWN = "CALENDAR_DOWN"
UNMAPPED      = "UNMAPPED"

# Currencies that affect each symbol. A symbol missing from this map cannot
# be checked against the calendar, so it is not allowed to trade (UNMAPPED).
# The bot registers every symbol it discovers by MT5's base/profit currency.
SYMBOL_CURRENCIES: dict[str, list[str]] = {
    "EURUSD": ["EUR", "USD"],
    "GBPUSD": ["GBP", "USD"],
    "XAUUSD": ["USD"],          # Gold is driven almost entirely by USD events
    "USDJPY": ["USD", "JPY"],
    "USDCHF": ["USD", "CHF"],
    "USDCAD": ["USD", "CAD"],
    "EURCHF": ["EUR", "CHF"],
    "EURGBP": ["EUR", "GBP"],
    "EURJPY": ["EUR", "JPY"],
    "GBPJPY": ["GBP", "JPY"],
    "AUDUSD": ["AUD", "USD"],
    "NZDUSD": ["NZD", "USD"],
    "US30":   ["USD"],
    "NAS100": ["USD"],
    "UK100":  ["GBP"],
    "GER40":  ["EUR"],
}


def register_symbol(symbol: str, currencies: list[str]) -> None:
    """
    Map a symbol discovered at runtime to the currencies whose events pause it.

    The bot trades whatever the account offers, including crosses and broker
    suffixes (EURUSD.r) no static table can anticipate. MT5 reports each
    symbol's base and profit currency, so the bot registers those at startup
    and the filter never falls open on an unknown name.
    """
    key = symbol.upper()
    if key in SYMBOL_CURRENCIES:
        return
    cleaned = [c.upper() for c in currencies if c]
    if cleaned:
        SYMBOL_CURRENCIES[key] = list(dict.fromkeys(cleaned))


def unmapped_symbols(symbols: list[str]) -> list[str]:
    """
    Symbols with no SYMBOL_CURRENCIES entry. These are refused by
    blackout_status(); the bot logs them at startup so the cause is visible.
    """
    return [s for s in symbols if s.upper() not in SYMBOL_CURRENCIES]


def _parse_event_time(dt_str: str) -> datetime:
    """
    Parse ForexFactory date stamps to UTC-aware datetime.

    Current feed: ISO 8601 with colon offset — 2026-08-09T19:50:00-04:00
    Legacy fallback: 01-06-2025T08:30:00-0500
    """
    text = (dt_str or "").strip()
    if not text:
        raise ValueError("empty date")

    try:
        # Handles YYYY-MM-DDTHH:MM:SS±HH:MM (and Z)
        event_dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        # Legacy MM-DD-YYYY… with %z offset (no colon)
        event_dt = datetime.strptime(text, "%m-%d-%YT%H:%M:%S%z")

    if event_dt.tzinfo is None:
        event_dt = event_dt.replace(tzinfo=timezone.utc)
    return event_dt.astimezone(timezone.utc)


class NewsFilter:
    """
    Wraps ForexFactory calendar fetching and event-window checking.

    Usage:
        nf = NewsFilter()
        state, reason = nf.blackout_status("EURUSD")
        if state != CLEAR:
            ...   # no new trade
    """

    def __init__(self):
        self._events: list[dict]    = []
        self._last_fetch: datetime | None = None
        self._last_success: datetime | None = None
        # True when the last fetch/parse failed — fail closed until a good load
        self._fetch_failed: bool    = False

    # ═══════════════════════════════════════════════════════════════
    # PUBLIC
    # ═══════════════════════════════════════════════════════════════

    def blackout_status(self, symbol: str, now: datetime | None = None) -> tuple[str, str]:
        """(state, reason). Only CLEAR allows a new trade."""
        self._refresh_if_stale()
        now = now or datetime.now(timezone.utc)

        if self._last_success is None:
            return CALENDAR_DOWN, "Economic calendar could not be loaded"
        age_min = (now - self._last_success).total_seconds() / 60
        if age_min > MAX_CALENDAR_AGE_MIN:
            return CALENDAR_DOWN, f"Economic calendar last loaded {age_min:.0f} min ago"

        currencies = SYMBOL_CURRENCIES.get(symbol.upper(), [])
        if not currencies:
            return UNMAPPED, f"{symbol} has no currency mapping for the news calendar"

        event = self._blocking_event(currencies, now)
        if event is not None:
            t = event["_parsed_time"]
            return BLACKOUT, (f"News blackout: {event.get('title', 'event')} ({event['currency']}) "
                              f"at {t.strftime('%H:%M')} UTC")
        return CLEAR, ""

    def _blocking_event(self, currencies: list[str], now: datetime) -> dict | None:
        before, after = timedelta(minutes=PAUSE_BEFORE_MIN), timedelta(minutes=PAUSE_AFTER_MIN)
        for event in self._events:
            if event.get("impact") != "High" or event.get("currency") not in currencies:
                continue
            t = event.get("_parsed_time")
            if t is not None and t - before <= now <= t + after:
                return event
        return None

    def high_impact_today(self, currencies: list[str], now: datetime | None = None) -> list[dict]:
        """Today's (UTC) high-impact events for these currencies, for the app."""
        self._refresh_if_stale()
        now = now or datetime.now(timezone.utc)
        wanted = {c.upper() for c in currencies}
        before, after = timedelta(minutes=PAUSE_BEFORE_MIN), timedelta(minutes=PAUSE_AFTER_MIN)
        out = []
        for e in self._events:
            t = e.get("_parsed_time")
            if e.get("impact") != "High" or e.get("currency") not in wanted or t is None:
                continue
            if t.date() != now.date():
                continue
            out.append({
                "time":         t.isoformat(),
                "currency":     e["currency"],
                "title":        str(e.get("title") or ""),
                "window_start": (t - before).isoformat(),
                "window_end":   (t + after).isoformat(),
                "in_blackout":  t - before <= now <= t + after,
                "done":         now > t + after,
            })
        return sorted(out, key=lambda x: x["time"])

    def next_blackout(self, currencies: list[str], now: datetime | None = None) -> dict | None:
        """The current or next blackout window for these currencies, or None this week."""
        self._refresh_if_stale()
        now = now or datetime.now(timezone.utc)
        wanted = {c.upper() for c in currencies}
        before, after = timedelta(minutes=PAUSE_BEFORE_MIN), timedelta(minutes=PAUSE_AFTER_MIN)
        upcoming = [e for e in self._events
                    if e.get("impact") == "High" and e.get("currency") in wanted
                    and e.get("_parsed_time") is not None and e["_parsed_time"] + after >= now]
        if not upcoming:
            return None
        e = min(upcoming, key=lambda x: x["_parsed_time"])
        t = e["_parsed_time"]
        return {"time": t.isoformat(), "currency": e["currency"], "title": str(e.get("title") or ""),
                "window_start": (t - before).isoformat(), "window_end": (t + after).isoformat()}

    def next_event_time(self, symbol: str, now: datetime | None = None) -> datetime | None:
        """
        Time of the next high-impact event (now or later) for the symbol's
        currencies: the exit manager closes trades 10 min before it (D30).
        None when there is none, or the calendar is down (stop and target still hold).
        """
        self._refresh_if_stale()
        now = now or datetime.now(timezone.utc)
        if not self.calendar_ok:
            return None
        wanted = set(SYMBOL_CURRENCIES.get(symbol.upper(), []))
        times = [e["_parsed_time"] for e in self._events
                 if e.get("impact") == "High" and e.get("currency") in wanted
                 and e.get("_parsed_time") is not None and e["_parsed_time"] >= now]
        return min(times) if times else None

    @property
    def calendar_ok(self) -> bool:
        return (self._last_success is not None and
                (datetime.now(timezone.utc) - self._last_success).total_seconds() / 60
                <= MAX_CALENDAR_AGE_MIN)

    def is_safe_to_trade(self, symbol: str) -> bool:
        """True only when blackout_status() is CLEAR."""
        state, reason = self.blackout_status(symbol)
        if state != CLEAR:
            log.warning(f"NewsFilter: [{symbol}] {state} — {reason}")
        return state == CLEAR

    # ═══════════════════════════════════════════════════════════════
    # INTERNAL
    # ═══════════════════════════════════════════════════════════════

    def _refresh_if_stale(self) -> None:
        now = datetime.now(timezone.utc)

        if (
            self._last_fetch is not None
            and (now - self._last_fetch).total_seconds() < CACHE_TTL_SECONDS
        ):
            return  # Still fresh

        self._fetch()

    def _fetch(self) -> None:
        try:
            log.info("NewsFilter: Fetching ForexFactory calendar...")
            resp = requests.get(FOREXFACTORY_URL, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()

            raw = resp.json()
            if not isinstance(raw, list):
                raise ValueError(f"expected a list of events, got {type(raw).__name__}")

            parsed = []
            date_failures = 0

            for item in raw:
                if not isinstance(item, dict):
                    continue

                # Feed uses "country" (e.g. USD); keep "currency" for callers
                country = (item.get("country") or item.get("currency") or "").strip().upper()
                if not country:
                    continue
                item["currency"] = country

                dt_str = item.get("date", "")
                if not dt_str:
                    date_failures += 1
                    continue

                try:
                    item["_parsed_time"] = _parse_event_time(dt_str)
                    parsed.append(item)
                except ValueError:
                    date_failures += 1
                    continue

            # Payload had rows but none survived parsing → treat as failure
            if raw and not parsed:
                raise ValueError(
                    f"parsed 0 of {len(raw)} events "
                    f"({date_failures} date/currency failures) — schema mismatch?"
                )

            self._events       = parsed
            self._last_fetch   = datetime.now(timezone.utc)
            self._last_success = self._last_fetch
            self._fetch_failed = False

            high_impact = [e for e in parsed if e.get("impact") == "High"]
            log.info(
                f"NewsFilter: Loaded {len(parsed)} events "
                f"({len(high_impact)} high-impact) for this week"
                + (f" — skipped {date_failures} bad rows" if date_failures else "")
            )

        except requests.exceptions.RequestException as e:
            log.warning(f"NewsFilter: Failed to fetch calendar — {e}")
            self._fetch_failed = True
            self._last_fetch   = datetime.now(timezone.utc)
            # Keep existing events if we had a previous good load

        except (ValueError, TypeError) as e:
            log.warning(f"NewsFilter: Calendar payload unusable — {e}")
            self._fetch_failed = True
            self._last_fetch   = datetime.now(timezone.utc)
            # Keep existing events if we had them; otherwise _events stays empty
            # and is_safe_to_trade will fail closed
