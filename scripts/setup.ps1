# OffGrid AI - one-time setup (needs internet ONCE; afterwards the app runs fully offline).
#   Double-click Setup.bat, or:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
#   -SkipModels     skip the Docling + Ollama model downloads (already done)
#   -SkipShortcuts  do not add Start-menu / desktop shortcuts
#   -SkipGpu        keep CPU-only PyTorch even when an NVIDIA GPU is present
# Windows PowerShell 5.1 compatible. Installs only for the current user (no admin needed, except installers that
# winget may run for Python / Ollama if they are missing).
param([switch]$SkipModels, [switch]$SkipShortcuts, [switch]$SkipGpu)

# 'Continue', not 'Stop': in Windows PowerShell 5.1 a native program's progress output on stderr (pip, tqdm bars)
# would otherwise abort the script. Failures are detected from each program's exit code instead.
$ErrorActionPreference = 'Continue'
$App = Split-Path -Parent $PSScriptRoot
Set-Location $App
$Py = Join-Path $App '.venv\Scripts\python.exe'
$Models = @('phi4-mini', 'nomic-embed-text')

function Step($n, $text) { Write-Host ''; Write-Host (" [$n/6] " + $text) -ForegroundColor Cyan }
function Have($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

Write-Host ' OffGrid AI setup - offline datasheet assistant' -ForegroundColor Green
Write-Host (' Folder: ' + $App) -ForegroundColor Gray

# ---------------------------------------------------------------- 1. Python 3.11
Step 1 'Python 3.11'
$base = $null
if (Have 'py') { try { $v = & py -3.11 -c "import sys; print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0) { $base = $v.Trim() } } catch {} }
if (-not $base -and (Have 'python')) {
    $v = & python -c "import sys; print('%d.%d' % sys.version_info[:2]); print(sys.executable)" 2>$null
    if ($LASTEXITCODE -eq 0 -and $v[0] -eq '3.11') { $base = $v[1].Trim() }
}
if (-not $base -and -not (Test-Path $Py)) {
    if (Have 'winget') {
        Write-Host ' Python 3.11 not found - installing it with winget.' -ForegroundColor Yellow
        winget install -e --id Python.Python.3.11 --scope user --accept-package-agreements --accept-source-agreements
        $base = (& py -3.11 -c "import sys; print(sys.executable)").Trim()
    } else {
        throw 'Python 3.11 is required: install it from https://www.python.org/downloads/ and run setup again.'
    }
}
Write-Host (' using ' + $(if (Test-Path $Py) { $Py } else { $base })) -ForegroundColor Gray

# ---------------------------------------------------------------- 2. virtual environment + packages
Step 2 'Python packages (.venv) - first time takes several minutes'
if (-not (Test-Path $Py)) { & $base -m venv (Join-Path $App '.venv'); if ($LASTEXITCODE -ne 0) { throw 'Could not create .venv' } }
& $Py -m pip install --upgrade pip --quiet
& $Py -m pip install -r (Join-Path $App 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'pip install failed (are you online?)' }
# NVIDIA GPU: the GPU build of PyTorch parses PDF tables about 4x faster (the app falls back to the CPU by itself
# when the GPU is busy, warm or missing). Needs a driver for CUDA 13; with an older driver the CPU is used.
if (-not $SkipGpu -and (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Write-Host ' NVIDIA GPU found: installing GPU PyTorch for faster PDF parsing (about 2.5 GB, one time)' -ForegroundColor Gray
    & $Py -m pip install --no-deps --force-reinstall 'torch==2.14.1+cu130' 'torchvision==0.29.1+cu130' --index-url https://download.pytorch.org/whl/cu130
    if ($LASTEXITCODE -ne 0) { Write-Host ' GPU PyTorch could not be installed: PDF parsing stays on the CPU.' -ForegroundColor Yellow }
}

# ---------------------------------------------------------------- 3. Docling models (table-aware PDF parsing)
Step 3 'PDF parsing models (Docling layout + TableFormer, ~700 MB)'
# models\docling\.complete is written only after a full download + offline test, so a crashed download is retried.
if ($SkipModels -or (Test-Path (Join-Path $App 'models\docling\.complete'))) { Write-Host ' already present / skipped' -ForegroundColor Gray }
else {
    & $Py (Join-Path $App 'scripts\download_models.py')
    if ($LASTEXITCODE -ne 0) { throw 'PDF model download or offline check failed (are you online?). Run Setup.bat again.' }
}

# ---------------------------------------------------------------- 4. Ollama + local language model
Step 4 'Ollama and the local models (phi4-mini ~2.5 GB, nomic-embed-text ~270 MB)'
$ollama = $null
if (Have 'ollama') { $ollama = (Get-Command ollama).Source }
elseif (Test-Path "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe") { $ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }
if (-not $ollama -and (Have 'winget')) {
    Write-Host ' Ollama not found - installing it with winget.' -ForegroundColor Yellow
    winget install -e --id Ollama.Ollama --accept-package-agreements --accept-source-agreements
    $ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
}
if (-not $ollama -or -not (Test-Path $ollama)) {
    Write-Host ' Ollama is not installed. Get it from https://ollama.com/download then run setup again.' -ForegroundColor Red
    Write-Host ' (Without it the app still searches and cites, but cannot write answers.)' -ForegroundColor Yellow
} elseif (-not $SkipModels) {
    $env:OLLAMA_HOST = '127.0.0.1:11434'
    try { $null = Invoke-RestMethod http://127.0.0.1:11434/api/version -TimeoutSec 2 }
    catch { Start-Process -FilePath $ollama -ArgumentList 'serve' -WindowStyle Hidden; Start-Sleep 4 }
    foreach ($m in $Models) {
        Write-Host (' pulling ' + $m) -ForegroundColor Gray; & $ollama pull $m
        if ($LASTEXITCODE -ne 0) { Write-Host (' could not pull ' + $m + ' (are you online?)') -ForegroundColor Red }
    }
}

# ---------------------------------------------------------------- 5. sample datasheets
Step 5 'Loading the 3 sample datasheets into the library'
$db = Join-Path $App 'data\chunks.db'
if (Test-Path $db) { Write-Host ' library already exists - kept' -ForegroundColor Gray }
else { & $Py -m core.ingest (Join-Path $App 'testdata\synthetic'); if ($LASTEXITCODE -ne 0) { Write-Host ' sample ingest failed - add PDFs from the app instead' -ForegroundColor Yellow } }

# ---------------------------------------------------------------- 6. shortcuts
Step 6 'Start-menu and desktop shortcuts'
if ($SkipShortcuts) { Write-Host ' skipped' -ForegroundColor Gray }
else { & powershell -ExecutionPolicy Bypass -File (Join-Path $App 'desktop\install.ps1') }

Write-Host ''
Write-Host ' Setup complete. You can now turn Wi-Fi off.' -ForegroundColor Green
Write-Host '   Desktop app : "OffGrid AI" in the Start menu / on the desktop' -ForegroundColor Green
Write-Host '   Web version : scripts\start_app.ps1  ->  http://127.0.0.1:8765 in Chrome' -ForegroundColor Green
