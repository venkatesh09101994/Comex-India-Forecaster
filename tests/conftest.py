"""Shared fixtures for the Comex India Forecaster test suite."""
import os
import shutil
import sys
import warnings

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))
warnings.filterwarnings("ignore")

import engine as eng  # noqa: E402


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Isolated data dir seeded with cached CSVs; never hits the network."""
    d = str(tmp_path / "data")
    os.makedirs(d, exist_ok=True)
    source = os.path.join(ROOT, "python", ".tmpdata")
    for name in ("gold_comex.csv", "silver_comex.csv", "usdinr.csv"):
        src = os.path.join(source, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(d, name))

    def local_only(directory, key, symbol, max_age_hours=6, force=False, status=None):
        df = eng.read_cached_csv(eng.cache_path(directory, key))
        if df is None:
            if status is not None and force:
                status["stale"] = True
                status["failed"].append(symbol)
            return None
        return df

    monkeypatch.setattr(eng, "load_or_fetch", local_only)
    d = str(tmp_path / "data")
    return d


@pytest.fixture
def aligned(data_dir):
    gold = eng.read_cached_csv(eng.cache_path(data_dir, "gold_comex"))
    silver = eng.read_cached_csv(eng.cache_path(data_dir, "silver_comex"))
    fx = eng.read_cached_csv(eng.cache_path(data_dir, "usdinr"))
    return eng.add_indian_prices(eng.build_aligned(gold, silver, fx), 12.0)
