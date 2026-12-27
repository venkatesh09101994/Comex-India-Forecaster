"""Engine tests: data, implied pricing, config, cache, scoring, calibration, CLI."""
import io
import json
import os
import shutil
import sys
import contextlib

import pytest

import engine as eng


def run_cli(data_dir, payload):
    old_argv, old_stdin, old_stdout = sys.argv, sys.stdin, sys.stdout
    buf = io.StringIO()
    try:
        sys.argv = ["engine.py", "--data-dir", data_dir]
        sys.stdin = io.StringIO(json.dumps(payload))
        sys.stdout = buf
        rc = eng.main()
    finally:
        sys.argv, sys.stdin, sys.stdout = old_argv, old_stdin, old_stdout
    assert rc == 0
    return json.loads(buf.getvalue().strip())


def test_dashboard_returns_aligned_quotes(data_dir):
    res = eng.get_dashboard(data_dir)
    assert res["ok"] is True
    assert res["gold"]["asOf"] == res["silver"]["asOf"] == res["usdinr"]["asOf"]
    expected = (
        res["comexGold"]["price"] * res["usdinr"]["price"] / eng.TROY_OZ_TO_GRAMS
    ) * 10 * (1 + res["premiumPct"] / 100)
    assert abs(res["gold"]["price"] - expected) < 1.0


def test_implied_price_formula(aligned):
    row = aligned.iloc[-1]
    assert abs(row["gold_inr_10g"] - row["gold_usd_oz"] * row["usdinr"] / eng.TROY_OZ_TO_GRAMS * 10 * 1.12) < 1e-6
    assert abs(row["silver_inr_1kg"] - row["silver_usd_oz"] * row["usdinr"] / eng.TROY_OZ_TO_GRAMS * 1000 * 1.12) < 1e-6


def test_forecast_shape_and_invariants(data_dir):
    for metal in ("gold", "silver"):
        for h in (7, 30):
            r = eng.get_forecast(data_dir, metal, h, force=False)
            assert r["ok"] is True
            assert r["metal"] == metal and r["horizonDays"] == h
            s = r["signal"]
            assert s["direction"] in ("UP", "DOWN", "FLAT")
            assert 35 <= s["confidence"] <= 95
            assert s["rangeLowInr"] <= s["targetInr"] <= s["rangeHighInr"]
            assert len(r["forecast"]) > 0 and len(r["history"]) > 0
            for p in r["forecast"]:
                assert p["lower_inr"] <= p["predicted_inr"] <= p["upper_inr"]


def test_forecast_cache_hit_and_invalidation(data_dir):
    r1 = eng.get_forecast(data_dir, "gold", 30, force=True)
    assert r1.get("cached") in (None, False)
    r2 = eng.get_forecast(data_dir, "gold", 30, force=False)
    assert r2.get("cached") is True
    assert r2["signal"] == r1["signal"]
    # Changing premium invalidates the cache.
    assert run_cli(data_dir, {"action": "set_config", "premium_pct": 14.0})["ok"]
    r3 = eng.get_forecast(data_dir, "gold", 30, force=False)
    assert r3.get("cached") in (None, False)
    assert r3["signal"]["targetInr"] > r1["signal"]["targetInr"]


@pytest.mark.parametrize("payload", [
    {"action": "set_config", "premium_pct": -51},
    {"action": "set_config", "premium_pct": 101},
    {"action": "set_config", "premium_pct": "garbage"},
    {"action": "unknown"},
    {"action": "forecast", "horizonDays": "bad"},
])
def test_cli_errors_always_emit_json(data_dir, payload):
    r = run_cli(data_dir, payload)
    assert r["ok"] is False and isinstance(r["error"], str)


def test_corrupt_prediction_log_is_backed_up_and_recovered(data_dir):
    path = eng._predictions_path(data_dir)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{corrupt")
    rows = eng._load_predictions(data_dir)
    assert rows == []
    assert os.path.exists(path + ".bad")


def test_non_dict_prediction_log_entries_ignored(data_dir, aligned):
    path = eng._predictions_path(data_dir)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(["bad", 42, None], f)
    rows, meta = eng._score_predictions(data_dir, aligned)
    assert rows == [] and meta["scored"] == 0


def test_prediction_logging_and_auto_scoring(data_dir, aligned):
    # Seed a matured prediction with known error.
    base, target = aligned.iloc[-40], aligned.iloc[-10]
    bdate, tdate = eng.pd_to_iso(base["date"]), eng.pd_to_iso(target["date"])
    base_p, actual = float(base["gold_inr_10g"]), float(target["gold_inr_10g"])
    pred = base_p * 0.99
    eng._save_predictions(data_dir, [{
        "id": "seed", "metal": "gold", "horizonDays": 7, "latestDate": bdate,
        "targetDate": tdate, "latestPriceInr": base_p, "predictedPriceInr": pred,
        "predictedChangePct": -1.0, "rangeLowInr": pred * 0.98, "rangeHighInr": pred * 1.02,
        "direction": "DOWN", "confidence": 55, "status": "pending",
    }])
    rows, meta = eng._score_predictions(data_dir, aligned)
    assert meta["scored"] == 1
    r = rows[0]
    assert r["status"] == "scored"
    assert abs(r["actualChangePct"] - (actual / base_p - 1) * 100) < 1e-3
    assert abs(r["errorPct"] - (r["actualChangePct"] - (-1.0))) < 1e-3
    assert os.path.exists(os.path.join(data_dir, "backups"))


def test_calibration_triggers_after_enough_matured_samples(data_dir, aligned):
    rows = []
    for i in range(10):
        base, target = aligned.iloc[-60 - i * 10], aligned.iloc[-30 - i * 10]
        bdate, tdate = eng.pd_to_iso(base["date"]), eng.pd_to_iso(target["date"])
        base_p, pred = float(base["gold_inr_10g"]), float(base["gold_inr_10g"]) * 0.99
        rows.append({
            "id": f"s{i}", "metal": "gold", "horizonDays": 7, "latestDate": bdate,
            "targetDate": tdate, "latestPriceInr": base_p, "predictedPriceInr": pred,
            "predictedChangePct": -1.0, "rangeLowInr": pred * 0.98, "rangeHighInr": pred * 1.02,
            "direction": "DOWN", "confidence": 55, "status": "pending",
        })
    eng._save_predictions(data_dir, rows)
    res = eng.get_forecast(data_dir, "gold", 7, force=True)
    assert res["ok"] is True
    assert res["calibration"]["applied"] is True
    assert res["calibration"]["samples"] == 10
    assert res["accuracy"]["selected"]["count"] == 10
    assert run_cli(data_dir, {"action": "accuracy"})["accuracy"]["scored"] == 10


def test_tz_aware_and_corrupt_cache_handling(tmp_path):
    import pandas as pd
    p = tmp_path / "tz.csv"
    pd.DataFrame({
        "date": pd.date_range("2024-01-01", periods=5, tz="UTC"),
        "close": [100, 101, 102, 103, 104],
    }).to_csv(p, index=False)
    df = eng.read_cached_csv(str(p))
    assert df["close"].tolist() == [100, 101, 102, 103, 104]
    assert str(df["date"].dt.tz) == "None"

    bad = tmp_path / "bad.csv"
    bad.write_text("not,a,csv", encoding="utf-8")
    assert eng.read_cached_csv(str(bad)) is None


def test_thin_history_graceful_error(tmp_path):
    import pandas as pd
    d = str(tmp_path / "thin")
    os.makedirs(d, exist_ok=True)
    dates = pd.date_range("2024-01-01", periods=30)
    for name, val in (("gold_comex", 2000), ("silver_comex", 25), ("usdinr", 83)):
        pd.DataFrame({"date": dates, "close": val}).to_csv(os.path.join(d, name + ".csv"), index=False)
    res = eng.get_forecast(d, "gold", 30)
    assert res["ok"] is False and "Not enough historical data" in res["error"]
