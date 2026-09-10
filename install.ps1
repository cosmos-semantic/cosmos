# Cosmos Platform One-Line Installer (Windows PowerShell)
# https://github.com/cosmos-semantic/cosmos

$ErrorActionPreference = "Stop"

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "          Cosmos Platform — Developer Preview Installer               " -ForegroundColor Cyan
Write-Host "  Semantic Operating Environment for Interchangeable Intelligence     " -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan

# 1. Locate Python
$PythonBin = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonBin = "py"
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonBin = "python"
} else {
    Write-Host "❌ Error: Python 3.10+ was not found on your system." -ForegroundColor Red
    Write-Host "Please install Python from https://www.python.org/ or via 'winget install Python.Python.3.12'."
    exit 1
}

$PyVersion = & $PythonBin -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
$PyMajor = [int](& $PythonBin -c "import sys; print(sys.version_info.major)")
$PyMinor = [int](& $PythonBin -c "import sys; print(sys.version_info.minor)")

if ($PyMajor -lt 3 -or $PyMinor -lt 10) {
    Write-Host "❌ Error: Python $PyVersion detected. Cosmos requires Python 3.10 or newer." -ForegroundColor Red
    exit 1
}

Write-Host "✓ Detected Python $PyVersion ($PythonBin)" -ForegroundColor Green

# 2. Install cosmos-platform
Write-Host "Installing cosmos-platform..." -ForegroundColor Yellow
if (Test-Path "pyproject.toml") {
    & $PythonBin -m pip install --upgrade --user -e .
} else {
    & $PythonBin -m pip install --upgrade --user cosmos-platform
}

# 3. Verify CLI on PATH
if (Get-Command cosmos -ErrorAction SilentlyContinue) {
    Write-Host "✓ 'cosmos' CLI is installed and available on PATH." -ForegroundColor Green
} else {
    $UserBase = & $PythonBin -m site --user-base
    $UserScripts = Join-Path $UserBase "Scripts"
    Write-Host "⚠️ Notice: '$UserScripts' is not currently in your system PATH." -ForegroundColor Yellow
    Write-Host "To run 'cosmos' directly, add the scripts directory to your user PATH."
}

Write-Host ""
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "✓ COSMOS PLATFORM SUCCESSFULLY INSTALLED!" -ForegroundColor Green
Write-Host ""
Write-Host "Quickstart:"
Write-Host "  1. Navigate to any git repository:  cd path\to\my-repo"
Write-Host "  2. Give your agent a World:         cosmos init ."
Write-Host "  3. Open the Cosmos Studio:          cosmos open ."
Write-Host "======================================================================" -ForegroundColor Cyan
