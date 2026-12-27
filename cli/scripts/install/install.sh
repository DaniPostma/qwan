#!/bin/sh
# QWAN installer for Linux (glibc/musl), WSL, macOS, and FreeBSD.
#
# Canonical POSIX sh installer (no bashisms). Works when saved locally:
#
#   sh cli/scripts/install/install.sh
#
# or piped from GitHub raw (flags are passed through `sh -s --`):
#
#   curl -fsSL https://raw.githubusercontent.com/DaniPostma/qwan/main/cli/scripts/install/install.sh | sh
#
# Contract highlights (see cli/docs/spec/installer-*.md):
# - Installs BOTH global commands: `qwan` (full CLI) and `qwan-studio` (TUI).
# - Installs only prebuilt release payloads. It NEVER compiles, builds, runs a
#   package manager, or fetches a compiler toolchain.
# - Always verifies SHA-256 before extraction; OpenPGP signatures are verified
#   whenever published, with a pinned release fingerprint and fail-closed rules.
# - Stages under the install prefix, activates atomically via `current`, and
#   writes `install.json` last with both shims, PATH edits, and completions.
# - Never invokes sudo or elevates privileges. Never modifies unrelated files.
#
# Exit codes: 0 ok, 1 generic, 2 usage, 3 config/state, 4 not found,
# 5 conflict/locked, 6 permission, 7 missing tool/backend, 8 integrity,
# 9 cancelled, 10 transport/offline miss, 11 partial, 14 platform/Python,
# 130 interrupted.

set -u

INSTALLER_VERSION="1.0.0"
DEFAULT_PRODUCT_VERSION="2.0.0"
DEFAULT_CHANNEL="stable"
DEFAULT_RELEASE_BASE_URL="https://github.com/DaniPostma/qwan/releases/download"
DEFAULT_RELEASE_KEY_URL="https://qwan.dev/release-key.asc"

# Pinned release signing-key fingerprint (uppercase hex without spaces). Release
# engineering keeps this in sync with the published key, manifest signing.key_id,
# and cli/packaging/keys/qwan-release.asc. QWAN_RELEASE_KEY_FINGERPRINT is a
# testing/mirror override; a malformed or all-zero pin fails closed.
QWAN_RELEASE_KEY_FINGERPRINT_DEFAULT="D4E7C9A1B2F3568091A2B3C4D5E6F708192A3B4C"
QWAN_RELEASE_KEY_FINGERPRINT="${QWAN_RELEASE_KEY_FINGERPRINT:-$QWAN_RELEASE_KEY_FINGERPRINT_DEFAULT}"

MAX_ARTIFACT_BYTES=1073741824
MAX_SIDECAR_BYTES=4194304
MAX_ARCHIVE_ENTRIES=100000
MAX_ARCHIVE_KIB=2097152

# ---------------------------------------------------------------------------
# Runtime state (initialised before option parsing)
# ---------------------------------------------------------------------------

ACTION="install"
INSTALLER_VERSION_ONLY=0
PRODUCT_VERSION=""
PRODUCT_VERSION_FROM_ENV=0
CHANNEL="$DEFAULT_CHANNEL"
PREFIX_OPT=""
PREFIX_FROM_ENV=0
NO_PATH=0
SHELL_FILTER=""
NO_COMPLETIONS=0
FORCE_COMPLETIONS=0
DRY_RUN=0
VERIFY_DOWNLOAD=0
YES=0
FORCE=0
FORCE_PLATFORM=0
ARTIFACT_OPT=""
SHA256_OPT=""
NO_SIGNATURE=0
ALLOW_UNSIGNED=0
INSECURE=0
OFFLINE=0
LIBC_OPT=""
PYTHON_OPT=""
SKIP_PYTHON_CHECK=0
KEEP_STATE=0
PURGE_CONFIG=0
KEEP_VERSIONS=2
KEEP_VERSIONS_SET=0
RC_FILE_OPT=""
ALLOW_HTTP=0
JSON_MODE=0
QUIET=0
VERBOSE=0
DEBUG=0
NO_COLOR_FLAG=0
ASCII_FLAG=0
WINDOWS_INTEROP_PATH=0
RELEASE_BASE_URL_OPT=""

OS=""
ARCH=""
ARTIFACT_OS=""
ARTIFACT_ARCH=""
LIBC=""
LIBC_SUFFIX=""
WSL=0
PLATFORM_LABEL=""

TARGET_HOME="${HOME:-}"
BIN_DIR=""
PREFIX=""
SHARE_DIR=""
VERSIONS_DIR=""
CURRENT_LINK=""
CURRENT_TXT=""
INSTALL_JSON=""
LOCK_DIR="$SHARE_DIR/install.json.lock"
PREFIX_COMPLETIONS=""
USER_COMPLETIONS_DIR=""
FISH_COMPLETIONS_DIR=""
PS_COMPLETIONS_DIR=""
CONFIG_HOME=""
DATA_HOME=""
STATE_DIR=""
CACHE_DIR=""
CONFIG_FILE=""

TMP_DIR=""
STAGING_DIR=""
LOCK_HELD=0
LOCK_OWNER_PID=""
PHASE_INDEX=0
PHASE_TOTAL=6
PHASE_START_TS=0
PHASE_LABEL=""
ANY_CHANGED=0
EXISTING_INSTALL=0
EXISTING_VERSION=""
EXISTING_SHA=""
EXISTING_INSTALLED_AT=""
EXISTING_UPDATED_AT=""
EXISTING_PREVIOUS=""
TARGET_VERSION=""
ARTIFACT_NAME=""
ARTIFACT_SHA=""
ARTIFACT_URL=""
ARTIFACT_LOCAL=""
MANIFEST_FILE=""
MANIFEST_SHA=""
MANIFEST_SIGNATURE_DECLARED=0
MANIFEST_KEY_ID=""
MANIFEST_ARTIFACT=""
SIDECAR_SHA=""
SUMS_SHA=""
EXPECTED_SHA=""
SIG_PRESENT=0
SIG_VERIFIED=0
SIG_BYPASSED=0
SIG_FINGERPRINT=""
SIG_WARNING=""
INSECURE_TRANSPORT=0
CHANGED_VERSION_ACTIVE=""
PREVIOUS_VERSION=""
PYTHON_BIN=""
SMOKE_FAILED=0
SMOKE_WARNED=0
RC_TARGETS_FILE=""
PATH_EDITS_FILE=""
COMPLETIONS_FILE=""
PLAN_LINES_FILE=""
UNINSTALL_REMOVED_FILE=""
UNINSTALL_FAILED=0
INSTALL_STARTED_AT=""
LOCK_TIMEOUT_DEFAULT=30
LOCK_TIMEOUT=30

ERROR_CODE="E_GENERIC"
ERROR_EXIT=1
ERROR_MESSAGE=""
ERROR_HINT=""
ERROR_EXPECTED=""
ERROR_ACTUAL=""
ERROR_DETAIL=""

# Palette / glyphs (filled by setup_palette; Studio design tokens).
C_RESET=""
C_BOLD=""
C_ACCENT=""
C_INFO=""
C_SUCCESS=""
C_WARNING=""
C_DANGER=""
C_MUTED=""
C_SUBTLE=""
C_TEXT=""
G_BRAND="*"
G_STEP=">"
G_OK="+"
G_FAIL="x"
G_WARN="!"
G_DOT="-"
G_ARROW="->"
G_BULLET="-"
USE_COLOR=0
USE_ASCII=0
UI_FD=1

# ---------------------------------------------------------------------------
# Palette, glyphs, and output primitives
# ---------------------------------------------------------------------------

setup_palette() {
  USE_ASCII=0
  if [ "$ASCII_FLAG" -eq 1 ] || [ "${QWAN_ASCII:-0}" = "1" ] || [ "${TERM:-}" = "dumb" ]; then
    USE_ASCII=1
  else
    _charmap=""
    if command -v locale >/dev/null 2>&1; then
      _charmap="$(locale charmap 2>/dev/null || true)"
    fi
    case "$_charmap" in
      UTF-8|utf-8|UTF8|utf8) ;;
      *) USE_ASCII=1 ;;
    esac
  fi

  USE_COLOR=0
  if [ "$NO_COLOR_FLAG" -eq 0 ] && [ -z "${NO_COLOR:-}" ] && [ "${QWAN_NO_COLOR:-0}" != "1" ]; then
    if [ "${TERM:-dumb}" != "dumb" ] && [ "${CI:-}" != "true" ] && [ "${CI:-}" != "1" ]; then
      if [ "$JSON_MODE" -eq 1 ]; then
        [ -t 2 ] && USE_COLOR=1
      else
        [ -t 1 ] && USE_COLOR=1
      fi
    fi
  fi

  if [ "$USE_ASCII" -eq 1 ]; then
    G_BRAND="*"; G_STEP=">"; G_OK="+"; G_FAIL="x"; G_WARN="!"
    G_DOT="-"; G_ARROW="->"; G_BULLET="-"
  else
    G_BRAND="◆"; G_STEP="▸"; G_OK="✓"; G_FAIL="✗"; G_WARN="!"
    G_DOT="•"; G_ARROW="▸"; G_BULLET="•"
  fi

  C_RESET=""; C_BOLD=""; C_ACCENT=""; C_INFO=""; C_SUCCESS=""
  C_WARNING=""; C_DANGER=""; C_MUTED=""; C_SUBTLE=""; C_TEXT=""
  if [ "$USE_COLOR" -eq 1 ]; then
    _tc=0
    case "${COLORTERM:-}" in
      *truecolor*|*24bit*|*24-bit*) _tc=1 ;;
    esac
    if [ "$_tc" -eq 1 ]; then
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
  if [ "$JSON_MODE" -eq 1 ]; then UI_FD=2; else UI_FD=1; fi
}

ui_printf() {
  _fmt="$1"
  shift
  if [ "$JSON_MODE" -eq 1 ]; then
    printf "$_fmt" "$@" >&2
  else
    printf "$_fmt" "$@" >&1
  fi
}

ui_line() {
  _fmt="$1"
  shift
  ui_printf "$_fmt\n" "$@"
}

rule() {
  _n="${1:-64}"
  _i=0
  _ch="-"
  [ "$USE_ASCII" -eq 1 ] || _ch="─"
  _s=""
  while [ "$_i" -lt "$_n" ]; do
    _s="${_s}${_ch}"
    _i=$((_i + 1))
  done
  ui_printf '%s%s%s\n' "$C_SUBTLE" "$_s" "$C_RESET"
}

banner() {
  [ "$QUIET" -eq 1 ] && return 0
  [ "$JSON_MODE" -eq 1 ] && [ "$VERBOSE" -eq 0 ] && return 0
  ui_line ""
  ui_line "  %s%s%s%s QWAN%s %sinstaller%s %s%s%s" \
    "$C_BOLD" "$C_ACCENT" "$G_BRAND" "$C_BOLD" "$C_RESET" \
    "$C_MUTED" "$INSTALLER_VERSION" "$C_SUBTLE" "" "$C_RESET"
  if [ -n "$PLATFORM_LABEL" ]; then
    ui_line "  %s%s%s %s %s (%s)%s" "$C_SUBTLE" "$G_DOT" "$C_RESET" \
      "$C_TEXT" "$PLATFORM_LABEL" "$LIBC" "$C_RESET"
  fi
  ui_line ""
}

info() {
  [ "$QUIET" -eq 1 ] && return 0
  ui_line "  %s%s%s %s%s%s" "$C_SUBTLE" "$G_BULLET" "$C_RESET" "$C_TEXT" "$*" "$C_RESET"
}

ok_line() {
  [ "$QUIET" -eq 1 ] && return 0
  ui_line "  %s%s%s %s%s%s" "$C_SUCCESS" "$G_OK" "$C_RESET" "$C_TEXT" "$*" "$C_RESET"
}

verbose() {
  [ "$VERBOSE" -eq 1 ] && [ "$QUIET" -eq 0 ] || return 0
  ui_line "  %s%s%s" "$C_SUBTLE" "$*" "$C_RESET"
}

debug() {
  [ "$DEBUG" -eq 1 ] || return 0
  printf '%s[debug]%s %s\n' "$C_SUBTLE" "$C_RESET" "$*" >&2
}

warn() {
  printf '%s%s%s %swarning:%s %s\n' "$C_WARNING" "$G_WARN" "$C_RESET" \
    "$C_WARNING" "$C_RESET" "$*" >&2
}

phase_begin() {
  PHASE_LABEL="$1"
  PHASE_INDEX=$((PHASE_INDEX + 1))
  PHASE_START_TS="$(date +%s 2>/dev/null || printf '0')"
  [ "$QUIET" -eq 1 ] && return 0
  if [ "$USE_COLOR" -eq 1 ] && [ "$USE_ASCII" -eq 0 ] && [ "$JSON_MODE" -eq 0 ] && [ -t 1 ]; then
    ui_line "  %s[%s/%s]%s %s%s%s" "$C_MUTED" "$PHASE_INDEX" "$PHASE_TOTAL" "$C_RESET" \
      "$C_TEXT" "$PHASE_LABEL" "$C_RESET"
  else
    ui_line "==> %s" "$PHASE_LABEL"
  fi
}

phase_detail() {
  [ "$QUIET" -eq 1 ] && return 0
  ui_line "      %s%s%s" "$C_SUBTLE" "$*" "$C_RESET"
}

phase_end() {
  _status="${1:-ok}"
  _now="$(date +%s 2>/dev/null || printf '0')"
  _elapsed=$((_now - PHASE_START_TS))
  [ "$_elapsed" -lt 0 ] && _elapsed=0
  [ "$QUIET" -eq 1 ] && return 0
  _eltext=""
  if [ "$VERBOSE" -eq 1 ] || [ "$_elapsed" -gt 2 ]; then
    _eltext=" (${_elapsed}s)"
  fi
  case "$_status" in
    ok)
      if [ "$USE_COLOR" -eq 1 ] && [ "$USE_ASCII" -eq 0 ] && [ "$JSON_MODE" -eq 0 ] && [ -t 1 ]; then
        ui_line "      %s%s %s%s%s" "$C_SUCCESS" "$G_OK" "ok" "$_eltext" "$C_RESET"
      else
        ui_line "    %s%s" "ok" "$_eltext"
      fi
      ;;
    skipped) ui_line "    skipped%s" "$_eltext" ;;
    failed)
      if [ "$USE_COLOR" -eq 1 ] && [ "$USE_ASCII" -eq 0 ] && [ "$JSON_MODE" -eq 0 ] && [ -t 1 ]; then
        ui_line "      %s%s %s%s%s" "$C_DANGER" "$G_FAIL" "failed" "$_eltext" "$C_RESET"
      else
        ui_line "    failed%s" "$_eltext"
      fi
      ;;
  esac
}

json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/\t/\\t/g' -e 's/\r//g' | tr '\n' ' '
}

json_array_from_lines() {
  _file="$1"
  if [ ! -s "$_file" ]; then
    printf '[]'
    return 0
  fi
  printf '['
  _first=1
  while IFS= read -r _line; do
    [ -n "$_line" ] || continue
    if [ "$_first" -eq 1 ]; then
      _first=0
      printf '%s' "$_line"
    else
      printf ',%s' "$_line"
    fi
  done < "$_file"
  printf ']'
}

json_string_array_from_lines() {
  _file="$1"
  if [ ! -s "$_file" ]; then
    printf '[]'
    return 0
  fi
  printf '['
  _first=1
  while IFS= read -r _line; do
    [ -n "$_line" ] || continue
    if [ "$_first" -eq 1 ]; then
      _first=0
    else
      printf ','
    fi
    printf '"%s"' "$(json_escape "$_line")"
  done < "$_file"
  printf ']'
}

# Emit a machine-readable error envelope on stdout (JSON mode only).
emit_json_error() {
  [ "$JSON_MODE" -eq 1 ] || return 0
  _cmd="install"
  case "$ACTION" in
    uninstall) _cmd="uninstall" ;;
    update) _cmd="update" ;;
    rollback) _cmd="rollback" ;;
    repair) _cmd="repair" ;;
  esac
  printf '{"schema_version":"1.0","ok":false,"status":"error","command":"%s","data":null,"error":{"code":"%s","message":"%s","exit_code":%s,"hint":"%s"' \
    "$(json_escape "$_cmd")" "$(json_escape "$ERROR_CODE")" \
    "$(json_escape "$ERROR_MESSAGE")" "$ERROR_EXIT" "$(json_escape "$ERROR_HINT")"
  if [ -n "$ERROR_EXPECTED" ]; then
    printf ',"expected":"%s"' "$(json_escape "$ERROR_EXPECTED")"
  fi
  if [ -n "$ERROR_ACTUAL" ]; then
    printf ',"actual":"%s"' "$(json_escape "$ERROR_ACTUAL")"
  fi
  if [ -n "$ERROR_DETAIL" ]; then
    printf ',"detail":"%s"' "$(json_escape "$ERROR_DETAIL")"
  fi
  printf '}}\n'
}

# fail_error CODE EXIT MESSAGE [HINT]
fail_error() {
  ERROR_CODE="$1"
  ERROR_EXIT="$2"
  ERROR_MESSAGE="$3"
  ERROR_HINT="${4:-}"
  ERROR_EXPECTED=""
  ERROR_ACTUAL=""
  ERROR_DETAIL=""
  print_error_block
  emit_json_error
  exit "$ERROR_EXIT"
}

print_error_block() {
  if [ "$USE_COLOR" -eq 1 ]; then
    printf '%s%s%s %serror [%s]:%s %s\n' "$C_DANGER" "$G_FAIL" "$C_RESET" \
      "$C_DANGER" "$ERROR_CODE" "$C_RESET" "$ERROR_MESSAGE" >&2
  else
    printf 'qwan-install: error: [%s] %s\n' "$ERROR_CODE" "$ERROR_MESSAGE" >&2
  fi
  if [ -n "$ERROR_EXPECTED" ]; then
    printf '  expected: %s\n' "$ERROR_EXPECTED" >&2
  fi
  if [ -n "$ERROR_ACTUAL" ]; then
    printf '  actual:   %s\n' "$ERROR_ACTUAL" >&2
  fi
  if [ -n "$ERROR_DETAIL" ]; then
    printf '  detail:   %s\n' "$ERROR_DETAIL" >&2
  fi
  if [ -n "$ERROR_HINT" ]; then
    printf '  hint: %s\n' "$ERROR_HINT" >&2
  fi
}

usage_error() {
  fail_error "E_USAGE" 2 "$1" "${2:-Run with --help for usage.}"
}

# ---------------------------------------------------------------------------
# Usage and option parsing
# ---------------------------------------------------------------------------

usage() {
  cat <<'EOF'
QWAN installer — prebuilt local-first CLI + Studio TUI installer

Primary one-liner:
  curl -fsSL https://raw.githubusercontent.com/DaniPostma/qwan/main/cli/scripts/install/install.sh | sh
  curl -fsSL .../install.sh | sh -s -- --product-version 2.0.0 --prefix "$HOME/.local"

Installs BOTH global commands:
  qwan          Full CLI (python -m qwan_cli)
  qwan-studio   Studio TUI (python -m studio.entry)

The installer NEVER compiles or builds anything. It downloads a verified
prebuilt release archive, installs it under <prefix>/share/qwan, links both
shims into <prefix>/bin, configures shell PATH blocks, and installs shell
completions for bash, zsh, fish, and PowerShell.

Release selection:
  --product-version VER   Select product version (semver, preferred).
  --version VER           Select product version when VER is semver.
  --version               With no value (or --installer-version), print the
                          installer version and exit.
  --channel NAME          Release channel: stable (default) or dev.
  --release-base-url URL  Override release download base URL
                          (env: QWAN_RELEASE_BASE_URL).
  --artifact PATH         Install a local prebuilt archive (still verified).
  --sha256 HEX            Pin expected archive SHA-256 (64 hex).

Install location and shell integration:
  --prefix PATH           Install prefix (default ~/.local, /usr/local as root).
  --no-path               Do not edit shell rc files; print reload guidance.
  --shell NAME            Restrict PATH/completion edits: bash|zsh|fish|powershell.
  --no-completions        Skip installing completion scripts.
  --completions           Force completion installation for all four shells.
  --rc-file FILE          Additional explicit rc/profile file for PATH block.

Verification and transport:
  --no-signature          Skip OpenPGP verification (SHA-256 still mandatory).
  --allow-unsigned        Permit an unsigned dev/local artifact.
  --insecure              Dev only; allows HTTP and skips signature, never
                          SHA-256. Requires --channel dev or --artifact.
  --allow-http            Allow http:// release URLs with a warning.
  --offline               Use only cached/local assets; never access network.
  --libc LIBC             Override Linux libc detection: glibc|musl.
  --skip-python-check     Do not fail when Python 3.10+ is unavailable.
  --python PATH           Python 3.10+ interpreter to validate/record.
  --force-platform        Allow a cross-target artifact (testing only).

Lifecycle:
  --dry-run               Print the action plan; make no writes or downloads
                          (unless --verify-download is also passed).
  --verify-download       With --dry-run, download and verify the archive.
  --update                Upgrade/install with confirmation policy.
  --rollback              Switch back to previous_version on disk.
  --repair                Repair shims/completions/PATH without downloading.
  --uninstall             Remove both commands, payloads, PATH blocks,
                          completions, and state (unless --keep-state).
  --keep-state            With --uninstall, keep state and cache directories.
  --purge-config          With --uninstall, also remove user config file.
  --keep-versions N       Retained immutable versions after upgrade (default 2).
  --force, -f             Overwrite QWAN-managed conflicts and same-version
                          payloads; never removes unrelated files.
  --yes, -y               Assume yes for destructive confirmations.

Output:
  --quiet, -q             Suppress progress; errors and final summary remain.
  --verbose, -v           Show URLs, commands, decisions, and timings.
  --json                  Emit one JSON envelope on stdout (progress stderr).
  --no-color              Disable ANSI color; NO_COLOR is also honored.
  --ascii                 Use ASCII glyph fallbacks.
  --help, -h              Show this help and exit 0.
  --installer-version     Print installer version and exit 0.

Environment:
  QWAN_VERSION, QWAN_CHANNEL, QWAN_PREFIX, QWAN_RELEASE_BASE_URL,
  QWAN_ARTIFACT, QWAN_SHA256, QWAN_NO_PATH=1, QWAN_NO_SIGNATURE=1,
  QWAN_OFFLINE=1, QWAN_YES=1, QWAN_PYTHON, QWAN_INSTALL_LOCK_TIMEOUT,
  QWAN_DEBUG=1, QWAN_OS, QWAN_ARCH, QWAN_LIBC, QWAN_RELEASE_KEY,
  QWAN_RELEASE_KEY_URL, QWAN_RELEASE_KEY_FINGERPRINT.

Exit codes: 0 ok, 1 generic, 2 usage, 3 config/state, 4 not found, 5 conflict/
locked, 6 permission, 7 missing tool, 8 integrity, 9 cancelled, 10 transport/
offline miss, 11 partial, 14 platform/Python, 130 interrupted.
EOF
}

print_installer_version() {
  printf 'qwan-installer %s\n' "$INSTALLER_VERSION"
}

is_semver() {
  printf '%s\n' "$1" | awk '
    /^[0-9]+\.[0-9]+\.[0-9]+([-+][0-9A-Za-z.-]+)?$/ { ok=1 }
    END { exit ok ? 0 : 1 }
  '
}

is_nonnegative_int() {
  case "$1" in
    ''|*[!0-9]*) return 1 ;;
    *) return 0 ;;
  esac
}

normalize_shell_name() {
  case "$1" in
    bash|zsh|fish|powershell) printf '%s' "$1" ;;
    pwsh|ps|ps1) printf '%s' "powershell" ;;
    *) return 1 ;;
  esac
}

parse_args() {
  # Environment defaults; CLI flags below override these.
  if [ -n "${QWAN_VERSION:-}" ]; then
    PRODUCT_VERSION="$QWAN_VERSION"
    PRODUCT_VERSION_FROM_ENV=1
  fi
  if [ -n "${QWAN_CHANNEL:-}" ]; then CHANNEL="$QWAN_CHANNEL"; fi
  if [ -n "${QWAN_PREFIX:-}" ]; then
    PREFIX_OPT="$QWAN_PREFIX"
    PREFIX_FROM_ENV=1
  fi
  if [ -n "${QWAN_ARTIFACT:-}" ]; then ARTIFACT_OPT="$QWAN_ARTIFACT"; fi
  if [ -n "${QWAN_SHA256:-}" ]; then SHA256_OPT="$QWAN_SHA256"; fi
  if [ "${QWAN_NO_PATH:-0}" = "1" ]; then NO_PATH=1; fi
  if [ "${QWAN_NO_SIGNATURE:-0}" = "1" ]; then NO_SIGNATURE=1; fi
  if [ "${QWAN_OFFLINE:-0}" = "1" ]; then OFFLINE=1; fi
  if [ "${QWAN_YES:-0}" = "1" ]; then YES=1; fi
  if [ -n "${QWAN_PYTHON:-}" ]; then PYTHON_OPT="$QWAN_PYTHON"; fi
  if [ "${QWAN_DEBUG:-0}" = "1" ]; then DEBUG=1; VERBOSE=1; fi
  if [ -n "${QWAN_INSTALL_LOCK_TIMEOUT:-}" ]; then LOCK_TIMEOUT="$QWAN_INSTALL_LOCK_TIMEOUT"; fi

  while [ "$#" -gt 0 ]; do
    case "$1" in
      --help|-h)
        usage
        exit 0
        ;;
      --installer-version)
        print_installer_version
        exit 0
        ;;
      --version|-V)
        if [ "$1" = "-V" ]; then
          print_installer_version
          exit 0
        fi
        if [ "$#" -ge 2 ]; then
          case "$2" in
            -*)
              print_installer_version
              exit 0
              ;;
            *)
              if is_semver "$2"; then
                PRODUCT_VERSION="$2"
                PRODUCT_VERSION_FROM_ENV=0
                shift 2
                continue
              fi
              usage_error "--version value must be a semantic version (for example 2.0.0)"
              ;;
          esac
        fi
        print_installer_version
        exit 0
        ;;
      --version=*)
        _ver="${1#*=}"
        [ -n "$_ver" ] || usage_error "--version requires a value"
        is_semver "$_ver" || usage_error "--version value must be a semantic version: $_ver"
        PRODUCT_VERSION="$_ver"
        PRODUCT_VERSION_FROM_ENV=0
        ;;
      --product-version)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        [ -n "$2" ] || usage_error "$1 requires a non-empty value"
        is_semver "$2" || usage_error "--product-version must be a semantic version: $2"
        PRODUCT_VERSION="$2"
        PRODUCT_VERSION_FROM_ENV=0
        shift
        ;;
      --product-version=*)
        _ver="${1#*=}"
        [ -n "$_ver" ] || usage_error "--product-version requires a value"
        is_semver "$_ver" || usage_error "--product-version must be a semantic version: $_ver"
        PRODUCT_VERSION="$_ver"
        PRODUCT_VERSION_FROM_ENV=0
        ;;
      --channel)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        CHANNEL="$2"
        shift
        ;;
      --channel=*)
        CHANNEL="${1#*=}"
        ;;
      --release-base-url|--release-url)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        RELEASE_BASE_URL_OPT="$2"
        shift
        ;;
      --release-base-url=*|--release-url=*)
        RELEASE_BASE_URL_OPT="${1#*=}"
        ;;
      --prefix|-p)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        [ -n "$2" ] || usage_error "$1 requires a non-empty value"
        PREFIX_OPT="$2"
        PREFIX_FROM_ENV=0
        shift
        ;;
      --prefix=*)
        PREFIX_OPT="${1#*=}"
        [ -n "$PREFIX_OPT" ] || usage_error "--prefix requires a non-empty value"
        PREFIX_FROM_ENV=0
        ;;
      --no-path) NO_PATH=1 ;;
      --shell)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        SHELL_FILTER="$(normalize_shell_name "$2")" || usage_error "unsupported shell: $2 (use bash, zsh, fish, powershell)"
        shift
        ;;
      --shell=*)
        SHELL_FILTER="$(normalize_shell_name "${1#*=}")" || usage_error "unsupported shell: ${1#*=} (use bash, zsh, fish, powershell)"
        ;;
      --no-completions) NO_COMPLETIONS=1 ;;
      --completions) FORCE_COMPLETIONS=1; NO_COMPLETIONS=0 ;;
      --dry-run|-n) DRY_RUN=1 ;;
      --verify-download) VERIFY_DOWNLOAD=1 ;;
      --yes|-y) YES=1 ;;
      --force|-f) FORCE=1 ;;
      --force-platform) FORCE_PLATFORM=1 ;;
      --artifact)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        [ -n "$2" ] || usage_error "$1 requires a non-empty value"
        ARTIFACT_OPT="$2"
        shift
        ;;
      --artifact=*)
        ARTIFACT_OPT="${1#*=}"
        [ -n "$ARTIFACT_OPT" ] || usage_error "--artifact requires a non-empty value"
        ;;
      --sha256)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        [ -n "$2" ] || usage_error "$1 requires a non-empty value"
        SHA256_OPT="$2"
        shift
        ;;
      --sha256=*)
        SHA256_OPT="${1#*=}"
        [ -n "$SHA256_OPT" ] || usage_error "--sha256 requires a non-empty value"
        ;;
      --no-signature) NO_SIGNATURE=1 ;;
      --allow-unsigned) ALLOW_UNSIGNED=1 ;;
      --insecure) INSECURE=1 ;;
      --allow-http) ALLOW_HTTP=1 ;;
      --offline) OFFLINE=1 ;;
      --libc)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        LIBC_OPT="$2"
        shift
        ;;
      --libc=*)
        LIBC_OPT="${1#*=}"
        ;;
      --python)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        [ -n "$2" ] || usage_error "$1 requires a non-empty value"
        PYTHON_OPT="$2"
        shift
        ;;
      --python=*)
        PYTHON_OPT="${1#*=}"
        [ -n "$PYTHON_OPT" ] || usage_error "--python requires a non-empty value"
        ;;
      --skip-python-check) SKIP_PYTHON_CHECK=1 ;;
      --update) [ "$ACTION" = "install" ] || usage_error "conflicting lifecycle action: --update"; ACTION="update" ;;
      --upgrade) [ "$ACTION" = "install" ] || usage_error "conflicting lifecycle action: --upgrade"; ACTION="update" ;;
      --rollback) [ "$ACTION" = "install" ] || usage_error "conflicting lifecycle action: --rollback"; ACTION="rollback" ;;
      --repair) [ "$ACTION" = "install" ] || usage_error "conflicting lifecycle action: --repair"; ACTION="repair" ;;
      --uninstall) [ "$ACTION" = "install" ] || usage_error "conflicting lifecycle action: --uninstall"; ACTION="uninstall" ;;
      --keep-state) KEEP_STATE=1 ;;
      --purge-config) PURGE_CONFIG=1 ;;
      --keep-versions)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        KEEP_VERSIONS="$2"
        KEEP_VERSIONS_SET=1
        shift
        ;;
      --keep-versions=*)
        KEEP_VERSIONS="${1#*=}"
        KEEP_VERSIONS_SET=1
        ;;
      --rc-file)
        [ "$#" -ge 2 ] || usage_error "$1 requires a value"
        [ -n "$2" ] || usage_error "$1 requires a non-empty value"
        RC_FILE_OPT="$2"
        shift
        ;;
      --rc-file=*)
        RC_FILE_OPT="${1#*=}"
        [ -n "$RC_FILE_OPT" ] || usage_error "--rc-file requires a non-empty value"
        ;;
      --quiet|-q) QUIET=1 ;;
      --verbose|-v) VERBOSE=1 ;;
      --json) JSON_MODE=1 ;;
      --no-color) NO_COLOR_FLAG=1 ;;
      --ascii) ASCII_FLAG=1 ;;
      --windows-interop-path) WINDOWS_INTEROP_PATH=1 ;;
      --)
        shift
        [ "$#" -eq 0 ] || usage_error "unexpected positional argument: $1"
        break
        ;;
      -*)
        usage_error "unknown option: $1"
        ;;
      *)
        usage_error "unexpected positional argument: $1"
        ;;
    esac
    shift
  done

  case "$CHANNEL" in
    stable|dev) ;;
    *) usage_error "unsupported channel: $CHANNEL (use stable or dev)" ;;
  esac

  if [ -n "$PRODUCT_VERSION" ] && ! is_semver "$PRODUCT_VERSION"; then
    usage_error "invalid product version: $PRODUCT_VERSION (expected semver)"
  fi

  if [ -n "$LIBC_OPT" ]; then
    case "$LIBC_OPT" in
      glibc|musl) LIBC="$LIBC_OPT" ;;
      *) usage_error "unsupported libc: $LIBC_OPT (use glibc or musl)" ;;
    esac
  fi

  if [ -n "$SHA256_OPT" ]; then
    _norm="$(printf '%s' "$SHA256_OPT" | tr 'A-F' 'a-f' | tr -d ' \t\r\n')"
    case "$_norm" in
      *[!0-9a-f]*) usage_error "--sha256 must be 64 hexadecimal characters" ;;
    esac
    [ "${#_norm}" -eq 64 ] || usage_error "--sha256 must be 64 hexadecimal characters"
    SHA256_OPT="$_norm"
  fi

  if ! is_nonnegative_int "$KEEP_VERSIONS"; then
    usage_error "--keep-versions must be a non-negative integer"
  fi
  if ! is_nonnegative_int "$LOCK_TIMEOUT"; then
    usage_error "QWAN_INSTALL_LOCK_TIMEOUT must be a non-negative integer"
  fi

  if [ "$INSECURE" -eq 1 ]; then
    if [ "$CHANNEL" != "dev" ] && [ -z "$ARTIFACT_OPT" ]; then
      usage_error "--insecure requires --channel dev or --artifact"
    fi
    NO_SIGNATURE=1
    ALLOW_HTTP=1
  fi

  if [ "$QUIET" -eq 1 ] && [ "$VERBOSE" -eq 1 ]; then
    usage_error "--quiet cannot be combined with --verbose"
  fi

  case "$ACTION" in
    uninstall)
      if [ -n "$ARTIFACT_OPT" ] || [ -n "$SHA256_OPT" ]; then
        usage_error "--artifact/--sha256 cannot be combined with --uninstall"
      fi
      if [ -n "$PRODUCT_VERSION" ]; then
        usage_error "--product-version/--version cannot be combined with --uninstall"
      fi
      ;;
    rollback|repair)
      if [ -n "$ARTIFACT_OPT" ] || [ -n "$SHA256_OPT" ] || [ -n "$PRODUCT_VERSION" ]; then
        usage_error "$ACTION does not download an artifact; remove --artifact/--sha256/--version"
      fi
      ;;
  esac

  if [ "$JSON_MODE" -eq 1 ] && [ "$VERBOSE" -eq 0 ]; then
    QUIET=1
  fi
}

