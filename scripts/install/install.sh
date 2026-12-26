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
DEFAULT_CONFIG_DIR="${XDG_CONFIG_HOME:-${HOME:-}/.config}/qwan"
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

# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------

usage() {
    cat <<'EOF'
QWAN installer — prebuilt local AI workbench (no compile, no sudo)

Usage:
  install.sh [options]

Install options:
  --version              Print the installer version and default release, then exit.
  --version VER          Install release VER (also --version=VER, --target-version).
  --prefix DIR           Install under DIR (bin/, share/qwan/, share completions).
  --system               Install system-wide under /usr/local (must be writable;
                         the installer never invokes sudo).
  --dir DIR              Override executable directory (default: ~/.local/bin).
  --data-dir DIR         Override shared data directory (default: ~/.local/share/qwan).
  --config-dir DIR       Override config directory (default: $XDG_CONFIG_HOME/qwan).
  --release-url URL      Base URL or local directory for release assets.
  --artifact-url URL     Complete archive URL or local path (overrides release URL).
  --asset NAME           Archive name inside the release base.
  --checksum-url URL     SHA256SUMS URL or local path (default: <release-base>/SHA256SUMS).
  --sha256 HEX           Expected SHA-256 of the archive (64 hex characters).
  --signature-url URL    Optional detached signature URL or local path (.sig / .asc).
  --signature-key PATH   Optional public key (or key URL) for signature verification.
  --require-signature    Fail unless a signature source/hook is configured and verifies.
  --no-completions       Do not install bash, zsh, or fish completions.
  --no-modify-path       Do not edit shell rc files; print PATH instructions instead.
  --force, -f            Overwrite existing unmanaged files and force reinstall.
  --upgrade, --update    Alias for the default idempotent install/upgrade behavior.
  --dry-run, -n          Print the plan without downloading or modifying target files.
  --uninstall            Remove files recorded in the install manifest and managed
                         shell rc blocks/completions.

General options:
  --yes, -y              Non-interactive mode (accepted; installer never prompts).
  --quiet, -q            Suppress normal output; warnings and errors still appear.
  --verbose, -v          Verbose output (paths, checksums, commands).
  --debug                Debug output (implies verbose and shell tracing).
  --color MODE           auto (default), always, or never.
  --no-color             Same as --color never; NO_COLOR is honored in auto mode.
  --ascii                Use ASCII glyphs and rules only.
  --help, -h             Show this help and exit.

Environment:
  QWAN_VERSION           Target release version.
  QWAN_PREFIX            Same as --prefix.
  QWAN_SYSTEM=1          Same as --system.
  QWAN_RELEASE_URL       Override release base URL or directory.
  QWAN_ARTIFACT_URL      Override complete archive URL or local path.
  QWAN_ASSET_NAME        Override archive asset file name.
  QWAN_CHECKSUMS_URL     Override checksum file URL or path.
  QWAN_SHA256            Expected archive SHA-256 (64 hex characters).
  QWAN_SIGNATURE_URL     Optional detached signature URL or path.
  QWAN_SIGNATURE_KEY     Optional public key path/URL for gpg verification.
  QWAN_SIGNATURE_HOOK    Optional executable invoked as: HOOK ARCHIVE SIGNATURE
                         (signature path may be empty); non-zero fails installation.
  QWAN_REQUIRE_SIGNATURE=1  Require signature verification.
  QWAN_BIN_DIR           Override executable install directory.
  QWAN_DATA_DIR          Override shared data directory.
  QWAN_CONFIG_DIR        Override config directory.
  QWAN_NO_MODIFY_PATH=1  Same as --no-modify-path.
  QWAN_NO_COMPLETIONS=1  Same as --no-completions.
  QWAN_DOWNLOADER        Force "curl" or "wget" for HTTP(S) downloads.
  QWAN_OS, QWAN_ARCH     Override detected platform (linux|wsl|darwin,
                         x86_64|aarch64); intended for packaging/tests.
  QWAN_COLOR             auto|always|never; QWAN_NO_COLOR=1 disables color.
  NO_COLOR               Disable color in auto mode.
  QWAN_ASCII=1           Force ASCII fallback glyphs.
  QWAN_PYTHON            Python 3.10+ interpreter used by the qwan CLI shim.

Platforms:
  Linux, WSL (detected automatically and treated as Linux), and macOS on
  x86_64 or aarch64. Unsupported platforms fail before any changes.

Release archive contract:
  A .tar.gz containing (at archive root or one top-level directory):
    qwan or bin/qwan             Prebuilt CLI executable or launcher (optional
                                 when a Python bundle is present). Installed as
                                 a private libexec app behind the qwan shim.
    bin/qwan-studio              Optional Studio launcher; installed behind
                                 the qwan-studio shim.
    bin/qwan-compile, bin/qwan-run  Optional native tools installed to BIN_DIR.
    python/                      Optional bundled Python CLI tree (qwan_cli and
                                 packages), invoked by the qwan shim with
                                 Python 3.10+. No build step is ever run.
    share/, lib/, libexec/, include/  Optional payload trees copied to DATA_DIR.
    completions/qwan.{bash,zsh,fish} or share/completions/*  Optional shell
                                 completions; embedded copies are used if absent.

  The archive must contain either a qwan executable or a Python bundle. It is
  inspected for absolute paths, `..` traversal, and escaping symlinks before
  extraction. SHA-256 is always verified before extraction (exit 3 on mismatch).
  Signature verification is optional unless --require-signature is given; gpg
  detached signatures or QWAN_SIGNATURE_HOOK are supported (exit 4 on failure).

Installed commands:
  qwan, qwan-studio             Managed shims in BIN_DIR
  qwan-compile, qwan-run        Only if present in the archive
  bash/zsh/fish completions     Installed to user or prefix completion dirs

Exit codes: 0 success, 1 runtime/install error, 2 usage error,
            3 checksum/integrity error, 4 signature error.
EOF
}

# ---------------------------------------------------------------------------
# Path and quoting helpers
# ---------------------------------------------------------------------------

expand_home() {
    _eh_in="$1"
    case "$_eh_in" in
        "~") EXPANDED_PATH="${HOME:-}" ;;
        "~/"*) EXPANDED_PATH="${HOME:-}/${_eh_in#\~/}" ;;
        *) EXPANDED_PATH="$_eh_in" ;;
    esac
}

normalize_dir() {
    _nd_in="$1"
    expand_home "$_nd_in"
    _nd_in="$EXPANDED_PATH"
    [ -n "$_nd_in" ] || die "directory path must not be empty"
    case "$_nd_in" in
        /*) ;;
        *) _nd_in="$(pwd)/$_nd_in" ;;
    esac
    while [ "$_nd_in" != "/" ]; do
        case "$_nd_in" in
            */) _nd_in="${_nd_in%/}" ;;
            *) break ;;
        esac
    done
    [ "$_nd_in" != "/" ] || die "refusing to use / as an install directory"
    NORMALIZED_DIR="$_nd_in"
}

shell_quote() {
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

fish_quote() {
    printf "'%s'" "$(printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e "s/'/\\\\'/g")"
}

double_quote_escape() {
    printf '%s' "$1" | sed 's/[\\"$`]/\\&/g'
}

is_within() {
    _iw_path="$1"
    _iw_root="${2%/}"
    [ -n "$_iw_root" ] || return 1
    case "$_iw_path" in
        "$_iw_root"/*) ;;
        *) return 1 ;;
    esac
    _iw_rest="${_iw_path#"$_iw_root"/}"
    [ -n "$_iw_rest" ] || return 1
    case "/$_iw_rest/" in
        */../*) return 1 ;;
    esac
    return 0
}

path_has_dir() {
    _pd_dir="$1"
    case ":${PATH:-}:" in
        *":$_pd_dir:"*) return 0 ;;
    esac
    return 1
}

# ---------------------------------------------------------------------------
# Platform detection
# ---------------------------------------------------------------------------

detect_platform() {
    if [ -n "${QWAN_OS:-}" ]; then
        OS="$QWAN_OS"
    else
        _uname_s="$(uname -s 2>/dev/null || true)"
        case "$_uname_s" in
            Linux)
                if [ -n "${WSL_DISTRO_NAME:-}" ] || [ -n "${WSL_INTEROP:-}" ]; then
                    OS="wsl"
                elif [ -r /proc/version ] && grep -qi microsoft /proc/version 2>/dev/null; then
                    OS="wsl"
                elif [ -r /proc/sys/kernel/osrelease ] && grep -qi microsoft /proc/sys/kernel/osrelease 2>/dev/null; then
                    OS="wsl"
                else
                    OS="linux"
                fi
                ;;
            Darwin) OS="darwin" ;;
            *)
                die "unsupported operating system '${_uname_s:-unknown}'; QWAN supports Linux, WSL, and macOS"
                ;;
        esac
    fi

    if [ -n "${QWAN_ARCH:-}" ]; then
        ARCH="$QWAN_ARCH"
    else
        _uname_m="$(uname -m 2>/dev/null || true)"
        case "$_uname_m" in
            x86_64|amd64) ARCH="x86_64" ;;
            aarch64|arm64) ARCH="aarch64" ;;
            *)
                die "unsupported architecture '${_uname_m:-unknown}'; QWAN supports x86_64 and aarch64"
                ;;
        esac
    fi

    case "$OS" in
        linux|wsl|darwin) ;;
        *) die "unsupported OS override '$OS'; expected linux, wsl, or darwin" ;;
    esac
    case "$ARCH" in
        x86_64|aarch64) ;;
        *) die "unsupported arch override '$ARCH'; expected x86_64 or aarch64" ;;
    esac

    if [ "$OS" = "wsl" ]; then
        ARTIFACT_OS="linux"
        PLATFORM_LABEL="WSL (Linux)"
    elif [ "$OS" = "darwin" ]; then
        ARTIFACT_OS="darwin"
        PLATFORM_LABEL="macOS"
    else
        ARTIFACT_OS="linux"
        PLATFORM_LABEL="Linux"
    fi
}

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

REQUESTED_VERSION=""
BIN_DIR_IN=""
DATA_DIR_IN=""
CONFIG_DIR_IN=""
PREFIX_IN=""
RELEASE_URL_IN=""
ARTIFACT_URL_IN=""
ASSET_NAME_IN=""
CHECKSUMS_URL_IN=""
SHA256_IN=""
SIGNATURE_URL_IN=""
SIGNATURE_KEY_IN=""
NEED_ARG=0

parse_args() {
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --help|-h)
                usage
                exit 0
                ;;
            --version|-V)
                if [ "$1" = "-V" ]; then
                    printf 'qwan installer %s (default release %s)\n' "$SCRIPT_VERSION" "$DEFAULT_VERSION"
                    exit 0
                fi
                if [ "$#" -ge 2 ]; then
                    case "$2" in
                        -*) ;;
                        *)
                            REQUESTED_VERSION="$2"
                            shift 2
                            continue
                            ;;
                    esac
                fi
                printf 'qwan installer %s (default release %s)\n' "$SCRIPT_VERSION" "$DEFAULT_VERSION"
                exit 0
                ;;
            --version=*)
                REQUESTED_VERSION="${1#*=}"
                [ -n "$REQUESTED_VERSION" ] || die_usage "--version requires a value"
                ;;
            --target-version)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                REQUESTED_VERSION="$2"
                shift
                ;;
            --target-version=*)
                REQUESTED_VERSION="${1#*=}"
                [ -n "$REQUESTED_VERSION" ] || die_usage "$1 requires a value"
                ;;
            --prefix|-p)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                PREFIX_IN="$2"
                shift
                ;;
            --prefix=*)
                PREFIX_IN="${1#*=}"
                [ -n "$PREFIX_IN" ] || die_usage "--prefix requires a non-empty value"
                ;;
            --system)
                SYSTEM_INSTALL=1
                ;;
            --dir)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                BIN_DIR_IN="$2"
                shift
                ;;
            --dir=*)
                BIN_DIR_IN="${1#*=}"
                [ -n "$BIN_DIR_IN" ] || die_usage "--dir requires a non-empty value"
                ;;
            --data-dir)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                DATA_DIR_IN="$2"
                shift
                ;;
            --data-dir=*)
                DATA_DIR_IN="${1#*=}"
                [ -n "$DATA_DIR_IN" ] || die_usage "--data-dir requires a non-empty value"
                ;;
            --config-dir)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                CONFIG_DIR_IN="$2"
                shift
                ;;
            --config-dir=*)
                CONFIG_DIR_IN="${1#*=}"
                [ -n "$CONFIG_DIR_IN" ] || die_usage "--config-dir requires a non-empty value"
                ;;
            --release-url)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                RELEASE_URL_IN="$2"
                shift
                ;;
            --release-url=*)
                RELEASE_URL_IN="${1#*=}"
                [ -n "$RELEASE_URL_IN" ] || die_usage "--release-url requires a non-empty value"
                ;;
            --artifact-url)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                ARTIFACT_URL_IN="$2"
                shift
                ;;
            --artifact-url=*)
                ARTIFACT_URL_IN="${1#*=}"
                [ -n "$ARTIFACT_URL_IN" ] || die_usage "--artifact-url requires a non-empty value"
                ;;
            --asset)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                ASSET_NAME_IN="$2"
                shift
                ;;
            --asset=*)
                ASSET_NAME_IN="${1#*=}"
                [ -n "$ASSET_NAME_IN" ] || die_usage "--asset requires a non-empty value"
                ;;
            --checksum-url|--checksums-url)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                CHECKSUMS_URL_IN="$2"
                shift
                ;;
            --checksum-url=*|--checksums-url=*)
                CHECKSUMS_URL_IN="${1#*=}"
                [ -n "$CHECKSUMS_URL_IN" ] || die_usage "--checksum-url requires a non-empty value"
                ;;
            --sha256)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                SHA256_IN="$2"
                shift
                ;;
            --sha256=*)
                SHA256_IN="${1#*=}"
                [ -n "$SHA256_IN" ] || die_usage "--sha256 requires a non-empty value"
                ;;
            --signature-url)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                SIGNATURE_URL_IN="$2"
                shift
                ;;
            --signature-url=*)
                SIGNATURE_URL_IN="${1#*=}"
                [ -n "$SIGNATURE_URL_IN" ] || die_usage "--signature-url requires a non-empty value"
                ;;
            --signature-key)
                [ "$#" -ge 2 ] || die_usage "$1 requires a value"
                [ -n "$2" ] || die_usage "$1 requires a non-empty value"
                SIGNATURE_KEY_IN="$2"
                shift
                ;;
            --signature-key=*)
                SIGNATURE_KEY_IN="${1#*=}"
                [ -n "$SIGNATURE_KEY_IN" ] || die_usage "--signature-key requires a non-empty value"
                ;;
            --require-signature)
                REQUIRE_SIGNATURE=1
                ;;
            --no-modify-path)
                NO_MODIFY_PATH=1
                ;;
            --no-completions)
                NO_COMPLETIONS=1
                ;;
            --yes|-y)
                YES=1
                ;;
            --dry-run|-n)
                DRY_RUN=1
                ;;
            --uninstall)
                ACTION="uninstall"
                ;;
            --upgrade|--update)
                UPGRADE_FLAG=1
                ;;
            --force|-f)
                FORCE=1
                ;;
            --quiet|-q)
                QUIET=1
                ;;
            --verbose|-v)
                VERBOSE=1
                ;;
            --debug)
                DEBUG=1
                VERBOSE=1
                ;;
            --color)
                [ "$#" -ge 2 ] || die_usage "$1 requires auto|always|never"
                COLOR_MODE="$2"
                shift
                ;;
            --color=*)
                COLOR_MODE="${1#*=}"
                ;;
            --no-color)
                COLOR_MODE="never"
                ;;
            --ascii)
                ASCII_INPUT=1
                ;;
            --)
                shift
                [ "$#" -eq 0 ] || die_usage "unexpected argument: $1"
                break
                ;;
            -*)
                printf 'error: unknown option: %s\n\n' "$1" >&2
                usage >&2
                exit 2
                ;;
            *)
                printf 'error: unexpected argument: %s\n\n' "$1" >&2
                usage >&2
                exit 2
                ;;
        esac
        shift
    done

    case "$COLOR_MODE" in
        auto|always|never) ;;
        *) die_usage "invalid --color mode '$COLOR_MODE' (use auto, always, or never)" ;;
    esac

    if [ "$QUIET" -eq 1 ] && { [ "$VERBOSE" -eq 1 ] || [ "$DEBUG" -eq 1 ]; }; then
        die_usage "--quiet cannot be combined with --verbose or --debug"
    fi

    if [ "${QWAN_NO_MODIFY_PATH:-0}" = "1" ]; then
        NO_MODIFY_PATH=1
    fi
    if [ "${QWAN_NO_COMPLETIONS:-0}" = "1" ]; then
        NO_COMPLETIONS=1
    fi
    if [ "${QWAN_FORCE:-0}" = "1" ]; then
        FORCE=1
    fi
    if [ "${QWAN_REQUIRE_SIGNATURE:-0}" = "1" ]; then
        REQUIRE_SIGNATURE=1
    fi
    if [ "${QWAN_SYSTEM:-0}" = "1" ]; then
        SYSTEM_INSTALL=1
    fi
    if [ -z "$PREFIX_IN" ] && [ -n "${QWAN_PREFIX:-}" ]; then
        PREFIX_IN="$QWAN_PREFIX"
    fi

    if [ "$ACTION" = "uninstall" ]; then
        if [ -n "$ARTIFACT_URL_IN" ] || [ -n "$RELEASE_URL_IN" ] || [ -n "$SHA256_IN" ] || \
           [ -n "$CHECKSUMS_URL_IN" ] || [ -n "$SIGNATURE_URL_IN" ] || [ -n "$ASSET_NAME_IN" ]; then
            die_usage "release/checksum/signature options cannot be combined with --uninstall"
        fi
    fi

    if [ "$DEBUG" -eq 1 ]; then
        set -x
    fi
}

# ---------------------------------------------------------------------------
# Configuration resolution
# ---------------------------------------------------------------------------

normalize_sha() {
    _ns_in="$1"
    _ns_clean="$(printf '%s' "$_ns_in" | tr 'A-F' 'a-f' | tr -d ' \t\r\n')"
    [ "${#_ns_clean}" -eq 64 ] || return 1
    case "$_ns_clean" in
        *[!0-9a-f]*) return 1 ;;
    esac
    printf '%s\n' "$_ns_clean"
}

resolve_config() {
    SCRIPT_DIR=""
    case "${0:-}" in
        */*)
            _sd_dir="${0%/*}"
            [ -n "$_sd_dir" ] || _sd_dir="/"
            if [ -d "$_sd_dir" ]; then
                SCRIPT_DIR="$(cd "$_sd_dir" 2>/dev/null && pwd || true)"
            fi
            ;;
    esac

    if [ -n "$REQUESTED_VERSION" ]; then
        _raw_version="$REQUESTED_VERSION"
    elif [ -n "${QWAN_VERSION:-}" ]; then
        _raw_version="$QWAN_VERSION"
    elif [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/../../VERSION" ]; then
        _raw_version="$(tr -d ' \t\r\n' < "$SCRIPT_DIR/../../VERSION")"
        [ -n "$_raw_version" ] || _raw_version="$DEFAULT_VERSION"
    else
        _raw_version="$DEFAULT_VERSION"
    fi
    VERSION="${_raw_version#v}"
    VERSION="${VERSION#V}"
    [ -n "$VERSION" ] || die "version must not be empty"
    case "$VERSION" in
        *[!0-9A-Za-z._+-]*)
            die "invalid version string '$VERSION'"
            ;;
    esac
    TAG="v$VERSION"

    # Prefix and install directories.
    PREFIX=""
    PREFIX_ACTIVE=0
    if [ -n "$PREFIX_IN" ]; then
        normalize_dir "$PREFIX_IN"
        PREFIX="$NORMALIZED_DIR"
        PREFIX_ACTIVE=1
    elif [ "$SYSTEM_INSTALL" -eq 1 ]; then
        PREFIX="/usr/local"
        PREFIX_ACTIVE=1
    fi

    if [ "$PREFIX_ACTIVE" -eq 1 ]; then
        _default_bin="$PREFIX/bin"
        _default_data="$PREFIX/share/qwan"
        _default_comp_bash="$PREFIX/share/bash-completion/completions"
        _default_comp_zsh="$PREFIX/share/zsh/site-functions"
        _default_comp_fish="$PREFIX/share/fish/vendor_completions.d"
    else
        _default_bin="$DEFAULT_BIN_DIR"
        _default_data="$DEFAULT_DATA_DIR"
        _xdg_data="${XDG_DATA_HOME:-${HOME:-}/.local/share}"
        _default_comp_bash="$_xdg_data/bash-completion/completions"
        _default_comp_zsh="$_xdg_data/zsh/site-functions"
        _default_comp_fish="${XDG_CONFIG_HOME:-${HOME:-}/.config}/fish/completions"
    fi

    if [ -n "$BIN_DIR_IN" ]; then
        normalize_dir "$BIN_DIR_IN"
    elif [ -n "${QWAN_BIN_DIR:-}" ]; then
        normalize_dir "$QWAN_BIN_DIR"
    else
        normalize_dir "$_default_bin"
    fi
    BIN_DIR="$NORMALIZED_DIR"

    if [ -n "$DATA_DIR_IN" ]; then
        normalize_dir "$DATA_DIR_IN"
    elif [ -n "${QWAN_DATA_DIR:-}" ]; then
        normalize_dir "$QWAN_DATA_DIR"
    else
        normalize_dir "$_default_data"
    fi
    DATA_DIR="$NORMALIZED_DIR"
    LIBEXEC_DIR="$DATA_DIR/libexec"

    if [ -n "$CONFIG_DIR_IN" ]; then
        normalize_dir "$CONFIG_DIR_IN"
    elif [ -n "${QWAN_CONFIG_DIR:-}" ]; then
        normalize_dir "$QWAN_CONFIG_DIR"
    else
        normalize_dir "$DEFAULT_CONFIG_DIR"
    fi
    CONFIG_DIR="$NORMALIZED_DIR"
    MANIFEST="$DATA_DIR/install-manifest"

    normalize_dir "$_default_comp_bash"
    COMP_BASH_DIR="$NORMALIZED_DIR"
    normalize_dir "$_default_comp_zsh"
    COMP_ZSH_DIR="$NORMALIZED_DIR"
    normalize_dir "$_default_comp_fish"
    COMP_FISH_DIR="$NORMALIZED_DIR"
    COMP_BASH_FILE="$COMP_BASH_DIR/qwan"
    COMP_ZSH_FILE="$COMP_ZSH_DIR/_qwan"
    COMP_FISH_FILE="$COMP_FISH_DIR/qwan.fish"

    # Release URLs and integrity inputs.
    if [ -n "$RELEASE_URL_IN" ]; then
        RELEASE_URL="$RELEASE_URL_IN"
    elif [ -n "${QWAN_RELEASE_URL:-}" ]; then
        RELEASE_URL="$QWAN_RELEASE_URL"
    else
        RELEASE_URL="${DEFAULT_RELEASE_BASE}/${TAG}"
    fi
    while :; do
        case "$RELEASE_URL" in
            */) RELEASE_URL="${RELEASE_URL%/}" ;;
            *) break ;;
        esac
    done
    [ -n "$RELEASE_URL" ] || die "release URL must not be empty"

    if [ -n "$ASSET_NAME_IN" ]; then
        ASSET_NAME="$ASSET_NAME_IN"
    elif [ -n "${QWAN_ASSET_NAME:-}" ]; then
        ASSET_NAME="$QWAN_ASSET_NAME"
    else
        ASSET_NAME="qwan-${VERSION}-${ARTIFACT_OS}-${ARCH}.tar.gz"
    fi
    [ -n "$ASSET_NAME" ] || die "asset name must not be empty"
    case "$ASSET_NAME" in
        */*|..|.) die "asset name must be a plain file name: $ASSET_NAME" ;;
    esac

    if [ -n "$ARTIFACT_URL_IN" ]; then
        ARTIFACT_URL="$ARTIFACT_URL_IN"
    elif [ -n "${QWAN_ARTIFACT_URL:-}" ]; then
        ARTIFACT_URL="$QWAN_ARTIFACT_URL"
    else
        ARTIFACT_URL="${RELEASE_URL}/${ASSET_NAME}"
    fi

    if [ -n "$CHECKSUMS_URL_IN" ]; then
        CHECKSUM_URL="$CHECKSUMS_URL_IN"
    elif [ -n "${QWAN_CHECKSUMS_URL:-}" ]; then
        CHECKSUM_URL="$QWAN_CHECKSUMS_URL"
    else
        CHECKSUM_URL=""
    fi

    if [ -n "$SHA256_IN" ]; then
        EXPECTED_SHA="$SHA256_IN"
    elif [ -n "${QWAN_SHA256:-}" ]; then
        EXPECTED_SHA="$QWAN_SHA256"
    else
        EXPECTED_SHA=""
    fi
    if [ -n "$EXPECTED_SHA" ]; then
        EXPECTED_SHA="$(normalize_sha "$EXPECTED_SHA")" || die_usage "--sha256/QWAN_SHA256 must be a 64-character hex digest"
    fi

    if [ -z "$EXPECTED_SHA" ] && [ -z "$CHECKSUM_URL" ]; then
        if [ -z "$ARTIFACT_URL_IN" ] && [ -z "${QWAN_ARTIFACT_URL:-}" ]; then
            CHECKSUM_URL="${RELEASE_URL}/${DEFAULT_CHECKSUMS_NAME}"
        else
            case "$ARTIFACT_URL" in
                *://*)
                    _au_no_q="${ARTIFACT_URL%%\?*}"
                    _au_dir="${_au_no_q%/*}"
                    CHECKSUM_URL="${_au_dir}/${DEFAULT_CHECKSUMS_NAME}"
                    ;;
                *)
                    _au_no_q="${ARTIFACT_URL%%\?*}"
                    _au_dir="${_au_no_q%/*}"
                    if [ "$_au_dir" = "$_au_no_q" ]; then
                        CHECKSUM_URL="${DEFAULT_CHECKSUMS_NAME}"
                    else
                        CHECKSUM_URL="${_au_dir}/${DEFAULT_CHECKSUMS_NAME}"
                    fi
                    ;;
            esac
        fi
    fi

    ARCHIVE_NAME="${ARTIFACT_URL%%\?*}"
    ARCHIVE_NAME="${ARCHIVE_NAME##*/}"
    [ -n "$ARCHIVE_NAME" ] || ARCHIVE_NAME="$ASSET_NAME"

    if [ -n "$SIGNATURE_URL_IN" ]; then
        SIGNATURE_URL="$SIGNATURE_URL_IN"
    elif [ -n "${QWAN_SIGNATURE_URL:-}" ]; then
        SIGNATURE_URL="$QWAN_SIGNATURE_URL"
    else
        SIGNATURE_URL=""
    fi

    if [ -n "$SIGNATURE_KEY_IN" ]; then
        SIGNATURE_KEY="$SIGNATURE_KEY_IN"
    elif [ -n "${QWAN_SIGNATURE_KEY:-}" ]; then
        SIGNATURE_KEY="$QWAN_SIGNATURE_KEY"
    else
        SIGNATURE_KEY=""
    fi
    SIGNATURE_HOOK="${QWAN_SIGNATURE_HOOK:-}"

    if [ "$REQUIRE_SIGNATURE" -eq 1 ] && [ -z "$SIGNATURE_URL" ] && [ -z "$SIGNATURE_HOOK" ]; then
        SIGNATURE_URL="${ARTIFACT_URL}.sig"
    fi
}

# ---------------------------------------------------------------------------
# Temporary workspace, backup, rollback, and atomic install helpers
# ---------------------------------------------------------------------------

cleanup_on_exit() {
    _exit_status=$?
    trap - EXIT INT TERM HUP
    if [ "$_exit_status" -ne 0 ] && [ "${ROLLBACK_ACTIVE:-0}" -eq 1 ]; then
        rollback_install
    fi
    if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
        rm -rf -- "$TMP_DIR" 2>/dev/null || true
    fi
    exit "$_exit_status"
}

init_temp() {
    _tmp_base="${TMPDIR:-/tmp}"
    TMP_DIR="$(mktemp -d "${_tmp_base%/}/qwan-install.XXXXXX" 2>/dev/null || true)"
    [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ] || die "failed to create temporary directory under ${_tmp_base%/}"
    chmod 700 "$TMP_DIR" 2>/dev/null || true
    BACKUP_DIR="$TMP_DIR/backup"
    BACKUP_INDEX="$TMP_DIR/backup.index"
    CREATED_DIRS_FILE="$TMP_DIR/created-dirs"
    RC_LIST="$TMP_DIR/rc-targets"
    INSTALLED_MANIFEST_TMP="$TMP_DIR/install-manifest.new"
    : > "$BACKUP_INDEX"
    : > "$CREATED_DIRS_FILE"
    : > "$RC_LIST"
    trap cleanup_on_exit EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
}

backup_target() {
    _bt_path="$1"
    if [ -e "$_bt_path" ] || [ -L "$_bt_path" ]; then
        BACKUP_COUNT=$((BACKUP_COUNT + 1))
        mkdir -p "$BACKUP_DIR" || die "failed to create backup directory"
        cp -Rp "$_bt_path" "$BACKUP_DIR/$BACKUP_COUNT" || die "failed to back up $_bt_path"
        printf 'old\t%s\t%s\n' "$BACKUP_COUNT" "$_bt_path" >> "$BACKUP_INDEX" || die "failed to record backup"
        debug "backup $_bt_path -> $BACKUP_DIR/$BACKUP_COUNT"
    else
        printf 'new\t0\t%s\n' "$_bt_path" >> "$BACKUP_INDEX" || die "failed to record new path"
        debug "new path recorded: $_bt_path"
    fi
}

ensure_dir() {
    _ed_input="$1"
    [ -n "$_ed_input" ] || die "internal error: empty directory path"
    if [ -d "$_ed_input" ]; then
        return 0
    fi
    if [ -e "$_ed_input" ] && [ ! -d "$_ed_input" ]; then
        die "path exists and is not a directory: $_ed_input"
    fi
    _ed_cur="$_ed_input"
    _ed_missing=""
    while [ ! -d "$_ed_cur" ]; do
        _ed_missing="$_ed_cur${_ed_missing:+$NL}$_ed_missing"
        _ed_parent="${_ed_cur%/*}"
        if [ -z "$_ed_parent" ]; then
            _ed_parent="/"
        fi
        if [ "$_ed_parent" = "$_ed_cur" ]; then
            break
        fi
        _ed_cur="$_ed_parent"
    done
    printf '%s\n' "$_ed_missing" > "$TMP_DIR/ensure-dirs.list" || die "failed to prepare directory list"
    while IFS= read -r _ed_line; do
        [ -n "$_ed_line" ] || continue
        if [ ! -d "$_ed_line" ]; then
            mkdir "$_ed_line" 2>/dev/null || die "failed to create directory: $_ed_line (check permissions; the installer never runs sudo)"
            printf '%s\n' "$_ed_line" >> "$CREATED_DIRS_FILE" || true
            debug "created directory $_ed_line"
        fi
    done < "$TMP_DIR/ensure-dirs.list"
}

rollback_install() {
    printf '%s%s%s Rolling back incomplete installation...\n' "$C_WARNING" "$G_WARN" "$C_RESET" >&2
    ROLLBACK_ACTIVE=0

    if [ -f "$BACKUP_INDEX" ]; then
        awk '{ lines[NR] = $0 } END { for (i = NR; i >= 1; i--) print lines[i] }' "$BACKUP_INDEX" > "$TMP_DIR/rollback.index" 2>/dev/null || : > "$TMP_DIR/rollback.index"
        while IFS="$TAB" read -r _rb_kind _rb_a _rb_b; do
            [ -n "${_rb_kind:-}" ] || continue
            case "$_rb_kind" in
                old)
                    rm -rf -- "$_rb_b" 2>/dev/null || true
                    if [ -e "$BACKUP_DIR/$_rb_a" ] || [ -L "$BACKUP_DIR/$_rb_a" ]; then
                        _rb_parent="${_rb_b%/*}"
                        [ -n "$_rb_parent" ] && [ "$_rb_parent" != "$_rb_b" ] && mkdir -p "$_rb_parent" 2>/dev/null || true
                        cp -Rp "$BACKUP_DIR/$_rb_a" "$_rb_b" 2>/dev/null || warn "could not restore $_rb_b"
                    fi
                    ;;
                new)
                    rm -rf -- "$_rb_b" 2>/dev/null || true
                    ;;
            esac
        done < "$TMP_DIR/rollback.index"
    fi

    if [ -f "$CREATED_DIRS_FILE" ]; then
        awk '{ lines[NR] = $0 } END { for (i = NR; i >= 1; i--) print lines[i] }' "$CREATED_DIRS_FILE" > "$TMP_DIR/created.reverse" 2>/dev/null || : > "$TMP_DIR/created.reverse"
        while IFS= read -r _cd_dir; do
            [ -n "$_cd_dir" ] || continue
            rmdir "$_cd_dir" 2>/dev/null || true
        done < "$TMP_DIR/created.reverse"
    fi
}

atomic_install_file() {
    # atomic_install_file SRC DEST MODE
    _aif_src="$1"
    _aif_dest="$2"
    _aif_mode="${3:-0644}"
    _aif_parent="${_aif_dest%/*}"
    [ -n "$_aif_parent" ] || _aif_parent="/"
    ensure_dir "$_aif_parent"
    backup_target "$_aif_dest"
    _aif_tmp="$_aif_parent/.qwan-install.$$.tmp"
    rm -f -- "$_aif_tmp" 2>/dev/null || true
    cp "$_aif_src" "$_aif_tmp" || { rm -f -- "$_aif_tmp" 2>/dev/null || true; die "failed to stage file at $_aif_dest"; }
    chmod "$_aif_mode" "$_aif_tmp" 2>/dev/null || { rm -f -- "$_aif_tmp" 2>/dev/null || true; die "failed to set mode $_aif_mode on $_aif_dest"; }
    mv -f -- "$_aif_tmp" "$_aif_dest" || { rm -f -- "$_aif_tmp" 2>/dev/null || true; die "failed to atomically install $_aif_dest"; }
    verbose "installed file $_aif_dest"
}

atomic_install_tree() {
    # atomic_install_tree SRC DEST
    _ait_src="$1"
    _ait_dest="$2"
    _ait_parent="${_ait_dest%/*}"
    [ -n "$_ait_parent" ] || _ait_parent="/"
    ensure_dir "$_ait_parent"
    backup_target "$_ait_dest"
    _ait_tmp="$_ait_parent/.qwan-tree.$$.tmp"
    rm -rf -- "$_ait_tmp" 2>/dev/null || true
    cp -R "$_ait_src" "$_ait_tmp" || { rm -rf -- "$_ait_tmp" 2>/dev/null || true; die "failed to stage directory payload $_ait_dest"; }
    rm -rf -- "$_ait_dest" 2>/dev/null || true
    mv -- "$_ait_tmp" "$_ait_dest" || { rm -rf -- "$_ait_tmp" 2>/dev/null || true; die "failed to install directory payload $_ait_dest"; }
    verbose "installed payload tree $_ait_dest"
}

# ---------------------------------------------------------------------------
# Download, checksum, and optional signature verification
# ---------------------------------------------------------------------------

select_downloader() {
    _sd_choice="${QWAN_DOWNLOADER:-}"
    if [ -n "$_sd_choice" ]; then
        case "$_sd_choice" in
            curl)
                command -v curl >/dev/null 2>&1 || die "QWAN_DOWNLOADER=curl but curl was not found"
                DOWNLOADER="curl"
                ;;
            wget)
                command -v wget >/dev/null 2>&1 || die "QWAN_DOWNLOADER=wget but wget was not found"
                DOWNLOADER="wget"
                ;;
            *)
                die "unsupported QWAN_DOWNLOADER '$_sd_choice' (use curl or wget)"
                ;;
        esac
    elif command -v curl >/dev/null 2>&1; then
        DOWNLOADER="curl"
    elif command -v wget >/dev/null 2>&1; then
        DOWNLOADER="wget"
    else
        die "curl or wget is required to download release assets (or pass a local --artifact-url path)"
    fi
}

fetch_to() {
    # fetch_to URL_OR_PATH DEST
    _ft_src="$1"
    _ft_dest="$2"
    debug "fetch $_ft_src -> $_ft_dest"
    case "$_ft_src" in
        file://*)
            _ft_local="${_ft_src#file://}"
            [ -f "$_ft_local" ] || die "local release file not found: $_ft_local"
            cp "$_ft_local" "$_ft_dest" || die "failed to copy $_ft_local"
            ;;
        http://*|https://*)
            select_downloader
            if [ "$DOWNLOADER" = "curl" ]; then
                curl -fsSL --retry 2 --connect-timeout 15 -o "$_ft_dest" "$_ft_src" || die "download failed: $_ft_src"
            else
                wget -q -O "$_ft_dest" "$_ft_src" || die "download failed: $_ft_src"
            fi
            ;;
        /*|./*|../*)
            [ -f "$_ft_src" ] || die "local release file not found: $_ft_src"
            cp "$_ft_src" "$_ft_dest" || die "failed to copy $_ft_src"
            ;;
        *)
            if [ -f "$_ft_src" ]; then
                cp "$_ft_src" "$_ft_dest" || die "failed to copy $_ft_src"
            else
                die "unsupported URL or missing file: $_ft_src"
            fi
            ;;
    esac
    [ -f "$_ft_dest" ] || die "download did not produce a file: $_ft_dest"
}

detect_sha_tool() {
    if command -v sha256sum >/dev/null 2>&1; then
        SHA_TOOL="sha256sum"
    elif command -v shasum >/dev/null 2>&1; then
        SHA_TOOL="shasum"
    elif command -v openssl >/dev/null 2>&1; then
        SHA_TOOL="openssl"
    elif command -v sha256 >/dev/null 2>&1; then
        SHA_TOOL="sha256"
    else
        die "no SHA-256 tool found (need sha256sum, shasum, openssl, or sha256)"
    fi
}

compute_sha256() {
    _cs_file="$1"
    case "$SHA_TOOL" in
        sha256sum)
            _cs_out="$(sha256sum "$_cs_file" 2>/dev/null)" || return 1
            printf '%s\n' "${_cs_out%% *}"
            ;;
        shasum)
            _cs_out="$(shasum -a 256 "$_cs_file" 2>/dev/null)" || return 1
            printf '%s\n' "${_cs_out%% *}"
            ;;
        openssl)
            _cs_out="$(openssl dgst -sha256 "$_cs_file" 2>/dev/null)" || return 1
            printf '%s\n' "${_cs_out##* }"
            ;;
        sha256)
            sha256 -q "$_cs_file" 2>/dev/null || return 1
            ;;
        *)
            return 1
            ;;
    esac
}

resolve_expected_sha() {
    if [ -n "$EXPECTED_SHA" ]; then
        verbose "using expected SHA-256 supplied by option/environment"
        return 0
    fi
    [ -n "$CHECKSUM_URL" ] || die_checksum "no checksum source configured; pass --sha256 or --checksum-url"
    verbose "fetching checksum file: $CHECKSUM_URL"
    fetch_to "$CHECKSUM_URL" "$TMP_DIR/checksums" || die_checksum "failed to fetch checksum file: $CHECKSUM_URL"
    _res_sha="$(awk -v target="$ARCHIVE_NAME" '
        BEGIN { found = 0 }
        {
            line = $0
            sub(/\r$/, "", line)
            sub(/^[ \t]+/, "", line)
            if (line == "" || substr(line, 1, 1) == "#") next
            n = split(line, parts, /[ \t]+/)
            if (n >= 1 && parts[1] ~ /^[0-9A-Fa-f]+$/) {
                h = tolower(parts[1])
                if (length(h) != 64) next
                if (n == 1) {
                    print h
                    found = 1
                    exit 0
                }
                f = parts[2]
                sub(/^\*/, "", f)
                sub(/^\.\//, "", f)
                if (f == target) {
                    print h
                    found = 1
                    exit 0
                }
            } else if (index(line, target) > 0) {
                if (match(line, /[0-9A-Fa-f]+/)) {
                    h = tolower(substr(line, RSTART, RLENGTH))
                    if (length(h) == 64) {
                        print h
                        found = 1
                        exit 0
                    }
                }
            }
        }
        END { if (!found) exit 1 }
    ' "$TMP_DIR/checksums" 2>/dev/null)" || die_checksum "no SHA-256 entry for $ARCHIVE_NAME found in checksum file"
    EXPECTED_SHA="$(normalize_sha "$_res_sha")" || die_checksum "checksum file contained an invalid SHA-256 digest"
}

verify_archive_checksum() {
    _va_file="$1"
    detect_sha_tool
    _va_actual="$(compute_sha256 "$_va_file")" || die_checksum "failed to compute SHA-256 of downloaded archive"
    _va_actual="$(normalize_sha "$_va_actual")" || die_checksum "computed SHA-256 was invalid"
    if [ "$_va_actual" != "$EXPECTED_SHA" ]; then
        die_checksum "SHA-256 mismatch for $ARCHIVE_NAME (expected $EXPECTED_SHA, got $_va_actual)"
    fi
    ok "SHA-256 verified: $_va_actual"
}

verify_archive_signature() {
    _vs_archive="$1"
    _vs_sig="$TMP_DIR/archive.sig"

    if [ -n "$SIGNATURE_HOOK" ]; then
        case "$SIGNATURE_HOOK" in
            */*)
                [ -x "$SIGNATURE_HOOK" ] || die_signature "signature hook is not executable: $SIGNATURE_HOOK"
                ;;
            *)
                command -v "$SIGNATURE_HOOK" >/dev/null 2>&1 || die_signature "signature hook not found in PATH: $SIGNATURE_HOOK"
                ;;
        esac
        if [ -n "$SIGNATURE_URL" ]; then
            fetch_to "$SIGNATURE_URL" "$_vs_sig" || die_signature "failed to fetch signature: $SIGNATURE_URL"
        else
            : > "$_vs_sig"
        fi
        verbose "running signature hook: $SIGNATURE_HOOK"
        "$SIGNATURE_HOOK" "$_vs_archive" "$_vs_sig" || die_signature "signature hook verification failed"
        ok "signature verified (hook)"
        return 0
    fi

    if [ -z "$SIGNATURE_URL" ]; then
        if [ "$REQUIRE_SIGNATURE" -eq 1 ]; then
            die_signature "signature verification required but no --signature-url or QWAN_SIGNATURE_HOOK was configured"
        fi
        verbose "no signature source configured; skipping optional signature verification"
        return 0
    fi

    fetch_to "$SIGNATURE_URL" "$_vs_sig" || die_signature "failed to fetch signature: $SIGNATURE_URL"
    command -v gpg >/dev/null 2>&1 || die_signature "gpg is required to verify $SIGNATURE_URL (or use QWAN_SIGNATURE_HOOK)"

    _vs_gnupg="$TMP_DIR/gnupg"
    mkdir -p "$_vs_gnupg" || die_signature "failed to create temporary gpg home"
    chmod 700 "$_vs_gnupg" 2>/dev/null || true

    if [ -n "$SIGNATURE_KEY" ]; then
        _vs_keyfile="$TMP_DIR/signing-key"
        fetch_to "$SIGNATURE_KEY" "$_vs_keyfile" || die_signature "failed to fetch signing key: $SIGNATURE_KEY"
        gpg --batch --no-tty --homedir "$_vs_gnupg" --import "$_vs_keyfile" >/dev/null 2>&1 || \
            die_signature "failed to import signing key: $SIGNATURE_KEY"
    fi

    if ! gpg --batch --no-tty --homedir "$_vs_gnupg" --verify "$_vs_sig" "$_vs_archive" >/dev/null 2>&1; then
        die_signature "gpg signature verification failed for $ARCHIVE_NAME"
    fi
    ok "signature verified (gpg)"
}

# ---------------------------------------------------------------------------
# Archive handling and preflight checks
# ---------------------------------------------------------------------------

extract_and_validate_archive() {
    _ea_dir="$1"
    _ea_archive="$2"
    command -v tar >/dev/null 2>&1 || die "tar is required to extract the release archive"
    tar -tzf "$_ea_archive" > "$_ea_dir/listing.txt" 2>/dev/null || die "failed to read archive (not a valid .tar.gz): $_ea_archive"
    while IFS= read -r _ea_entry; do
        [ -n "$_ea_entry" ] || continue
        case "$_ea_entry" in
            /*|..|../*|*/..|*/../*)
                die "unsafe path in archive: $_ea_entry"
                ;;
        esac
    done < "$_ea_dir/listing.txt"
    mkdir -p "$_ea_dir/extract" || die "failed to create extraction directory"
    tar -xzf "$_ea_archive" -C "$_ea_dir/extract" || die "failed to extract archive: $_ea_archive"

    # Reject symlinks that point outside the extraction tree.
    _ea_links="$TMP_DIR/archive-symlinks"
    find "$_ea_dir/extract" -type l -print > "$_ea_links" 2>/dev/null || true
    while IFS= read -r _ea_link; do
        [ -n "$_ea_link" ] || continue
        _ea_target="$(readlink "$_ea_link" 2>/dev/null || true)"
        case "$_ea_target" in
            "")
                die "invalid empty symlink target in archive: $_ea_link"
                ;;
            /*)
                die "unsafe absolute symlink in archive: $_ea_link -> $_ea_target"
                ;;
        esac
        case "/$_ea_target/" in
            */../*)
                die "unsafe symlink traversal in archive: $_ea_link -> $_ea_target"
                ;;
        esac
    done < "$_ea_links"
}

locate_archive_root() {
    _la_extract="$1/extract"
    _la_root="$_la_extract"
    if [ ! -f "$_la_extract/qwan" ] && [ ! -f "$_la_extract/bin/qwan" ] && \
       [ ! -d "$_la_extract/python" ] && [ ! -d "$_la_extract/qwan_cli" ] && \
       [ ! -d "$_la_extract/cli/src/qwan_cli" ] && [ ! -f "$_la_extract/bin/qwan-compile" ] && \
       [ ! -d "$_la_extract/share" ] && [ ! -d "$_la_extract/completions" ]; then
        _la_count=0
        _la_single=""
        for _la_entry in "$_la_extract"/*; do
            [ -e "$_la_entry" ] || [ -L "$_la_entry" ] || continue
            _la_count=$((_la_count + 1))
            _la_single="$_la_entry"
        done
        if [ "$_la_count" -eq 1 ] && [ -d "$_la_single" ]; then
            _la_root="$_la_single"
        fi
    fi
    ARCHIVE_ROOT="$_la_root"

    HAS_QWAN_EXE=0
    QWAN_EXE_SRC=""
    if [ -f "$ARCHIVE_ROOT/bin/qwan" ]; then
        HAS_QWAN_EXE=1
        QWAN_EXE_SRC="$ARCHIVE_ROOT/bin/qwan"
    elif [ -f "$ARCHIVE_ROOT/qwan" ]; then
        HAS_QWAN_EXE=1
        QWAN_EXE_SRC="$ARCHIVE_ROOT/qwan"
    fi

    HAS_STUDIO_EXE=0
    STUDIO_EXE_SRC=""
    if [ -f "$ARCHIVE_ROOT/bin/qwan-studio" ]; then
        HAS_STUDIO_EXE=1
        STUDIO_EXE_SRC="$ARCHIVE_ROOT/bin/qwan-studio"
    elif [ -f "$ARCHIVE_ROOT/qwan-studio" ]; then
        HAS_STUDIO_EXE=1
        STUDIO_EXE_SRC="$ARCHIVE_ROOT/qwan-studio"
    fi

    HAS_PY_PAYLOAD=0
    PY_SRC=""
    PY_LAYOUT=""
    if [ -f "$ARCHIVE_ROOT/python/qwan_cli/__main__.py" ]; then
        HAS_PY_PAYLOAD=1
        PY_SRC="$ARCHIVE_ROOT/python"
        PY_LAYOUT="direct"
    elif [ -f "$ARCHIVE_ROOT/python/cli/src/qwan_cli/__main__.py" ]; then
        HAS_PY_PAYLOAD=1
        PY_SRC="$ARCHIVE_ROOT/python"
        PY_LAYOUT="nested"
    elif [ -f "$ARCHIVE_ROOT/cli/src/qwan_cli/__main__.py" ]; then
        HAS_PY_PAYLOAD=1
        PY_SRC="$ARCHIVE_ROOT/cli/src"
        PY_LAYOUT="direct"
    elif [ -f "$ARCHIVE_ROOT/qwan_cli/__main__.py" ]; then
        HAS_PY_PAYLOAD=1
        PY_SRC="$ARCHIVE_ROOT"
        PY_LAYOUT="root"
    fi

    if [ "$HAS_QWAN_EXE" -eq 0 ] && [ "$HAS_PY_PAYLOAD" -eq 0 ]; then
        die "release archive does not contain a qwan executable or Python CLI bundle (expected qwan, bin/qwan, or python/qwan_cli)"
    fi
}

find_existing_dir() {
    _fed_dir="$1"
    while [ ! -d "$_fed_dir" ]; do
        _fed_parent="${_fed_dir%/*}"
        if [ -z "$_fed_parent" ]; then
            _fed_parent="/"
        fi
        if [ "$_fed_parent" = "$_fed_dir" ]; then
            break
        fi
        _fed_dir="$_fed_parent"
    done
    printf '%s\n' "$_fed_dir"
}

check_writable_target() {
    _cwt_label="$1"
    _cwt_dir="$2"
    if [ -e "$_cwt_dir" ] && [ ! -d "$_cwt_dir" ]; then
        die "$_cwt_label path exists and is not a directory: $_cwt_dir"
    fi
    if [ -d "$_cwt_dir" ]; then
        [ -w "$_cwt_dir" ] || die "$_cwt_label directory is not writable: $_cwt_dir (rerun with sufficient permissions yourself, or use --prefix to install in a writable location; the installer never runs sudo)"
    else
        _cwt_parent="$(find_existing_dir "$_cwt_dir")"
        [ -w "$_cwt_parent" ] || die "cannot create $_cwt_label directory $_cwt_dir: $_cwt_parent is not writable (choose --prefix or run with appropriate permissions yourself; the installer never runs sudo)"
    fi
}

preflight_install_targets() {
    check_writable_target "executable" "$BIN_DIR"
    check_writable_target "data" "$DATA_DIR"
    check_writable_target "config" "$CONFIG_DIR"
    if [ "$NO_COMPLETIONS" -eq 0 ]; then
        check_writable_target "bash completion" "$COMP_BASH_DIR"
        check_writable_target "zsh completion" "$COMP_ZSH_DIR"
        check_writable_target "fish completion" "$COMP_FISH_DIR"
    fi

    if [ "$FORCE" -eq 0 ] && [ ! -f "$MANIFEST" ]; then
        for _pf_target in "$BIN_DIR/qwan" "$BIN_DIR/qwan-studio"; do
            if [ -e "$_pf_target" ] || [ -L "$_pf_target" ]; then
                die "refusing to overwrite unmanaged file $_pf_target; rerun with --force to replace it"
            fi
        done
    fi
}

# ---------------------------------------------------------------------------
# Shell completions (embedded fallback; archive copies take precedence)
# ---------------------------------------------------------------------------

write_embedded_completions() {
    # write_embedded_completions STAGE_DIR
    _wec_dir="$1"
    mkdir -p "$_wec_dir" || die "failed to create completion staging directory"

    cat > "$_wec_dir/qwan.bash" <<'QWAN_COMPLETION_BASH'
# bash completion for qwan and qwan-studio
# Generated/installed by the QWAN installer.

_qwan_complete() {
    local cur prev words cword
    if declare -F _init_completion >/dev/null 2>&1; then
        _init_completion || return
    else
        cur="${COMP_WORDS[COMP_CWORD]}"
        prev="${COMP_WORDS[COMP_CWORD-1]}"
        words=("${COMP_WORDS[@]}")
        cword="${COMP_CWORD}"
    fi

    local global_opts="--help -h --version -V --no-color --json --plain --quiet --verbose"
    local commands="init new compile train run chat inspect doctor install update serve bench config ls info rm models pack unpack studio help completions uninstall version plugins wizard project"

    if [[ ${cword} -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${commands} ${global_opts}" -- "${cur}") )
        return 0
    fi

    case "${words[1]}" in
        inspect)
            if [[ ${cword} -eq 2 ]]; then
                COMPREPLY=( $(compgen -W "tensors model --help" -- "${cur}") )
            else
                COMPREPLY=( $(compgen -W "--help --json --no-color" -- "${cur}") )
            fi
            ;;
        studio)
            COMPREPLY=( $(compgen -W "settings explorer train graph --help --no-color --bridge --port" -- "${cur}") )
            ;;
        train)
            COMPREPLY=( $(compgen -W "--tui --resume --epochs --steps --seed --dataset --help --no-color" -- "${cur}") )
            ;;
        compile)
            COMPREPLY=( $(compgen -W "--spec --out --validate --check --help --no-color" -- "${cur}") )
            ;;
        chat|run)
            COMPREPLY=( $(compgen -W "--model --system --prompt --help --no-color" -- "${cur}") )
            ;;
        serve)
            COMPREPLY=( $(compgen -W "--host --port --model --help --no-color" -- "${cur}") )
            ;;
        bench)
            COMPREPLY=( $(compgen -W "--model --iterations --json --help --no-color" -- "${cur}") )
            ;;
        config)
            COMPREPLY=( $(compgen -W "get set list unset edit --help" -- "${cur}") )
            ;;
        models)
            COMPREPLY=( $(compgen -W "list info verify remove import index --help --json" -- "${cur}") )
            ;;
        pack)
            COMPREPLY=( $(compgen -W "create list inspect verify extract --help --json" -- "${cur}") )
            ;;
        uninstall)
            COMPREPLY=( $(compgen -W "--dry-run --yes --force --keep-config --purge-config --json --help" -- "${cur}") )
            ;;
        init|wizard|project)
            COMPREPLY=( $(compgen -W "--template --preset --name --force --dry-run --check --json --plain --help" -- "${cur}") )
            ;;
        *)
            COMPREPLY=( $(compgen -W "${global_opts}" -- "${cur}") )
            ;;
    esac
}

complete -F _qwan_complete qwan
complete -F _qwan_complete qwan-studio
QWAN_COMPLETION_BASH

    cat > "$_wec_dir/qwan.zsh" <<'QWAN_COMPLETION_ZSH'
#compdef qwan qwan-studio
# zsh completion for qwan and qwan-studio
# Installed as _qwan in a directory on $fpath.

_qwan() {
    local -a commands
    commands=(
        'init:Initialize a QWAN project'
        'new:Alias for init'
        'compile:Compile a model spec into a qbin bank'
        'train:Train or fine-tune a local model'
        'run:Run a local model'
        'chat:Start an interactive chat session'
        'inspect:Inspect tensors or model metadata'
        'doctor:Check the local QWAN environment'
        'install:Install a model or artifact into the local store'
        'update:Update QWAN-managed artifacts'
        'serve:Serve a local model endpoint'
        'bench:Benchmark a model or operation'
        'config:Read or modify QWAN configuration'
        'ls:List local models'
        'info:Show model details'
        'rm:Remove an installed model'
        'models:List and manage local models'
        'pack:Package a model or project artifact'
        'unpack:Extract a QWAN artifact'
        'studio:Open the Studio workbench'
        'help:Show help'
        'completions:Print or install shell completions'
        'uninstall:Remove QWAN-managed artifacts'
        'version:Show version information'
        'plugins:Manage local plugins'
        'wizard:Open the project wizard'
        'project:Alias for wizard'
    )

    _arguments -C \
        '(-h --help)'{-h,--help}'[Show help]' \
        '(-V --version)'{-V,--version}'[Show version]' \
        '--no-color[Disable colored output]' \
        '--json[Emit machine-readable JSON where supported]' \
        '--plain[Use plain output]' \
        '1:command:->command' \
        '*::arg:->args'

    case $state in
        command)
            _describe -t commands 'qwan command' commands
            ;;
        args)
            case $words[1] in
                inspect)
                    local -a inspect_cmds
                    inspect_cmds=(
                        'tensors:Inspect tensor data'
                        'model:Inspect model structure and metadata'
                    )
                    if (( CURRENT == 2 )); then
                        _describe -t commands 'inspect subcommand' inspect_cmds
                    else
                        _arguments '--help[Show help]' '--json[Emit JSON]' '--no-color[Disable color]'
                    fi
                    ;;
                studio)
                    _arguments \
                        '--bridge[Start local Studio bridge]' \
                        '--port[Bridge port]:port:' \
                        '--help[Show help]' \
                        '--no-color[Disable color]' \
                        '*:studio view:(settings explorer train graph)'
                    ;;
                train)
                    _arguments \
                        '--tui[Use the interactive training TUI]' \
                        '--resume[Resume from a checkpoint]' \
                        '--epochs[Number of epochs]:epochs:' \
                        '--steps[Number of steps]:steps:' \
                        '--seed[Random seed]:seed:' \
                        '--dataset[Dataset path]:file:_files' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                compile)
                    _arguments \
                        '--spec[Model spec path]:file:_files -g "*.qms"' \
                        '--out[Output qbin path]:file:_files -g "*.qbin"' \
                        '--validate[Validate without writing output]' \
                        '--check[Alias for validate]' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                chat|run)
                    _arguments \
                        '--model[Model path or name]:model:' \
                        '--system[System prompt]:prompt:' \
                        '--prompt[One-shot prompt]:prompt:' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                serve)
                    _arguments \
                        '--host[Bind address]:host:' \
                        '--port[Bind port]:port:' \
                        '--model[Model path or name]:model:' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                bench)
                    _arguments \
                        '--model[Model path or name]:model:' \
                        '--iterations[Iteration count]:count:' \
                        '--json[Emit JSON]' \
                        '--help[Show help]' \
                        '--no-color[Disable color]'
                    ;;
                config)
                    local -a config_cmds
                    config_cmds=(
                        'get:Read a configuration value'
                        'set:Set a configuration value'
                        'list:List configuration values'
                        'unset:Remove a configuration value'
                        'edit:Edit the configuration file'
                    )
                    _describe -t commands 'config subcommand' config_cmds
                    ;;
                models)
                    local -a model_cmds
                    model_cmds=(
                        'list:List installed models'
                        'info:Show model details'
                        'verify:Verify a model artifact'
                        'remove:Remove an installed model'
                    )
                    _describe -t commands 'models subcommand' model_cmds
                    ;;
                *)
                    _arguments '--help[Show help]' '--no-color[Disable color]' '--json[Emit JSON]' '--plain[Use plain output]'
                    ;;
            esac
            ;;
    esac
}

_qwan "$@"
QWAN_COMPLETION_ZSH

    cat > "$_wec_dir/qwan.fish" <<'QWAN_COMPLETION_FISH'
# fish completion for qwan and qwan-studio
# Installed as qwan.fish in a fish completions directory.

complete -c qwan -f
complete -c qwan-studio -w qwan

complete -c qwan -n '__fish_use_subcommand' -s h -l help -d 'Show help'
complete -c qwan -n '__fish_use_subcommand' -s V -l version -d 'Show version'
complete -c qwan -n '__fish_use_subcommand' -l no-color -d 'Disable colored output'
complete -c qwan -n '__fish_use_subcommand' -l json -d 'Emit machine-readable JSON where supported'
complete -c qwan -n '__fish_use_subcommand' -l plain -d 'Use plain output'

complete -c qwan -n '__fish_use_subcommand' -a init -d 'Initialize a QWAN project'
complete -c qwan -n '__fish_use_subcommand' -a new -d 'Alias for init'
complete -c qwan -n '__fish_use_subcommand' -a compile -d 'Compile a model spec into a qbin bank'
complete -c qwan -n '__fish_use_subcommand' -a train -d 'Train or fine-tune a local model'
complete -c qwan -n '__fish_use_subcommand' -a run -d 'Run a local model'
complete -c qwan -n '__fish_use_subcommand' -a chat -d 'Start an interactive chat session'
complete -c qwan -n '__fish_use_subcommand' -a inspect -d 'Inspect tensors or model metadata'
complete -c qwan -n '__fish_use_subcommand' -a doctor -d 'Check the local QWAN environment'
complete -c qwan -n '__fish_use_subcommand' -a install -d 'Install a model or artifact into the local store'
complete -c qwan -n '__fish_use_subcommand' -a update -d 'Update QWAN-managed artifacts'
complete -c qwan -n '__fish_use_subcommand' -a serve -d 'Serve a local model endpoint'
complete -c qwan -n '__fish_use_subcommand' -a bench -d 'Benchmark a model or operation'
complete -c qwan -n '__fish_use_subcommand' -a config -d 'Read or modify QWAN configuration'
complete -c qwan -n '__fish_use_subcommand' -a ls -d 'List local models'
complete -c qwan -n '__fish_use_subcommand' -a info -d 'Show model details'
complete -c qwan -n '__fish_use_subcommand' -a rm -d 'Remove an installed model'
complete -c qwan -n '__fish_use_subcommand' -a models -d 'List and manage local models'
complete -c qwan -n '__fish_use_subcommand' -a pack -d 'Package a model or project artifact'
complete -c qwan -n '__fish_use_subcommand' -a unpack -d 'Extract a QWAN artifact'
complete -c qwan -n '__fish_use_subcommand' -a studio -d 'Open the Studio workbench'
complete -c qwan -n '__fish_use_subcommand' -a help -d 'Show help'
complete -c qwan -n '__fish_use_subcommand' -a completions -d 'Print or install shell completions'
complete -c qwan -n '__fish_use_subcommand' -a uninstall -d 'Remove QWAN-managed artifacts'
complete -c qwan -n '__fish_use_subcommand' -a version -d 'Show version information'
complete -c qwan -n '__fish_use_subcommand' -a plugins -d 'Manage local plugins'
complete -c qwan -n '__fish_use_subcommand' -a wizard -d 'Open the project wizard'
complete -c qwan -n '__fish_use_subcommand' -a project -d 'Alias for wizard'

complete -c qwan -n '__fish_seen_subcommand_from inspect; and not __fish_seen_subcommand_from tensors model' -a tensors -d 'Inspect tensor data'
complete -c qwan -n '__fish_seen_subcommand_from inspect; and not __fish_seen_subcommand_from tensors model' -a model -d 'Inspect model structure and metadata'
complete -c qwan -n '__fish_seen_subcommand_from studio; and not __fish_seen_subcommand_from settings explorer train graph' -a settings -d 'Studio settings view'
complete -c qwan -n '__fish_seen_subcommand_from studio; and not __fish_seen_subcommand_from settings explorer train graph' -a explorer -d 'Studio model explorer'
complete -c qwan -n '__fish_seen_subcommand_from studio; and not __fish_seen_subcommand_from settings explorer train graph' -a train -d 'Studio train view'
complete -c qwan -n '__fish_seen_subcommand_from studio; and not __fish_seen_subcommand_from settings explorer train graph' -a graph -d 'Studio graph view'

complete -c qwan -n '__fish_seen_subcommand_from train' -l tui -d 'Use the interactive training TUI'
complete -c qwan -n '__fish_seen_subcommand_from train' -l resume -d 'Resume from a checkpoint'
complete -c qwan -n '__fish_seen_subcommand_from train' -l epochs -r -d 'Number of epochs'
complete -c qwan -n '__fish_seen_subcommand_from train' -l steps -r -d 'Number of steps'
complete -c qwan -n '__fish_seen_subcommand_from train' -l seed -r -d 'Random seed'
complete -c qwan -n '__fish_seen_subcommand_from train' -l dataset -r -F -d 'Dataset path'
complete -c qwan -n '__fish_seen_subcommand_from compile' -l spec -r -F -d 'Model spec path'
complete -c qwan -n '__fish_seen_subcommand_from compile' -l out -r -F -d 'Output qbin path'
complete -c qwan -n '__fish_seen_subcommand_from compile' -l validate -d 'Validate without writing output'
complete -c qwan -n '__fish_seen_subcommand_from compile' -l check -d 'Alias for validate'
complete -c qwan -n '__fish_seen_subcommand_from chat run' -l model -r -d 'Model path or name'
complete -c qwan -n '__fish_seen_subcommand_from chat' -l system -r -d 'System prompt'
complete -c qwan -n '__fish_seen_subcommand_from chat run' -l prompt -r -d 'One-shot prompt'
complete -c qwan -n '__fish_seen_subcommand_from serve' -l host -r -d 'Bind address'
complete -c qwan -n '__fish_seen_subcommand_from serve' -l port -r -d 'Bind port'
complete -c qwan -n '__fish_seen_subcommand_from serve' -l model -r -d 'Model path or name'
complete -c qwan -n '__fish_seen_subcommand_from bench' -l model -r -d 'Model path or name'
complete -c qwan -n '__fish_seen_subcommand_from bench' -l iterations -r -d 'Iteration count'
complete -c qwan -n '__fish_seen_subcommand_from studio' -l bridge -d 'Start local Studio bridge'
complete -c qwan -n '__fish_seen_subcommand_from studio' -l port -r -d 'Bridge port'
complete -c qwan -n '__fish_seen_subcommand_from init compile train chat run inspect doctor install update serve bench config ls info rm models pack unpack studio uninstall wizard project' -s h -l help -d 'Show command help'
complete -c qwan -n '__fish_seen_subcommand_from init compile train chat run inspect doctor install update serve bench config ls info rm models pack unpack studio uninstall wizard project' -l no-color -d 'Disable colored output'
QWAN_COMPLETION_FISH
}

stage_completions() {
    # stage_completions ARCHIVE_ROOT STAGE_DIR
    _sc_root="$1"
    _sc_dir="$2"
    write_embedded_completions "$_sc_dir"
    for _sc_pair in bash:qwan.bash zsh:qwan.zsh fish:qwan.fish; do
        _sc_shell="${_sc_pair%%:*}"
        _sc_name="${_sc_pair##*:}"
        for _sc_candidate in "$_sc_root/completions/$_sc_name" "$_sc_root/share/completions/$_sc_name" "$_sc_root/completions/qwan.$_sc_shell"; do
            if [ -f "$_sc_candidate" ]; then
                cp "$_sc_candidate" "$_sc_dir/$_sc_name" || die "failed to stage completion $_sc_candidate"
                verbose "using archive completion for $_sc_shell: $_sc_candidate"
                break
            fi
        done
    done
}

# ---------------------------------------------------------------------------
# Shell rc PATH and completion configuration
# ---------------------------------------------------------------------------

rc_list_add() {
    _rla_type="$1"
    _rla_path="$2"
    if [ -f "$RC_LIST" ] && awk -F "$TAB" -v t="$_rla_type" -v p="$_rla_path" \
        '$1 == t && $2 == p { found = 1; exit 0 } END { exit(found ? 0 : 1) }' "$RC_LIST" 2>/dev/null; then
        return 0
    fi
    printf '%s\t%s\n' "$_rla_type" "$_rla_path" >> "$RC_LIST"
}

collect_rc_targets() {
    : > "$RC_LIST"
    _ct_shell=""
    if [ -n "${SHELL:-}" ]; then
        _ct_shell="${SHELL##*/}"
    fi

    # bash
    if [ -f "$HOME/.bashrc" ] || [ "$_ct_shell" = "bash" ] || command -v bash >/dev/null 2>&1; then
        if [ "$OS" = "darwin" ] && [ ! -f "$HOME/.bashrc" ] && [ -f "$HOME/.bash_profile" ]; then
            rc_list_add "bash" "$HOME/.bash_profile"
        else
            rc_list_add "bash" "$HOME/.bashrc"
        fi
    elif [ -f "$HOME/.bash_profile" ]; then
        rc_list_add "bash" "$HOME/.bash_profile"
    fi

    # zsh
    if [ -f "$HOME/.zshrc" ] || [ "$_ct_shell" = "zsh" ] || command -v zsh >/dev/null 2>&1; then
        rc_list_add "zsh" "$HOME/.zshrc"
    fi

    # fish
    _ct_fish_rc="${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
    if [ -f "$_ct_fish_rc" ] || command -v fish >/dev/null 2>&1 || [ "$_ct_shell" = "fish" ]; then
        rc_list_add "fish" "$_ct_fish_rc"
    fi
}

rc_file_has_marker() {
    [ -f "$1" ] || return 1
    grep -q '^# >>> qwan initialize >>>$' "$1" 2>/dev/null
}

strip_rc_block_to() {
    _sr_rc="$1"
    _sr_out="$2"
    if [ -f "$_sr_rc" ]; then
        awk '
            /^# >>> qwan initialize >>>$/ { skip = 1; next }
            /^# <<< qwan initialize <<<$/ { skip = 0; next }
            !skip { print }
        ' "$_sr_rc" > "$_sr_out" || die "failed to process shell rc file: $_sr_rc"
    else
        : > "$_sr_out" || die "failed to create temporary rc file"
    fi
}

write_rc_path_block() {
    _wr_type="$1"
    _wr_rc="$2"
    _wr_dir="$3"
    _wr_tmp="$TMP_DIR/rc.new"
    _wr_cleaned="$TMP_DIR/rc.clean"

    strip_rc_block_to "$_wr_rc" "$_wr_cleaned"
    cp "$_wr_cleaned" "$_wr_tmp" || die "failed to prepare shell rc update"

    {
        printf '# >>> qwan initialize >>>\n'
        printf '# Managed by the QWAN installer; remove this block manually or\n'
        printf '# rerun the installer with --uninstall.\n'
        case "$_wr_type" in
            bash|zsh)
                _wr_esc="$(double_quote_escape "$_wr_dir")"
                printf 'case ":${PATH}:" in\n'
                printf '  *:"%s":*) ;;\n' "$_wr_esc"
                printf '  *) PATH="%s:${PATH}"; export PATH ;;\n' "$_wr_esc"
                printf 'esac\n'
                if [ "$_wr_type" = "zsh" ] && [ "$NO_COMPLETIONS" -eq 0 ]; then
                    _wr_cdir="$(double_quote_escape "$COMP_ZSH_DIR")"
                    printf 'if [ -d "%s" ]; then\n' "$_wr_cdir"
                    printf '  case ":${fpath}:" in\n'
                    printf '    *:"%s":*) ;;\n' "$_wr_cdir"
                    printf '    *) fpath=("%s" $fpath) ;;\n' "$_wr_cdir"
                    printf '  esac\n'
                    printf 'fi\n'
                fi
                if [ "$_wr_type" = "bash" ] && [ "$NO_COMPLETIONS" -eq 0 ]; then
                    _wr_cfile="$(double_quote_escape "$COMP_BASH_FILE")"
                    printf 'if [ -r "%s" ] && [ -n "${BASH_VERSION:-}" ]; then\n' "$_wr_cfile"
                    printf '  case $- in *i*) . "%s" ;; esac\n' "$_wr_cfile"
                    printf 'fi\n'
                fi
                ;;
            fish)
                _wr_fq="$(fish_quote "$_wr_dir")"
                printf 'if not contains -- %s $PATH\n' "$_wr_fq"
                printf '    set -gx PATH %s $PATH\n' "$_wr_fq"
                printf 'end\n'
                if [ "$NO_COMPLETIONS" -eq 0 ]; then
                    _wr_fcdir="$(fish_quote "$COMP_FISH_DIR")"
                    printf 'if test -d %s\n' "$_wr_fcdir"
                    printf '    if not contains -- %s $fish_complete_path\n' "$_wr_fcdir"
                    printf '        set -gx fish_complete_path %s $fish_complete_path\n' "$_wr_fcdir"
                    printf '    end\n'
                    printf 'end\n'
                fi
                ;;
            *)
                die "internal error: unsupported shell rc type '$_wr_type'"
                ;;
        esac
        printf '# <<< qwan initialize <<<\n'
    } >> "$_wr_tmp" || die "failed to write shell rc block"

    if [ -f "$_wr_rc" ] && cmp -s "$_wr_tmp" "$_wr_rc" 2>/dev/null; then
        verbose "shell rc already up to date: $_wr_rc"
        return 0
    fi

    _wr_parent="${_wr_rc%/*}"
    [ -n "$_wr_parent" ] || _wr_parent="/"
    ensure_dir "$_wr_parent"
    backup_target "$_wr_rc"
    if [ -L "$_wr_rc" ]; then
        cat "$_wr_tmp" > "$_wr_rc" || die "failed to update shell rc file: $_wr_rc"
    else
        _wr_stage="$_wr_parent/.qwan-rc.$$.tmp"
        cp "$_wr_tmp" "$_wr_stage" || die "failed to stage shell rc update: $_wr_rc"
        mv -f -- "$_wr_stage" "$_wr_rc" || { rm -f -- "$_wr_stage" 2>/dev/null || true; die "failed to update shell rc file: $_wr_rc"; }
    fi
    verbose "updated PATH block in $_wr_rc"
}

remove_rc_path_block() {
    _rr_rc="$1"
    [ -f "$_rr_rc" ] || return 0
    rc_file_has_marker "$_rr_rc" || return 0
    _rr_tmp="$TMP_DIR/rc.remove.$$"
    strip_rc_block_to "$_rr_rc" "$_rr_tmp"
    if [ -L "$_rr_rc" ]; then
        cat "$_rr_tmp" > "$_rr_rc" || warn "could not update shell rc file: $_rr_rc"
    else
        _rr_stage="${_rr_rc%/*}/.qwan-rc.$$.tmp"
        cp "$_rr_tmp" "$_rr_stage" && mv -f -- "$_rr_stage" "$_rr_rc" || {
            rm -f -- "$_rr_stage" 2>/dev/null || true
            warn "could not update shell rc file: $_rr_rc"
        }
    fi
    rm -f -- "$_rr_tmp" 2>/dev/null || true
    verbose "removed PATH block from $_rr_rc"
}

apply_path_configuration() {
    if [ "$NO_MODIFY_PATH" -eq 1 ]; then
        verbose "skipping shell rc edits (--no-modify-path)"
        return 0
    fi
    # Even when BIN_DIR is already on PATH, the marked block also wires shell
    # completions and is rewritten idempotently; skip only when it is a no-op.
    collect_rc_targets
    if [ ! -s "$RC_LIST" ]; then
        verbose "no supported shell rc files detected; printing PATH instructions only"
        return 0
    fi
    while IFS="$TAB" read -r _ap_type _ap_rc; do
        [ -n "${_ap_type:-}" ] || continue
        [ -n "${_ap_rc:-}" ] || continue
        _ap_existed=0
        if [ -e "$_ap_rc" ] || [ -L "$_ap_rc" ]; then
            _ap_existed=1
        fi
        write_rc_path_block "$_ap_type" "$_ap_rc" "$BIN_DIR"
        manifest_add "rc" "$_ap_rc"
        if [ "$_ap_existed" -eq 0 ]; then
            manifest_add "rc_created" "$_ap_rc"
        fi
    done < "$RC_LIST"
}

print_path_instructions() {
    if path_has_dir "$BIN_DIR"; then
        return 0
    fi
    log ""
    if [ "$NO_MODIFY_PATH" -eq 1 ]; then
        log "Add the QWAN executable directory to your PATH:"
        log "  export PATH=\"$BIN_DIR:\$PATH\""
        case "${SHELL:-}" in
            *fish) log "  fish: fish_add_path \"$BIN_DIR\"" ;;
        esac
    else
        log "The installer updated your shell rc file(s) to add:"
        log "  export PATH=\"$BIN_DIR:\$PATH\""
        log "Open a new terminal or run the export above in this shell."
    fi
}

# ---------------------------------------------------------------------------
# Managed command shims and manifest helpers
# ---------------------------------------------------------------------------

make_qwan_shim() {
    _mqs_out="$1"
    {
        printf '#!/bin/sh\n'
        printf '# QWAN CLI shim generated by installer %s. Managed via the install manifest.\n' "$SCRIPT_VERSION"
        printf 'QWAN_LIBEXEC=%s\n' "$(shell_quote "$LIBEXEC_DIR")"
        printf 'QWAN_DATA=%s\n' "$(shell_quote "$DATA_DIR")"
        cat <<'QWAN_QWAN_SHIM_BODY'
_qwan_python_path=""
if [ -f "$QWAN_DATA/python/qwan_cli/__main__.py" ]; then
    _qwan_python_path="$QWAN_DATA/python"
elif [ -f "$QWAN_DATA/python/cli/src/qwan_cli/__main__.py" ]; then
    _qwan_python_path="$QWAN_DATA/python/cli/src"
fi

if [ -x "$QWAN_LIBEXEC/qwan-app" ]; then
    if [ -n "$_qwan_python_path" ]; then
        PYTHONPATH="$_qwan_python_path${PYTHONPATH:+:$PYTHONPATH}" exec "$QWAN_LIBEXEC/qwan-app" "$@"
    fi
    exec "$QWAN_LIBEXEC/qwan-app" "$@"
fi

_find_python() {
    for _c in "${QWAN_PYTHON:-}" python3 python; do
        [ -n "$_c" ] || continue
        if command -v "$_c" >/dev/null 2>&1; then
            if "$_c" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)' >/dev/null 2>&1; then
                printf '%s\n' "$_c"
                return 0
            fi
        fi
    done
    return 1
}

if [ -n "$_qwan_python_path" ]; then
    _qwan_py="$(_find_python)" || {
        printf 'qwan: error: Python 3.10+ is required to run the bundled QWAN CLI.\n' >&2
        printf 'Install python3 (3.10 or newer) or set QWAN_PYTHON to a compatible interpreter.\n' >&2
        exit 127
    }
    PYTHONPATH="$_qwan_python_path${PYTHONPATH:+:$PYTHONPATH}" exec "$_qwan_py" -m qwan_cli "$@"
fi

_qwan_py="$(_find_python)" || {
    printf 'qwan: error: QWAN installation is incomplete and no Python 3.10+ was found.\n' >&2
    printf 'Expected runtime at %s/qwan-app or %s/python/qwan_cli.\n' "$QWAN_LIBEXEC" "$QWAN_DATA" >&2
    printf 'Reinstall with install.sh --force.\n' >&2
    exit 127
}
if "$_qwan_py" -c 'import qwan_cli' >/dev/null 2>&1; then
    exec "$_qwan_py" -m qwan_cli "$@"
fi
printf 'qwan: error: QWAN installation is incomplete (missing %s/qwan-app and bundled python/qwan_cli).\n' "$QWAN_LIBEXEC" >&2
printf 'Reinstall with install.sh --force.\n' >&2
exit 127
QWAN_QWAN_SHIM_BODY
    } > "$_mqs_out" || die "failed to generate qwan shim"
    chmod 0755 "$_mqs_out" 2>/dev/null || die "failed to mark qwan shim executable"
}

make_qwan_studio_shim() {
    _mqss_out="$1"
    {
        printf '#!/bin/sh\n'
        printf '# QWAN Studio global command shim generated by installer %s.\n' "$SCRIPT_VERSION"
        printf 'QWAN_LIBEXEC=%s\n' "$(shell_quote "$LIBEXEC_DIR")"
        printf 'QWAN_DATA=%s\n' "$(shell_quote "$DATA_DIR")"
        printf 'QWAN_BIN=%s\n' "$(shell_quote "$BIN_DIR/qwan")"
        cat <<'QWAN_STUDIO_SHIM_BODY'
_qwan_python_path=""
if [ -f "$QWAN_DATA/python/qwan_cli/__main__.py" ]; then
    _qwan_python_path="$QWAN_DATA/python"
elif [ -f "$QWAN_DATA/python/cli/src/qwan_cli/__main__.py" ]; then
    _qwan_python_path="$QWAN_DATA/python/cli/src"
fi

if [ -x "$QWAN_LIBEXEC/qwan-studio-app" ]; then
    if [ -n "$_qwan_python_path" ]; then
        PYTHONPATH="$_qwan_python_path${PYTHONPATH:+:$PYTHONPATH}" exec "$QWAN_LIBEXEC/qwan-studio-app" "$@"
    fi
    exec "$QWAN_LIBEXEC/qwan-studio-app" "$@"
fi

if [ -x "$QWAN_BIN" ]; then
    exec "$QWAN_BIN" studio "$@"
fi

_qwan_studio_dir=$(CDPATH= cd -- "$(dirname -- "$0")" 2>/dev/null && pwd) || _qwan_studio_dir=""
if [ -n "$_qwan_studio_dir" ] && [ -x "$_qwan_studio_dir/qwan" ]; then
    exec "$_qwan_studio_dir/qwan" studio "$@"
fi
if command -v qwan >/dev/null 2>&1; then
    exec qwan studio "$@"
fi

printf 'qwan-studio: error: qwan executable not found; reinstall QWAN with install.sh --force.\n' >&2
exit 127
QWAN_STUDIO_SHIM_BODY
    } > "$_mqss_out" || die "failed to generate qwan-studio shim"
    chmod 0755 "$_mqss_out" 2>/dev/null || die "failed to mark qwan-studio shim executable"
}

manifest_begin() {
    {
        printf '# qwan-install-manifest v2\n'
        printf 'manifest_version\t2\n'
        printf 'installer_version\t%s\n' "$SCRIPT_VERSION"
        printf 'version\t%s\n' "$VERSION"
        printf 'os\t%s\n' "$OS"
        printf 'artifact_os\t%s\n' "$ARTIFACT_OS"
        printf 'arch\t%s\n' "$ARCH"
        printf 'prefix\t%s\n' "$PREFIX"
        printf 'bin_dir\t%s\n' "$BIN_DIR"
        printf 'data_dir\t%s\n' "$DATA_DIR"
        printf 'libexec_dir\t%s\n' "$LIBEXEC_DIR"
        printf 'config_dir\t%s\n' "$CONFIG_DIR"
    } > "$INSTALLED_MANIFEST_TMP" || die "failed to write install manifest"
}

manifest_add() {
    printf '%s\t%s\n' "$1" "$2" >> "$INSTALLED_MANIFEST_TMP" || die "failed to write install manifest"
}

# ---------------------------------------------------------------------------
# Install helpers
# ---------------------------------------------------------------------------

read_existing_manifest() {
    OLD_MANIFEST="$TMP_DIR/old-manifest"
    OLD_VERSION=""
    OLD_BIN_DIR=""
    OLD_DATA_DIR=""
    OLD_CONFIG_DIR=""
    OLD_CONFIG_CREATED="0"
    OLD_PRESENT=0
    if [ -f "$MANIFEST" ]; then
        cp "$MANIFEST" "$OLD_MANIFEST" || die "failed to read existing install manifest"
        OLD_PRESENT=1
        while IFS="$TAB" read -r _om_key _om_val; do
            [ -n "${_om_key:-}" ] || continue
            case "$_om_key" in
                \#*) continue ;;
                version) OLD_VERSION="$_om_val" ;;
                bin_dir) OLD_BIN_DIR="$_om_val" ;;
                data_dir) OLD_DATA_DIR="$_om_val" ;;
                config_dir) OLD_CONFIG_DIR="$_om_val" ;;
                created_config_dir) OLD_CONFIG_CREATED="$_om_val" ;;
            esac
        done < "$OLD_MANIFEST"
    fi
}

stage_python_payload() {
    # stage_python_payload STAGE_DEST
    _spp_dest="$1"
    [ "$HAS_PY_PAYLOAD" -eq 1 ] || return 0
    rm -rf -- "$_spp_dest" 2>/dev/null || true
    mkdir -p "$_spp_dest" || die "failed to stage Python CLI payload"
    if [ "$PY_LAYOUT" = "root" ]; then
        for _spp_pkg in qwan_cli design shell commands studio platform project; do
            if [ -d "$PY_SRC/$_spp_pkg" ]; then
                cp -R "$PY_SRC/$_spp_pkg" "$_spp_dest/$_spp_pkg" || die "failed to stage Python package $_spp_pkg"
            fi
        done
    else
        cp -R "$PY_SRC/." "$_spp_dest/" || die "failed to stage bundled Python CLI tree"
    fi
    if [ ! -f "$_spp_dest/qwan_cli/__main__.py" ] && [ ! -f "$_spp_dest/cli/src/qwan_cli/__main__.py" ]; then
        die "bundled Python payload does not contain qwan_cli/__main__.py"
    fi
}

install_one_completion() {
    # install_one_completion SHELL STAGED_SRC DEST_FILE DEST_DIR
    _ioc_shell="$1"
    _ioc_src="$2"
    _ioc_file="$3"
    _ioc_cdir="$4"
    [ -f "$_ioc_src" ] || die "staged $_ioc_shell completion missing: $_ioc_src"
    [ -n "$_ioc_file" ] || die "internal error: empty completion destination"
    [ -n "$_ioc_cdir" ] || die "internal error: empty completion directory"
    atomic_install_file "$_ioc_src" "$_ioc_file" 0644
    manifest_add "file" "$_ioc_file"
    manifest_add "completion_dir" "$_ioc_cdir"
    verbose "installed $_ioc_shell completion at $_ioc_file"
}

install_completions() {
    _ic_dir="$1"
    if [ "$NO_COMPLETIONS" -eq 1 ]; then
        verbose "skipping shell completions (--no-completions)"
        return 0
    fi
    install_one_completion "bash" "$_ic_dir/qwan.bash" "$COMP_BASH_FILE" "$COMP_BASH_DIR"
    install_one_completion "zsh" "$_ic_dir/qwan.zsh" "$COMP_ZSH_FILE" "$COMP_ZSH_DIR"
    install_one_completion "fish" "$_ic_dir/qwan.fish" "$COMP_FISH_FILE" "$COMP_FISH_DIR"
}

install_archive_payload() {
    stage "Preparing installation"
    ROLLBACK_ACTIVE=1

    _iap_shim_dir="$TMP_DIR/shims"
    mkdir -p "$_iap_shim_dir" || die "failed to create shim staging directory"
    make_qwan_shim "$_iap_shim_dir/qwan"
    make_qwan_studio_shim "$_iap_shim_dir/qwan-studio"

    _iap_comp_dir="$TMP_DIR/completions"
    mkdir -p "$_iap_comp_dir" || die "failed to create completion staging directory"
    if [ "$NO_COMPLETIONS" -eq 0 ]; then
        stage_completions "$ARCHIVE_ROOT" "$_iap_comp_dir"
    fi

    ensure_dir "$BIN_DIR"
    ensure_dir "$DATA_DIR"
    _iap_config_created="0"
    if [ ! -d "$CONFIG_DIR" ]; then
        ensure_dir "$CONFIG_DIR"
        _iap_config_created="1"
    fi

    manifest_begin
    manifest_add "created_config_dir" "$_iap_config_created"

    # Install optional payload trees.
    for _iap_payload in share lib include; do
        if [ -d "$ARCHIVE_ROOT/$_iap_payload" ]; then
            atomic_install_tree "$ARCHIVE_ROOT/$_iap_payload" "$DATA_DIR/$_iap_payload"
            manifest_add "tree" "$DATA_DIR/$_iap_payload"
        fi
    done

    if [ "$HAS_PY_PAYLOAD" -eq 1 ]; then
        stage "Installing bundled Python CLI"
        _iap_py_stage="$TMP_DIR/python-stage"
        stage_python_payload "$_iap_py_stage"
        atomic_install_tree "$_iap_py_stage" "$DATA_DIR/python"
        manifest_add "tree" "$DATA_DIR/python"
        ok "bundled Python CLI staged at $DATA_DIR/python"
    fi

    if [ -d "$ARCHIVE_ROOT/libexec" ]; then
        atomic_install_tree "$ARCHIVE_ROOT/libexec" "$DATA_DIR/libexec"
        manifest_add "tree" "$DATA_DIR/libexec"
    fi

    if [ "$HAS_QWAN_EXE" -eq 1 ]; then
        stage "Installing prebuilt CLI runtime"
        ensure_dir "$LIBEXEC_DIR"
        atomic_install_file "$QWAN_EXE_SRC" "$LIBEXEC_DIR/qwan-app" 0755
        manifest_add "file" "$LIBEXEC_DIR/qwan-app"
        ok "installed prebuilt runtime at $LIBEXEC_DIR/qwan-app"
    fi

    if [ "$HAS_STUDIO_EXE" -eq 1 ]; then
        ensure_dir "$LIBEXEC_DIR"
        atomic_install_file "$STUDIO_EXE_SRC" "$LIBEXEC_DIR/qwan-studio-app" 0755
        manifest_add "file" "$LIBEXEC_DIR/qwan-studio-app"
    fi

    for _iap_native in qwan-compile qwan-run; do
        _iap_native_src=""
        if [ -f "$ARCHIVE_ROOT/bin/$_iap_native" ]; then
            _iap_native_src="$ARCHIVE_ROOT/bin/$_iap_native"
        elif [ -f "$ARCHIVE_ROOT/$_iap_native" ]; then
            _iap_native_src="$ARCHIVE_ROOT/$_iap_native"
        fi
        if [ -n "$_iap_native_src" ]; then
            atomic_install_file "$_iap_native_src" "$BIN_DIR/$_iap_native" 0755
            manifest_add "file" "$BIN_DIR/$_iap_native"
        fi
    done

    stage "Installing QWAN commands"
    atomic_install_file "$_iap_shim_dir/qwan" "$BIN_DIR/qwan" 0755
    manifest_add "file" "$BIN_DIR/qwan"
    atomic_install_file "$_iap_shim_dir/qwan-studio" "$BIN_DIR/qwan-studio" 0755
    manifest_add "file" "$BIN_DIR/qwan-studio"
    ok "installed $BIN_DIR/qwan and $BIN_DIR/qwan-studio"

    if [ "$NO_COMPLETIONS" -eq 0 ]; then
        stage "Installing shell completions"
        install_completions "$_iap_comp_dir"
        ok "installed bash, zsh, and fish completions"
    fi

    stage "Configuring shell PATH"
    apply_path_configuration

    stage "Writing install manifest"
    ensure_dir "$DATA_DIR"
    backup_target "$MANIFEST"
    _iap_manifest_stage="${MANIFEST%/*}/.qwan-manifest.$$.tmp"
    cp "$INSTALLED_MANIFEST_TMP" "$_iap_manifest_stage" || die "failed to stage install manifest"
    mv -f -- "$_iap_manifest_stage" "$MANIFEST" || { rm -f -- "$_iap_manifest_stage" 2>/dev/null || true; die "failed to write install manifest: $MANIFEST"; }
    verbose "wrote $MANIFEST"

    stage "Verifying installed command"
    _installed_qwan="$BIN_DIR/qwan"
    [ -f "$_installed_qwan" ] || die "expected installed command is missing: $_installed_qwan"
    [ -x "$_installed_qwan" ] || chmod 0755 "$_installed_qwan" 2>/dev/null || die "installed qwan is not executable"
    if ! _verify_out="$("$_installed_qwan" --version 2>&1)"; then
        die "installed qwan failed verification ('qwan --version' exited non-zero): ${_verify_out:-no output}"
    fi
    [ -n "${_verify_out:-}" ] || die "installed qwan --version produced no output"
    ok "qwan --version: $_verify_out"

    _installed_studio="$BIN_DIR/qwan-studio"
    [ -f "$_installed_studio" ] && [ -x "$_installed_studio" ] || die "installed qwan-studio shim is missing or not executable: $_installed_studio"

    ROLLBACK_ACTIVE=0

    if [ "$OLD_PRESENT" -eq 1 ] && [ -f "$OLD_MANIFEST" ]; then
        cleanup_stale_from_old_manifest
    fi

    if [ "$OLD_PRESENT" -eq 1 ]; then
        if [ -n "$OLD_VERSION" ] && [ "$OLD_VERSION" != "$VERSION" ]; then
            log ""
            ok "Upgraded QWAN $OLD_VERSION -> $VERSION"
        elif [ -n "$OLD_VERSION" ]; then
            log ""
            ok "Reinstalled QWAN $VERSION"
        fi
    fi

    log ""
    ok "QWAN $VERSION installed successfully ($PLATFORM_LABEL/$ARCH)"
    info "command:  $BIN_DIR/qwan"
    info "studio:   $BIN_DIR/qwan-studio"
    info "data:     $DATA_DIR"
    info "config:   $CONFIG_DIR"
    info "manifest: $MANIFEST"
    info "verified: $_verify_out"
    print_path_instructions
    log ""
    log "Try:  qwan --version  |  qwan studio"
}

install_from_archive() {
    stage "Fetching release archive"
    info "$ARTIFACT_URL"
    fetch_to "$ARTIFACT_URL" "$TMP_DIR/archive.tar.gz"

    stage "Verifying release integrity"
    resolve_expected_sha
    info "expected SHA-256: $EXPECTED_SHA"
    verify_archive_checksum "$TMP_DIR/archive.tar.gz"
    verify_archive_signature "$TMP_DIR/archive.tar.gz"

    stage "Extracting release archive"
    extract_and_validate_archive "$TMP_DIR" "$TMP_DIR/archive.tar.gz"
    locate_archive_root "$TMP_DIR"
    verbose "archive root: $ARCHIVE_ROOT"
    if [ "$HAS_QWAN_EXE" -eq 1 ]; then
        verbose "prebuilt qwan runtime: $QWAN_EXE_SRC"
    fi
    if [ "$HAS_PY_PAYLOAD" -eq 1 ]; then
        verbose "bundled Python CLI: $PY_SRC ($PY_LAYOUT)"
    fi

    install_archive_payload
}

cleanup_stale_from_old_manifest() {
    _st_old_bin=""
    _st_old_data=""
    _st_old_config=""
    while IFS="$TAB" read -r _st_key _st_val; do
        [ -n "${_st_key:-}" ] || continue
        case "$_st_key" in
            bin_dir) _st_old_bin="$_st_val" ;;
            data_dir) _st_old_data="$_st_val" ;;
            config_dir) _st_old_config="$_st_val" ;;
        esac
    done < "$OLD_MANIFEST"

    _st_roots="$TMP_DIR/stale-roots"
    : > "$_st_roots"
    for _st_r in "$_st_old_bin" "$_st_old_data" "$_st_old_config" "$BIN_DIR" "$DATA_DIR" "$CONFIG_DIR"; do
        [ -n "$_st_r" ] && printf '%s\n' "$_st_r" >> "$_st_roots"
    done
    while IFS="$TAB" read -r _st_kind _st_val; do
        if [ "$_st_kind" = "completion_dir" ] && [ -n "${_st_val:-}" ]; then
            printf '%s\n' "$_st_val" >> "$_st_roots"
        fi
    done < "$OLD_MANIFEST"
    while IFS="$TAB" read -r _st_kind _st_val; do
        if [ "$_st_kind" = "completion_dir" ] && [ -n "${_st_val:-}" ]; then
            printf '%s\n' "$_st_val" >> "$_st_roots"
        fi
    done < "$INSTALLED_MANIFEST_TMP"

    while IFS="$TAB" read -r _st_kind _st_path; do
        [ -n "${_st_kind:-}" ] || continue
        case "$_st_kind" in
            file|tree) ;;
            *) continue ;;
        esac
        [ -n "${_st_path:-}" ] || continue
        if awk -F "$TAB" -v k="$_st_kind" -v p="$_st_path" '
            $1 == k && $2 == p { found = 1; exit 0 }
            END { exit(found ? 0 : 1) }
        ' "$INSTALLED_MANIFEST_TMP"; then
            continue
        fi
        _st_allowed=0
        while IFS= read -r _st_root; do
            [ -n "$_st_root" ] || continue
            if is_within "$_st_path" "$_st_root"; then
                _st_allowed=1
                break
            fi
        done < "$_st_roots"
        if [ "$_st_allowed" -ne 1 ]; then
            warn "skipping stale path outside managed directories: $_st_path"
            continue
        fi
        if [ "$_st_kind" = "tree" ]; then
            if [ -e "$_st_path" ] || [ -L "$_st_path" ]; then
                rm -rf -- "$_st_path" 2>/dev/null && verbose "removed stale tree $_st_path" || warn "could not remove stale tree: $_st_path"
            fi
        else
            if [ -e "$_st_path" ] || [ -L "$_st_path" ]; then
                rm -f -- "$_st_path" 2>/dev/null && verbose "removed stale file $_st_path" || warn "could not remove stale file: $_st_path"
            fi
        fi
    done < "$OLD_MANIFEST"

    while IFS="$TAB" read -r _st_key _st_rc; do
        [ "$_st_key" = "rc" ] || continue
        [ -n "${_st_rc:-}" ] || continue
        if awk -F "$TAB" -v p="$_st_rc" '$1 == "rc" && $2 == p { found = 1; exit 0 } END { exit(found ? 0 : 1) }' "$INSTALLED_MANIFEST_TMP"; then
            continue
        fi
        remove_rc_path_block "$_st_rc"
    done < "$OLD_MANIFEST"

    while IFS="$TAB" read -r _st_kind _st_dir; do
        [ "$_st_kind" = "completion_dir" ] || continue
        [ -n "${_st_dir:-}" ] || continue
        if awk -F "$TAB" -v p="$_st_dir" '$1 == "completion_dir" && $2 == p { found = 1; exit 0 } END { exit(found ? 0 : 1) }' "$INSTALLED_MANIFEST_TMP"; then
            continue
        fi
        rmdir "$_st_dir" 2>/dev/null || true
    done < "$OLD_MANIFEST"
}

plan_dry_run() {
    banner
    log "QWAN install plan (dry run; target files will not be changed)"
    info "installer version: $SCRIPT_VERSION"
    info "target release:    $VERSION ($TAG)"
    info "platform:          $PLATFORM_LABEL/$ARCH (artifact: $ARTIFACT_OS/$ARCH)"
    if [ "$ACTION" = "uninstall" ]; then
        info "action:            uninstall"
    elif [ "$UPGRADE_FLAG" -eq 1 ]; then
        info "action:            upgrade/reinstall"
    else
        info "action:            install"
    fi
    info "prefix:            ${PREFIX:-<user default>}"
    info "bin dir:           $BIN_DIR"
    info "data dir:          $DATA_DIR"
    info "config dir:        $CONFIG_DIR"
    info "manifest:          $MANIFEST"
    if [ "$FORCE" -eq 1 ]; then
        info "force:             enabled (unmanaged files may be replaced)"
    fi

    if [ "$ACTION" = "uninstall" ]; then
        if [ -f "$MANIFEST" ]; then
            info "manifest found:    $MANIFEST"
            _dr_bin=""
            _dr_data=""
            _dr_config=""
            _dr_created="0"
            _dr_comp=""
            while IFS="$TAB" read -r _dr_key _dr_val; do
                case "$_dr_key" in
                    \#*|"") continue ;;
                    bin_dir) _dr_bin="$_dr_val" ;;
                    data_dir) _dr_data="$_dr_val" ;;
                    config_dir) _dr_config="$_dr_val" ;;
                    created_config_dir) _dr_created="$_dr_val" ;;
                    completion_dir)
                        if [ -z "$_dr_comp" ]; then _dr_comp="$_dr_val"; else _dr_comp="$_dr_comp, $_dr_val"; fi
                        ;;
                esac
            done < "$MANIFEST"
            info "would remove files recorded in manifest under:"
            info "  bin:         ${_dr_bin:-$BIN_DIR}"
            info "  data:        ${_dr_data:-$DATA_DIR}"
            info "  completions: ${_dr_comp:-none recorded}"
            info "  config:      ${_dr_config:-$CONFIG_DIR} (created=$_dr_created; user config is kept)"
            info "would remove QWAN PATH blocks from recorded shell rc files"
        else
            info "no manifest at $MANIFEST"
            info "would remove known launchers from $BIN_DIR: qwan, qwan-studio, qwan-compile, qwan-run"
            info "would remove known completion files and QWAN PATH blocks"
        fi
        info "dry run complete"
        return 0
    fi

    info "release base:      $RELEASE_URL"
    info "archive URL:       $ARTIFACT_URL"
    info "expected SHA-256:  ${EXPECTED_SHA:-from $CHECKSUM_URL}"
    if [ -n "$SIGNATURE_URL" ]; then
        info "signature:         $SIGNATURE_URL"
    elif [ -n "$SIGNATURE_HOOK" ]; then
        info "signature:         hook $SIGNATURE_HOOK"
    elif [ "$REQUIRE_SIGNATURE" -eq 1 ]; then
        info "signature:         required (no source configured yet)"
    else
        info "signature:         optional (not configured)"
    fi
    if [ -f "$MANIFEST" ]; then
        _old_ver="$(awk -F "$TAB" '$1 == "version" { print $2; exit }' "$MANIFEST" 2>/dev/null || true)"
        info "existing install:  ${_old_ver:-unknown} (will be upgraded/replaced)"
    else
        info "existing install:  none"
    fi
    if [ "$NO_MODIFY_PATH" -eq 1 ]; then
        info "PATH handling:     --no-modify-path (instructions only)"
    else
        collect_rc_targets
        if [ -s "$RC_LIST" ]; then
            _dr_targets=""
            while IFS="$TAB" read -r _dr_type _dr_rc; do
                if [ -z "$_dr_targets" ]; then _dr_targets="$_dr_rc"; else _dr_targets="$_dr_targets, $_dr_rc"; fi
            done < "$RC_LIST"
            info "PATH handling:     would update: $_dr_targets"
        else
            info "PATH handling:     no supported shell rc detected; instructions only"
        fi
    fi
    if [ "$NO_COMPLETIONS" -eq 1 ]; then
        info "completions:       disabled (--no-completions)"
    elif [ "$PREFIX_ACTIVE" -eq 1 ]; then
        info "completions:       $COMP_BASH_DIR, $COMP_ZSH_DIR, $COMP_FISH_DIR"
    else
        info "completions:       $COMP_BASH_FILE"
        info "                   $COMP_ZSH_FILE"
        info "                   $COMP_FISH_FILE"
    fi
    info "would install:     qwan and qwan-studio shims in $BIN_DIR"
    info "                   prebuilt runtime or bundled Python CLI in $DATA_DIR"
    info "                   manifest $MANIFEST"
    info "would never:       compile/build code, download models, or invoke sudo"
    info "dry run complete"
    return 0
}

# ---------------------------------------------------------------------------
# Uninstall flow
# ---------------------------------------------------------------------------

manifest_collect_roots() {
    # manifest_collect_roots MANIFEST OUT_FILE
    _mcr_manifest="$1"
    _mcr_out="$2"
    : > "$_mcr_out"
    while IFS="$TAB" read -r _mcr_key _mcr_val; do
        case "$_mcr_key" in
            bin_dir|data_dir|config_dir|completion_dir)
                [ -n "${_mcr_val:-}" ] && printf '%s\n' "$_mcr_val" >> "$_mcr_out"
                ;;
        esac
    done < "$_mcr_manifest"
}

uninstall_qwan() {
    stage "Uninstalling QWAN"

    if [ ! -f "$MANIFEST" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            info "no install manifest at $MANIFEST"
            info "would remove known launchers from $BIN_DIR: qwan, qwan-studio, qwan-compile, qwan-run"
            info "would remove QWAN PATH blocks and known completion files"
            return 0
        fi
        if [ "$FORCE" -ne 1 ]; then
            die "no install manifest found at $MANIFEST; rerun with --force to remove known QWAN launchers, completions, and rc blocks"
        fi
        warn "no install manifest found at $MANIFEST; removing known QWAN launchers only"
        for _un_known in qwan qwan-studio qwan-compile qwan-run; do
            _un_file="$BIN_DIR/$_un_known"
            if [ -e "$_un_file" ] || [ -L "$_un_file" ]; then
                rm -f -- "$_un_file" && verbose "removed $_un_file"
            fi
        done
        if [ "$NO_COMPLETIONS" -eq 0 ]; then
            for _un_cf in "$COMP_BASH_FILE" "$COMP_ZSH_FILE" "$COMP_FISH_FILE"; do
                if [ -e "$_un_cf" ] || [ -L "$_un_cf" ]; then
                    rm -f -- "$_un_cf" && verbose "removed $_un_cf"
                fi
            done
        fi
        for _un_rc in "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.zshrc" "${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"; do
            if [ -f "$_un_rc" ] && rc_file_has_marker "$_un_rc"; then
                remove_rc_path_block "$_un_rc"
            fi
        done
        log "Removed known QWAN launchers, completions, and PATH blocks (no manifest was present)."
        log "Left $DATA_DIR and $CONFIG_DIR untouched because no manifest recorded them."
        return 0
    fi

    _un_manifest_copy="$TMP_DIR/uninstall-manifest"
    cp "$MANIFEST" "$_un_manifest_copy" || die "failed to read manifest: $MANIFEST"
    _un_roots="$TMP_DIR/uninstall-roots"
    manifest_collect_roots "$_un_manifest_copy" "$_un_roots"

    UN_BIN_DIR="$BIN_DIR"
    UN_DATA_DIR="$DATA_DIR"
    UN_CONFIG_DIR="$CONFIG_DIR"
    UN_CONFIG_CREATED="0"
    UN_VERSION=""
    while IFS="$TAB" read -r _un_key _un_val; do
        [ -n "${_un_key:-}" ] || continue
        case "$_un_key" in
            \#*) continue ;;
            version) UN_VERSION="$_un_val" ;;
            bin_dir) UN_BIN_DIR="${_un_val:-$UN_BIN_DIR}" ;;
            data_dir) UN_DATA_DIR="${_un_val:-$UN_DATA_DIR}" ;;
            config_dir) UN_CONFIG_DIR="${_un_val:-$UN_CONFIG_DIR}" ;;
            created_config_dir) UN_CONFIG_CREATED="${_un_val:-0}" ;;
        esac
    done < "$_un_manifest_copy"

    info "manifest: $MANIFEST"
    info "version:  ${UN_VERSION:-unknown}"

    while IFS="$TAB" read -r _un_kind _un_path; do
        [ -n "${_un_kind:-}" ] || continue
        case "$_un_kind" in
            file|tree) ;;
            *) continue ;;
        esac
        [ -n "${_un_path:-}" ] || continue
        _un_allowed=0
        while IFS= read -r _un_root; do
            [ -n "$_un_root" ] || continue
            if is_within "$_un_path" "$_un_root"; then
                _un_allowed=1
                break
            fi
        done < "$_un_roots"
        if [ "$_un_allowed" -ne 1 ]; then
            warn "skipping manifest path outside managed directories: $_un_path"
            continue
        fi
        if [ "$_un_path" = "$UN_BIN_DIR" ] || [ "$_un_path" = "$UN_DATA_DIR" ] || [ "$_un_path" = "$UN_CONFIG_DIR" ]; then
            warn "skipping directory path in manifest: $_un_path"
            continue
        fi
        if [ "$DRY_RUN" -eq 1 ]; then
            info "would remove $_un_kind: $_un_path"
        else
            if [ "$_un_kind" = "tree" ]; then
                if [ -e "$_un_path" ] || [ -L "$_un_path" ]; then
                    rm -rf -- "$_un_path" || warn "could not remove tree: $_un_path"
                    verbose "removed tree $_un_path"
                fi
            else
                if [ -e "$_un_path" ] || [ -L "$_un_path" ]; then
                    rm -f -- "$_un_path" || warn "could not remove file: $_un_path"
                    verbose "removed file $_un_path"
                fi
            fi
        fi
    done < "$_un_manifest_copy"

    while IFS="$TAB" read -r _un_kind _un_rc; do
        [ "$_un_kind" = "rc" ] || continue
        [ -n "${_un_rc:-}" ] || continue
        if [ "$DRY_RUN" -eq 1 ]; then
            if [ -f "$_un_rc" ] && rc_file_has_marker "$_un_rc"; then
                info "would remove PATH block from $_un_rc"
            fi
        else
            remove_rc_path_block "$_un_rc"
        fi
    done < "$_un_manifest_copy"
    for _un_rc in "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.zshrc" "${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"; do
        [ -f "$_un_rc" ] || continue
        if [ "$DRY_RUN" -eq 1 ]; then
            if rc_file_has_marker "$_un_rc"; then
                info "would remove PATH block from $_un_rc"
            fi
        elif rc_file_has_marker "$_un_rc"; then
            remove_rc_path_block "$_un_rc"
        fi
    done

    if [ "$DRY_RUN" -eq 1 ]; then
        info "would remove manifest: $MANIFEST"
        info "would prune empty install directories"
        info "dry run complete"
        return 0
    fi

    while IFS="$TAB" read -r _un_kind _un_rc; do
        [ "$_un_kind" = "rc_created" ] || continue
        [ -n "${_un_rc:-}" ] || continue
        if [ -f "$_un_rc" ] && [ ! -s "$_un_rc" ]; then
            rm -f -- "$_un_rc" 2>/dev/null || true
            verbose "removed empty installer-created rc file $_un_rc"
        fi
    done < "$_un_manifest_copy"

    if [ -f "$MANIFEST" ]; then
        rm -f -- "$MANIFEST" || warn "could not remove manifest: $MANIFEST"
    fi

    while IFS="$TAB" read -r _un_kind _un_dir; do
        [ "$_un_kind" = "completion_dir" ] || continue
        [ -n "${_un_dir:-}" ] || continue
        rmdir "$_un_dir" 2>/dev/null || true
        _un_parent="${_un_dir%/*}"
        case "$_un_parent" in
            */bash-completion|*/fish|*/zsh) rmdir "$_un_parent" 2>/dev/null || true ;;
        esac
    done < "$_un_manifest_copy"
    rmdir "$UN_DATA_DIR/libexec" 2>/dev/null || true
    rmdir "$UN_DATA_DIR" 2>/dev/null || true
    rmdir "$UN_CONFIG_DIR" 2>/dev/null || true
    rmdir "$UN_BIN_DIR" 2>/dev/null || true

    log ""
    ok "QWAN ${UN_VERSION:-} uninstalled."
    if [ -d "$UN_DATA_DIR" ]; then
        info "kept non-empty data directory: $UN_DATA_DIR"
    fi
    if [ -d "$UN_CONFIG_DIR" ]; then
        info "kept non-empty config directory: $UN_CONFIG_DIR"
    fi
    log "Restart your shell (or run 'hash -r') to refresh command lookup."
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

main() {
    parse_args "$@"
    setup_palette

    [ -n "${HOME:-}" ] || die "HOME is not set; cannot determine install directories"

    detect_platform
    resolve_config

    if [ "$ACTION" = "install" ]; then
        if [ -n "$EXPECTED_SHA" ]; then
            debug "expected SHA-256 supplied directly"
        else
            [ -n "$CHECKSUM_URL" ] || die_checksum "no checksum source available; pass --sha256 or --checksum-url"
        fi
        case "$ARTIFACT_URL" in
            http://*|https://*)
                if [ "$DRY_RUN" -ne 1 ]; then
                    select_downloader
                fi
                ;;
            *)
                if [ "$DRY_RUN" -ne 1 ]; then
                    _pre_local="${ARTIFACT_URL#file://}"
                    [ -f "$_pre_local" ] || die "release archive not found: $ARTIFACT_URL"
                fi
                ;;
        esac
        if [ "$DRY_RUN" -ne 1 ]; then
            preflight_install_targets
        fi
    fi

    init_temp

    if [ "$DRY_RUN" -eq 1 ]; then
        plan_dry_run
        return 0
    fi

    banner

    if [ "$ACTION" = "uninstall" ]; then
        uninstall_qwan
        return 0
    fi

    read_existing_manifest
    if [ "$OLD_PRESENT" -eq 1 ]; then
        if [ -n "$OLD_VERSION" ]; then
            verbose "existing QWAN $OLD_VERSION installation detected"
        else
            verbose "existing installation manifest detected"
        fi
        if [ "$UPGRADE_FLAG" -eq 1 ]; then
            verbose "upgrade/reinstall mode requested"
        fi
    elif [ "$UPGRADE_FLAG" -eq 1 ]; then
        verbose "no existing install found; performing a fresh install"
    fi

    install_from_archive
}

main "$@"
