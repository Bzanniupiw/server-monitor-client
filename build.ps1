[CmdletBinding()]
param(
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VirtualEnvironment = Join-Path $ProjectRoot ".venv"
$PythonExecutable = Join-Path $VirtualEnvironment "Scripts\python.exe"
$Executable = Join-Path $ProjectRoot "dist\ServerMonitor.exe"

function Assert-NativeSuccess {
    param([string]$Step)
    if ($LASTEXITCODE -ne 0) {
        throw "$Step 失败，退出码：$LASTEXITCODE"
    }
}

Set-Location $ProjectRoot

if (-not (Test-Path -LiteralPath $PythonExecutable)) {
    python -m venv $VirtualEnvironment
    Assert-NativeSuccess "创建虚拟环境"
}

if (-not $SkipInstall) {
    & $PythonExecutable -m pip install --upgrade pip
    Assert-NativeSuccess "升级 pip"
    & $PythonExecutable -m pip install -e ".[dev]"
    Assert-NativeSuccess "安装项目依赖"
}

$PreviousQtPlatform = $env:QT_QPA_PLATFORM
try {
    $env:QT_QPA_PLATFORM = "offscreen"
    & $PythonExecutable packaging\make_icon.py
    Assert-NativeSuccess "生成应用图标"
}
finally {
    if ($null -eq $PreviousQtPlatform) {
        Remove-Item Env:\QT_QPA_PLATFORM -ErrorAction SilentlyContinue
    }
    else {
        $env:QT_QPA_PLATFORM = $PreviousQtPlatform
    }
}

& $PythonExecutable -m pytest
Assert-NativeSuccess "运行测试"

if (Test-Path -LiteralPath $Executable) {
    Remove-Item -LiteralPath $Executable -Force
}
& $PythonExecutable -m PyInstaller --clean --noconfirm ServerMonitor.spec
Assert-NativeSuccess "构建单文件 EXE"

if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
    throw "PyInstaller 未生成预期文件：$Executable"
}
Write-Host ""
Write-Host "构建完成：$Executable" -ForegroundColor Green
