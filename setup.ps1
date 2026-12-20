param(
    [switch]$Gpu
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment..."
    # Prefer a normal Python 3.12 install when the py launcher has it.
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
& ".venv\Scripts\python.exe" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PySide6') else 1)" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Warning "PySide6 未安装成功；桌面课伴「小页」会启动失败，请检查 requirements.txt 安装。"
}
$go = Get-Command go -ErrorAction SilentlyContinue
if ($go) {
    Write-Host "Building legacy Go profile service (optional)..."
    Push-Location profile_service
    go build -o classmate-profile.exe . 2>$null
    if ($LASTEXITCODE -ne 0) {
        Pop-Location
        Write-Warning "旧版 Go 画像服务构建失败；新端已不依赖它，可继续使用。"
    } else {
        Pop-Location
    }
} else {
    Write-Host "未安装 Go：跳过旧版画像服务（新端已不依赖它）。"
}
Write-Host ""
Write-Host "Setup complete. Run start.bat."
