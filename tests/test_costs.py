"""Cost measurement helpers (D37): scripts/costs_report.py spread summary."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import costs_report  # noqa: E402


def test_spread_summary_skips_stale_rows(tmp_path):
    p = tmp_path / "spreads.csv"
    p.write_text(
        "utc,uk_time,pair,symbol,bid,ask,spread_pips,tick_age_s,stale\n"
        "1,2026-12-15 08:00:00,EURUSD,EURUSD,1.1,1.10001,0.1,1,0\n"
        "2,2026-12-15 08:01:00,EURUSD,EURUSD,1.1,1.10003,0.3,1,0\n"
        "3,2026-12-16 09:00:00,EURUSD,EURUSD,1.1,1.10002,0.2,1,0\n"
        "4,2026-12-16 09:01:00,EURUSD,EURUSD,1.1,1.1009,9.0,500,1\n",
        encoding="utf-8")
    s = costs_report.spread_summary(p)["EURUSD"]
    assert s["samples"] == 3 and s["days"] == 2
    assert s["median"] == pytest.approx(0.2) and s["max"] == pytest.approx(0.3)
    assert s["median_by_uk_hour"] == {"08": pytest.approx(0.2), "09": pytest.approx(0.2)}


def test_missing_file_gives_nothing(tmp_path):
    assert costs_report.spread_summary(tmp_path / "none.csv") == {}
