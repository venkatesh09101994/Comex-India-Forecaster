# Comex India Forecaster

Desktop app (Electron + Python sidecar) that estimates **Indian Gold/Silver prices** from **COMEX** movement + **USD/INR** (free Yahoo Finance data, no API key) and produces a **future price forecast** with walk-forward backtesting and realized-outcome calibration.

> Not investment advice. Forecasts are probabilistic and can be wrong, especially around news/volatility/regime changes.

## What it does
- Fetches daily historical data (free, no API key) via Yahoo Finance:
  - COMEX Gold: `GC=F`, COMEX Silver: `SI=F`, USD/INR: `INR=X`
  - Optional macro series (non-fatal if unavailable): DXY `DX-Y.NYB`, US 10Y `^TNX`, Crude `CL=F`
- Computes **implied Indian price** (no MCX feed required):
  - Gold: INR per 10g; Silver: INR per 1kg
  - Formula: `COMEX (USD/oz) * USDINR / 31.1034768 * unit * (1 + premium%)`
- Runs an **expanding walk-forward backtest** (time-series safe, no look-ahead) with tuned `StandardScaler + Ridge`.
- Produces a **future forecast** (7D / 30D): direction, confidence, trade zone (`ACTIONABLE` / `LOW_CONFIDENCE`), target, and empirical range band.
- **Logs every forecast** and auto-scores matured predictions against actual implied prices, applying guarded bias/confidence calibration with automatic daily backups.
- **Settings + calibration**: adjust India premium, or import real local/MCX prices from CSV to calibrate the premium automatically.
- **Export CSV** of history and forecast.
- Packs as a Windows **portable EXE** with a custom app icon (Electron Builder).

## Important limitations
- **Indian price is implied**, not official MCX. Default premium is 12%; calibrate to your local market in Settings or via CSV import.
- Uses free Yahoo Finance data (unofficial). Data can be delayed/missing/revised. Offline mode falls back to cached CSVs and shows "Cached data (sync failed)".
- **No intraday**. Daily horizon only (by design).
- This is a decision-support signal, not a guarantee.

## Project structure
- `src/main/` - Electron main process and Python sidecar bridge
- `src/preload/` - secure IPC bridge
- `src/renderer/` - React UI (Vite + lightweight-charts)
- `python/engine.py` - Python sidecar (data fetch, backtest, forecast, calibration, CLI)
- `python/build_sidecar.ps1` - PyInstaller sidecar build
- `tests/` - automated engine tests (pytest) and packaged UI E2E (CDP)
- `resources/icon.ico` - Windows app icon

## Prerequisites (development)
- Node.js 18+ (recommended 20+)
- Python 3.10+ available as `python` (or create `python/.venv`)
- Internet access (for Yahoo Finance data)

## Setup (development)

```bash
npm install
cd python
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install pytest
cd ..
```

## Run in dev

```bash
npm run dev
```

## Tests

```bash
# Engine unit/integration tests (offline, cached CSVs)
python\.venv\Scripts\python.exe -m pytest tests -q

# Packaged UI E2E (launch the EXE with --remote-debugging-port=9222 first)
node tests/qa_ui.mjs 9222
```

## How forecasting works
- 23+ daily features from COMEX and USD/INR returns, realized volatility, trend/mean-reversion, RSI-14, COMEX×FX carry, day-of-week, plus optional macro returns (DXY/US10Y/crude).
- Model: expanding-window walk-forward `StandardScaler + Ridge` with closed-form incremental sufficient statistics for fast evaluation (no look-ahead).
- Uncertainty band: empirical out-of-sample residual quantiles blended with standard deviation.
- Signal: direction, calibrated confidence, low-confidence zone when signal-to-noise is weak; guarded bias/confidence adjustment from matured predictions.

## Build portable EXE (Windows)

```powershell
npm run dist:all
```

Or step by step:

```powershell
npm run py:build   # python/dist/engine.exe + python/dist/_internal/
npm run dist       # release/Comex-India-Forecaster-0.1.0-Portable.exe
```

The sidecar uses PyInstaller `--onedir` so startup stays ~1s; forecast caching keeps repeat requests instant.

## Data & calibration
App data lives at `%APPDATA%/comex-india-forecaster/data/`:
- `config.json` - `premium_pct` (default `12.0`)
- `gold_comex.csv`, `silver_comex.csv`, `usdinr.csv`, optional `dxy.csv`, `us10y.csv`, `crude.csv`
- `forecast_<metal>_<horizon>.json` - model forecast caches
- `predictions_log.json` + `backups/` - realized-outcome accuracy log and daily backups

### Import real local prices
In **Settings → Import real local / MCX prices (CSV)**, provide a CSV with `date` and at least one of `gold_inr_10g` / `silver_inr_1kg`. Dates must overlap the cached COMEX/USDINR history. The app sets `premium_pct` to the median `local / COMEX-base - 1` and refreshes forecasts. Back up this folder periodically for safety.

## Notes
- Yearly/seasonal drift and local taxes vary; recalibrate premium periodically.
- For official MCX accuracy, use a licensed MCX feed or accurate local price CSVs.
