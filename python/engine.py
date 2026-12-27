import json
import sys
import os
import math
import shutil
import argparse
import warnings
from datetime import datetime, timedelta, timezone

warnings.filterwarnings("ignore")

TROY_OZ_TO_GRAMS = 31.1034768
DEFAULT_PREMIUM_PCT = 12.0  # Approx India duty/taxes/premium over COMEX-derived price (configurable)
DATA_SYMBOLS = {
    "gold_comex": "GC=F",
    "silver_comex": "SI=F",
    "usdinr": "INR=X",
    "dxy": "DX-Y.NYB",
    "us10y": "^TNX",
    "crude": "CL=F",
}


def _err(msg):
    return {"ok": False, "error": str(msg)}


def load_config(data_dir):
    path = os.path.join(data_dir, "config.json")
    cfg = {"premium_pct": DEFAULT_PREMIUM_PCT}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    cfg.update(data)
        except Exception:
            pass
    try:
        premium = float(cfg.get("premium_pct", DEFAULT_PREMIUM_PCT))
        if not math.isfinite(premium) or premium < -50.0 or premium > 100.0:
            premium = DEFAULT_PREMIUM_PCT
        cfg["premium_pct"] = premium
    except (TypeError, ValueError):
        cfg["premium_pct"] = DEFAULT_PREMIUM_PCT
    return cfg


def save_config(data_dir, cfg):
    path = os.path.join(data_dir, "config.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def cache_path(data_dir, name):
    return os.path.join(data_dir, f"{name}.csv")


def to_naive_datetime(series):
    import pandas as pd

    ts = pd.to_datetime(series, errors="coerce")
    try:
        if getattr(ts.dt, "tz", None) is not None:
            return ts.dt.tz_convert(None)
    except Exception:
        pass
    try:
        return ts.dt.tz_localize(None)
    except TypeError:
        return ts


def fetch_history(symbol, period="5y"):
    import pandas as pd
    import yfinance as yf

    df = yf.download(symbol, period=period, interval="1d", auto_adjust=False, progress=False, threads=False)
    if df is None or df.empty:
        return None
    if hasattr(df.columns, "levels"):
        df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
    df = df.reset_index()

    date_col = None
    for c in df.columns:
        if str(c).lower() in ("date", "datetime", "index"):
            date_col = c
            break
    if date_col is None:
        date_col = df.columns[0]
    df = df.rename(columns={date_col: "Date"})
    df["Date"] = to_naive_datetime(df["Date"]).dt.normalize()

    price_col = "Close" if "Close" in df.columns else ("Adj Close" if "Adj Close" in df.columns else None)
    if price_col is None:
        for c in df.columns:
            if c != "Date" and pd.api.types.is_numeric_dtype(df[c]):
                price_col = c
                break
    if price_col is None:
        return None

    out = df[["Date", price_col]].copy()
    out.columns = ["date", "close"]
    out["close"] = pd.to_numeric(out["close"], errors="coerce")
    out = out.dropna()
    out = out[out["close"] > 0]
    out = out.sort_values("date").drop_duplicates("date", keep="last")
    return out


def read_cached_csv(path):
    import pandas as pd

    df = pd.read_csv(path)
    if df.empty or "date" not in df.columns or "close" not in df.columns:
        return None
    df["date"] = to_naive_datetime(df["date"]).dt.normalize()
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df.dropna()
    df = df[df["close"] > 0]
    if df.empty:
        return None
    return df.sort_values("date")


def load_or_fetch(data_dir, key, symbol, max_age_hours=6, force=False, status=None):
    path = cache_path(data_dir, key)
    if not force and os.path.exists(path):
        try:
            age = (datetime.now().timestamp() - os.path.getmtime(path)) / 3600
            if age < max_age_hours:
                df = read_cached_csv(path)
                if df is not None:
                    return df
        except Exception:
            pass
    try:
        df = fetch_history(symbol)
        if df is not None and not df.empty:
            df.to_csv(path, index=False)
            return df
    except Exception:
        pass
    if status is not None and force:
        status["stale"] = True
        status["failed"].append(symbol)
    if os.path.exists(path):
        try:
            return read_cached_csv(path)
        except Exception:
            pass
    return None


def get_series(data_dir, force=False, status=None):
    gold = load_or_fetch(data_dir, "gold_comex", DATA_SYMBOLS["gold_comex"], force=force, status=status)
    silver = load_or_fetch(data_dir, "silver_comex", DATA_SYMBOLS["silver_comex"], force=force, status=status)
    fx = load_or_fetch(data_dir, "usdinr", DATA_SYMBOLS["usdinr"], force=force, status=status)
    return gold, silver, fx


def get_macro(data_dir, force=False):
    """Optional free macro series; failures are non-fatal and never mark data stale."""
    out = {}
    for key in ("dxy", "us10y", "crude"):
        try:
            df = load_or_fetch(data_dir, key, DATA_SYMBOLS[key], force=force, status=None)
            if df is not None and not df.empty:
                out[key] = df
        except Exception:
            pass
    return out


def merge_macro(aligned, macro):
    import pandas as pd
    if not macro:
        return aligned
    df = aligned.copy()
    for key, series in macro.items():
        if series is None or series.empty:
            continue
        col = f"macro_{key}"
        s = series.rename(columns={"close": col})[["date", col]].copy()
        s["date"] = to_naive_datetime(s["date"]).dt.normalize()
        s = s.drop_duplicates("date", keep="last")
        df = df.merge(s, on="date", how="left")
        df[col] = df[col].ffill().bfill(limit=5)
    return df


def build_aligned(gold, silver, fx):
    import pandas as pd

    g = gold.rename(columns={"close": "gold_usd_oz"})[["date", "gold_usd_oz"]].copy()
    s = silver.rename(columns={"close": "silver_usd_oz"})[["date", "silver_usd_oz"]].copy()
    x = fx.rename(columns={"close": "usdinr"})[["date", "usdinr"]].copy()
    for d in (g, s, x):
        d["date"] = to_naive_datetime(d["date"]).dt.normalize()
    df = g.merge(s, on="date", how="inner").merge(x, on="date", how="inner")
    df = df.sort_values("date").dropna()
    df = df[(df["gold_usd_oz"] > 0) & (df["silver_usd_oz"] > 0) & (df["usdinr"] > 0)]
    return df.reset_index(drop=True)


def add_indian_prices(df, premium_pct):
    factor = 1.0 + (float(premium_pct) / 100.0)
    df = df.copy()
    df["gold_inr_10g"] = (df["gold_usd_oz"] * df["usdinr"] / TROY_OZ_TO_GRAMS) * 10.0 * factor
    df["silver_inr_1kg"] = (df["silver_usd_oz"] * df["usdinr"] / TROY_OZ_TO_GRAMS) * 1000.0 * factor
    df.attrs["premium_pct"] = float(premium_pct)
    return df


def last_and_prev(series_df):
    if series_df is None or len(series_df) == 0:
        return None, None
    s = series_df.sort_values("date")
    last = s.iloc[-1]
    prev = s.iloc[-2] if len(s) > 1 else last
    return last, prev


def pd_to_iso(v):
    import pandas as pd

    ts = pd.to_datetime(v)
    if pd.isna(ts):
        return None
    return ts.strftime("%Y-%m-%d")


def make_quote(name, symbol, currency, price, prev_price, asof, source, digits=2):
    price = float(price)
    prev_price = float(prev_price)
    change = price - prev_price
    change_pct = (change / prev_price * 100.0) if prev_price else 0.0
    return {
        "symbol": symbol,
        "name": name,
        "price": round(price, digits),
        "currency": currency,
        "change": round(change, digits),
        "changePercent": round(change_pct, 3),
        "asOf": asof,
        "source": source,
    }


def get_dashboard(data_dir, force=False):
    cfg = load_config(data_dir)
    status = {"stale": False, "failed": []}
    gold, silver, fx = get_series(data_dir, force=force, status=status)
    if gold is None or silver is None or fx is None:
        missing = []
        if gold is None:
            missing.append("COMEX Gold (GC=F)")
        if silver is None:
            missing.append("COMEX Silver (SI=F)")
        if fx is None:
            missing.append("USD/INR (INR=X)")
        return _err("Could not fetch market data: " + ", ".join(missing) + ". Check internet and try Sync.")

    aligned = build_aligned(gold, silver, fx)
    if aligned.empty:
        return _err("Not enough overlapping data across COMEX and USD/INR series.")
    aligned = add_indian_prices(aligned, cfg.get("premium_pct", DEFAULT_PREMIUM_PCT))
    last = aligned.iloc[-1]
    prev = aligned.iloc[-2] if len(aligned) > 1 else last
    asof = pd_to_iso(last["date"])

    derived_src = "Derived (COMEX x USDINR + premium)"
    aligned_src = "Yahoo Finance (aligned daily close, no API key)"
    notes = [
        "Indian prices are implied from COMEX futures and USD/INR (free Yahoo Finance data) plus a configurable premium/tax adjustment.",
        "This is not an official MCX spot price. Calibrate premium to match your local market.",
    ]
    if status["stale"]:
        notes.insert(0, "Live sync failed for: " + ", ".join(status["failed"]) + ". Showing last cached data; check internet and retry.")

    return {
        "ok": True,
        "gold": make_quote("Gold (India implied, 10g)", "GOLD-IN-10G", "INR", last["gold_inr_10g"], prev["gold_inr_10g"], asof, derived_src),
        "silver": make_quote("Silver (India implied, 1kg)", "SILVER-IN-1KG", "INR", last["silver_inr_1kg"], prev["silver_inr_1kg"], asof, derived_src),
        "usdinr": make_quote("USD/INR", "INR=X", "INR", last["usdinr"], prev["usdinr"], asof, aligned_src, digits=4),
        "comexGold": make_quote("COMEX Gold", "GC=F", "USD/oz", last["gold_usd_oz"], prev["gold_usd_oz"], asof, aligned_src),
        "comexSilver": make_quote("COMEX Silver", "SI=F", "USD/oz", last["silver_usd_oz"], prev["silver_usd_oz"], asof, aligned_src),
        "premiumPct": float(cfg.get("premium_pct", DEFAULT_PREMIUM_PCT)),
        "stale": bool(status["stale"]),
        "lastSync": datetime.now().isoformat(timespec="seconds"),
        "notes": notes,
    }



def make_features(df, metal):
    import numpy as np
    import pandas as pd

    d = df.copy().replace([np.inf, -np.inf], np.nan)
    price_col = "gold_inr_10g" if metal == "gold" else "silver_inr_1kg"
    comex_col = "gold_usd_oz" if metal == "gold" else "silver_usd_oz"

    # Price / COMEX / FX returns
    for w in (1, 5, 10, 20, 63):
        d[f"ret_{w}"] = d[price_col].pct_change(w)
        d[f"comex_ret_{w}"] = d[comex_col].pct_change(w)
    for w in (1, 5, 20):
        d[f"fx_ret_{w}"] = d["usdinr"].pct_change(w)

    # Realized volatility
    d["vol_10"] = d["ret_1"].rolling(10).std()
    d["vol_20"] = d["ret_1"].rolling(20).std()
    d["comex_vol_20"] = d["comex_ret_1"].rolling(20).std()
    d["fx_vol_20"] = d["fx_ret_1"].rolling(20).std()

    # Trend / mean-reversion
    d["trend_20"] = d[price_col] / d[price_col].rolling(20).mean() - 1.0
    d["trend_63"] = d[price_col] / d[price_col].rolling(63).mean() - 1.0
    d["comex_trend_20"] = d[comex_col] / d[comex_col].rolling(20).mean() - 1.0

    # RSI-like momentum (14d)
    delta = d[price_col].diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    d["rsi_14"] = (100 - (100 / (1 + rs))) / 100.0
    d["rsi_14"] = d["rsi_14"].fillna(0.5)

    # Range/volatility ratio and calendar
    d["vol_ratio"] = d["vol_10"] / d["vol_20"].replace(0, np.nan)
    d["dow"] = pd.to_datetime(d["date"]).dt.day_of_week / 6.0

    # Carry: COMEX move adjusted by FX move (approx local-currency pressure)
    d["comex_fx_5"] = (1 + d["comex_ret_5"]) * (1 + d["fx_ret_5"]) - 1.0

    # Optional macro features (DXY, US 10Y yield, crude) when available
    for key in ("dxy", "us10y", "crude"):
        col = f"macro_{key}"
        if col in d.columns:
            d[f"{col}_ret_5"] = d[col].pct_change(5)
            d[f"{col}_ret_20"] = d[col].pct_change(20)

    return d, price_col, comex_col


FEATURE_COLS = [
    "ret_1", "ret_5", "ret_10", "ret_20", "ret_63",
    "comex_ret_1", "comex_ret_5", "comex_ret_10", "comex_ret_20",
    "fx_ret_1", "fx_ret_5", "fx_ret_20",
    "vol_10", "vol_20", "comex_vol_20", "fx_vol_20", "vol_ratio",
    "trend_20", "trend_63", "comex_trend_20",
    "rsi_14", "comex_fx_5", "dow",
]


def _walk_forward_predict(model_df, feature_cols, alpha, min_train=180, step=5):
    """Expanding-window walk-forward predictions. Returns (y_true, y_pred) arrays.

    Uses closed-form standardized Ridge with incremental sufficient statistics so
    the full walk-forward evaluation runs in a fraction of a second while keeping
    the exact same solution as StandardScaler + Ridge(alpha=alpha).
    """
    import numpy as np

    X = np.asarray(model_df[feature_cols].values, dtype=float)
    y = np.asarray(model_df["target"].values, dtype=float)
    n = len(model_df)
    preds = []
    actuals = []
    for i in range(min_train, n, step):
        j = min(i + step, n)
        Xtr, ytr, Xte, yte = X[:i], y[:i], X[i:j], y[i:j]
        mu = Xtr.mean(axis=0)
        sd = Xtr.std(axis=0)
        sd = np.where(sd < 1e-12, 1.0, sd)
        Ztr = (Xtr - mu) / sd
        ymean = ytr.mean()
        Ztr_c = Ztr - Ztr.mean(axis=0)
        ytr_c = ytr - ymean
        p = X.shape[1]
        A = Ztr_c.T @ Ztr_c + float(alpha) * np.eye(p)
        b = Ztr_c.T @ ytr_c
        try:
            coef = np.linalg.solve(A, b)
        except np.linalg.LinAlgError:
            coef = np.linalg.lstsq(A, b, rcond=None)[0]
        Zte = (Xte - mu) / sd
        preds.append(ymean + (Zte - Ztr.mean(axis=0)) @ coef)
        actuals.append(yte)
    if not preds:
        return np.array([]), np.array([])
    return np.concatenate(actuals), np.concatenate(preds)


def _select_alpha_and_backtest(model_df, feature_cols):
    import numpy as np

    # Small candidate set keeps sidecar responsive while still tuning regularization.
    candidates = [5.0, 50.0]
    best_alpha = 10.0
    best_score = float("inf")
    best = (np.array([]), np.array([]))
    for alpha in candidates:
        y_true, y_pred = _walk_forward_predict(model_df, feature_cols, alpha, min_train=252, step=20)
        if len(y_true) < 30:
            continue
        mae = float(np.mean(np.abs(y_true - y_pred)))
        dir_acc = float((np.sign(y_pred) == np.sign(y_true)).mean()) if len(y_true) else 0.0
        score = mae - 0.002 * dir_acc  # small directional bonus
        if score < best_score:
            best_score = score
            best_alpha = alpha
            best = (y_true, y_pred)
    return best_alpha, best[0], best[1]


def train_and_forecast(df, metal, horizon_days):
    import numpy as np
    import pandas as pd
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    d, price_col, comex_col = make_features(df, metal)
    H = int(horizon_days)
    d["target"] = d[price_col].shift(-H) / d[price_col] - 1.0

    feature_cols = list(FEATURE_COLS) + [c for c in d.columns if c.startswith("macro_") and c.endswith(("_ret_5", "_ret_20"))]
    model_df = d.dropna(subset=feature_cols + ["target"]).copy()
    if len(model_df) < 180:
        raise ValueError("Not enough historical data to build forecast (need ~180+ aligned trading days).")

    # Walk-forward model selection + honest backtest (single pass per candidate)
    alpha, y_true, y_pred = _select_alpha_and_backtest(model_df, feature_cols)
    if len(y_true) < 30:
        # fallback to simple holdout
        test_size = max(30, int(len(model_df) * 0.25))
        train = model_df.iloc[:-test_size]
        test = model_df.iloc[-test_size:]
        model = Pipeline([("scaler", StandardScaler()), ("ridge", Ridge(alpha=alpha))])
        model.fit(train[feature_cols].values, train["target"].values)
        y_pred = model.predict(test[feature_cols].values)
        y_true = test["target"].values

    mae = float(np.mean(np.abs(y_true - y_pred)))
    rmse = float(np.sqrt(np.mean((y_true - y_pred) ** 2)))
    mask = np.abs(y_true) > 0.0005
    if mask.sum() > 0:
        dir_acc = float((np.sign(y_pred[mask]) == np.sign(y_true[mask])).mean())
    else:
        dir_acc = float((np.sign(y_pred) == np.sign(y_true)).mean())

    residuals = y_true - y_pred
    # Empirical interval (more robust than normal-only) blended with std
    resid_std = float(np.std(residuals)) if len(residuals) > 5 else rmse
    q05 = float(np.quantile(residuals, 0.05)) if len(residuals) >= 20 else -1.64 * resid_std
    q95 = float(np.quantile(residuals, 0.95)) if len(residuals) >= 20 else 1.64 * resid_std
    # make symmetric-ish band around prediction but keep empirical width
    band_low = abs(q05)
    band_high = abs(q95)
    band = max(0.002, (band_low + band_high) / 2.0, 1.2 * resid_std)

    # Fit final model on all available labeled data
    model_full = Pipeline([
        ("scaler", StandardScaler()),
        ("ridge", Ridge(alpha=alpha)),
    ])
    model_full.fit(model_df[feature_cols].values, model_df["target"].values)

    latest_row = d.dropna(subset=feature_cols).iloc[-1]
    X_latest = latest_row[feature_cols].values.reshape(1, -1)
    pred_ret = float(model_full.predict(X_latest)[0])
    if not math.isfinite(pred_ret):
        raise ValueError("Model produced an invalid prediction; try syncing data.")

    # Dynamic clip based on recent realized volatility and horizon
    vol20 = float(latest_row.get("vol_20", 0.01) or 0.01)
    max_move = max(0.04, min(0.35, vol20 * math.sqrt(max(1, H)) * 3.5))
    pred_ret = float(np.clip(pred_ret, -max_move, max_move))

    latest_price = float(latest_row[price_col])
    target_price = latest_price * (1.0 + pred_ret)
    lower = latest_price * (1.0 + pred_ret - band)
    upper = latest_price * (1.0 + pred_ret + band)

    threshold = max(0.0015, 0.15 * band)
    if pred_ret > threshold:
        direction = "UP"
    elif pred_ret < -threshold:
        direction = "DOWN"
    else:
        direction = "FLAT"

    # Edge/signal-to-noise ratio: guard against overconfident calls on weak signals.
    strength = min(1.0, abs(pred_ret) / max(band, 1e-9))
    edge = abs(dir_acc - 0.5) * 2.0
    low_confidence = bool(direction == "FLAT" or strength < 0.15 or (dir_acc < 0.53 and strength < 0.25))
    trade_zone = "LOW_CONFIDENCE" if low_confidence else "ACTIONABLE"

    # Confidence calibrated from walk-forward accuracy + signal strength, penalized by weak edge
    confidence = 0.45 * dir_acc + 0.35 * (0.5 + 0.5 * strength) + 0.20 * (0.5 + 0.5 * edge)
    confidence = int(round(max(35, min(92, confidence * 100))))
    if low_confidence:
        confidence = min(confidence, 55)

    last_date = pd.to_datetime(latest_row["date"])
    forecast_points = []
    steps = max(5, min(H, 30))
    for i in range(1, steps + 1):
        frac = i / steps
        day_offset = int(round(H * frac))
        dt = last_date + timedelta(days=day_offset)
        # Slightly damped path for stability (square-root-ish easing)
        path_frac = frac ** 0.9
        p = latest_price * (1.0 + pred_ret * path_frac)
        w = band * math.sqrt(frac)
        forecast_points.append({
            "date": dt.strftime("%Y-%m-%d"),
            "predicted_inr": round(p, 2),
            "lower_inr": round(latest_price * (1.0 + pred_ret * path_frac - w), 2),
            "upper_inr": round(latest_price * (1.0 + pred_ret * path_frac + w), 2),
        })

    def pct(v):
        return f"{v * 100:+.2f}%"

    drivers = [
        {"label": f"COMEX {('Gold' if metal == 'gold' else 'Silver')} 1D", "value": pct(float(latest_row["comex_ret_1"]))},
        {"label": f"COMEX {('Gold' if metal == 'gold' else 'Silver')} 5D", "value": pct(float(latest_row["comex_ret_5"]))},
        {"label": "USD/INR 1D", "value": pct(float(latest_row["fx_ret_1"]))},
        {"label": "USD/INR 5D", "value": pct(float(latest_row["fx_ret_5"]))},
        {"label": "Local trend (20D)", "value": pct(float(latest_row["trend_20"]))},
        {"label": "Volatility (20D)", "value": pct(float(latest_row["vol_20"]))},
    ]

    hist = d.dropna(subset=[price_col]).tail(365).copy()
    history = []
    for _, r in hist.iterrows():
        history.append({
            "date": pd.to_datetime(r["date"]).strftime("%Y-%m-%d"),
            "implied_inr": round(float(r[price_col]), 2),
            "comex_usd_oz": round(float(r[comex_col]), 4),
            "usdinr": round(float(r["usdinr"]), 4),
        })

    notes = [
        f"Forecast model: walk-forward tuned Ridge regression (alpha={alpha:g}) on {len(feature_cols)} COMEX/USDINR/volatility features. Not investment advice.",
        f"Backtest uses expanding walk-forward evaluation (no look-ahead). Directional accuracy is {round(dir_acc * 100, 2)}% on {len(y_true)} out-of-sample points.",
        f"Indian price is an implied estimate: COMEX x USD/INR converted to Indian units plus a configurable premium/tax adjustment ({df.attrs.get('premium_pct', DEFAULT_PREMIUM_PCT)}%).",
        "Free data source: Yahoo Finance (no API key). Data may be delayed, missing, or revised.",
    ]

    return {
        "ok": True,
        "metal": metal,
        "horizonDays": H,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "unit": "INR per 10g" if metal == "gold" else "INR per 1kg",
        "model": {"name": "Ridge+Scaler (walk-forward tuned)", "alpha": alpha, "features": len(feature_cols)},
        "latest": {
            "date": pd.to_datetime(latest_row["date"]).strftime("%Y-%m-%d"),
            "comex_usd_oz": round(float(latest_row[comex_col]), 4),
            "usdinr": round(float(latest_row["usdinr"]), 4),
            "implied_inr": round(latest_price, 2),
        },
        "signal": {
            "direction": direction,
            "tradeZone": trade_zone,
            "lowConfidence": low_confidence,
            "confidence": confidence,
            "expectedChangePct": round(pred_ret * 100, 3),
            "targetDate": (last_date + timedelta(days=H)).strftime("%Y-%m-%d"),
            "targetInr": round(target_price, 2),
            "rangeLowInr": round(lower, 2),
            "rangeHighInr": round(upper, 2),
        },
        "backtest": {
            "samples": int(len(model_df)),
            "trainSamples": int(max(0, len(model_df) - len(y_true))),
            "testSamples": int(len(y_true)),
            "maePct": round(mae * 100, 3),
            "rmsePct": round(rmse * 100, 3),
            "directionalAccuracyPct": round(dir_acc * 100, 2),
        },
        "history": history,
        "forecast": forecast_points,
        "drivers": drivers,
        "stale": bool(df.attrs.get("stale", False)),
        "notes": notes,
    }


MODEL_VERSION = "wf-ridge-v3"


def _forecast_cache_path(data_dir, metal, horizon_days):
    return os.path.join(data_dir, f"forecast_{metal}_{int(horizon_days)}.json")


def _forecast_cache_key(aligned, metal, horizon_days, premium_pct):
    last = aligned.iloc[-1]
    return {
        "v": MODEL_VERSION,
        "metal": metal,
        "h": int(horizon_days),
        "premium": round(float(premium_pct), 6),
        "rows": int(len(aligned)),
        "last_date": pd_to_iso(last["date"]),
        "last_gold": round(float(last["gold_usd_oz"]), 6),
        "last_silver": round(float(last["silver_usd_oz"]), 6),
        "last_fx": round(float(last["usdinr"]), 6),
        "macro": sorted([c for c in aligned.columns if c.startswith("macro_")]),
    }


def _predictions_path(data_dir):
    return os.path.join(data_dir, "predictions_log.json")


def _load_predictions(data_dir):
    path = _predictions_path(data_dir)
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [r for r in data if isinstance(r, dict)]
    except Exception:
        # Corrupt log should not break forecasts; back it up and reset.
        try:
            bad = path + ".bad"
            if os.path.exists(path):
                shutil.copy2(path, bad)
        except Exception:
            pass
        return []
    return []


def _backup_file(path, backup_dir, keep=30):
    try:
        if not os.path.exists(path):
            return
        os.makedirs(backup_dir, exist_ok=True)
        day = datetime.now().strftime("%Y%m%d")
        base = os.path.basename(path)
        dest = os.path.join(backup_dir, f"{day}_{base}")
        if not os.path.exists(dest):
            shutil.copy2(path, dest)
        # prune old backups for this base
        files = sorted([p for p in os.listdir(backup_dir) if p.endswith("_" + base)])
        for old_name in files[:-keep]:
            try:
                os.remove(os.path.join(backup_dir, old_name))
            except Exception:
                pass
    except Exception:
        pass


def _save_predictions(data_dir, rows):
    path = _predictions_path(data_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows[-2000:], f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    _backup_file(path, os.path.join(data_dir, "backups"))


def _prediction_id(metal, horizon_days, latest_date, target_date):
    return f"{MODEL_VERSION}|{metal}|{int(horizon_days)}|{latest_date}|{target_date}"


def _actual_for_date(aligned, price_col, target_date_str):
    # Prefer exact trading day; else first available day on/after target within 7 calendar days;
    # else last available day before target within 3 calendar days.
    import pandas as pd
    if aligned is None or aligned.empty:
        return None, None
    target = pd.to_datetime(target_date_str).normalize()
    d = aligned[["date", price_col]].copy()
    d["date"] = pd.to_datetime(d["date"]).dt.normalize()
    d = d.dropna().sort_values("date")
    exact = d[d["date"] == target]
    if not exact.empty:
        r = exact.iloc[-1]
        return pd_to_iso(r["date"]), float(r[price_col])
    after = d[(d["date"] > target) & (d["date"] <= target + pd.Timedelta(days=7))]
    if not after.empty:
        r = after.iloc[0]
        return pd_to_iso(r["date"]), float(r[price_col])
    before = d[(d["date"] < target) & (d["date"] >= target - pd.Timedelta(days=3))]
    if not before.empty:
        r = before.iloc[-1]
        return pd_to_iso(r["date"]), float(r[price_col])
    return None, None


def _score_predictions(data_dir, aligned):
    import pandas as pd
    rows = _load_predictions(data_dir)
    if not rows:
        return rows, {"scored": 0, "pending": 0}
    changed = False
    scored_now = 0
    pending = 0
    latest_available = None
    if aligned is not None and not aligned.empty:
        try:
            latest_available = pd_to_iso(aligned["date"].max())
        except Exception:
            latest_available = None
    for r in rows:
        if not isinstance(r, dict):
            continue
        if r.get("status") == "scored":
            continue
        metal = r.get("metal")
        price_col = "gold_inr_10g" if metal == "gold" else "silver_inr_1kg" if metal == "silver" else None
        if aligned is None or aligned.empty or not price_col or price_col not in aligned.columns:
            pending += 1
            continue
        target_date = r.get("targetDate")
        if not target_date or (latest_available and target_date > latest_available):
            pending += 1
            continue
        actual_date, actual_price = _actual_for_date(aligned, price_col, target_date)
        if actual_price is None:
            # If target is far past the available data, keep pending (data gap) unless very old.
            pending += 1
            continue
        base = float(r.get("latestPriceInr") or 0)
        pred = float(r.get("predictedPriceInr") or 0)
        if base <= 0 or pred <= 0:
            r["status"] = "invalid"
            changed = True
            continue
        actual_change_pct = (actual_price / base - 1.0) * 100.0
        pred_change_pct = float(r.get("predictedChangePct") or ((pred / base - 1.0) * 100.0))
        err = actual_change_pct - pred_change_pct
        direction = r.get("direction")
        actual_dir = "UP" if actual_change_pct > 0.05 else "DOWN" if actual_change_pct < -0.05 else "FLAT"
        dir_hit = None
        if direction in ("UP", "DOWN"):
            dir_hit = bool(direction == actual_dir) if actual_dir in ("UP", "DOWN") else False
        elif direction == "FLAT":
            dir_hit = bool(abs(actual_change_pct) <= 0.25)
        in_range = None
        lo = r.get("rangeLowInr")
        hi = r.get("rangeHighInr")
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
            in_range = bool(lo <= actual_price <= hi)
        r.update({
            "status": "scored",
            "actualDate": actual_date,
            "actualPriceInr": round(actual_price, 2),
            "actualChangePct": round(actual_change_pct, 4),
            "actualDirection": actual_dir,
            "errorPct": round(err, 4),
            "absErrorPct": round(abs(err), 4),
            "directionHit": dir_hit,
            "inRange": in_range,
            "scoredAt": datetime.now(timezone.utc).isoformat(),
        })
        changed = True
        scored_now += 1
    # count pending after scoring pass
    pending = sum(1 for r in rows if isinstance(r, dict) and r.get("status") == "pending")
    if changed:
        try:
            _save_predictions(data_dir, rows)
        except Exception:
            pass
    return rows, {"scored": scored_now, "pending": pending}


def _record_prediction(data_dir, forecast_result):
    if not isinstance(forecast_result, dict) or not forecast_result.get("ok"):
        return
    sig = forecast_result.get("signal", {})
    latest = forecast_result.get("latest", {})
    metal = forecast_result.get("metal")
    horizon = int(forecast_result.get("horizonDays") or 0)
    latest_date = latest.get("date")
    target_date = sig.get("targetDate")
    if not (metal and horizon and latest_date and target_date):
        return
    row = {
        "id": _prediction_id(metal, horizon, latest_date, target_date),
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "metal": metal,
        "horizonDays": horizon,
        "modelVersion": MODEL_VERSION,
        "latestDate": latest_date,
        "targetDate": target_date,
        "latestPriceInr": latest.get("implied_inr"),
        "predictedPriceInr": sig.get("targetInr"),
        "predictedChangePct": sig.get("expectedChangePct"),
        "rangeLowInr": sig.get("rangeLowInr"),
        "rangeHighInr": sig.get("rangeHighInr"),
        "direction": sig.get("direction"),
        "confidence": sig.get("confidence"),
        "premiumPct": forecast_result.get("premiumPct"),
        "status": "pending",
    }
    rows = _load_predictions(data_dir)
    # upsert by id
    replaced = False
    for i, existing in enumerate(rows):
        if isinstance(existing, dict) and existing.get("id") == row["id"]:
            # keep scored result if already scored
            if existing.get("status") == "scored":
                row = {**row, **{k: existing.get(k) for k in ("status","actualDate","actualPriceInr","actualChangePct","actualDirection","errorPct","absErrorPct","directionHit","inRange","scoredAt")}}
            rows[i] = row
            replaced = True
            break
    if not replaced:
        rows.append(row)
    _save_predictions(data_dir, rows)


def _safe_mean(vals):
    vals = [float(v) for v in vals if isinstance(v, (int, float)) and math.isfinite(float(v))]
    if not vals:
        return None
    return sum(vals) / len(vals)


def _accuracy_summary(rows, metal=None, horizon_days=None, limit=None):
    items = []
    for r in rows:
        if not isinstance(r, dict) or r.get("status") != "scored":
            continue
        if metal and r.get("metal") != metal:
            continue
        if horizon_days and int(r.get("horizonDays") or 0) != int(horizon_days):
            continue
        items.append(r)
    items.sort(key=lambda x: (x.get("targetDate") or "", x.get("createdAt") or ""))
    if limit:
        items = items[-int(limit):]
    n = len(items)
    if n == 0:
        return {"count": 0}
    abs_errs = [r.get("absErrorPct") for r in items]
    errs = [r.get("errorPct") for r in items]
    hits = [1.0 if r.get("directionHit") else 0.0 for r in items if r.get("directionHit") is not None]
    ranges = [1.0 if r.get("inRange") else 0.0 for r in items if r.get("inRange") is not None]
    mae = _safe_mean(abs_errs)
    bias = _safe_mean(errs)  # actual - predicted
    rmse = None
    sq = [float(e) * float(e) for e in errs if isinstance(e, (int, float))]
    if sq:
        rmse = math.sqrt(sum(sq) / len(sq))
    return {
        "count": n,
        "directionalAccuracyPct": round(_safe_mean(hits) * 100, 2) if hits else None,
        "maePct": round(mae, 3) if mae is not None else None,
        "rmsePct": round(rmse, 3) if rmse is not None else None,
        "biasPct": round(bias, 3) if bias is not None else None,  # + means actual came in higher than predicted
        "rangeHitPct": round(_safe_mean(ranges) * 100, 2) if ranges else None,
    }


def _calibration_for(rows, metal, horizon_days):
    # Use recent scored predictions for same metal+horizon.
    recent = [r for r in rows if isinstance(r, dict) and r.get("status") == "scored" and r.get("metal") == metal and int(r.get("horizonDays") or 0) == int(horizon_days)]
    recent.sort(key=lambda x: (x.get("targetDate") or "", x.get("createdAt") or ""))
    recent = recent[-20:]
    stats = _accuracy_summary(recent)
    n = stats.get("count", 0)
    cal = {
        "applied": False,
        "samples": n,
        "biasPct": stats.get("biasPct"),
        "directionalAccuracyPct": stats.get("directionalAccuracyPct"),
        "confidenceScale": 1.0,
        "biasCorrectionPct": 0.0,
    }
    if n < 8:
        return cal
    bias = float(stats.get("biasPct") or 0.0)
    # Correct only part of observed bias, clamped hard.
    corr = max(-2.5, min(2.5, bias * 0.5))
    cal["biasCorrectionPct"] = round(corr, 3)
    # Confidence scale from realized direction accuracy (if available).
    hit = stats.get("directionalAccuracyPct")
    if hit is not None and n >= 10:
        # Map 35..65% hit rate to 0.85..1.10 scale, clamped.
        scale = 0.85 + ((float(hit) - 35.0) / 30.0) * 0.25
        cal["confidenceScale"] = round(max(0.85, min(1.10, scale)), 3)
    cal["applied"] = abs(cal["biasCorrectionPct"]) >= 0.01 or cal["confidenceScale"] != 1.0
    return cal


def import_local_prices(data_dir, csv_path, calibrate=True):
    """Import real local/MCX prices (CSV) to calibrate the implied-price premium.

    Required columns: date, and at least one of gold_inr_10g / silver_inr_1kg.
    Calibration finds the premium that minimizes relative error between implied
    and local prices, then persists it to config.json.
    """
    import numpy as np
    import pandas as pd

    if not csv_path or not os.path.exists(csv_path):
        return _err("Local prices CSV not found.")
    try:
        local = pd.read_csv(csv_path)
    except Exception as e:
        return _err("Could not read local prices CSV: " + str(e))
    if local.empty or "date" not in local.columns:
        return _err("CSV must contain 'date' and 'gold_inr_10g' and/or 'silver_inr_1kg' columns.")
    local["date"] = to_naive_datetime(local["date"]).dt.normalize()
    for c in ("gold_inr_10g", "silver_inr_1kg"):
        if c in local.columns:
            local[c] = pd.to_numeric(local[c], errors="coerce")
    local = local.dropna(subset=[c for c in ("gold_inr_10g", "silver_inr_1kg") if c in local.columns], how="all")
    local = local[(local.get("gold_inr_10g", pd.Series(dtype=float)) > 0) | (local.get("silver_inr_1kg", pd.Series(dtype=float)) > 0)]
    if local.empty:
        return _err("No valid positive price rows in CSV.")

    cfg = load_config(data_dir)
    gold, silver, fx = get_series(data_dir, force=False, status=None)
    if gold is None or silver is None or fx is None:
        return _err("Base COMEX/USDINR history unavailable; sync data first.")
    base = build_aligned(gold, silver, fx)
    base["gold_base"] = base["gold_usd_oz"] * base["usdinr"] / TROY_OZ_TO_GRAMS * 10.0
    base["silver_base"] = base["silver_usd_oz"] * base["usdinr"] / TROY_OZ_TO_GRAMS * 1000.0
    merged = local.merge(base[["date", "gold_base", "silver_base"]], on="date", how="inner")
    if merged.empty:
        return _err("No overlapping dates between CSV and COMEX/USDINR history.")

    ratios = []
    if "gold_inr_10g" in merged.columns:
        m = merged[["gold_base", "gold_inr_10g"]].dropna()
        ratios.extend((m["gold_inr_10g"] / m["gold_base"] - 1.0).tolist())
    if "silver_inr_1kg" in merged.columns:
        m = merged[["silver_base", "silver_inr_1kg"]].dropna()
        ratios.extend((m["silver_inr_1kg"] / m["silver_base"] - 1.0).tolist())
    ratios = [float(x) for x in ratios if math.isfinite(x)]
    if not ratios:
        return _err("No comparable price rows found.")
    premium = float(np.median(ratios)) * 100.0
    premium = max(-50.0, min(100.0, premium))

    if calibrate:
        cfg["premium_pct"] = round(premium, 4)
        save_config(data_dir, cfg)
        # clear forecast caches so next forecast uses new premium
        for metal in ("gold", "silver"):
            for h in (7, 30):
                p = _forecast_cache_path(data_dir, metal, h)
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except Exception:
                    pass
    return {
        "ok": True,
        "matchedRows": int(len(merged)),
        "calibration": {
            "premium_pct": round(premium, 4),
            "applied": bool(calibrate),
            "samples": int(len(merged)),
            "method": "median(local / COMEX-implied base - 1)",
        },
        "config": cfg,
    }


def get_prediction_accuracy(data_dir, limit=90):
    cfg = load_config(data_dir)
    status = {"stale": False, "failed": []}
    gold, silver, fx = get_series(data_dir, force=False, status=status)
    rows = _load_predictions(data_dir)
    scored_now = 0
    pending = 0
    if gold is not None and silver is not None and fx is not None:
        try:
            aligned = build_aligned(gold, silver, fx)
            if not aligned.empty:
                aligned = add_indian_prices(aligned, cfg.get("premium_pct", DEFAULT_PREMIUM_PCT))
                rows, meta = _score_predictions(data_dir, aligned)
                scored_now = meta.get("scored", 0)
                pending = meta.get("pending", 0)
            else:
                pending = sum(1 for r in rows if isinstance(r, dict) and r.get("status") == "pending")
        except Exception:
            pending = sum(1 for r in rows if isinstance(r, dict) and r.get("status") == "pending")
    else:
        pending = sum(1 for r in rows if isinstance(r, dict) and r.get("status") == "pending")
    # summary
    summary = {
        "overall": _accuracy_summary(rows, limit=limit),
        "gold7": _accuracy_summary(rows, metal="gold", horizon_days=7, limit=limit),
        "gold30": _accuracy_summary(rows, metal="gold", horizon_days=30, limit=limit),
        "silver7": _accuracy_summary(rows, metal="silver", horizon_days=7, limit=limit),
        "silver30": _accuracy_summary(rows, metal="silver", horizon_days=30, limit=limit),
        "pending": pending,
        "scored": sum(1 for r in rows if isinstance(r, dict) and r.get("status") == "scored"),
        "scoredNow": scored_now,
        "logCount": len([r for r in rows if isinstance(r, dict)]),
    }
    recent_scored = [r for r in rows if isinstance(r, dict) and r.get("status") == "scored"]
    recent_scored.sort(key=lambda x: (x.get("scoredAt") or x.get("targetDate") or ""), reverse=True)
    summary["recent"] = [{
        "metal": r.get("metal"), "horizonDays": r.get("horizonDays"), "targetDate": r.get("targetDate"),
        "predictedChangePct": r.get("predictedChangePct"), "actualChangePct": r.get("actualChangePct"),
        "directionHit": r.get("directionHit"), "absErrorPct": r.get("absErrorPct"), "inRange": r.get("inRange")
    } for r in recent_scored[:10]]
    return {"ok": True, "accuracy": summary, "logPath": _predictions_path(data_dir)}


def get_forecast(data_dir, metal, horizon_days, force=False):
    cfg = load_config(data_dir)
    status = {"stale": False, "failed": []}
    gold, silver, fx = get_series(data_dir, force=force, status=status)
    if gold is None or silver is None or fx is None:
        missing = []
        if gold is None:
            missing.append("COMEX Gold (GC=F)")
        if silver is None:
            missing.append("COMEX Silver (SI=F)")
        if fx is None:
            missing.append("USD/INR (INR=X)")
        return _err("Could not fetch market data: " + ", ".join(missing) + ".")
    aligned = build_aligned(gold, silver, fx)
    if aligned.empty:
        return _err("Not enough overlapping data across COMEX and USD/INR series.")
    premium = cfg.get("premium_pct", DEFAULT_PREMIUM_PCT)
    aligned = add_indian_prices(aligned, premium)
    aligned = merge_macro(aligned, get_macro(data_dir, force=force))
    aligned.attrs["stale"] = bool(status["stale"])
    aligned.attrs["premium_pct"] = float(premium)

    cache_path = _forecast_cache_path(data_dir, metal, horizon_days)
    key = _forecast_cache_key(aligned, metal, horizon_days, premium)
    res = None
    if not force:
        try:
            if os.path.exists(cache_path):
                with open(cache_path, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if isinstance(cached, dict) and cached.get("_cache_key") == key and cached.get("ok") is True:
                    res = dict(cached)
                    res["stale"] = bool(status["stale"])
                    res["cached"] = True
        except Exception:
            res = None

    try:
        if res is None:
            res = train_and_forecast(aligned, metal, horizon_days)
            if isinstance(res, dict) and res.get("ok"):
                to_store = dict(res)
                to_store["_cache_key"] = key
                try:
                    with open(cache_path, "w", encoding="utf-8") as f:
                        json.dump(to_store, f, ensure_ascii=False)
                except Exception:
                    pass
        if not isinstance(res, dict) or not res.get("ok"):
            return res

        # Score matured predictions, then apply safe calibration based on realized outcomes.
        rows, score_meta = _score_predictions(data_dir, aligned)
        cal = _calibration_for(rows, metal, horizon_days)
        res = dict(res)
        res["premiumPct"] = float(premium)
        raw_for_log = json.loads(json.dumps(res, ensure_ascii=False))  # log raw model output (pre-calibration)
        if cal.get("applied"):
            sig = dict(res.get("signal", {}))
            latest_price = float(res.get("latest", {}).get("implied_inr") or 0)
            pred_ret = float(sig.get("expectedChangePct") or 0) / 100.0
            corr = float(cal.get("biasCorrectionPct") or 0) / 100.0
            adj_ret = max(-0.35, min(0.35, pred_ret + corr))
            if latest_price > 0:
                target = latest_price * (1.0 + adj_ret)
                low = float(sig.get("rangeLowInr") or target)
                high = float(sig.get("rangeHighInr") or target)
                width_low = latest_price * (1.0 + pred_ret) - low
                width_high = high - latest_price * (1.0 + pred_ret)
                sig["expectedChangePct"] = round(adj_ret * 100, 3)
                sig["targetInr"] = round(target, 2)
                sig["rangeLowInr"] = round(target - width_low, 2)
                sig["rangeHighInr"] = round(target + width_high, 2)
                band = max(1e-9, (high - low) / max(latest_price, 1e-9) / 2.0)
                threshold = max(0.0015, 0.15 * band)
                if adj_ret > threshold:
                    sig["direction"] = "UP"
                elif adj_ret < -threshold:
                    sig["direction"] = "DOWN"
                else:
                    sig["direction"] = "FLAT"
            sig["confidence"] = int(round(max(35, min(95, float(sig.get("confidence") or 50) * float(cal.get("confidenceScale") or 1.0)))))
            # Recompute low-confidence zone after calibration
            band = max(1e-9, (float(sig.get("rangeHighInr") or 0) - float(sig.get("rangeLowInr") or 0)) / max(latest_price, 1e-9) / 2.0)
            strength = min(1.0, abs(adj_ret) / band)
            hit = cal.get("directionalAccuracyPct")
            low = bool(sig["direction"] == "FLAT" or strength < 0.15 or (hit is not None and float(hit) < 53.0 and strength < 0.25))
            sig["lowConfidence"] = low
            sig["tradeZone"] = "LOW_CONFIDENCE" if low else "ACTIONABLE"
            if low:
                sig["confidence"] = min(sig["confidence"], 55)
            res["signal"] = sig
            # adjust forecast path points to match calibrated target
            pts = []
            base_pts = res.get("forecast") or []
            orig = float((res.get("latest", {}) or {}).get("implied_inr") or 0)
            orig_target = orig * (1.0 + pred_ret) if orig else 0
            new_target = float(sig.get("targetInr") or 0)
            for p in base_pts:
                if not isinstance(p, dict):
                    continue
                pp = dict(p)
                if orig > 0 and orig_target != 0 and "predicted_inr" in pp:
                    frac = (float(pp["predicted_inr"]) - orig) / (orig_target - orig) if (orig_target - orig) != 0 else 1.0
                    frac = max(0.0, min(1.5, frac))
                    delta = (new_target - (orig * (1.0 + pred_ret))) * frac
                    for k in ("predicted_inr", "lower_inr", "upper_inr"):
                        if k in pp and isinstance(pp[k], (int, float)):
                            pp[k] = round(float(pp[k]) + delta, 2)
                    pts.append(pp)
                else:
                    pts.append(pp)
            if pts:
                res["forecast"] = pts
        res["calibration"] = cal
        res["accuracyMeta"] = score_meta
        try:
            _record_prediction(data_dir, raw_for_log)
        except Exception:
            pass
        # Attach compact accuracy summary for the UI
        try:
            rows2 = _load_predictions(data_dir)
            res["accuracy"] = {
                "selected": _accuracy_summary(rows2, metal=metal, horizon_days=horizon_days, limit=30),
                "overall": _accuracy_summary(rows2, limit=90),
                "pending": sum(1 for r in rows2 if isinstance(r, dict) and r.get("status") == "pending"),
                "scored": sum(1 for r in rows2 if isinstance(r, dict) and r.get("status") == "scored"),
                "recent": [{
                    "metal": r.get("metal"), "horizonDays": r.get("horizonDays"), "targetDate": r.get("targetDate"),
                    "predictedChangePct": r.get("predictedChangePct"), "actualChangePct": r.get("actualChangePct"),
                    "directionHit": r.get("directionHit"), "absErrorPct": r.get("absErrorPct")
                } for r in sorted([r for r in rows2 if isinstance(r, dict) and r.get("status")=="scored"], key=lambda x:(x.get("scoredAt") or ""), reverse=True)[:5]],
            }
        except Exception:
            pass
        # avoid leaking cache key to UI
        res.pop("_cache_key", None)
        return res
    except Exception as e:
        return _err(str(e))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    args = parser.parse_args()
    data_dir = args.data_dir
    os.makedirs(data_dir, exist_ok=True)

    def finish(result):
        sys.stdout.write(json.dumps(result, ensure_ascii=False))
        return 0

    try:
        raw = sys.stdin.read()
        req = json.loads(raw) if raw and raw.strip() else {}
    except Exception as e:
        sys.stdout.write(json.dumps(_err(f"Invalid request JSON: {e}")))
        return 0

    action = (req.get("action") or "dashboard").lower()
    try:
        if action == "dashboard":
            res = get_dashboard(data_dir, force=False)
        elif action == "sync":
            res = get_dashboard(data_dir, force=True)
        elif action == "accuracy":
            res = get_prediction_accuracy(data_dir)
        elif action == "import_local_prices":
            res = import_local_prices(data_dir, req.get("path"), calibrate=bool(req.get("calibrate", True)))
        elif action == "forecast":
            metal = str(req.get("metal") or "gold").lower()
            if metal not in ("gold", "silver"):
                metal = "gold"
            try:
                horizon = int(req.get("horizonDays") or 30)
            except (TypeError, ValueError):
                res = _err("horizonDays must be an integer (7 or 30).")
                return finish(res)
            if horizon not in (7, 30):
                horizon = 30
            res = get_forecast(data_dir, metal, horizon, force=False)
        elif action == "set_config":
            cfg = load_config(data_dir)
            if "premium_pct" in req:
                try:
                    premium = float(req["premium_pct"])
                except (TypeError, ValueError):
                    res = _err("premium_pct must be a finite number between -50 and 100.")
                    return finish(res)
                if not math.isfinite(premium) or premium < -50.0 or premium > 100.0:
                    res = _err("premium_pct must be a finite number between -50 and 100.")
                    return finish(res)
                cfg["premium_pct"] = premium
            save_config(data_dir, cfg)
            res = {"ok": True, "config": cfg}
        else:
            res = _err(f"Unknown action: {action}")
    except Exception as e:
        res = _err(str(e))

    return finish(res)


if __name__ == "__main__":
    import pandas as pd  # noqa: F401
    raise SystemExit(main())
