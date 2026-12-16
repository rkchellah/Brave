"""Calibration review picks, rule wording, no-outcome charts, answers CSV (owner, 2026-12-14)."""
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import calibration_review as cr  # noqa: E402

REASONS = [
    "QUALIFYING setup", "Z5 impulse ended without a body close beyond structure",
    "Z5 no structural level before the zone", "Z5 no break yet (end of data)",
    "Z7 imbalance filled before the break", "S4 no trend yet", "S8 H4 down / H1 up disagree",
    "S7 H1 ranging (2+ flips in 20 bars)", "Z6 demand zone in a downtrend",
    "Z6 supply zone in a uptrend at touch", "Z8 trap: unfilled imbalance behind the zone",
    "valid, not touched (end of data)", "S1 first touch outside UK session hours (zone used up)",
    "S9 entry not in the lower half of the H1 range",
    "Z9 first touch did not fill the limit (ask short of the entry)",
    "cost/size: stop 9.1p over 0.5% at 0.01 lot", "cost/size: target 6.0p < 1.5R (6.5p)",
]


@pytest.mark.parametrize("reason", REASONS)
def test_every_scan_reason_maps_to_one_failed_step(reason):
    steps = cr.step_results(reason)
    failed = [s for s in steps if s["result"] == "failed"]
    assert len(failed) == (0 if reason.startswith("QUALIFYING") else 1)
    seen_fail = False
    for s in steps:                       # passed ... failed ... not reached
        if s["result"] == "failed":
            seen_fail = True
        elif seen_fail:
            assert s["result"] == "not reached"
        assert s["agent"] and all(1 <= k <= len(cr.zs.AGENT_CHOICES) for k in s["agent"])


def test_unknown_reason_is_an_error():
    with pytest.raises(ValueError):
        cr.failed_step("something new")


def test_z8_rejection_reads_in_plain_words():
    steps = {s["key"]: s for s in cr.step_results("Z8 trap: unfilled imbalance behind the zone")}
    assert steps["z5"]["result"] == "passed" and steps["trend"]["result"] == "passed"
    assert steps["z8"]["result"] == "failed" and "Z8 trap" in steps["z8"]["why"]
    assert steps["touch"]["result"] == "not reached"
    assert cr.A["z8"] in steps["z8"]["agent"]
    assert cr.decided_by("Z8 trap: unfilled imbalance behind the zone").startswith("Z8")
    assert cr.decided_by("cost/size: stop 9.1p over 0.5% at 0.01 lot") == "cost/size"


def _rec(sym, tf, reason):
    return {"symbol": sym, "tf": tf, "reason": reason}


def test_select_40_with_8_z8_spread_over_pairs_and_timeframes():
    recs, pairs = [], ["EURUSD", "USDJPY", "GBPUSD", "USDCAD"]
    for p in pairs:
        for tf in ("M15", "M5"):
            recs += [_rec(p, tf, "QUALIFYING setup")] * 5
            recs += [_rec(p, tf, r) for r in REASONS[1:] if r != "valid, not touched (end of data)"] * 3
    picks = cr.select(recs, seed=1)
    v = Counter("accepted" if r["reason"].startswith("QUALIFYING") else "rejected" for r in picks)
    assert v == {"accepted": 20, "rejected": 20}
    assert sum(r["reason"].startswith("Z8") for r in picks) >= 8
    assert not any(r["reason"].startswith("valid, not touched") for r in picks)
    cells = Counter((r["symbol"], r["tf"]) for r in picks)
    assert len(cells) == 8 and max(cells.values()) - min(cells.values()) <= 1
    accepted_cells = Counter((r["symbol"], r["tf"]) for r in picks if r["reason"].startswith("QUALIFYING"))
    assert len(accepted_cells) == 8


def test_select_stops_when_there_are_too_few_zones():
    with pytest.raises(SystemExit):
        cr.select([_rec("EURUSD", "M5", "QUALIFYING setup")] * 3, seed=1)


def test_chart_ends_before_the_entry_bar():
    zone = SimpleNamespace(candle=500, last=503, first=502, direction=1, near=1.10, far=1.09)
    near = {"zone": zone, "valid_at": 510, "touch": 540}
    sp, end = cr.spans(near, 2000)
    assert end == 540 and all(b <= 540 for a, b in sp)
    far = {"zone": zone, "valid_at": 510, "touch": 900}
    sp, _ = cr.spans(far, 2000)
    assert len(sp) == 2 and sp[-1][1] == 900 and sp[0][1] < sp[1][0]
    untouched = {"zone": zone, "valid_at": None, "touch": None}
    assert cr.spans(untouched, 2000) == ([(460, 530)], None)


def test_rejected_chart_also_stops_where_price_comes_back_to_the_entry():
    """No hindsight: a rejected demand zone's chart ends before price returns to the near edge."""
    zone = SimpleNamespace(candle=500, last=503, first=502, direction=1, near=1.10, far=1.09)
    high = np.full(2000, 1.13)
    low = np.full(2000, 1.12)
    low[515] = 1.099                       # back at the entry 5 bars after the break
    rec = {"zone": zone, "valid_at": 510, "touch": None, "trap": None}
    sp, end = cr.spans(rec, 2000, high, low)
    assert end == 515 and sp == [(460, 515)]


def test_far_z8_trap_gets_its_own_panel():
    zone = SimpleNamespace(candle=500, last=503, first=502, direction=1, near=1.10, far=1.09)
    rec = {"zone": zone, "valid_at": 510, "touch": None, "trap": SimpleNamespace(i=100)}
    sp, _ = cr.spans(rec, 2000)
    assert sp[0] == (85, 125) and sp[1][0] == 460
    rec["trap"] = SimpleNamespace(i=400)   # close enough: one panel, widened
    sp, _ = cr.spans(rec, 2000)
    assert sp[0][0] == 390 and len(sp) == 1


def test_answers_csv_round_trip(tmp_path):
    path = tmp_path / "review_answers.csv"
    cr.write_answers([
        {"chart": "02_x.png", "pair": "GBPUSD", "timeframe": "M5", "accepted_rejected": "rejected",
         "decided_by": "Z8 trap", "my_call": "yes", "note": 'Z8: trap is "tiny", ignore'},
        {"chart": "01_x.png", "pair": "EURUSD", "timeframe": "M15", "accepted_rejected": "accepted",
         "decided_by": "all rules passed", "my_call": "yes", "note": "", "extra": "dropped"},
        {"chart": "03_x.png", "pair": "USDJPY", "timeframe": "M5", "accepted_rejected": "accepted",
         "decided_by": "all rules passed", "my_call": "unsure",
         "rules_verdict": "no", "match": "yes"},          # sent values are ignored: derived
        {"my_call": "yes"},
    ], path)
    rows = cr.read_answers(path)
    assert [r["chart"] for r in rows] == ["01_x.png", "02_x.png", "03_x.png"]
    assert list(rows[0]) == cr.ANSWER_COLUMNS
    assert [(r["my_call"], r["rules_verdict"], r["match"]) for r in rows] == [
        ("yes", "yes", "yes"), ("yes", "no", "no"), ("unsure", "yes", "unsure")]
    assert rows[1]["note"] == 'Z8: trap is "tiny", ignore'
    assert cr.read_answers(tmp_path / "missing.csv") == []


@pytest.mark.parametrize("call,rules,want", [
    ("yes", "yes", "yes"), ("no", "no", "yes"), ("yes", "no", "no"), ("no", "yes", "no"),
    ("unsure", "yes", "unsure"), ("unsure", "no", "unsure"), ("", "yes", "")])
def test_match(call, rules, want):
    assert cr.match(call, rules) == want


def test_row_without_a_call_is_refused(tmp_path):
    with pytest.raises(ValueError):
        cr.write_answers([{"chart": "01_x.png", "accepted_rejected": "accepted", "my_call": "agree"}],
                         tmp_path / "a.csv")


def test_answers_from_before_blind_mode_are_set_aside(tmp_path):
    path = tmp_path / "review_answers.csv"
    path.write_text("chart,pair,timeframe,accepted_rejected,decided_by,answer,note\n01_x.png,EURUSD,M5,"
                    "accepted,all rules passed,agree,\n", encoding="utf-8")
    old = cr.set_aside_old_answers(path)
    assert old is not None and not path.exists() and "agree" in old.read_text(encoding="utf-8")
    cr.write_answers([{"chart": "01_x.png", "accepted_rejected": "accepted", "my_call": "no"}], path)
    assert cr.set_aside_old_answers(path) is None and path.exists()
    assert cr.set_aside_old_answers(tmp_path / "missing.csv") is None


def test_page_has_no_verdict_before_the_call():
    """The template keeps the rule panel hidden and empty until my_call is set."""
    html = (Path(cr.__file__).parent / "calibration_review.html").read_text(encoding="utf-8")
    assert 'class="card hidden" id="reveal"' in html
    assert "Would JeaFx take this zone?" in html
    assert "'my_call', 'rules_verdict', 'match'" in html
