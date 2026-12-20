$ErrorActionPreference = "SilentlyContinue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataDir = if ($env:CLASSMATE_DATA_DIR) { $env:CLASSMATE_DATA_DIR } else { Join-Path $Root "data" }
$RunDir = Join-Path $DataDir "run"
$names = @("desktop", "api_fast", "streamlit", "profile")
foreach ($name in $names) {
    $file = Join-Path $RunDir "$name.pid"
    if (Test-Path $file) {
        $procId = (Get-Content $file | Select-Object -First 1)
        if ($procId) {
            # /T 同时结束子进程：venv 的 python.exe 会再拉起基础解释器，
            # 只杀 launcher 会把真正的进程留成孤儿，下次启动就出现两个桌宠/API。
            & taskkill /PID ([int]$procId) /T /F 2>$null | Out-Null
            Write-Host "Stopped $name process $procId"
        }
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
}
Remove-Item -LiteralPath (Join-Path $RunDir "api_fast.lock") -Force -ErrorAction SilentlyContinue
exit 0