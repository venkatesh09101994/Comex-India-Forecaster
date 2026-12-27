"""Tests for macro features, calibration edge cases, and offline stale handling."""
import json
import os
import pandas as pd

import engine as eng
from tests.test_engine import run_cli


def test_macro_features_improve_or_stay_stable(data_dir):
    dates = pd.date_range("2021-01-01", periods=1400)
    for key in ("dxy", "us10y", "crude"):
        pd.DataFrame({"date": dates, "close": 100 + pd.Series(range(1400)) * 0.01}).to_csv(
            os.path.join(data_dir, key + ".csv"), index=False
        )
    r = eng.get_forecast(data_dir, "gold", 30, force=True)
    assert r["ok"] is True
    assert r["model"]["features"] > 23
    assert run_cli(data_dir, {"action": "dashboard"})["ok"] is True


def test_import_local_prices_validation(data_dir, tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("foo,bar\n1,2\n", encoding="utf-8")
    assert run_cli(data_dir, {"action": "import_local_prices", "path": str(bad)})["ok"] is False
    assert run_cli(data_dir, {"action": "import_local_prices", "path": "does_not_exist.csv"})["ok"] is False


def test_import_local_prices_dry_run_does_not_change_config(data_dir):
    dash = eng.get_dashboard(data_dir)
    csv = os.path.join(data_dir, "local.csv")
    pd.DataFrame({"date": [dash["gold"]["asOf"]], "gold_inr_10g": [dash["gold"]["price"] * 1.03]}).to_csv(csv, index=False)
    before = eng.load_config(data_dir)["premium_pct"]
    res = run_cli(data_dir, {"action": "import_local_prices", "path": csv, "calibrate": False})
    assert res["ok"] is True and res["calibration"]["applied"] is False
    assert eng.load_config(data_dir)["premium_pct"] == before


def test_offline_dashboard_marks_stale(data_dir, monkeypatch):
    orig = eng.load_or_fetch

    def force_offline(directory, key, symbol, max_age_hours=6, force=False, status=None):
        if force:
            if status is not None:
                status["stale"] = True
                status["failed"].append(symbol)
            return eng.read_cached_csv(eng.cache_path(directory, key))
        return orig(directory, key, symbol, max_age_hours=max_age_hours, force=force, status=status)

    monkeypatch.setattr(eng, "load_or_fetch", force_offline)
    res = eng.get_dashboard(data_dir, force=True)
    assert res["ok"] is True
    assert res["stale"] is True
    assert any("Live sync failed" in n for n in res["notes"])
