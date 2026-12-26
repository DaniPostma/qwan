#!/usr/bin/env bash
# QWAN uninstaller launcher.
#
# Usage:
#   scripts/uninstall/uninstall.sh [--dry-run] [--yes|--force]
#                                  [--keep-config|--purge-config]
#                                  [--json] [--report PATH]
#                                  [--manifest PATH] [--prefix DIR] [--rc-file PATH]
#
# Defaults:
#   * user config is kept (--purge-config removes it);
#   * an interactive confirmation is required; use --yes in scripts/CI;
#   * --dry-run lists planned removals with sizes and writes nothing.
#
# Environment:
#   QWAN_PYTHON       Python interpreter to use (must be Python 3.10+)
#   QWAN_CLI_SRC      directory containing the `commands` Python package
#   QWAN_UNINSTALL_MODULE  module name (default: commands.uninstall)
#
# The launcher only forwards to the Python command module in
# cli/src/commands/uninstall; all discovery, safety, and report logic lives
# there.

set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)"

MODULE="${QWAN_UNINSTALL_MODULE:-commands.uninstall}"

# Locate a Python 3.10+ interpreter.
find_python() {
    local candidate
    if [[ -n "${QWAN_PYTHON:-}" ]]; then
        if command -v "$QWAN_PYTHON" >/dev/null 2>&1; then
            printf '%s\n' "$QWAN_PYTHON"
            return 0
        fi
        printf 'uninstall.sh: QWAN_PYTHON=%s is not executable\n' "$QWAN_PYTHON" >&2
        return 1
    fi
    for candidate in python3 python; do
        if command -v "$candidate" >/dev/null 2>&1; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    printf 'uninstall.sh: Python 3.10+ was not found in PATH\n' >&2
    return 1
}

PYTHON_BIN="$(find_python)" || exit 127

if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
    printf 'uninstall.sh: QWAN requires Python 3.10+ (found: %s)\n' "$("$PYTHON_BIN" --version 2>&1 || true)" >&2
    exit 127
fi

can_import_module() {
    "$PYTHON_BIN" -c 'import importlib.util, sys
try:
    spec = importlib.util.find_spec(sys.argv[1])
except (ImportError, ValueError):
    spec = None
sys.exit(0 if spec is not None else 1)' "$MODULE" >/dev/null 2>&1
}

CHOSEN_PYTHONPATH="${PYTHONPATH:-}"

# Candidate source locations, in priority order:
#   1. QWAN_CLI_SRC override
#   2. repository checkout (../cli/src from this script)
#   3. installed copies alongside a prefix (lib/qwan/cli/src, lib/qwan/src)
PYTHONPATH_CANDIDATES=()
if [[ -n "${QWAN_CLI_SRC:-}" ]]; then
    PYTHONPATH_CANDIDATES+=("$QWAN_CLI_SRC")
fi
PYTHONPATH_CANDIDATES+=(
    "$REPO_ROOT/cli/src"
    "$REPO_ROOT/lib/qwan/cli/src"
    "$REPO_ROOT/lib/qwan/src"
    "$REPO_ROOT/../lib/qwan/cli/src"
    "$REPO_ROOT/../lib/qwan/src"
)

MODULE_READY=0
for candidate in "${PYTHONPATH_CANDIDATES[@]}"; do
    [[ -d "$candidate" ]] || continue
    trial_path="$candidate"
    if [[ -n "${PYTHONPATH:-}" ]]; then
        trial_path="$candidate:$PYTHONPATH"
    fi
    if PYTHONPATH="$trial_path" can_import_module; then
        CHOSEN_PYTHONPATH="$trial_path"
        MODULE_READY=1
        break
    fi
done

if [[ "$MODULE_READY" -eq 0 ]]; then
    if can_import_module; then
        MODULE_READY=1
    else
        printf 'uninstall.sh: cannot import %s.\n' "$MODULE" >&2
        printf 'Run from the QWAN repository checkout, or set QWAN_CLI_SRC to the directory containing the commands package.\n' >&2
        exit 2
    fi
fi

if [[ -n "$CHOSEN_PYTHONPATH" ]]; then
    export PYTHONPATH="$CHOSEN_PYTHONPATH"
fi
exec "$PYTHON_BIN" -m "$MODULE" "$@"
