param([switch]$NoBrowser, [switch]$NoDesktop)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$LogDir = Join-Path $Root "data\logs"
$RunDir = Join-Path $Root "data\run"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
New-Item -ItemType Directory -Path $RunDir -Force | Out-Null

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "First run: setting up..."
    & (Join-Path $Root "setup.ps1")
}

$python = Join-Path $Root ".venv\Scripts\python.exe"
& $python -c "import streamlit" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Streamlit is not installed in .venv. Run setup.bat first."
    exit 1
}

$ServiceExe = Join-Path $Root "profile_service\classmate-profile.exe"
$go = Get-Command go -ErrorAction SilentlyContinue
if ($go) {
    Push-Location (Join-Path $Root "profile_service")
    go build -o classmate-profile.exe .
    $buildExit = $LASTEXITCODE
    Pop-Location
    if ($buildExit -ne 0) {
        if (-not (Test-Path $ServiceExe)) { throw "Go profile service build failed and no existing binary exists." }
        Write-Warning "Go build failed; using existing classmate-profile.exe"
    }
} elseif (-not (Test-Path $ServiceExe)) {
    Write-Error "Go is not installed and profile_service\classmate-profile.exe is missing."
    exit 1
}

$ProfileUrl = "http://127.0.0.1:8090"
$Health = $null
try { $Health = Invoke-RestMethod -Uri "$ProfileUrl/health" -TimeoutSec 1 } catch { $Health = $null }
if (-not $Health) {
    $serviceOut = Join-Path $LogDir "profile-service.out.log"
    $serviceErr = Join-Path $LogDir "profile-service.err.log"
    $service = Start-Process -FilePath $ServiceExe -ArgumentList @("-addr", "127.0.0.1:8090", "-file", (Join-Path $Root "learner.json")) -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $serviceOut -RedirectStandardError $serviceErr -PassThru
    Set-Content -Path (Join-Path $RunDir "profile.pid") -Value $service.Id
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 300
        try {
            $Health = Invoke-RestMethod -Uri "$ProfileUrl/health" -TimeoutSec 1
            if ($Health) { break }
        } catch { }
    }
}
if (-not $Health) {
    Write-Error "Profile service failed to start. See data\logs\profile-service.err.log"
    exit 1
}

$env:CLASSMATE_PROFILE_URL = $ProfileUrl
$streamlitOut = Join-Path $LogDir "streamlit.out.log"
$streamlitErr = Join-Path $LogDir "streamlit.err.log"
$streamlit = Start-Process -FilePath $python -ArgumentList @("-m", "streamlit", "run", "ui\app.py", "--server.headless=true", "--server.address=127.0.0.1", "--server.port=8501", "--browser.gatherUsageStats=false") -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $streamlitOut -RedirectStandardError $streamlitErr -PassThru
Set-Content -Path (Join-Path $RunDir "streamlit.pid") -Value $streamlit.Id

$streamlitReady = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    if ($streamlit.HasExited) { break }
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8501/_stcore/health" -TimeoutSec 2 -UseBasicParsing
        if ($resp.StatusCode -eq 200) { $streamlitReady = $true; break }
    } catch { }
}
if (-not $streamlitReady) {
    Stop-Process -Id $streamlit.Id -Force -ErrorAction SilentlyContinue
    Write-Error "Streamlit failed to start. See data\logs\streamlit.err.log"
    exit 1
}

$desktop = $null
if (-not $NoDesktop) {
    & $python -c "import importlib.util, sys; sys.exit(0 if (importlib.util.find_spec('PySide6') or importlib.util.find_spec('tkinter')) else 1)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "This Python has neither PySide6 nor Tkinter; desktop pet skipped. Install with: .\.venv\Scripts\pip install -r requirements.txt"
        $NoDesktop = $true
    }
}
if (-not $NoDesktop) {
    $desktopOut = Join-Path $LogDir "desktop.out.log"
    $desktopErr = Join-Path $LogDir "desktop.err.log"
    try {
        $desktop = Start-Process -FilePath $python -ArgumentList @("-m", "classmate", "desktop", "--hidden") -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $desktopOut -RedirectStandardError $desktopErr -PassThru
        Set-Content -Path (Join-Path $RunDir "desktop.pid") -Value $desktop.Id
    } catch {
        Write-Warning "Desktop assistant failed to start; UI still works. See data\logs\desktop.err.log"
        $desktop = $null
    }
}

Write-Host ""
Write-Host "ClassMate is running: http://127.0.0.1:8501"
Write-Host "Desktop pet: 小页 (click the pet or press Ctrl+Alt+C to ask)"
Write-Host "Keep this window open. Close it or run stop.bat to stop all services."
if (-not $NoBrowser) { Start-Process "http://127.0.0.1:8501" | Out-Null }

try {
    Wait-Process -Id $streamlit.Id
} finally {
    $profilePidFile = Join-Path $RunDir "profile.pid"
    if (Test-Path $profilePidFile) {
        $pidValue = Get-Content $profilePidFile -ErrorAction SilentlyContinue
        if ($pidValue) { Stop-Process -Id ([int]$pidValue) -Force -ErrorAction SilentlyContinue }
    }
    $desktopPidFile = Join-Path $RunDir "desktop.pid"
    if (Test-Path $desktopPidFile) {
        $pidValue = Get-Content $desktopPidFile -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($pidValue) { & taskkill /PID ([int]$pidValue) /T /F 2>$null | Out-Null }
    }
}
