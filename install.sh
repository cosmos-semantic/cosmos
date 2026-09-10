#!/usr/bin/env sh
# Cosmos Platform One-Line Installer (Linux & macOS)
# https://github.com/cosmos-semantic/cosmos

set -e

echo "======================================================================"
echo "          Cosmos Platform — Developer Preview Installer               "
echo "  Semantic Operating Environment for Interchangeable Intelligence     "
echo "======================================================================"

# 1. Check Python 3.10+
if command -v python3 >/dev/null 2>&1; then
    PY_BIN="python3"
elif command -v python >/dev/null 2>&1; then
    PY_BIN="python"
else
    echo "❌ Error: Python 3.10 or newer is required, but python was not found."
    echo "Please install Python from https://www.python.org/ or your package manager."
    exit 1
fi

PY_VERSION=$($PY_BIN -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
PY_MAJOR=$($PY_BIN -c "import sys; print(sys.version_info.major)")
PY_MINOR=$($PY_BIN -c "import sys; print(sys.version_info.minor)")

if [ "$PY_MAJOR" -lt 3 ] || [ "$PY_MINOR" -lt 10 ]; then
    echo "❌ Error: Python $PY_VERSION detected. Cosmos requires Python 3.10+."
    exit 1
fi

echo "✓ Detected Python $PY_VERSION ($PY_BIN)"

# 2. Install or Upgrade cosmos-platform
echo "Installing cosmos-platform..."
if [ -f "pyproject.toml" ]; then
    $PY_BIN -m pip install --upgrade --user -e .
else
    $PY_BIN -m pip install --upgrade --user cosmos-platform
fi

# 3. Verify CLI on PATH
if command -v cosmos >/dev/null 2>&1; then
    echo "✓ 'cosmos' CLI is installed and available on PATH."
else
    USER_BASE=$($PY_BIN -m site --user-base)
    USER_BIN="$USER_BASE/bin"
    echo "⚠️ Notice: '$USER_BIN' is not in your current PATH."
    echo "To access 'cosmos' directly, add it to your shell configuration:"
    echo "    export PATH=\"$USER_BIN:\$PATH\""
fi

echo ""
echo "======================================================================"
echo "✓ COSMOS PLATFORM SUCCESSFULLY INSTALLED!"
echo ""
echo "Quickstart:"
echo "  1. Navigate to any git repository:  cd path/to/my-repo"
echo "  2. Give your agent a World:         cosmos init ."
echo "  3. Open the Cosmos Studio:          cosmos open ."
echo "======================================================================"
