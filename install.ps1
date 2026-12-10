# Cosmos Platform One-Line Installer (Windows PowerShell)
# https://github.com/cosmos-semantic/cosmos
#
# Optional environment overrides:
#   COSMOS_PYTHON        interpreter to install into (default: the 'py' launcher, then 'python')
#   COSMOS_INSTALL_SPEC  what pip installs when this script is NOT run from a Cosmos clone
#                        (default: the main-branch archive on GitHub)
#   COSMOS_INSTALL_WHEELHOUSE reviewed offline wheels/build backend, supplied by the demo helper
#
# This installer only reports success after every step has exited 0 and the
# installed package has been imported and run from a neutral directory.

$ErrorActionPreference = "Stop"

$DefaultInstallSpec = "https://github.com/cosmos-semantic/cosmos/archive/refs/heads/main.zip"

function Stop-Install([string]$Message) {
    Write-Host "[error] $Message" -ForegroundColor Red
    # throw (not exit) so that running this via `irm ... | iex` does not close the user's shell.
    # Run as a file, an unhandled throw exits the process with a non-zero code.
    throw "Cosmos install failed: $Message"
}

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "          Cosmos Platform - Developer Preview Installer               " -ForegroundColor Cyan
Write-Host "  Semantic Operating Environment for Interchangeable Intelligence     " -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan

# 1. Locate Python
if ($env:COSMOS_PYTHON) {
    $PythonBin = $env:COSMOS_PYTHON
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonBin = "py"
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonBin = "python"
} else {
    Stop-Install "Python 3.10+ was not found. Install it from https://www.python.org/ or 'winget install Python.Python.3.12'."
}

$VersionText = & $PythonBin -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ($LASTEXITCODE -ne 0) {
    Stop-Install "could not run '$PythonBin'. Set COSMOS_PYTHON to a working Python 3.10+ interpreter."
}
$VersionParts = $VersionText.Trim().Split('.')
$PyMajor = [int]$VersionParts[0]
$PyMinor = [int]$VersionParts[1]

if ($PyMajor -lt 3 -or ($PyMajor -eq 3 -and $PyMinor -lt 10)) {
    Stop-Install "Python $VersionText detected. Cosmos requires Python 3.10 or newer."
}

Write-Host "[ok] Detected Python $VersionText ($PythonBin)" -ForegroundColor Green

# 2. Decide what to install. A Cosmos clone is detected by its pyproject name, not by the
#    mere presence of a pyproject.toml, so this never installs an unrelated project.
$InClone = $false
if (Test-Path "pyproject.toml") {
    $InClone = (Get-Content "pyproject.toml" -Raw) -match '(?m)^name\s*=\s*"cosmos-platform"'
}

# Inside a virtual environment --user is not allowed, so only pass it for the system/user site.
$InVenv = (& $PythonBin -c "import sys; print(sys.prefix != sys.base_prefix)").Trim() -eq "True"
if ($InVenv) { $UserArgs = @() } else { $UserArgs = @("--user") }

if ($InClone) {
    $PipTarget = @("-e", ".")
    $SourceDescription = "this Cosmos checkout (editable)"
} else {
    if ($env:COSMOS_INSTALL_SPEC) { $InstallSpec = $env:COSMOS_INSTALL_SPEC } else { $InstallSpec = $DefaultInstallSpec }
    $PipTarget = @($InstallSpec)
    $SourceDescription = $InstallSpec
}

# A local source directory is built in place, and setuptools leaves build/ behind; on Windows the next build then
# fails with WinError 183. Those folders are generated output (ignored by git), so clear them first.
if (-not $InClone -and (Test-Path (Join-Path $PipTarget[0] "pyproject.toml"))) {
    foreach ($generated in @("build")) {
        $path = Join-Path $PipTarget[0] $generated
        if (Test-Path $path) { Remove-Item -Recurse -Force $path }
    }
}

# 3. Install
Write-Host "Installing Cosmos from $SourceDescription..." -ForegroundColor Yellow
$OfflineArgs = @()
if ($env:COSMOS_INSTALL_WHEELHOUSE) {
    if (-not (Test-Path $env:COSMOS_INSTALL_WHEELHOUSE -PathType Container)) {
        Stop-Install "the declared offline wheelhouse is unavailable"
    }
    # The demo validates the protected bundle's public wheel hashes before
    # supplying this directory and installs its reviewed build backend first.
    # Build the actual candidate source; never install the bundle's Cosmos wheel.
    $OfflineArgs = @("--no-index", "--find-links", $env:COSMOS_INSTALL_WHEELHOUSE, "--no-build-isolation")
}
# PR-layer installs (from a staged temp copy) skip deps and build isolation; the base layer
# provides dependencies through a .pth reference. User installs keep --upgrade.
$InstallArgs = @("--upgrade")
if ($env:COSMOS_INSTALL_NO_DEPS) {
    $InstallArgs = @("--no-deps", "--no-build-isolation")
}
& $PythonBin -m pip install @InstallArgs @OfflineArgs @UserArgs @PipTarget
if ($LASTEXITCODE -ne 0) {
    Stop-Install "pip install failed (exit code $LASTEXITCODE). Cosmos is NOT installed. See the pip error above."
}

# 4. Verify the install. Run from a neutral directory so that an import of the repository
#    copy in the current folder cannot masquerade as a successful install.
$NeutralDir = [System.IO.Path]::GetTempPath()
Push-Location $NeutralDir
try {
    & $PythonBin -c "import tools.cosmos"
    if ($LASTEXITCODE -ne 0) {
        Stop-Install "pip reported success but 'import tools.cosmos' fails under $PythonBin."
    }
    # Same entry point as the 'cosmos' console script (tools.cosmos:main), run with this interpreter.
    & $PythonBin -m tools.cosmos --help | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Stop-Install "pip reported success but 'cosmos --help' fails under $PythonBin."
    }
} finally {
    Pop-Location
}
Write-Host "[ok] Verified: 'import tools.cosmos' and 'cosmos --help' succeed under $PythonBin" -ForegroundColor Green

# 4b. Register Cosmos once for every installed AI tool (zero-step attach). Each project is then attached
#     on first use. COSMOS_SKIP_SETUP=1 skips this step; COSMOS_SETUP_HOME writes into another home folder
#     (the demos use both, so they never change a real user config).
if ($env:COSMOS_SKIP_SETUP -ne "1") {
    $setupArgs = @("-m", "tools.cosmos", "setup")
    if ($env:COSMOS_SETUP_HOME) { $setupArgs += @("--home", $env:COSMOS_SETUP_HOME) }
    Push-Location $NeutralDir
    try {
        & $PythonBin @setupArgs
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[warn] 'cosmos setup' did not register every tool; see the report above, fix those files, then run 'cosmos setup' again." -ForegroundColor Yellow
        } else {
            Write-Host "[ok] Registered Cosmos once for each installed AI tool (cosmos setup --print shows exactly what was written)." -ForegroundColor Green
        }
    } finally {
        Pop-Location
    }
}

# 5. Is the 'cosmos' command on PATH? (Warning only: the package itself is verified.)
if (Get-Command cosmos -ErrorAction SilentlyContinue) {
    Write-Host "[ok] 'cosmos' CLI is available on PATH." -ForegroundColor Green
} else {
    $ScriptsDir = if ($InVenv) {
        Join-Path (& $PythonBin -c "import sys; print(sys.prefix)") "Scripts"
    } else {
        Join-Path (& $PythonBin -m site --user-base) "Scripts"
    }
    Write-Host "[warn] '$ScriptsDir' is not on your PATH. Add it to run 'cosmos' directly." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "[ok] COSMOS PLATFORM SUCCESSFULLY INSTALLED AND VERIFIED" -ForegroundColor Green
Write-Host ""
Write-Host "Quickstart:"
Write-Host "  1. Navigate to any git repository:  cd path\to\my-repo"
Write-Host "  2. Open it in any AI tool: it is attached on first use (nothing to run per project)"
Write-Host "  3. Check the project:               cosmos status ."
Write-Host "======================================================================" -ForegroundColor Cyan
