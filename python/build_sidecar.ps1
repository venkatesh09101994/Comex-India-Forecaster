$ErrorActionPreference = 'Stop'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Here

if (!(Test-Path '.venv')) {
  python -m venv .venv
}

$VenvPy = Join-Path $Here '.venv\Scripts\python.exe'
& $VenvPy -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'pip upgrade failed' }
& $VenvPy -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'pip install requirements failed' }

# --onedir avoids extracting ~200 MB to %TEMP% on every engine invocation,
# cutting sidecar startup from ~15s to ~1s. Output goes to python/dist:
#   engine.exe + _internal/
$Stage = Join-Path $Here 'dist_build'
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
& $VenvPy -m PyInstaller --noconfirm --clean --onedir --name engine --distpath $Stage --workpath (Join-Path $Here 'build') engine.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }

$Built = Join-Path $Stage 'engine'
if (!(Test-Path (Join-Path $Built 'engine.exe'))) { throw "PyInstaller output missing: $Built\engine.exe" }

$Dest = Join-Path $Here 'dist'
if (Test-Path $Dest) { Remove-Item -Recurse -Force $Dest }
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
Get-ChildItem -LiteralPath $Built | Copy-Item -Destination $Dest -Recurse -Force
Remove-Item -Recurse -Force $Stage

Write-Host "Built sidecar (onedir): $Dest\engine.exe"
