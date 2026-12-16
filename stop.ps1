$ErrorActionPreference = "SilentlyContinue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunDir = Join-Path $Root "data\run"
foreach ($name in @("streamlit", "profile", "desktop")) {
    $file = Join-Path $RunDir "$name.pid"
    if (Test-Path $file) {
        $procId = (Get-Content $file | Select-Object -First 1)
        if ($procId) {
            # /T 同时结束子进程：venv 的 python.exe 会再拉起基础解释器，
            # 只杀 launcher 会把真正的桌面进程留成孤儿，下次启动就出现两个桌宠。
            & taskkill /PID ([int]$procId) /T /F 2>$null | Out-Null
            Write-Host "Stopped $name process $procId"
        }
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
}
exit 0