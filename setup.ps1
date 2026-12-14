param(
    [switch]$Gpu
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment..."
    # Prefer a normal Python 3.12 install: the bundled runner Python often
    # ships without Tcl/Tk data, so tkinter (the floating window) cannot start.
    $pythonCmd = "python"
    $pythonArgs = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3.12 -c "import tkinter" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $pythonCmd = "py"
            $pythonArgs = @("-3.12")
        }
    }
    & $pythonCmd @pythonArgs -m venv .venv
}
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example. Fill model settings before running."
}
Write-Host "Installing Python dependencies..."
& ".venv\Scripts\python.exe" -m pip install --index-url https://pypi.org/simple -r requirements.txt
if ($Gpu) {
    Write-Host "Installing CUDA runtime for faster-whisper (about 1.3 GB)..."
    & ".venv\Scripts\python.exe" -m pip install --index-url https://pypi.org/simple -r requirements-asr-gpu.txt
    if ($LASTEXITCODE -ne 0) { throw "GPU runtime install failed" }
} elseif (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Write-Host "检测到 NVIDIA 显卡。想要 GPU 转写加速，重新运行：.\setup.ps1 -Gpu"
}
& ".venv\Scripts\python.exe" -c "import tkinter" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Warning "这个 Python 没有可用的 Tkinter；桌面助手/悬浮窗会启动失败。请用 Python 3.12 重建 .venv：py -3.12 -m venv .venv"
}
Write-Host "Building Go profile service..."
Push-Location profile_service
go build -o classmate-profile.exe .
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Go profile service build failed" }
Pop-Location
Write-Host ""
Write-Host "Setup complete. Run start.bat."
