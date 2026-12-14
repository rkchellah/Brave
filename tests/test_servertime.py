"""MT5 server clock = New York + 7 h (UTC+2 winter, UTC+3 US summer)."""
from datetime import datetime, timezone

import servertime as st

UTC = timezone.utc


def test_winter_offset_two_hours():
    utc = datetime(2026, 12, 14, 0, 0, tzinfo=UTC)
    server = st.to_server_epoch(utc)
    assert server - int(utc.timestamp()) == 2 * 3600
    assert st.to_utc(server) == utc


def test_us_summer_offset_three_hours():
    utc = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    assert st.to_server_epoch(utc) - int(utc.timestamp()) == 3 * 3600
    assert st.to_utc(st.to_server_epoch(utc)) == utc


def test_week_opens_monday_midnight_server_time():
    # Sunday 22:00 UTC in winter = Monday 00:00 server
    utc = datetime(2026, 12, 13, 22, 0, tzinfo=UTC)
    server_wall = datetime.fromtimestamp(st.to_server_epoch(utc), UTC)
    assert server_wall.strftime("%a %H:%M") == "Mon 00:00"


def test_clock_matches_tolerance():
    now = datetime(2026, 12, 14, 13, 0, tzinfo=UTC)
    assert st.clock_matches(st.to_server_epoch(now) - 60, now)
    assert not st.clock_matches(int(now.timestamp()), now), "a UTC-stamped tick means the model is wrong"
