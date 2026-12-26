#!/bin/sh
# QWAN installer for Linux, WSL, and macOS.
#
# Canonical POSIX sh installer. Works with `sh install.sh`, `bash install.sh`,
# `zsh install.sh` (POSIX mode), or when piped from a release download:
#
#   curl -fsSL https://github.com/qwan/qwan/releases/download/v2.0.0/install.sh | sh
#
# Design guarantees:
# - Never compiles, builds, or generates model/runtime artifacts. It only
#   fetches a prebuilt/bundled release archive, verifies it, and installs it.
# - Never invokes sudo or escalates privileges. If a target directory is not
#   writable it fails before changing anything and tells you how to proceed.
# - All downloads and extraction happen in a private temporary directory.
# - Replaced files and shell rc files are backed up and restored on failure.
# - Installed paths are recorded in a manifest for idempotent upgrades and
#   safe `--uninstall`.
# - No external AI/model services are contacted. Only the configured release
#   artifact, checksum, and optional detached signature are fetched.
#
# Exit codes: 0 success, 1 install/runtime error, 2 usage error,
#             3 checksum/integrity error, 4 signature error.

set -u

SCRIPT_VERSION="4.0.0"
DEFAULT_VERSION="2.0.0"
DEFAULT_REPO="qwan/qwan"
DEFAULT_RELEASE_BASE="https://github.com/${DEFAULT_REPO}/releases/download"
DEFAULT_CHECKSUMS_NAME="SHA256SUMS"
DEFAULT_BIN_DIR="${HOME:-}/.local/bin"
DEFAULT_DATA_DIR="${HOME:-}/.local/share/qwan"
DEFAULT_CONFIG_DIR="${XDG_CONFIG_HOME:-${HOME:-/.config}}/qwan"
TAB="$(printf '\t')"
NL="
"

# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------

VERBOSE=0
DEBUG=0
QUIET=0
DRY_RUN=0
YES=0
FORCE=0
NO_MODIFY_PATH=0
NO_COMPLETIONS=0
SYSTEM_INSTALL=0
REQUIRE_SIGNATURE=0
ACTION="install"
UPGRADE_FLAG=0
COLOR_MODE="auto"
ASCII_INPUT=0
USE_COLOR=0
USE_ASCII=0
C_RESET=""
C_BOLD=""
C_ACCENT=""
C_SUBTLE=""
C_TEXT=""
C_MUTED=""
C_INFO=""
C_SUCCESS=""
C_WARNING=""
C_DANGER=""
G_BRAND="*"
G_OK="+"
G_FAIL="x"
G_WARN="!"
G_DOT="*"
G_ARROW="->"
G_BULLET="-"

TMP_DIR=""
ROLLBACK_ACTIVE=0
BACKUP_DIR=""
BACKUP_INDEX=""
BACKUP_COUNT=0
CREATED_DIRS_FILE=""
RC_LIST=""
INSTALLED_MANIFEST_TMP=""

# ---------------------------------------------------------------------------
# Output and palette
# ---------------------------------------------------------------------------

setup_palette() {
    USE_ASCII=0
    if [ "${QWAN_ASCII:-0}" = "1" ] || [ "$ASCII_INPUT" -eq 1 ]; then
        USE_ASCII=1
    elif [ "${TERM:-}" = "dumb" ]; then
        USE_ASCII=1
    elif command -v locale >/dev/null 2>&1; then
        _sp_charmap="$(locale charmap 2>/dev/null || true)"
        case "$_sp_charmap" in
            UTF-8|utf-8|UTF8|utf8) ;;
            *) USE_ASCII=1 ;;
        esac
    fi

    USE_COLOR=0
    case "$COLOR_MODE" in
        always) USE_COLOR=1 ;;
        never) USE_COLOR=0 ;;
        auto)
            if [ -n "${NO_COLOR:-}" ] || [ "${QWAN_NO_COLOR:-0}" = "1" ]; then
                USE_COLOR=0
            elif [ "${TERM:-dumb}" = "dumb" ] || [ ! -t 1 ]; then
                USE_COLOR=0
            else
                USE_COLOR=1
            fi
            ;;
        *) USE_COLOR=0 ;;
    esac

    if [ "$USE_ASCII" -eq 1 ]; then
        G_BRAND="*"; G_OK="+"; G_FAIL="x"; G_WARN="!"; G_DOT="*"
        G_ARROW="->"; G_BULLET="-"
    else
        G_BRAND="◆"; G_OK="✓"; G_FAIL="✕"; G_WARN="!"; G_DOT="●"
        G_ARROW="›"; G_BULLET="•"
    fi

    if [ "$USE_COLOR" -eq 1 ]; then
        _sp_tc=0
        case "${COLORTERM:-}" in
            *truecolor*|*24bit*|*24-bit*) _sp_tc=1 ;;
        esac
        if [ "$_sp_tc" -eq 1 ]; then
            C_ACCENT="$(printf '\033[38;2;87;227;194m')"
            C_INFO="$(printf '\033[38;2;98;182;255m')"
            C_SUCCESS="$(printf '\033[38;2;71;223;154m')"
            C_WARNING="$(printf '\033[38;2;246;190;92m')"
            C_DANGER="$(printf '\033[38;2;255;111;127m')"
            C_MUTED="$(printf '\033[38;2;154;169;189m')"
            C_SUBTLE="$(printf '\033[38;2;111;127;148m')"
            C_TEXT="$(printf '\033[38;2;232;238;246m')"
        else
            C_ACCENT="$(printf '\033[38;5;80m')"
            C_INFO="$(printf '\033[38;5;75m')"
            C_SUCCESS="$(printf '\033[38;5;78m')"
            C_WARNING="$(printf '\033[38;5;215m')"
            C_DANGER="$(printf '\033[38;5;204m')"
            C_MUTED="$(printf '\033[38;5;247m')"
            C_SUBTLE="$(printf '\033[38;5;244m')"
            C_TEXT="$(printf '\033[38;5;255m')"
        fi
        C_BOLD="$(printf '\033[1m')"
        C_RESET="$(printf '\033[0m')"
    fi
}

rule() {
    _rl_n="${1:-60}"
    _rl_i=0
    _rl_out=""
    _rl_ch="-"
    [ "$USE_ASCII" -eq 1 ] || _rl_ch="─"
    while [ "$_rl_i" -lt "$_rl_n" ]; do
        _rl_out="${_rl_out}${_rl_ch}"
        _rl_i=$((_rl_i + 1))
    done
    printf '%s%s%s\n' "$C_SUBTLE" "$_rl_out" "$C_RESET"
}

banner() {
    [ "$QUIET" -eq 1 ] && return 0
    printf '%s%s%s%s QWAN%s %sinstaller%s %s%s%s\n' \
        "$C_BOLD" "$C_ACCENT" "$G_BRAND" "$C_BOLD" "$C_RESET" \
        "$C_MUTED" "$SCRIPT_VERSION" "$C_SUBTLE" "" "$C_RESET"
    rule 64
}

log() {
    [ "$QUIET" -eq 1 ] && return 0
    printf '%s\n' "$*"
}

stage() {
    [ "$QUIET" -eq 1 ] && return 0
    printf '\n%s%s %s%s%s\n' "$C_BOLD$C_ACCENT" "$G_ARROW" "$1" "$C_RESET" "$C_TEXT"
}

info() {
    [ "$QUIET" -eq 1 ] && return 0
    printf '  %s%s%s %s%s%s\n' "$C_SUBTLE" "$G_BULLET" "$C_RESET" "$C_TEXT" "$*" "$C_RESET"
}

ok() {
    [ "$QUIET" -eq 1 ] && return 0
    printf '%s%s%s %s%s%s\n' "$C_SUCCESS" "$G_OK" "$C_RESET" "$C_TEXT" "$*" "$C_RESET"
}

verbose() {
    [ "$VERBOSE" -eq 1 ] && [ "$QUIET" -eq 0 ] || return 0
    printf '  %s%s%s\n' "$C_SUBTLE" "$*" "$C_RESET"
}

debug() {
    [ "$DEBUG" -eq 1 ] || return 0
    printf '%s[debug]%s %s\n' "$C_SUBTLE" "$C_RESET" "$*" >&2
}

warn() {
    printf '%s%s%s %swarning:%s %s\n' "$C_WARNING" "$G_WARN" "$C_RESET" "$C_WARNING" "$C_RESET" "$*" >&2
}

die() {
    printf '%s%s%s %serror:%s %s\n' "$C_DANGER" "$G_FAIL" "$C_RESET" "$C_DANGER" "$C_RESET" "$*" >&2
    exit 1
}

die_usage() {
    printf '%s%s%s %serror:%s %s\n' "$C_DANGER" "$G_FAIL" "$C_RESET" "$C_DANGER" "$C_RESET" "$*" >&2
    printf 'Run with --help for usage.\n' >&2
    exit 2
}

die_checksum() {
    printf '%s%s%s %serror:%s %s\n' "$C_DANGER" "$G_FAIL" "$C_RESET" "$C_DANGER" "$C_RESET" "$*" >&2
    exit 3
}

die_signature() {
    printf '%s%s%s %serror:%s %s\n' "$C_DANGER" "$G_FAIL" "$C_RESET" "$C_DANGER" "$C_RESET" "$*" >&2
    exit 4
}

# __QWAN_APPEND_1__
