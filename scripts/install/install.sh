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

# __QWAN_APPEND_3__
