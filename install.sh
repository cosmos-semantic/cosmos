#!/usr/bin/env sh
# Cosmos Platform One-Line Installer (Linux & macOS)
# https://github.com/cosmos-semantic/cosmos
#
# Optional environment overrides:
#   COSMOS_PYTHON        interpreter to install into (default: python3, then python)
#   COSMOS_INSTALL_SPEC  what pip installs when this script is NOT run from a Cosmos clone
#                        (default: the main-branch archive on GitHub)
#
# Only reports success after every step has exited 0 and the installed package has
# been imported and run from a neutral directory.

set -e

DEFAULT_INSTALL_SPEC="https://github.com/cosmos-semantic/cosmos/archive/refs/heads/main.zip"

fail() {
    echo "[error] $1" >&2
    exit 1
}

echo "======================================================================"
echo "          Cosmos Platform - Developer Preview Installer               "
echo "  Semantic Operating Environment for Interchangeable Intelligence     "
echo "======================================================================"

# 1. Locate Python 3.10+
if [ -n "$COSMOS_PYTHON" ]; then
    PY_BIN="$COSMOS_PYTHON"
elif command -v python3 >/dev/null 2>&1; then
    PY_BIN="python3"
elif command -v python >/dev/null 2>&1; then
    PY_BIN="python"
else
    fail "Python 3.10 or newer is required, but python was not found. Install it from https://www.python.org/ or your package manager."
fi

PY_VERSION=$("$PY_BIN" -c "import sys; print('%d.%d' % sys.version_info[:2])") \
    || fail "could not run '$PY_BIN'. Set COSMOS_PYTHON to a working Python 3.10+ interpreter."
PY_MAJOR=${PY_VERSION%%.*}
PY_MINOR=${PY_VERSION#*.}

if [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 10 ]; }; then
    fail "Python $PY_VERSION detected. Cosmos requires Python 3.10+."
fi

echo "[ok] Detected Python $PY_VERSION ($PY_BIN)"

# 2. Decide what to install. A Cosmos clone is detected by its pyproject name.
IN_VENV=$("$PY_BIN" -c "import sys; print(sys.prefix != sys.base_prefix)")
if [ "$IN_VENV" = "True" ]; then
    USER_FLAG=""
else
    USER_FLAG="--user"
fi

IN_CLONE=0
if [ -f "pyproject.toml" ] && grep -q '^name *= *"cosmos-platform"' pyproject.toml; then
    IN_CLONE=1
fi

if [ "$IN_CLONE" -eq 1 ]; then
    SOURCE_DESCRIPTION="this Cosmos checkout (editable)"
else
    INSTALL_SPEC="${COSMOS_INSTALL_SPEC:-$DEFAULT_INSTALL_SPEC}"
    SOURCE_DESCRIPTION="$INSTALL_SPEC"
fi

# 3. Install (set -e stops the script if pip fails, so no success message can follow)
echo "Installing Cosmos from $SOURCE_DESCRIPTION..."
if [ "$IN_CLONE" -eq 1 ]; then
    # shellcheck disable=SC2086
    "$PY_BIN" -m pip install --upgrade $USER_FLAG -e . \
        || fail "pip install failed. Cosmos is NOT installed. See the pip error above."
else
    # A local source directory is built in place and setuptools leaves build/ behind, which breaks the next build on
    # Windows (WinError 183). build/ is generated output (ignored by git), so clear it first.
    if [ -f "$INSTALL_SPEC/pyproject.toml" ]; then rm -rf "$INSTALL_SPEC/build"; fi
    # shellcheck disable=SC2086
    "$PY_BIN" -m pip install --upgrade $USER_FLAG "$INSTALL_SPEC" \
        || fail "pip install failed. Cosmos is NOT installed. See the pip error above."
fi

# 4. Verify the install from a neutral directory, so the repository copy cannot satisfy the check.
NEUTRAL_DIR=$("$PY_BIN" -c "import tempfile; print(tempfile.gettempdir())")
(
    cd "$NEUTRAL_DIR"
    "$PY_BIN" -c "import tools.cosmos" \
        || fail "pip reported success but 'import tools.cosmos' fails under $PY_BIN."
    # Same entry point as the 'cosmos' console script (tools.cosmos:main), run with this interpreter.
    "$PY_BIN" -m tools.cosmos --help >/dev/null \
        || fail "pip reported success but 'cosmos --help' fails under $PY_BIN."
)
echo "[ok] Verified: 'import tools.cosmos' and 'cosmos --help' succeed under $PY_BIN"

# 5. Is the 'cosmos' command on PATH? (Warning only: the package itself is verified.)
if command -v cosmos >/dev/null 2>&1; then
    echo "[ok] 'cosmos' CLI is available on PATH."
else
    if [ "$IN_VENV" = "True" ]; then
        SCRIPTS_DIR="$("$PY_BIN" -c "import sys; print(sys.prefix)")/bin"
    else
        SCRIPTS_DIR="$("$PY_BIN" -m site --user-base)/bin"
    fi
    echo "[warn] '$SCRIPTS_DIR' is not on your PATH. Add it to run 'cosmos' directly:"
    echo "    export PATH=\"$SCRIPTS_DIR:\$PATH\""
fi

echo ""
echo "======================================================================"
echo "[ok] COSMOS PLATFORM SUCCESSFULLY INSTALLED AND VERIFIED"
echo ""
# Register Cosmos once for every installed AI tool (zero-step attach). COSMOS_SKIP_SETUP=1 skips it;
# COSMOS_SETUP_HOME writes into another home folder (the demos use both).
if [ "${COSMOS_SKIP_SETUP:-0}" != "1" ]; then
    SETUP_ARGS=(-m tools.cosmos setup)
    if [ -n "${COSMOS_SETUP_HOME:-}" ]; then SETUP_ARGS+=(--home "$COSMOS_SETUP_HOME"); fi
    if (cd "${TMPDIR:-/tmp}" && "$PY_BIN" "${SETUP_ARGS[@]}"); then
        echo "[ok] Registered Cosmos once for each installed AI tool (cosmos setup --print shows what was written)."
    else
        echo "[warn] 'cosmos setup' did not register every tool; fix the reported files, then run 'cosmos setup' again."
    fi
fi

echo "Quickstart:"
echo "  1. Navigate to any git repository:  cd path/to/my-repo"
echo "  2. Open it in any AI tool: it is attached on first use (nothing to run per project)"
echo "  3. Check the project:               cosmos status ."
echo "======================================================================"
