import { contextBridge, ipcRenderer } from 'electron'

contextBridge.exposeInMainWorld('comex', {
  getDashboard: () => ipcRenderer.invoke('dashboard:get'),
  getForecast: (input: { metal: 'gold' | 'silver'; horizonDays: number }) => ipcRenderer.invoke('forecast:get', input),
  syncNow: () => ipcRenderer.invoke('sync:now'),
  setPremium: (premium_pct: number) => ipcRenderer.invoke('config:set', { premium_pct }),
  getAccuracy: () => ipcRenderer.invoke('accuracy:get'),
  importLocalPrices: (input: { path: string; calibrate?: boolean }) => ipcRenderer.invoke('prices:import', input)
})
