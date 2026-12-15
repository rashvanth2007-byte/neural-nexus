# OffGrid AI - install the offline desktop app for this Windows user (no admin, no internet needed).
#   powershell -ExecutionPolicy Bypass -File nn-app\desktop\install.ps1
#   powershell -ExecutionPolicy Bypass -File nn-app\desktop\install.ps1 -Uninstall
# Adds "OffGrid AI" to the Start menu and the desktop. The app runs from this folder with the project's .venv,
# so keep neural-nexus\nn-app where it is (re-run this script if you move it).
param([switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$AppDir = Split-Path -Parent $PSScriptRoot          # nn-app
$Root = $AppDir                                       # .venv lives in the app folder (scripts\setup.ps1)
$PyW = Join-Path $Root '.venv\Scripts\pythonw.exe'
$Launcher = Join-Path $PSScriptRoot 'OffGridAI.pyw'
$Icon = Join-Path $PSScriptRoot 'OffGridAI.ico'
$Targets = @(
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'OffGrid AI.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'OffGrid AI.lnk')
)
# Shortcuts made before the app was renamed from "Neural Nexus" (they point at the old launcher file).
$Legacy = @(
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'Neural Nexus.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Neural Nexus.lnk')
)
foreach ($t in $Legacy) { if (Test-Path $t) { Remove-Item $t -Force; Write-Host " removed old shortcut $t" } }

if ($Uninstall) {
    foreach ($t in $Targets) { if (Test-Path $t) { Remove-Item $t -Force; Write-Host " removed $t" } }
    Write-Host ' OffGrid AI shortcuts removed. Your datasheets and the project folder were not touched.' -ForegroundColor Green
    return
}

if (-not (Test-Path $PyW)) { throw "Python environment not found: $PyW (run setup first)" }
& (Join-Path $Root '.venv\Scripts\python.exe') -c "import uvicorn, fastapi, pymupdf" 2>$null
if ($LASTEXITCODE -ne 0) { throw 'The .venv is missing uvicorn/fastapi/pymupdf (run setup first)' }

$sh = New-Object -ComObject WScript.Shell
foreach ($t in $Targets) {
    $lnk = $sh.CreateShortcut($t)
    $lnk.TargetPath = $PyW
    $lnk.Arguments = '"' + $Launcher + '"'
    $lnk.WorkingDirectory = $AppDir
    $lnk.IconLocation = $Icon + ',0'
    $lnk.Description = 'OffGrid AI - offline datasheet assistant'
    $lnk.Save()
    Write-Host " created $t" -ForegroundColor Green
}
Write-Host ' Installed. Open "OffGrid AI" from the Start menu or the desktop.' -ForegroundColor Green
Write-Host ' Closing the app window stops its local server. Log: desktop\last_run.log' -ForegroundColor Gray
