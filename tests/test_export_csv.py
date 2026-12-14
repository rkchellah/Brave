"""Trades, setups and events export to CSV (owner, 2026-12-14)."""
import csv
import json

import export_csv


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_export_writes_three_csvs(tmp_path):
    (tmp_path / "trades.json").write_text(json.dumps({
        "81": {"trade_id": "81", "symbol": "EURUSD", "status": "closed", "net": -0.45,
               "opened_at": "2026-12-14T09:00:00+00:00", "zone": {"timeframe": "M5", "near": 1.084}}}))
    (tmp_path / "activity.jsonl").write_text(
        json.dumps({"type": "system", "at": "2026-12-14T07:08:17+00:00", "code": "BOT_STARTED"}) + "\n"
        + json.dumps({"type": "system", "at": "2026-12-15T00:00:30+00:00", "code": "OPEN_AT_MIDNIGHT",
                      "positions": [{"ticket": 1}]}) + "\n" + '{"type": "torn')
    with open(tmp_path / "trade_log.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["timestamp", "symbol", "outcome", "risk_check_result"])
        w.writeheader()
        w.writerow({"timestamp": "2026-12-14T09:00", "symbol": "EURUSD", "outcome": "RISK_FAIL",
                    "risk_check_result": "PAIR_COOLDOWN: ..."})
    counts = export_csv.export(tmp_path)
    assert counts == {"trades.csv": 1, "setups.csv": 1, "events.csv": 2}
    t = read(tmp_path / "export" / "trades.csv")[0]
    assert t["zone_timeframe"] == "M5" and t["net"] == "-0.45"
    ev = read(tmp_path / "export" / "events.csv")
    assert ev[1]["code"] == "OPEN_AT_MIDNIGHT" and json.loads(ev[1]["positions"]) == [{"ticket": 1}]
    assert read(tmp_path / "export" / "setups.csv")[0]["outcome"] == "RISK_FAIL"


def test_export_with_no_data_writes_headers_only(tmp_path):
    assert export_csv.export(tmp_path) == {"trades.csv": 0, "setups.csv": 0, "events.csv": 0}
    assert (tmp_path / "export" / "events.csv").read_text().startswith("at,type")
