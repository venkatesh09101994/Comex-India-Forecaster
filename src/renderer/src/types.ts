export type Metal = 'gold' | 'silver'

export interface Quote {
  symbol: string
  name: string
  price: number
  currency: string
  change: number
  changePercent: number
  asOf: string | null
  source: string
}

export interface ForecastPoint {
  date: string
  predicted_inr: number
  lower_inr: number
  upper_inr: number
}

export interface HistoryPoint {
  date: string
  implied_inr: number
  comex_usd_oz: number
  usdinr: number
}

export interface DriverRow {
  label: string
  value: string
}

export interface AccuracyBucket {
  count: number
  directionalAccuracyPct?: number | null
  maePct?: number | null
  rmsePct?: number | null
  biasPct?: number | null
  rangeHitPct?: number | null
}

export interface AccuracySummary {
  selected?: AccuracyBucket
  overall?: AccuracyBucket
  pending?: number
  scored?: number
}

export interface CalibrationInfo {
  applied: boolean
  samples: number
  biasPct?: number | null
  directionalAccuracyPct?: number | null
  confidenceScale?: number
  biasCorrectionPct?: number
}

export interface ForecastResult {
  ok: true
  metal: Metal
  horizonDays: number
  generatedAt: string
  unit: string
  premiumPct?: number
  latest: {
    date: string
    comex_usd_oz: number
    usdinr: number
    implied_inr: number
  }
  signal: {
    direction: 'UP' | 'DOWN' | 'FLAT'
    tradeZone?: 'ACTIONABLE' | 'LOW_CONFIDENCE'
    lowConfidence?: boolean
    confidence: number
    expectedChangePct: number
    targetDate: string
    targetInr: number
    rangeLowInr: number
    rangeHighInr: number
  }
  backtest: {
    samples: number
    trainSamples: number
    testSamples: number
    maePct: number
    rmsePct: number
    directionalAccuracyPct: number
  }
  history: HistoryPoint[]
  forecast: ForecastPoint[]
  drivers: DriverRow[]
  stale?: boolean
  cached?: boolean
  calibration?: CalibrationInfo
  accuracy?: AccuracySummary
  notes: string[]
}

export interface DashboardPayload {
  ok: true
  gold: Quote
  silver: Quote
  usdinr: Quote
  comexGold: Quote
  comexSilver: Quote
  premiumPct: number
  stale?: boolean
  lastSync: string
  notes: string[]
}

export type EngineError = { ok: false; error: string }

declare global {
  interface Window {
    comex: {
      getDashboard: () => Promise<DashboardPayload | EngineError>
      getForecast: (input: { metal: Metal; horizonDays: number }) => Promise<ForecastResult | EngineError>
      syncNow: () => Promise<DashboardPayload | EngineError>
      setPremium: (premium_pct: number) => Promise<{ ok: boolean; config?: { premium_pct: number }; error?: string }>
      getAccuracy: () => Promise<any>
      importLocalPrices: (input: { path: string; calibrate?: boolean }) => Promise<any>
    }
  }
}

export {}
