# ClassMate 单入口启动：只拉起桌面课伴「小页」。
# 本地网页服务由小页的「打开网页」或「课伴网页」快捷方式按需启动；不再自动拉起旧服务。
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$DataDir = if ($env:CLASSMATE_DATA_DIR) { $env:CLASSMATE_DATA_DIR } else { Join-Path $Root "data" }
$LogDir = Join-Path $DataDir "logs"
$RunDir = Join-Path $DataDir "run"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
New-Item -ItemType Directory -Path $RunDir -Force | Out-Null

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "首次运行：正在准备环境..."
    & (Join-Path $Root "setup.ps1")
}

$python = Join-Path $Root ".venv\Scripts\python.exe"
$pidFile = Join-Path $RunDir "desktop.pid"
$stateFile = Join-Path $DataDir "desktop_state.json"

function Get-DesktopCommandLine([int]$ProcessId) {
    if ($ProcessId -le 0) { return "" }
    try {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue
        if ($proc) { return [string]$proc.CommandLine }
    } catch {}
    return ""
}

function Test-DesktopProcess([int]$ProcessId) {
    if ($ProcessId -le 0) { return $false }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if (-not $proc) { return $false }
    $cmd = Get-DesktopCommandLine $ProcessId
    if ($cmd) { return ($cmd -match 'classmate\s+desktop') }
    return $true
}

function Get-StateDesktopPid {
    if (-not (Test-Path $stateFile)) { return 0 }
    try {
        $state = Get-Content -LiteralPath $stateFile -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
        if ($state -and $state.pid) { return [int]$state.pid }
    } catch {}
    return 0
}

$runningPid = 0
if (Test-Path $pidFile) {
    $rawPid = (Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($rawPid -match '^\d+$') { $runningPid = [int]$rawPid }
    if (Test-DesktopProcess $runningPid) {
        Write-Host "ClassMate 已在运行：小页 pid=$runningPid"
        Write-Host "点小页或按 Ctrl+Alt+C 打开问答卡；点「打开网页」进入新课堂。"
        exit 0
    }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
}

# 旧版本或直接启动留下的桌宠不一定写 desktop.pid，再用运行状态里的 pid 兜底。
$statePid = Get-StateDesktopPid
if (Test-DesktopProcess $statePid) {
    Set-Content -Path $pidFile -Value $statePid
    Write-Host "ClassMate 已在运行：小页 pid=$statePid"
    Write-Host "点小页或按 Ctrl+Alt+C 打开问答卡；点「打开网页」进入新课堂。"
    exit 0
}

& $python -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PySide6') else 1)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Error "PySide6 未安装。请先运行 setup.bat，再启动 ClassMate。"
    exit 1
}

$desktopOut = Join-Path $LogDir "desktop.out.log"
$desktopErr = Join-Path $LogDir "desktop.err.log"
$desktop = Start-Process -FilePath $python -ArgumentList @("-m", "classmate", "desktop", "--hidden") -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $desktopOut -RedirectStandardError $desktopErr -PassThru
Set-Content -Path $pidFile -Value $desktop.Id

Start-Sleep -Milliseconds 1200
if ($desktop.HasExited) {
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    if ($desktop.ExitCode -eq 0) {
        $statePid = Get-StateDesktopPid
        if (Test-DesktopProcess $statePid) {
            Set-Content -Path $pidFile -Value $statePid
            Write-Host "ClassMate 已在运行：小页 pid=$statePid"
            exit 0
        }
        Write-Host "ClassMate 已在运行（单实例保护拦截了重复启动）。"
        exit 0
    }
    Write-Error "小页启动失败（退出码 $($desktop.ExitCode)）。请看 data\logs\desktop.err.log"
    exit 1
}

Write-Host ""
Write-Host "ClassMate 已启动：小页是唯一入口（pid=$($desktop.Id)）。"
Write-Host "点小页或按 Ctrl+Alt+C 打开问答卡；点「打开网页」按需启动本地服务并进入新课堂。"
Write-Host "停止：双击 stop.bat。"