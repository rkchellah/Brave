"""
news_fetcher.py — Finnhub headlines grouped by currency, for the app's News screen.

No AI in v1 (D24): headlines are matched to currencies by keywords and shown
in the app. They never gate a trade; the only news gate is the calendar
blackout in news_filter.py.

The general-news endpoint returns one feed for everything, so it is fetched
once and cached for CACHE_TTL_SECONDS.

Matching is on whole words, so "rand" does not match "brand" and "MAS" does
not match "Christmas". Short all-capital codes (EUR, ECB, MAS…) must match in
capitals; everything else ignores case.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any

import finnhub

from config import FINNHUB_API_KEY

log = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 300     # Re-fetch the feed at most every 5 minutes
MAX_ATTEMPTS      = 2       # One retry on transient API failure
RETRY_DELAY       = 2.0     # Seconds between attempts
_TOKEN_IN_URL     = re.compile(r"token=[^&\s]+", re.IGNORECASE)

CURRENCY_KEYWORDS: dict[str, list[str]] = {
    "USD": ["USD", "dollar", "Fed", "FOMC", "Powell", "Treasury"],
    "EUR": ["EUR", "euro", "ECB", "eurozone", "Lagarde"],
    "GBP": ["GBP", "pound", "sterling", "Bank of England", "BoE"],
    "JPY": ["JPY", "yen", "Bank of Japan", "BoJ"],
    "CHF": ["CHF", "Swiss franc", "SNB"],
    "CAD": ["CAD", "Canadian dollar", "loonie", "Bank of Canada"],
    "AUD": ["AUD", "Australian dollar", "aussie", "RBA"],
    "NZD": ["NZD", "New Zealand dollar", "kiwi", "RBNZ"],
    "XAU": ["XAU", "gold", "bullion"],
    "XAG": ["XAG", "silver"],
    "CNH": ["CNH", "yuan", "renminbi", "PBOC"],
    "SEK": ["SEK", "krona", "Riksbank"],
    "NOK": ["NOK", "krone", "Norges Bank"],
    "MXN": ["MXN", "peso", "Banxico"],
    "ZAR": ["ZAR", "rand", "SARB"],
    "TRY": ["TRY", "lira"],
    "SGD": ["SGD", "Singapore dollar", "MAS"],
    "HKD": ["HKD", "Hong Kong dollar", "HKMA"],
    "PLN": ["PLN", "zloty"],
}


def keywords_for(currency: str) -> list[str]:
    code = str(currency or "").upper()
    return CURRENCY_KEYWORDS.get(code, [code] if code else [])


def _pattern(keyword: str) -> re.Pattern:
    flags = 0 if (keyword.isupper() and len(keyword) <= 5) else re.IGNORECASE
    return re.compile(rf"(?<![A-Za-z]){re.escape(keyword)}(?![A-Za-z])", flags)


_patterns: dict[str, re.Pattern] = {}


def matches(text: str, keyword: str) -> bool:
    pat = _patterns.get(keyword)
    if pat is None:
        pat = _patterns[keyword] = _pattern(keyword)
    return bool(pat.search(text))


# ── Feed cache (the bot is multi-threaded via Firebase listeners) ─────
_cache_lock: threading.Lock = threading.Lock()
_cached_feed: list[dict[str, Any]] = []
_cached_at: float = 0.0
_client: finnhub.Client | None = None


def _get_client() -> finnhub.Client | None:
    """Lazily build the Finnhub client so a bad key doesn't crash at import."""
    global _client
    if _client is not None:
        return _client
    if not FINNHUB_API_KEY:
        log.warning("[news_fetcher] FINNHUB_API_KEY is empty — no headlines")
        return None
    try:
        _client = finnhub.Client(api_key=FINNHUB_API_KEY)
        return _client
    except Exception as e:
        log.error(f"[news_fetcher] Could not create Finnhub client: {e}")
        return None


def _safe_err(exc: BaseException) -> str:
    """Strip API keys out of SDK exception URLs before they hit the log."""
    return _TOKEN_IN_URL.sub("token=***", str(exc))


def _fetch_feed() -> tuple[list[dict[str, Any]], bool]:
    """
    Return (feed, ok). ok is False when the request failed and the cache is empty.
    On failure a previous feed is kept — stale headlines beat no headlines.
    """
    global _cached_feed, _cached_at

    with _cache_lock:
        if _cached_feed and (time.monotonic() - _cached_at) < CACHE_TTL_SECONDS:
            return _cached_feed, True

        client = _get_client()
        if client is None:
            return _cached_feed, bool(_cached_feed)

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                news = client.general_news("general", min_id=0)
                if not isinstance(news, list):
                    log.warning(f"[news_fetcher] Unexpected payload type: {type(news).__name__}")
                    news = []
                feed = [a for a in news if isinstance(a, dict) and a.get("headline")]
                if feed:
                    _cached_feed = feed
                    _cached_at   = time.monotonic()
                    log.info(f"[news_fetcher] Fetched {len(feed)} articles from Finnhub")
                    return _cached_feed, True
                log.warning("[news_fetcher] Finnhub returned no usable articles")
                return _cached_feed, bool(_cached_feed)
            except Exception as e:
                log.warning(f"[news_fetcher] Fetch attempt {attempt}/{MAX_ATTEMPTS} failed: {_safe_err(e)}")
                if attempt < MAX_ATTEMPTS:
                    time.sleep(RETRY_DELAY)

        log.error("[news_fetcher] All fetch attempts failed — using cached feed if available")
        return _cached_feed, bool(_cached_feed)


def group_by_currency(feed: list[dict[str, Any]], currencies: list[str],
                      per_currency: int = 5, now: datetime | None = None) -> dict[str, dict]:
    """
    {currency: {keywords, count_today, headlines[:per_currency]}}, newest first.
    A headline can appear under several currencies ("dollar slips against yen").
    count_today counts matches published since 00:00 UTC.
    """
    now      = now or datetime.now(timezone.utc)
    midnight = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    articles = sorted(feed, key=lambda a: int(a.get("datetime") or 0), reverse=True)

    out: dict[str, dict] = {}
    for ccy in dict.fromkeys(c.upper() for c in currencies if c):
        words = keywords_for(ccy)
        hits  = []
        for a in articles:
            text = f"{a.get('headline') or ''} {a.get('summary') or ''}"
            if any(matches(text, w) for w in words):
                hits.append(a)
        out[ccy] = {
            "keywords":    words,
            "count_today": sum(int(a.get("datetime") or 0) >= midnight for a in hits),
            "headlines":   [
                {
                    "headline": str(a.get("headline") or "").strip(),
                    "source":   str(a.get("source") or ""),
                    "url":      str(a.get("url") or ""),
                    "datetime": int(a.get("datetime") or 0),
                }
                for a in hits[:per_currency]
            ],
        }
    return out


def headlines_by_currency(currencies: list[str], per_currency: int = 5) -> tuple[dict[str, dict], bool]:
    """(grouped headlines, feed_ok) from the cached Finnhub feed."""
    feed, ok = _fetch_feed()
    return group_by_currency(feed, currencies, per_currency), ok
