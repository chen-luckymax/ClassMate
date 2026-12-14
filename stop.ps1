$ErrorActionPreference = "SilentlyContinue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunDir = Join-Path $Root "data\run"
foreach ($name in @("streamlit", "profile", "desktop")) {
    $file = Join-Path $RunDir "$name.pid"
    if (Test-Path $file) {
        $procId = Get-Content $file
        if ($procId) {
            Stop-Process -Id ([int]$procId) -Force -ErrorAction SilentlyContinue
            Write-Host "Stopped $name process $procId"
        }
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
}
