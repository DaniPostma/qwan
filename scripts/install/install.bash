#!/usr/bin/env bash
# QWAN installer entry point for bash environments.
#
# The canonical installer is the POSIX sh script `install.sh` in this
# directory. This launcher verifies bash is available, enforces bash strict
# mode for the launcher itself, and executes `install.sh` under bash with the
# original arguments. All options, environment variables, checksum handling,
# manifest, PATH management, and uninstall behavior are defined in install.sh.

set -euo pipefail

if [ -z "${BASH_VERSION:-}" ]; then
    printf 'error: install.bash must be run with bash (use install.sh for POSIX sh)\n' >&2
    exit 1
fi

_self_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_main="$_self_dir/install.sh"

if [ ! -f "$_main" ]; then
    printf 'error: canonical installer not found: %s\n' "$_main" >&2
    exit 1
fi

exec bash "$_main" "$@"
