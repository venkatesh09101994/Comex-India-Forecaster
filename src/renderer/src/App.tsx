import React, { useEffect, useRef, useState } from 'react'
import { createChart, ColorType, IChartApi, LineStyle } from 'lightweight-charts'
import type { DashboardPayload, ForecastResult, Metal, EngineError } from './types'

function isErr(x: any): x is EngineError {
  return x && x.ok === false && typeof x.error === 'string'
}

function fmtINR(n?: number, digits = 0) {
  if (n == null || !Number.isFinite(n)) return '—'
  return n.toLocaleString('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: digits, minimumFractionDigits: digits })
}
function fmtNum(n?: number, digits = 2) {
  if (n == null || !Number.isFinite(n)) return '—'
  return n.toLocaleString('en-IN', { maximumFractionDigits: digits, minimumFractionDigits: digits })
}
function pct(n?: number) {
  if (n == null || !Number.isFinite(n)) return '—'
  const sign = n > 0 ? '+' : ''
  return `${sign}${n.toFixed(2)}%`
}

function Card({ label, value, delta, sub }: { label: string; value: string; delta?: string; sub?: string }) {
  const toneClass = delta?.trim().startsWith('+') ? 'up' : delta?.trim().startsWith('-') ? 'down' : ''
  return (
    <div className="panel card">
      <div className="card-label">{label}</div>
      <div className="card-value">{value}</div>
      {(delta || sub) && <div className={`card-delta ${toneClass}`}>{delta}{delta && sub ? ' · ' : ''}{sub}</div>}
    </div>
  )
}

export function App() {
  const [metal, setMetal] = useState<Metal>('gold')
  const [horizon, setHorizon] = useState<30 | 7>(30)
  const [dashboard, setDashboard] = useState<DashboardPayload | null>(null)
  const [forecast, setForecast] = useState<ForecastResult | null>(null)
  const [loadingDash, setLoadingDash] = useState(true)
  const [loadingForecast, setLoadingForecast] = useState(true)
  const [dashError, setDashError] = useState<string | null>(null)
  const [forecastError, setForecastError] = useState<string | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const [premiumInput, setPremiumInput] = useState('')
  const [settingsMsg, setSettingsMsg] = useState<string | null>(null)
  const [settingsBusy, setSettingsBusy] = useState(false)
  const [dataDir, setDataDir] = useState<string | null>(null)

  const chartRef = useRef<HTMLDivElement | null>(null)
  const chartApi = useRef<IChartApi | null>(null)
  const dashReq = useRef(0)
  const forecastReq = useRef(0)

  async function loadDashboard(sync = false) {
    const reqId = ++dashReq.current
    try {
      if (sync) setSyncing(true)
      else setLoadingDash(true)
      setDashError(null)
      const res = sync ? await window.comex.syncNow() : await window.comex.getDashboard()
      if (reqId !== dashReq.current) return
      if (isErr(res)) throw new Error(res.error)
      setDashboard(res)
    } catch (e: any) {
      if (reqId === dashReq.current) setDashError(e?.message || String(e))
    } finally {
      if (reqId === dashReq.current) {
        setLoadingDash(false)
        setSyncing(false)
      }
    }
  }

  async function loadForecast(m: Metal, h: number) {
    const reqId = ++forecastReq.current
    try {
      setLoadingForecast(true)
      setForecastError(null)
      const res = await window.comex.getForecast({ metal: m, horizonDays: h })
      if (reqId !== forecastReq.current) return
      if (isErr(res)) throw new Error(res.error)
      setForecast(res)
    } catch (e: any) {
      if (reqId === forecastReq.current) {
        setForecastError(e?.message || String(e))
        setForecast(null)
      }
    } finally {
      if (reqId === forecastReq.current) setLoadingForecast(false)
    }
  }

  async function handleSync() {
    await loadDashboard(true)
    await loadForecast(metal, horizon)
  }

  function openSettings() {
    setPremiumInput(dashboard ? String(dashboard.premiumPct) : '12')
    setSettingsMsg(null)
    setShowSettings(true)
  }

  async function handleSavePremium() {
    const v = Number(premiumInput)
    if (!Number.isFinite(v) || v < -50 || v > 100) {
      setSettingsMsg('Enter a number between -50 and 100.')
      return
    }
    setSettingsBusy(true)
    setSettingsMsg(null)
    try {
      const r = await window.comex.setPremium(v)
      if (r && r.ok === false) throw new Error(r.error || 'Could not update premium.')
      setSettingsMsg(`Premium updated to ${v}%. Refreshing forecast...`)
      await handleSync()
    } catch (e: any) {
      setSettingsMsg(e?.message || String(e))
    } finally {
      setSettingsBusy(false)
    }
  }

  async function handleImportPrices() {
    setSettingsBusy(true)
    setSettingsMsg(null)
    try {
      const r = await window.comex.importLocalPrices({ path: dataDir || '', calibrate: true })
      if (r && r.ok === false) throw new Error(r.error || 'Import failed.')
      setSettingsMsg(`Imported ${r?.matchedRows ?? 0} rows. Calibrated premium to ${r?.calibration?.premium_pct ?? '—'}%.`)
      await handleSync()
    } catch (e: any) {
      setSettingsMsg(e?.message || String(e))
    } finally {
      setSettingsBusy(false)
    }
  }

  async function handleExportCsv() {
    if (!f) return
    const rows = [
      ['date', 'implied_inr', 'comex_usd_oz', 'usdinr'],
      ...f.history.map((p) => [p.date, p.implied_inr, p.comex_usd_oz, p.usdinr]),
      [],
      ['forecast_date', 'predicted_inr', 'lower_inr', 'upper_inr'],
      ...f.forecast.map((p) => [p.date, p.predicted_inr, p.lower_inr, p.upper_inr]),
    ]
    const csv = rows.map((r) => r.join(',')).join('\n')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
    a.download = `comex-${metal}-${horizon}d-${f.latest.date}.csv`
    a.click()
    URL.revokeObjectURL(a.href)
  }

  useEffect(() => { loadDashboard(false) }, [])
  useEffect(() => { loadForecast(metal, horizon) }, [metal, horizon])

  // Only render chart data that matches the currently selected metal/horizon.
  const visibleForecast = forecast && forecast.metal === metal && forecast.horizonDays === horizon ? forecast : null

  useEffect(() => {
    if (!chartRef.current) return
    if (chartApi.current) {
      chartApi.current.remove()
      chartApi.current = null
    }
    const chart = createChart(chartRef.current, {
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor: '#9aa9ba' },
      grid: { vertLines: { color: 'rgba(255,255,255,0.04)' }, horzLines: { color: 'rgba(255,255,255,0.04)' } },
      rightPriceScale: { borderColor: 'rgba(255,255,255,0.08)' },
      timeScale: { borderColor: 'rgba(255,255,255,0.08)' },
      crosshair: { vertLine: { color: 'rgba(255,255,255,0.2)' }, horzLine: { color: 'rgba(255,255,255,0.2)' } },
      height: chartRef.current.clientHeight || 380,
      width: chartRef.current.clientWidth,
    })
    chartApi.current = chart

    if (visibleForecast && visibleForecast.history && visibleForecast.history.length) {
      const histSeries = chart.addLineSeries({ color: metal === 'gold' ? '#d7b46a' : '#b9c7d8', lineWidth: 2, title: 'Implied INR' })
      histSeries.setData(visibleForecast.history.map((p) => ({ time: p.date, value: p.implied_inr })))

      if (visibleForecast.forecast && visibleForecast.forecast.length) {
        const lastHist = visibleForecast.history[visibleForecast.history.length - 1]
        const pred = chart.addLineSeries({ color: '#7cc7ff', lineWidth: 2, lineStyle: LineStyle.Dashed, title: 'Forecast' })
        pred.setData([{ time: lastHist.date, value: lastHist.implied_inr }, ...visibleForecast.forecast.map((p) => ({ time: p.date, value: p.predicted_inr }))] as any)

        const upper = chart.addLineSeries({ color: 'rgba(124,199,255,0.35)', lineWidth: 1, lineStyle: LineStyle.Dotted, title: 'Upper band' })
        const lower = chart.addLineSeries({ color: 'rgba(124,199,255,0.35)', lineWidth: 1, lineStyle: LineStyle.Dotted, title: 'Lower band' })
        upper.setData([{ time: lastHist.date, value: lastHist.implied_inr }, ...visibleForecast.forecast.map((p) => ({ time: p.date, value: p.upper_inr }))] as any)
        lower.setData([{ time: lastHist.date, value: lastHist.implied_inr }, ...visibleForecast.forecast.map((p) => ({ time: p.date, value: p.lower_inr }))] as any)
      }
      chart.timeScale().fitContent()
    }

    const ro = new ResizeObserver(() => {
      if (!chartRef.current || !chartApi.current) return
      chartApi.current.applyOptions({ width: chartRef.current.clientWidth, height: chartRef.current.clientHeight || 380 })
    })
    ro.observe(chartRef.current)
    return () => {
      ro.disconnect()
      chart.remove()
      if (chartApi.current === chart) chartApi.current = null
    }
  }, [visibleForecast, metal])

  const metalLabel = metal === 'gold' ? 'Gold' : 'Silver'
  const unit = metal === 'gold' ? 'INR / 10g' : 'INR / 1kg'
  const f = loadingForecast ? null : visibleForecast
  const signal = f?.signal
  const signalTone = signal?.direction === 'UP' ? 'up' : signal?.direction === 'DOWN' ? 'down' : ''
  const errors = [dashError, forecastError].filter(Boolean) as string[]

  return (
    <div className="app">
      <div className="header">
        <div>
          <div className="eyebrow">COMEX-driven Indian Price Intelligence</div>
          <h1>Gold & Silver Forecast (India)</h1>
          <p className="sub">Free-source forecast using COMEX + USD/INR movement. No intraday. Implied Indian price with configurable premium logic. Not investment advice.</p>
        </div>
        <div className="header-actions">
          <div className="status">
            <span className={`dot ${errors.length ? 'err' : dashboard ? 'ok' : ''}`}></span>
            <span>
              {loadingDash ? 'Loading...' : syncing ? 'Syncing...' : dashboard?.stale ? 'Cached data (sync failed)' : dashboard ? `Synced ${dashboard.lastSync}` : 'Not synced'}
            </span>
          </div>
          <button className="ghost" onClick={openSettings} aria-label="Open settings">Settings</button>
          <button className="primary" onClick={handleSync} disabled={syncing || loadingDash}>
            {syncing ? 'Syncing...' : 'Sync now'}
          </button>
        </div>
      </div>

      {errors.length > 0 && (
        <div className="panel" style={{ padding: 14, marginBottom: 14, borderColor: 'rgba(255,120,120,0.25)' }}>
          <div style={{ color: '#ffb0b0', fontWeight: 600, marginBottom: 6 }}>Could not load data</div>
          {errors.map((msg, i) => <div className="error" key={i}>{msg}</div>)}
          <div className="note">Cached CSVs are used when Yahoo Finance is unavailable. Check internet access and try Sync; in development also verify Python dependencies (see README).</div>
        </div>
      )}

      <div className="grid">
        <Card label="Gold (India implied)" value={dashboard ? fmtINR(dashboard.gold.price, 0) : '—'} delta={dashboard ? pct(dashboard.gold.changePercent) : undefined} sub="per 10g" />
        <Card label="Silver (India implied)" value={dashboard ? fmtINR(dashboard.silver.price, 0) : '—'} delta={dashboard ? pct(dashboard.silver.changePercent) : undefined} sub="per 1kg" />
        <Card label="COMEX Gold / Silver" value={dashboard ? `${fmtNum(dashboard.comexGold.price, 2)} / ${fmtNum(dashboard.comexSilver.price, 2)}` : '—'} delta={dashboard ? `G ${pct(dashboard.comexGold.changePercent)} · S ${pct(dashboard.comexSilver.changePercent)}` : undefined} sub="USD per oz" />
        <Card label="USD/INR" value={dashboard ? fmtNum(dashboard.usdinr.price, 4) : '—'} delta={dashboard ? pct(dashboard.usdinr.changePercent) : undefined} sub={dashboard ? `Premium ${fmtNum(dashboard.premiumPct, 2)}%` : undefined} />
      </div>

      <div className="main-grid">
        <div className="panel chart-panel">
          <div className="panel-head">
            <div>
              <div className="panel-title">{metalLabel} implied Indian price & forecast</div>
              <div className="panel-sub">History (solid) + forecast (dashed) with ~90% range band. Unit: {unit}.</div>
            </div>
            <div className="controls">
              <div className="seg">
                <button className={metal === 'gold' ? 'active' : ''} onClick={() => setMetal('gold')}>Gold</button>
                <button className={metal === 'silver' ? 'active' : ''} onClick={() => setMetal('silver')}>Silver</button>
              </div>
              <div className="seg">
                <button className={horizon === 30 ? 'active' : ''} onClick={() => setHorizon(30)}>30D</button>
                <button className={horizon === 7 ? 'active' : ''} onClick={() => setHorizon(7)}>7D</button>
              </div>
              <button className="ghost" onClick={handleExportCsv} disabled={!visibleForecast} title="Export history and forecast CSV">Export CSV</button>
            </div>
          </div>
          <div className="chart" ref={chartRef} />
          <div className="note">Model uses daily COMEX + USD/INR features and walk-forward backtest. Ranges are indicative, not guarantees.</div>
        </div>

        <div className="panel side">
          <div>
            <div className="panel-title">Forecast signal</div>
            <div className="panel-sub">Target horizon: {horizon} days (no intraday){loadingForecast ? ' · Updating...' : ''}</div>
          </div>

          <div className="forecast-box">
            <div className="muted" style={{ fontSize: 12, textTransform: 'uppercase', letterSpacing: '.08em' }}>Direction</div>
            <div className={`forecast-dir ${signalTone}`}>{loadingForecast ? 'Loading...' : (signal?.direction || '—')}</div>
            <div style={{ fontSize: 14, marginBottom: 6 }}>Confidence: <strong>{signal ? `${signal.confidence}%` : '—'}</strong></div>
            <div className="muted" style={{ fontSize: 13 }}>Expected move: <span className={signalTone}>{signal ? pct(signal.expectedChangePct) : '—'}</span></div>
            {signal?.tradeZone && (
              <div style={{ marginTop: 8 }}>
                <span className={`zone-pill ${signal.lowConfidence ? 'low' : 'ok'}`}>
                  {signal.lowConfidence ? 'Low-confidence zone · wait/reduce size' : 'Actionable signal'}
                </span>
              </div>
            )}
          </div>

          <div>
            <div className="metric"><span className="k">Latest implied price</span><span className="v">{f ? fmtINR(f.latest.implied_inr, 0) : '—'}</span></div>
            <div className="metric"><span className="k">Target ({f?.signal.targetDate || '—'})</span><span className="v">{f ? fmtINR(f.signal.targetInr, 0) : '—'}</span></div>
            <div className="metric"><span className="k">Expected range</span><span className="v">{f ? `${fmtINR(f.signal.rangeLowInr, 0)} – ${fmtINR(f.signal.rangeHighInr, 0)}` : '—'}</span></div>
            <div className="metric"><span className="k">Latest COMEX / USDINR</span><span className="v">{f ? `${fmtNum(f.latest.comex_usd_oz, 2)} / ${fmtNum(f.latest.usdinr, 4)}` : '—'}</span></div>
          </div>

          <div>
            <div className="panel-title" style={{ fontSize: 14, marginBottom: 8 }}>Key drivers (latest)</div>
            {(f?.drivers || []).map((d) => (
              <div className="metric" key={d.label}>
                <span className="k">{d.label}</span>
                <span className={`v ${d.value.startsWith('+') ? 'up' : d.value.startsWith('-') ? 'down' : ''}`}>{d.value}</span>
              </div>
            ))}
            {!f && !loadingForecast && <div className="muted">No forecast loaded.</div>}
          </div>
        </div>
      </div>

      <div className="panel table-panel">
        <div className="panel-head">
          <div>
            <div className="panel-title">Backtest (walk-forward)</div>
            <div className="panel-sub">Out-of-sample evaluation on historical daily data (no look-ahead).</div>
          </div>
          <div className="muted" style={{ fontSize: 12 }}>{f ? `Samples: ${f.backtest.samples} (train ${f.backtest.trainSamples} / test ${f.backtest.testSamples})` : ''}</div>
        </div>
        <table>
          <thead>
            <tr>
              <th>Metric</th>
              <th>Value</th>
              <th>What it means</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Directional accuracy</td>
              <td>{f ? `${f.backtest.directionalAccuracyPct.toFixed(2)}%` : '—'}</td>
              <td style={{ color: '#9aa9ba', textAlign: 'left' }}>How often the predicted direction matched actual move on test window.</td>
            </tr>
            <tr>
              <td>MAE (horizon return)</td>
              <td>{f ? `${f.backtest.maePct.toFixed(3)}%` : '—'}</td>
              <td style={{ color: '#9aa9ba', textAlign: 'left' }}>Average absolute error of predicted return over the horizon.</td>
            </tr>
            <tr>
              <td>RMSE (horizon return)</td>
              <td>{f ? `${f.backtest.rmsePct.toFixed(3)}%` : '—'}</td>
              <td style={{ color: '#9aa9ba', textAlign: 'left' }}>Error measure penalizing larger misses.</td>
            </tr>
          </tbody>
        </table>
        <div className="note">
          {(f?.notes || dashboard?.notes || ['Free data source: Yahoo Finance (no API key). Indian price is implied from COMEX x USD/INR plus premium adjustment; not official MCX.']).map((n, i) => (
            <div key={i}>• {n}</div>
          ))}
        </div>
      </div>

      <div className="panel table-panel" style={{ marginTop: 14 }}>
        <div className="panel-head">
          <div>
            <div className="panel-title">Prediction accuracy (realized outcomes)</div>
            <div className="panel-sub">Logs each forecast locally and auto-scores it when the target date is reached. Used for safe calibration (bias/confidence), not blind overfitting.</div>
          </div>
          <div className="muted" style={{ fontSize: 12 }}>
            {f?.accuracy ? `Scored: ${f.accuracy.scored ?? 0} · Pending: ${f.accuracy.pending ?? 0}` : 'No accuracy log yet'}
          </div>
        </div>
        <table>
          <thead>
            <tr>
              <th>Scope</th>
              <th>Scored</th>
              <th>Direction hit</th>
              <th>MAE</th>
              <th>Bias (actual-pred)</th>
            </tr>
          </thead>
          <tbody>
            {(() => {
              const sel = f?.accuracy?.selected
              const overall = f?.accuracy?.overall
              const fmtPct = (v: number | null | undefined, d = 2) => (v == null || !Number.isFinite(v)) ? '—' : `${v.toFixed(d)}%`
              const row = (label: string, b: any) => (
                <tr key={label}>
                  <td>{label}</td>
                  <td>{b?.count ?? 0}</td>
                  <td>{b?.count ? fmtPct(b.directionalAccuracyPct, 2) : '—'}</td>
                  <td>{b?.count ? fmtPct(b.maePct, 3) : '—'}</td>
                  <td>{b?.count ? fmtPct(b.biasPct, 3) : '—'}</td>
                </tr>
              )
              return <>
                {row(`Selected (${metalLabel} ${horizon}D)`, sel)}
                {row('Overall (all)', overall)}
              </>
            })()}
          </tbody>
        </table>
        <div className="note">
          {f?.calibration?.applied ? (
            <div>• Auto-calibration applied from realized outcomes ({f.calibration.samples} samples): bias correction {pct(f.calibration.biasCorrectionPct || 0)}, confidence scale {fmtNum(f.calibration.confidenceScale || 1, 2)}x.</div>
          ) : (
            <div>• Auto-calibration activates after enough matured predictions are scored (min 8 for bias, 10 for confidence). Until then, raw model output is shown.</div>
          )}
          <div>• Accuracy is measured against the app's implied India price (COMEX×USDINR+premium), not MCX spot. Local log is stored in the app data folder.</div>
        </div>
      </div>
      {showSettings && (
        <div className="modal-backdrop" onClick={() => setShowSettings(false)}>
          <div className="modal" role="dialog" aria-modal="true" aria-label="Settings" onClick={(e) => e.stopPropagation()}>
            <div className="panel-head">
              <div>
                <div className="panel-title">Settings &amp; calibration</div>
                <div className="panel-sub">Tune the India premium and calibrate against your real local prices (CSV).</div>
              </div>
              <button className="ghost" onClick={() => setShowSettings(false)} aria-label="Close settings">Close</button>
            </div>

            <div className="setting-block">
              <label htmlFor="premium-input">India premium / tax adjustment (%)</label>
              <div className="settings-row">
                <input id="premium-input" type="number" step="0.1" min="-50" max="100" value={premiumInput} onChange={(e) => setPremiumInput(e.target.value)} />
                <button className="primary" onClick={handleSavePremium} disabled={settingsBusy}>Save &amp; refresh</button>
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>Default 12%. Match to your local gold/jeweller price for more accurate implied INR levels.</div>
            </div>

            <div className="setting-block">
              <label htmlFor="local-csv">Import real local / MCX prices (CSV)</label>
              <div className="settings-row">
                <input id="local-csv" type="text" placeholder="C:\path\to\local_prices.csv" value={dataDir || ''} onChange={(e) => setDataDir(e.target.value)} />
                <button className="ghost" onClick={handleImportPrices} disabled={settingsBusy || !dataDir}>Import &amp; calibrate</button>
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>CSV columns: date, gold_inr_10g and/or silver_inr_1kg. Sets premium to the median local-to-COMEX ratio. You can also paste a path to a CSV inside the app data folder.</div>
            </div>

            {settingsMsg && <div className="note" role="status">{settingsMsg}</div>}
          </div>
        </div>
      )}
    </div>
  )
}
