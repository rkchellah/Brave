"""Calibration review picks, rule wording, no-outcome charts, answers CSV (owner, 2026-12-14)."""
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import calibration_review as cr  # noqa: E402

REAL_OUT = cr.OUT


@pytest.fixture(autouse=True)
def temp_out(tmp_path, monkeypatch):
    """Every test writes to a temp folder, never to the real logs/calibration."""
    out = tmp_path / "calibration"
    out.mkdir()
    monkeypatch.setattr(cr, "OUT", out)
    monkeypatch.setattr(cr, "ANSWERS", out / "review_answers.csv")
    yield out
    assert cr.OUT != REAL_OUT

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
    assert sp == [(460, 590), (840, 900)]
    untouched = {"zone": zone, "valid_at": None, "touch": None}
    assert cr.spans(untouched, 2000) == ([(460, 563)], None)


def test_rejected_chart_also_stops_where_price_comes_back_to_the_entry():
    """No hindsight: a rejected demand zone's chart ends before price returns to the near edge."""
    zone = SimpleNamespace(candle=500, last=503, first=502, direction=1, near=1.10, far=1.09)
    high = np.full(2000, 1.13)
    low = np.full(2000, 1.12)
    low[515] = 1.099                       # back at the entry 5 bars after the break
    rec = {"zone": zone, "valid_at": 510, "touch": None, "trap": None}
    sp, end = cr.spans(rec, 2000, high, low)
    assert end == 515 and sp == [(460, 515)]


def test_layout_ignores_rule_results():
    """Same zone, same return bar: same panels, whatever the trap, the break or the verdict."""
    zone = SimpleNamespace(candle=500, last=503, first=502, direction=1, near=1.10, far=1.09)
    base = {"zone": zone, "valid_at": 510, "touch": 900, "trap": None, "reason": "QUALIFYING setup"}
    z8 = dict(base, trap=SimpleNamespace(i=100), reason="Z8 trap: unfilled imbalance behind the zone")
    assert cr.spans(base, 2000) == cr.spans(z8, 2000)


def _gap(i, d, lo, hi, fill):
    return cr.zr.Gap(i, d, lo, hi, fill)


def test_chart_gaps_every_unfilled_imbalance_both_directions():
    zone = SimpleNamespace(candle=500, last=503, first=502, direction=1, near=1.10, far=1.09)
    gaps = [_gap(300, 1, 1.08, 1.085, 2000),    # behind the zone (a Z8 trap): shown like any other
            _gap(480, -1, 1.12, 1.13, 2000),    # opposite direction: shown
            _gap(502, 1, 1.095, 1.10, 2000),    # the zone's own: drawn separately
            _gap(400, 1, 1.05, 1.06, 450),      # filled before the chart starts
            _gap(200, 1, 1.04, 1.05, 2000),     # before the lookback
            _gap(539, 1, 1.11, 1.12, 2000)]     # formed by the close of 540: the bar not drawn
    got = cr.chart_gaps(zone, gaps, since=250, sp=[(460, 540)])
    assert [g.i for g in got] == [300, 480]


def _bars(n=900, seed=3):
    rng = np.random.default_rng(seed)
    close = 1.1 + np.cumsum(rng.normal(0, 0.0004, n))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0, 0.0004, n)
    low = np.minimum(open_, close) - rng.uniform(0, 0.0004, n)
    time = 1_750_000_000 + 900 * np.arange(n)
    return {"open": open_, "high": high, "low": low, "close": close, "time": time}


def test_chart_png_is_the_same_for_accepted_and_rejected(tmp_path):
    """Only the zone and the bars reach the image: a Z8 rejection and a qualifying setup draw alike."""
    z = _bars()
    gaps = cr.zr.find_gaps(z["high"], z["low"])
    zst = cr.zr.structure(z["high"], z["low"], z["close"], cr.zr.atr(z["high"], z["low"], z["close"]))
    spec = {"pip": 0.0001, "spread_pips": 0.2, "allin_pips": 0.2, "pip_value_lot": 10.0}
    h1_time = z["time"][::4]
    h1_protected = np.full(len(h1_time), 50)
    zone = next(zn for zn in cr.zr.find_zones(z["high"], z["low"], gaps)
                if zn.candle > 300 and cr.zr.first_touch(zn, z["high"], z["low"], zn.last + 1)[0])
    touch = cr.zr.first_touch(zone, z["high"], z["low"], zone.last + 1)[0]
    common = {"symbol": "EURUSD", "tf": "M15", "zone": zone, "dir": "demand" if zone.direction == 1 else "supply",
              "time": int(z["time"][zone.candle]), "height_pips": zone.height / 0.0001, "valid_at": None}
    accepted = dict(common, reason="QUALIFYING setup", touch=touch, trap=None,
                    plans={"ECN": {"stop": 0.0, "target": 9.9, "target_kind": "swing"}})
    rejected = dict(common, reason="Z8 trap: unfilled imbalance behind the zone", touch=None,
                    trap=gaps[0], plans={})
    pngs = []
    for k, rec in enumerate((accepted, rejected)):
        ctx = cr.chart_context(rec, z, spec, h1_time, h1_protected, zst)
        assert ctx["end"] == touch and ctx["plan"] is not None
        cr.draw(rec, z, spec, tmp_path / f"{k}.png", ctx)
        pngs.append((tmp_path / f"{k}.png").read_bytes())
    assert pngs[0] == pngs[1]


def test_server_saves_answers_in_its_own_folder(temp_out):
    """The serve path (page -> POST /answers -> CSV) writes where OUT points, not to logs/calibration."""
    import json as _json
    import threading
    import urllib.error
    import urllib.request
    (temp_out / "review.html").write_text("<!DOCTYPE html>", encoding="utf-8")
    srv = cr.ThreadingHTTPServer(("127.0.0.1", 0), cr.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        row = {"chart": "01_x.png", "accepted_rejected": "rejected", "my_call": "yes"}

        def post(body):
            req = urllib.request.Request(url + "/answers", data=_json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            try:
                return urllib.request.urlopen(req).status
            except urllib.error.HTTPError as e:
                return e.code
        assert post([row]) == 409                              # a page from round 1: refused
        assert post({"round": 1, "rows": [row]}) == 409
        assert not (temp_out / "review_answers.csv").exists()
        assert post({"round": cr.ROUND, "rows": [row]}) == 200
        page = urllib.request.urlopen(url + "/review.html")
        assert page.read() == b"<!DOCTYPE html>" and page.headers["Cache-Control"] == "no-store"
    finally:
        srv.shutdown()
        srv.server_close()
    rows = cr.read_answers()
    assert (temp_out / "review_answers.csv").exists() and rows[0]["match"] == "no"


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


def _row(n, verdict, call, rule, note=""):
    return {"chart": f"{n:02d}_EURUSD_M5_x.png", "pair": "EURUSD", "timeframe": "M5",
            "accepted_rejected": verdict, "decided_by": rule, "my_call": call, "note": note}


def test_compare_old_and_new_calls(temp_out):
    z8 = "Z8 trap: unfilled imbalance behind the zone"
    old = [_row(1, "rejected", "no", z8), _row(2, "rejected", "unsure", z8),
           _row(3, "accepted", "yes", "all rules passed"), _row(4, "accepted", "yes", "all rules passed"),
           _row(18, "accepted", "no", "all rules passed")]          # outside 01-17: ignored
    new = [_row(1, "rejected", "yes", z8, "Z8 too strict"), _row(2, "rejected", "unsure", z8),
           _row(3, "accepted", "no", "all rules passed"), _row(18, "accepted", "yes", "all rules passed")]
    cr.write_answers(old, temp_out / cr.OLD_ANSWERS_NAME)
    cr.write_answers(new)
    c = cr.compare_calls(cr.read_answers(temp_out / cr.OLD_ANSWERS_NAME), cr.read_answers(), range(1, 18))
    assert c["changed"] == 2 and len(c["rows"]) == 3 and c["missing"] == ["04_EURUSD_M5_x.png"]
    assert c["by_rule"] == {z8: (1, 2), "all rules passed": (1, 1)}
    assert (c["old_matches"], c["new_matches"]) == (2, 0)
    text = cr.compare(1, 17).read_text(encoding="utf-8")
    assert "Changed: **2 of 3**" in text and "Not yet answered again (1):** 04" in text
    assert "Z8 too strict" in text and "| 18 |" not in text
    every = cr.compare().read_text(encoding="utf-8")           # default: every chart in the old file
    assert "Changed: **3 of 4**" in every and "| 18 |" in every and "(5 charts, 01-18)" in every


def test_page_chart_urls_carry_the_file_hash(temp_out):
    (temp_out / "review").mkdir()
    (temp_out / "review" / "01_a.png").write_bytes(b"one")
    (temp_out / "review" / "02_b.png").write_bytes(b"two")
    cr.write_page({"made_uk": "x", "items": [{"chart": "review/01_a.png"}, {"chart": "review/02_b.png"}]})
    html = (temp_out / "review.html").read_text(encoding="utf-8")
    import hashlib
    for b in (b"one", b"two"):
        assert hashlib.sha256(b).hexdigest()[:16] in html
    assert "it.chart + '?v=' + encodeURIComponent(it.v" in html


def test_page_starts_at_18_and_ignores_round_1_browser_calls():
    html = (Path(cr.__file__).parent / "calibration_review.html").read_text(encoding="utf-8")
    assert "const START_AT = 18;" in html and "const ROUND = 2;" in html
    assert "brave-calibration-review-round${ROUND}-" in html
    assert "body: JSON.stringify({ round: ROUND, rows: rows() })" in html
