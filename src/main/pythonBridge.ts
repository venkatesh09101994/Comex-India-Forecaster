import { app } from 'electron'
import { spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'

export interface EngineRequest {
  action: 'dashboard' | 'forecast' | 'sync' | 'accuracy' | 'set_config' | 'import_local_prices'
  metal?: 'gold' | 'silver'
  horizonDays?: number
  premium_pct?: number
  path?: string
  calibrate?: boolean
}

function getDataDir() {
  const dir = path.join(app.getPath('userData'), 'data')
  fs.mkdirSync(dir, { recursive: true })
  return dir
}

function resolveEngine(): { cmd: string; args: string[]; cwd: string } {
  const dataDir = getDataDir()
  const baseArgs = ['--data-dir', dataDir]

  // Packaged: prefer bundled sidecar exe, fall back to bundled script (requires python on system)
  if (app.isPackaged) {
    const exe = path.join(process.resourcesPath, 'python', 'engine.exe')
    if (fs.existsSync(exe)) {
      return { cmd: exe, args: baseArgs, cwd: path.dirname(exe) }
    }
    const script = path.join(process.resourcesPath, 'python-src', 'engine.py')
    const py = process.env.COMEX_PYTHON || 'python'
    return { cmd: py, args: [script, ...baseArgs], cwd: path.dirname(script) }
  }

  // Dev: prefer local venv python, then python on PATH
  const projectRoot = path.resolve(__dirname, '../../')
  const script = path.join(projectRoot, 'python', 'engine.py')
  const venvPy = path.join(projectRoot, 'python', '.venv', 'Scripts', 'python.exe')
  const cmd = fs.existsSync(venvPy) ? venvPy : 'python'
  return { cmd, args: [script, ...baseArgs], cwd: path.join(projectRoot, 'python') }
}

export function runEngine(payload: EngineRequest): Promise<any> {
  const { cmd, args, cwd } = resolveEngine()
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args, {
      cwd,
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true
    })

    let settled = false
    let stdout = ''
    let stderr = ''
    const timer = setTimeout(() => {
      finish(() => {
        child.kill()
        reject(new Error('Python engine timed out after 90 seconds. Check your internet connection and try Sync again.'))
      })
    }, 90000)

    function finish(fn: () => void) {
      if (settled) return
      settled = true
      clearTimeout(timer)
      fn()
    }

    child.stdout?.on('data', (d) => { stdout += d.toString() })
    child.stderr?.on('data', (d) => { stderr += d.toString() })
    child.stdin?.on('error', () => { /* child may exit before stdin flush */ })
    child.on('error', (err) => finish(() => reject(new Error('Failed to start Python engine (' + cmd + '): ' + err.message))))
    child.on('close', (code) => {
      finish(() => {
        if (code !== 0) {
          reject(new Error(stderr || stdout || ('Python engine exited with code ' + code)))
          return
        }
        try {
          const trimmed = stdout.trim()
          const line = trimmed.split(/\r?\n/).filter(Boolean).pop() || '{}'
          resolve(JSON.parse(line))
        } catch (e: any) {
          reject(new Error('Invalid engine response: ' + (e && e.message ? e.message : String(e)) + '\n' + stdout + '\n' + stderr))
        }
      })
    })

    try {
      child.stdin.write(JSON.stringify(payload))
      child.stdin.end()
    } catch (e: any) {
      finish(() => reject(new Error('Failed to send request to Python engine: ' + (e?.message || String(e)))))
    }
  })
}

