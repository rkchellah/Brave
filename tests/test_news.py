"""News (D24): calendar blackout fails closed; headlines grouped by currency, never gating."""

from datetime import datetime, timedelta, timezone

import pytest

import news_fetcher
import news_filter
from news_filter import BLACKOUT, CALENDAR_DOWN, CLEAR, UNMAPPED, NewsFilter

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)


def loaded_filter(events, loaded_at=NOW):
    nf = NewsFilter()
    nf._events = [{"impact": "High", "currency": c, "title": t, "_parsed_time": at}
                  for c, t, at in events]
    nf._last_fetch = nf._last_success = loaded_at
    nf._refresh_if_stale = lambda: None
    return nf


# ── Blackout gate ──────────────────────────────────────────────────────
def test_clear_without_events():
    assert loaded_filter([]).blackout_status("EURUSD", NOW) == (CLEAR, "")


def test_blackout_30_minutes_either_side():
    nf = loaded_filter([("USD", "CPI", NOW + timedelta(minutes=30))])
    state, reason = nf.blackout_status("EURUSD", NOW)
    assert state == BLACKOUT and "CPI" in reason
    assert nf.blackout_status("EURUSD", NOW - timedelta(minutes=1))[0] == CLEAR
    assert nf.blackout_status("EURUSD", NOW + timedelta(minutes=60))[0] == BLACKOUT
    assert nf.blackout_status("EURUSD", NOW + timedelta(minutes=61))[0] == CLEAR


def test_event_on_other_currency_does_not_block():
    nf = loaded_filter([("JPY", "BoJ", NOW)])
    assert nf.blackout_status("EURUSD", NOW)[0] == CLEAR


def test_calendar_never_loaded_blocks():
    nf = NewsFilter()
    nf._refresh_if_stale = lambda: None
    assert nf.blackout_status("EURUSD", NOW)[0] == CALENDAR_DOWN


def test_stale_calendar_blocks():
    # A failed refresh keeps last week's events; past the age limit they must not count
    nf = loaded_filter([], loaded_at=NOW - timedelta(minutes=news_filter.MAX_CALENDAR_AGE_MIN + 1))
    assert nf.blackout_status("EURUSD", NOW)[0] == CALENDAR_DOWN


def test_unmapped_symbol_blocks():
    assert loaded_filter([]).blackout_status("ZZZYYY", NOW)[0] == UNMAPPED


def test_today_and_next_blackout_for_the_app():
    nf = loaded_filter([("GBP", "GDP", NOW.replace(hour=8)),
                        ("USD", "CPI", NOW + timedelta(minutes=90)),
                        ("USD", "NFP", NOW + timedelta(days=1))])
    today = nf.high_impact_today(["USD", "GBP"], NOW)
    assert [e["title"] for e in today] == ["GDP", "CPI"]
    assert today[0]["done"] and not today[1]["done"] and not today[1]["in_blackout"]
    nxt = nf.next_blackout(["USD", "EUR"], NOW)
    assert nxt["title"] == "CPI" and nxt["window_start"] == (NOW + timedelta(minutes=60)).isoformat()


# ── Headline matching ──────────────────────────────────────────────────
@pytest.mark.parametrize("text, keyword, hit", [
    ("Dollar climbs after Fed minutes", "dollar", True),
    ("Dollar climbs after Fed minutes", "Fed", True),
    ("Brand new retail figures", "rand", False),
    ("Christmas sales jump", "MAS", False),
    ("MAS tightens policy", "MAS", True),
    ("Urban growth slows", "RBA", False),
    ("Decade-high yields", "CAD", False),
    ("EUR/USD steady", "EUR", True),
    ("EUR/USD steady", "USD", True),
    ("The ecb holds", "ECB", False),   # short codes must be in capitals
])
def test_whole_word_matching(text, keyword, hit):
    assert news_fetcher.matches(text, keyword) is hit


def test_group_by_currency():
    midnight = int(NOW.replace(hour=0).timestamp())
    feed = [
        {"headline": "Dollar slips as yen rallies", "datetime": midnight + 3600, "source": "X"},
        {"headline": "ECB holds rates", "datetime": midnight - 3600, "source": "Y"},
        {"headline": "Brand results beat", "datetime": midnight + 100, "source": "Z"},
    ]
    out = news_fetcher.group_by_currency(feed, ["USD", "EUR", "JPY", "ZAR"], now=NOW)
    assert out["USD"]["count_today"] == 1 and out["JPY"]["count_today"] == 1
    assert out["EUR"]["count_today"] == 0 and len(out["EUR"]["headlines"]) == 1
    assert out["ZAR"]["headlines"] == []
    assert out["USD"]["headlines"][0]["source"] == "X"
    assert "Fed" in out["USD"]["keywords"]


def test_no_ai_left():
    import pipeline as graph
    assert not hasattr(news_fetcher, "format_headlines_for_llm")
    assert not any("deepseek" in name.lower() for name in dir(graph))
