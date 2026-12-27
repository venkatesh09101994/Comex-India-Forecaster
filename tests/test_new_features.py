"""TDD specs for new features: macro series, CSV calibration, low-confidence gate, performance."""
import json
import os
import sys
import io
import time

import pytest

import engine as eng
from tests.test_engine import run_cli


MACRO_SYMBOLS = {
    "dxy": "DX-Y.NYB",
    "us10y": "^TNX",
    "crude": "CL=F",
}


def test_macro_series_declared():
    assert eng.DATA_SYMBOLS["dxy"] == "DX-Y.NYB"
    assert eng.DATA_SYMBOLS["us10y"] == "^TNX"
    assert eng.DATA_SYMBOLS["crude"] == "CL=F"


def test_import_local_prices_and_calibrate_premium(data_dir):
    import pandas as pd
    aligned = eng.get_dashboard(data_dir)
    gold_implied = aligned["gold"]["price"]
    # Local price 2% higher than implied with premium=12 -> calibrate to ~14%
    local_csv = os.path.join(data_dir, "local_prices.csv")
    pd.DataFrame({
        "date": [aligned["gold"]["asOf"]],
        "gold_inr_10g": [gold_implied * 1.02],
        "silver_inr_1kg": [aligned["silver"]["price"] * 1.02],
    }).to_csv(local_csv, index=False)
    res = run_cli(data_dir, {"action": "import_local_prices", "path": local_csv, "calibrate": True})
    assert res["ok"] is True
    assert 13.5 < res["calibration"]["premium_pct"] < 14.5
    assert res["calibration"]["samples"] == 1
    cfg = eng.load_config(data_dir)
    assert abs(cfg["premium_pct"] - res["calibration"]["premium_pct"]) < 1e-6


def test_low_confidence_zone_when_signal_is_weak(data_dir, monkeypatch):
    r = eng.get_forecast(data_dir, "gold", 30, force=True)
    # Weak prediction near zero -> should be flagged low confidence
    orig = eng.train_and_forecast

    def weak(df, metal, horizon):
        out = orig(df, metal, horizon)
        out["signal"]["expectedChangePct"] = 0.01
        out["signal"]["targetInr"] = out["latest"]["implied_inr"] * 1.0001
        out["signal"]["direction"] = "FLAT"
        return out

    monkeypatch.setattr(eng, "train_and_forecast", weak)
    # Clear forecast cache so weak model runs
    fc = eng._forecast_cache_path(data_dir, "gold", 30)
    if os.path.exists(fc):
        os.remove(fc)
    r2 = eng.get_forecast(data_dir, "gold", 30, force=False)
    assert r2["signal"].get("tradeZone") == "LOW_CONFIDENCE"
    assert r2["signal"].get("lowConfidence") is True


def test_cold_forecast_under_10s(data_dir):
    fc = eng._forecast_cache_path(data_dir, "silver", 7)
    if os.path.exists(fc):
        os.remove(fc)
    t0 = time.time()
    r = eng.get_forecast(data_dir, "silver", 7, force=True)
    elapsed = time.time() - t0
    assert r["ok"] is True
    assert elapsed < 10.0, f"cold forecast took {elapsed:.2f}s"
