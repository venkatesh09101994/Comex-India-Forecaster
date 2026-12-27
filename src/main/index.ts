import { app, BrowserWindow, ipcMain, nativeTheme } from 'electron'
import path from 'node:path'
import { app as electronApp } from 'electron'
import { runEngine } from './pythonBridge'

const isDev = !!process.env.VITE_DEV_SERVER_URL
if (app.isPackaged) {
  electronApp.setAppUserModelId('com.opencode.comex.india.forecaster')
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1380,
    height: 900,
    minWidth: 1100,
    minHeight: 720,
    backgroundColor: '#0b0f14',
    title: 'Comex India Forecaster',
    webPreferences: {
      preload: path.join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false
    }
  })

  nativeTheme.themeSource = 'dark'

  if (isDev && process.env.VITE_DEV_SERVER_URL) {
    win.loadURL(process.env.VITE_DEV_SERVER_URL)
    win.webContents.openDevTools({ mode: 'detach' })
  } else {
    win.loadFile(path.join(__dirname, '../renderer/index.html'))
  }
}

app.whenReady().then(() => {
  ipcMain.handle('dashboard:get', async () => {
    return runEngine({ action: 'dashboard' })
  })

  ipcMain.handle('forecast:get', async (_evt, input: { metal: 'gold' | 'silver'; horizonDays: number }) => {
    const horizonDays = Number(input?.horizonDays) === 7 ? 7 : 30
    const metal = input?.metal === 'silver' ? 'silver' : 'gold'
    return runEngine({ action: 'forecast', metal, horizonDays })
  })

  ipcMain.handle('sync:now', async () => {
    return runEngine({ action: 'sync' })
  })

  ipcMain.handle('config:set', async (_evt, input: { premium_pct?: number }) => {
    return runEngine({ action: 'set_config', premium_pct: input?.premium_pct })
  })

  ipcMain.handle('accuracy:get', async () => {
    return runEngine({ action: 'accuracy' })
  })

  ipcMain.handle('prices:import', async (_evt, input: { path?: string; calibrate?: boolean }) => {
    return runEngine({ action: 'import_local_prices', path: input?.path, calibrate: input?.calibrate ?? true })
  })

  createWindow()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
