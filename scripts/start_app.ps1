# Neural Nexus - start the offline app (PRACTICE BUILD - rehearsal only, the real build happens onsite).
#   powershell -ExecutionPolicy Bypass -File nn-app\scripts\start_app.ps1
#   powershell -ExecutionPolicy Bypass -File nn-app\scripts\start_app.ps1 -Model qwen2.5:1.5b    # lighter LLM (hot GPU)
#   powershell -ExecutionPolicy Bypass -File nn-app\scripts\start_app.ps1 -NoBrowser
# Windows PowerShell 5.1 compatible.
#  1. sets the offline environment variables for this session (and child processes)
#  2. checks that Ollama answers on 127.0.0.1:11434 (starts it hidden if it is installed but not running)
#  3. runs the FastAPI server with uvicorn on 127.0.0.1:8765 and opens the browser there
param(
    [string]$Model = '',          # sets NN_LLM for the server (default in core\config.py: phi4-mini)
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$AppDir = Split-Path -Parent $PSScriptRoot          # nn-app
$Root = $AppDir                                       # .venv lives in the app folder (scripts\setup.ps1)
$Py = Join-Path $Root '.venv\Scripts\python.exe'
$OllamaUrl = 'http://127.0.0.1:11434'
$AppPort = 8765
$AppUrl = 'http://127.0.0.1:' + $AppPort

# ---------------------------------------------------------------- 1. offline environment
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:HF_DATASETS_OFFLINE = '1'
$env:HF_HUB_DISABLE_TELEMETRY = '1'
$env:DO_NOT_TRACK = '1'
$env:NO_PROXY = '127.0.0.1,localhost'
$env:OLLAMA_HOST = '127.0.0.1:11434'     # an Ollama we start binds to loopback only
if ($Model) { $env:NN_LLM = $Model }
Write-Host ' PRACTICE BUILD - rehearsal only (VELTRAXX 2.0 requires the real build onsite).' -ForegroundColor DarkYellow
Write-Host ' Offline env set: HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 DO_NOT_TRACK=1' -ForegroundColor Gray
if ($Model) { Write-Host (' LLM override: NN_LLM=' + $Model) -ForegroundColor Gray }

# Opens the app in Google Chrome (default for this project); falls back to the system default browser.
function Open-App([string]$Url) {
    $chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
                "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
                "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($chrome) { Start-Process -FilePath $chrome -ArgumentList $Url } else { Start-Process $Url }
}

# ---------------------------------------------------------------- 2. Ollama
function Test-Ollama {
    try {
        $null = Invoke-RestMethod -Uri ($OllamaUrl + '/api/version') -TimeoutSec 2
        return $true
    } catch {
        return $false
    }
}

$ollamaUp = Test-Ollama
if ($ollamaUp) {
    Write-Host (' Ollama answers at ' + $OllamaUrl) -ForegroundColor Green
} else {
    Write-Host (' Ollama does not answer at ' + $OllamaUrl + ' - trying to start it.') -ForegroundColor Yellow
    $ollama = $null
    $cmd = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if ($cmd) { $ollama = $cmd.Source }
    if (-not $ollama) {
        $guess = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
        if (Test-Path $guess) { $ollama = $guess }
    }
    if (-not $ollama) {
        Write-Host ' Ollama is not installed (ollama.exe not found).' -ForegroundColor Red
    } else {
        Write-Host (' Starting Ollama server (hidden): ' + $ollama) -ForegroundColor Yellow
        Start-Process -FilePath $ollama -ArgumentList 'serve' -WindowStyle Hidden | Out-Null
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Milliseconds 500
            if (Test-Ollama) { $ollamaUp = $true; break }
        }
    }
}

if ($ollamaUp) {
    try {
        $tags = Invoke-RestMethod -Uri ($OllamaUrl + '/api/tags') -TimeoutSec 3
        $names = @($tags.models | ForEach-Object { $_.name })
        $want = @('phi4-mini', 'nomic-embed-text')
        if ($Model) { $want = @($Model, 'nomic-embed-text') }
        foreach ($m in $want) {
            $hit = $names | Where-Object { $_ -eq $m -or $_ -eq ($m + ':latest') -or ($_ -split ':')[0] -eq $m } | Select-Object -First 1
            if ($hit) { Write-Host (' model ready: ' + $hit) -ForegroundColor Green }
            else { Write-Host (' model MISSING: ' + $m + '  (pull it while online: ollama pull ' + $m + ')') -ForegroundColor Red }
        }
    } catch {
        Write-Host ' Could not list Ollama models.' -ForegroundColor Yellow
    }
} else {
    Write-Host ''
    Write-Host ' ============================================================' -ForegroundColor Red
    Write-Host (' OLLAMA IS NOT ANSWERING on ' + $OllamaUrl) -ForegroundColor Red
    Write-Host ' The app will still start, but in RETRIEVAL-ONLY mode:' -ForegroundColor Red
    Write-Host '   - no generated answers; the best matching source passages are shown instead' -ForegroundColor Red
    Write-Host '   - search is keyword (BM25) only, because question embeddings also need Ollama' -ForegroundColor Red
    Write-Host '   - the refusal gates still run, so absent parts / pins are still refused' -ForegroundColor Red
    Write-Host ' Fix: start the Ollama app or run "ollama serve" in another window,' -ForegroundColor Red
    Write-Host '      then ask again (no app restart needed).' -ForegroundColor Red
    Write-Host ' ============================================================' -ForegroundColor Red
    Write-Host ''
}

# ---------------------------------------------------------------- 3. FastAPI server (uvicorn)
if (-not (Test-Path $Py)) {
    Write-Host (' venv python not found: ' + $Py) -ForegroundColor Red
    exit 1
}
if (-not (Test-Path (Join-Path $AppDir 'server.py'))) {
    Write-Host (' server.py not found in ' + $AppDir) -ForegroundColor Red
    exit 1
}

$listening = @(Get-NetTCPConnection -LocalPort $AppPort -State Listen -ErrorAction SilentlyContinue)
if ($listening.Count -gt 0) {
    $owner = Get-Process -Id $listening[0].OwningProcess -ErrorAction SilentlyContinue
    $ownerName = 'unknown'
    if ($owner) { $ownerName = $owner.ProcessName + '(' + $owner.Id + ')' }
    Write-Host (' Port ' + $AppPort + ' is already in use by ' + $ownerName + ' - the app is probably running already.') -ForegroundColor Yellow
    Write-Host (' Not starting a second server. Open ' + $AppUrl) -ForegroundColor Yellow
    if (-not $NoBrowser) { Open-App $AppUrl }
    exit 0
}

Write-Host (' Starting the app on ' + $AppUrl + '  (Ctrl+C to stop)') -ForegroundColor Cyan
# Working directory = project root, so the relative --app-dir avoids quoting the path (it contains spaces).
$uvArgs = '-m uvicorn server:app --app-dir "' + $AppDir + '" --host 127.0.0.1 --port ' + $AppPort
$server = Start-Process -FilePath $Py -ArgumentList $uvArgs -WorkingDirectory $Root -NoNewWindow -PassThru
$null = $server.Handle    # keeps the exit code readable in PowerShell 5.1

$ready = $false
for ($i = 0; $i -lt 120; $i++) {
    if ($server.HasExited) { break }
    try {
        $null = Invoke-RestMethod -Uri ($AppUrl + '/api/status') -TimeoutSec 5
        $ready = $true
        break
    } catch {
        Start-Sleep -Milliseconds 500
    }
}
if ($ready) {
    Write-Host (' App is up: ' + $AppUrl) -ForegroundColor Green
    if (-not $NoBrowser) { Open-App $AppUrl }
} elseif ($server.HasExited) {
    Write-Host (' The server exited during start-up (exit code ' + $server.ExitCode + '). See the messages above.') -ForegroundColor Red
    exit 1
} else {
    Write-Host (' The server has not answered yet; open ' + $AppUrl + ' by hand in a moment.') -ForegroundColor Yellow
}

$server.WaitForExit()
exit $server.ExitCode
