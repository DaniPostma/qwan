#!/bin/sh
# QWAN installer for Linux and macOS.
#
# Canonical POSIX sh installer. Works when invoked with `sh install.sh`,
# `bash install.sh`, or piped from a release download (`... | sh`).
#
# Design notes:
# - No external AI/model services are contacted. Only the configured release
#   artifact URL and its checksum file are fetched.
# - All downloads and extraction happen in a private temporary directory.
# - Files that are replaced are backed up and restored if installation fails.
# - Installed files are recorded in an install manifest for safe upgrades and
#   `--uninstall`.
#
# Exit codes: 0 success, 1 runtime/install error, 2 usage error,
#             3 checksum verification error.

set -u

SCRIPT_VERSION="1.0.0"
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
# Small output helpers
# ---------------------------------------------------------------------------

VERBOSE=0
DEBUG=0
DRY_RUN=0
YES=0
NO_MODIFY_PATH=0
ACTION="install"
UPGRADE_FLAG=0

log() {
    printf '%s\n' "$*"
}

stage() {
    printf '==> %s\n' "$*"
}

info() {
    printf '    %s\n' "$*"
}

verbose() {
    if [ "$VERBOSE" -eq 1 ]; then
        printf '    %s\n' "$*"
    fi
    return 0
}

debug() {
    if [ "$DEBUG" -eq 1 ]; then
        printf '[debug] %s\n' "$*" >&2
    fi
    return 0
}

warn() {
    printf 'warning: %s\n' "$*" >&2
}

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

die_checksum() {
    printf 'error: %s\n' "$*" >&2
    exit 3
}

usage() {
    cat <<'EOF'
QWAN installer

Usage:
  install.sh [options]

Options:
  --version [VER]        With no argument, print installer version and exit.
                         With a value (or --version=VER), install that release.
  --dir DIR              Install executable dir (default: ~/.local/bin).
  --data-dir DIR         Shared data dir (default: ~/.local/share/qwan).
  --config-dir DIR       Config dir (default: ${XDG_CONFIG_HOME:-~/.config}/qwan).
  --release-url URL      Base URL/directory containing release assets.
                         Default: GitHub releases tag for the target version
                         (https://github.com/qwan/qwan/releases/download/vVER).
  --artifact-url URL     Complete archive URL or local path. Overrides
                         --release-url/asset construction.
  --asset NAME           Archive file name inside the release base.
                         Default: qwan-VER-OS-ARCH.tar.gz.
  --checksum-url URL     Checksum file URL or local path.
                         Default: <release-base>/SHA256SUMS.
  --sha256 HEX           Expected SHA-256 of the archive (64 hex chars).
  --no-modify-path       Do not edit shell rc files; print PATH instructions.
  --yes, -y              Non-interactive mode (never prompts; accepted for
                         scripted installs and package managers).
  --dry-run, -n          Print the plan without downloading or changing files.
  --uninstall            Remove files recorded in the install manifest and
                         remove the managed PATH block from shell rc files.
  --upgrade, --update    Alias for the default behavior; upgrades/reinstalls
                         an existing installation in place.
  --verbose, -v          Verbose output.
  --debug                Debug output (implies verbose and shell tracing).
  --help, -h             Show this help and exit.

Environment:
  QWAN_VERSION           Target release version (default: 2.0.0).
  QWAN_RELEASE_URL       Override release base URL or local directory.
  QWAN_ARTIFACT_URL      Override complete archive URL or local path.
  QWAN_ASSET_NAME        Override archive asset file name.
  QWAN_CHECKSUMS_URL     Override checksum file URL or path.
  QWAN_SHA256            Expected archive SHA-256 (64 hex chars).
  QWAN_BIN_DIR           Override executable install dir.
  QWAN_DATA_DIR          Override shared data dir.
  QWAN_CONFIG_DIR        Override config dir.
  QWAN_NO_MODIFY_PATH=1  Same as --no-modify-path.
  QWAN_DOWNLOADER        Force "curl" or "wget" for HTTP(S) downloads.
  QWAN_OS, QWAN_ARCH     Override detected platform (linux|darwin,
                         x86_64|aarch64); intended for packaging/tests.

Supported platforms:
  Linux and macOS on x86_64 or aarch64.

Release archive contract:
  The archive must contain an executable `qwan` (at archive root or bin/qwan).
  Optional payloads: bin/qwan-compile, bin/qwan-run, and top-level payload
  directories share/, lib/, libexec/, include/, python/ (copied to the data
  dir). Checksums are verified against SHA256SUMS (or --sha256) before
  extraction.
EOF
}

# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

expand_home() {
    # Sets EXPANDED_PATH from $1, expanding a leading ~ or ~/.
    _eh_in="$1"
    case "$_eh_in" in
        "~") EXPANDED_PATH="${HOME:-}" ;;
        "~/"*) EXPANDED_PATH="${HOME:-}/${_eh_in#\~/}" ;;
        *) EXPANDED_PATH="$_eh_in" ;;
    esac
}

normalize_dir() {
    # Sets NORMALIZED_DIR to an absolute path without a trailing slash.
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
    # Single-quote a string for POSIX shells and bash/zsh.
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

fish_quote() {
    # Single-quote a string for fish.
    printf "'%s'" "$(printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e "s/'/\\\\'/g")"
}

double_quote_escape() {
    printf '%s' "$1" | sed 's/[\\"$`]/\\&/g'
}

is_within() {
    # is_within PATH ROOT: true when PATH is strictly below ROOT and has no
    # `..` component. ROOT and PATH should be normalized absolute paths.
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
    # path_has_dir DIR: true when DIR is present as a PATH entry.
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
            Linux) OS="linux" ;;
            Darwin) OS="darwin" ;;
            *)
                die "unsupported operating system '${_uname_s:-unknown}'; QWAN supports Linux and macOS"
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
        linux|darwin) ;;
        *) die "unsupported OS override '$OS'; expected linux or darwin" ;;
    esac
    case "$ARCH" in
        x86_64|aarch64) ;;
        *) die "unsupported arch override '$ARCH'; expected x86_64 or aarch64" ;;
    esac
}

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

REQUESTED_VERSION=""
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
                [ -n "$REQUESTED_VERSION" ] || die "--version requires a value"
                ;;
            --target-version)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                REQUESTED_VERSION="$2"
                shift
                ;;
            --target-version=*)
                REQUESTED_VERSION="${1#*=}"
                [ -n "$REQUESTED_VERSION" ] || die "--target-version requires a value"
                ;;
            --dir)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                [ -n "$2" ] || die "$1 requires a non-empty value"
                BIN_DIR_IN="$2"
                shift
                ;;
            --dir=*)
                BIN_DIR_IN="${1#*=}"
                [ -n "$BIN_DIR_IN" ] || die "--dir requires a non-empty value"
                ;;
            --data-dir)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                [ -n "$2" ] || die "$1 requires a non-empty value"
                DATA_DIR_IN="$2"
                shift
                ;;
            --data-dir=*)
                DATA_DIR_IN="${1#*=}"
                [ -n "$DATA_DIR_IN" ] || die "--data-dir requires a non-empty value"
                ;;
            --config-dir)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                [ -n "$2" ] || die "$1 requires a non-empty value"
                CONFIG_DIR_IN="$2"
                shift
                ;;
            --config-dir=*)
                CONFIG_DIR_IN="${1#*=}"
                [ -n "$CONFIG_DIR_IN" ] || die "--config-dir requires a non-empty value"
                ;;
            --release-url)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                [ -n "$2" ] || die "$1 requires a non-empty value"
                RELEASE_URL_IN="$2"
                shift
                ;;
            --release-url=*)
                RELEASE_URL_IN="${1#*=}"
                [ -n "$RELEASE_URL_IN" ] || die "--release-url requires a non-empty value"
                ;;
            --artifact-url)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                [ -n "$2" ] || die "$1 requires a non-empty value"
                ARTIFACT_URL_IN="$2"
                shift
                ;;
            --artifact-url=*)
                ARTIFACT_URL_IN="${1#*=}"
                [ -n "$ARTIFACT_URL_IN" ] || die "--artifact-url requires a non-empty value"
                ;;
            --asset)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                [ -n "$2" ] || die "$1 requires a non-empty value"
                ASSET_NAME_IN="$2"
                shift
                ;;
            --asset=*)
                ASSET_NAME_IN="${1#*=}"
                [ -n "$ASSET_NAME_IN" ] || die "--asset requires a non-empty value"
                ;;
            --checksum-url|--checksums-url)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                [ -n "$2" ] || die "$1 requires a non-empty value"
                CHECKSUMS_URL_IN="$2"
                shift
                ;;
            --checksum-url=*|--checksums-url=*)
                CHECKSUMS_URL_IN="${1#*=}"
                [ -n "$CHECKSUMS_URL_IN" ] || die "--checksum-url requires a non-empty value"
                ;;
            --sha256)
                [ "$#" -ge 2 ] || die "$1 requires a value"
                [ -n "$2" ] || die "$1 requires a non-empty value"
                SHA256_IN="$2"
                shift
                ;;
            --sha256=*)
                SHA256_IN="${1#*=}"
                [ -n "$SHA256_IN" ] || die "--sha256 requires a non-empty value"
                ;;
            --no-modify-path)
                NO_MODIFY_PATH=1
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
            --verbose|-v)
                VERBOSE=1
                ;;
            --debug)
                DEBUG=1
                VERBOSE=1
                ;;
            --)
                shift
                [ "$#" -eq 0 ] || die "unexpected argument: $1"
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

    if [ "$DEBUG" -eq 1 ]; then
        set -x
    fi

    if [ "${QWAN_NO_MODIFY_PATH:-0}" = "1" ]; then
        NO_MODIFY_PATH=1
    fi
}

resolve_config() {
    # Determine script directory when running from a checkout (empty when piped).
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

    # Target version: explicit flag/env, else local VERSION beside checkout,
    # else baked-in default.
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

    # Directories: options/env override defaults.
    if [ -n "${BIN_DIR_IN:-}" ]; then
        normalize_dir "$BIN_DIR_IN"
    elif [ -n "${QWAN_BIN_DIR:-}" ]; then
        normalize_dir "$QWAN_BIN_DIR"
    else
        normalize_dir "$DEFAULT_BIN_DIR"
    fi
    BIN_DIR="$NORMALIZED_DIR"

    if [ -n "${DATA_DIR_IN:-}" ]; then
        normalize_dir "$DATA_DIR_IN"
    elif [ -n "${QWAN_DATA_DIR:-}" ]; then
        normalize_dir "$QWAN_DATA_DIR"
    else
        normalize_dir "$DEFAULT_DATA_DIR"
    fi
    DATA_DIR="$NORMALIZED_DIR"

    if [ -n "${CONFIG_DIR_IN:-}" ]; then
        normalize_dir "$CONFIG_DIR_IN"
    elif [ -n "${QWAN_CONFIG_DIR:-}" ]; then
        normalize_dir "$QWAN_CONFIG_DIR"
    else
        normalize_dir "$DEFAULT_CONFIG_DIR"
    fi
    CONFIG_DIR="$NORMALIZED_DIR"

    MANIFEST="$DATA_DIR/install-manifest"

    # Release URLs and checksum inputs.
    if [ -n "${RELEASE_URL_IN:-}" ]; then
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

    if [ -n "${ASSET_NAME_IN:-}" ]; then
        ASSET_NAME="$ASSET_NAME_IN"
    elif [ -n "${QWAN_ASSET_NAME:-}" ]; then
        ASSET_NAME="$QWAN_ASSET_NAME"
    else
        ASSET_NAME="qwan-${VERSION}-${OS}-${ARCH}.tar.gz"
    fi
    [ -n "$ASSET_NAME" ] || die "asset name must not be empty"
    case "$ASSET_NAME" in
        */*|..|.) die "asset name must be a plain file name: $ASSET_NAME" ;;
    esac

    if [ -n "${ARTIFACT_URL_IN:-}" ]; then
        ARTIFACT_URL="$ARTIFACT_URL_IN"
    elif [ -n "${QWAN_ARTIFACT_URL:-}" ]; then
        ARTIFACT_URL="$QWAN_ARTIFACT_URL"
    else
        ARTIFACT_URL="${RELEASE_URL}/${ASSET_NAME}"
    fi

    if [ -n "${CHECKSUMS_URL_IN:-}" ]; then
        CHECKSUM_URL="$CHECKSUMS_URL_IN"
    elif [ -n "${QWAN_CHECKSUMS_URL:-}" ]; then
        CHECKSUM_URL="$QWAN_CHECKSUMS_URL"
    else
        CHECKSUM_URL=""
    fi

    if [ -n "${SHA256_IN:-}" ]; then
        EXPECTED_SHA="$SHA256_IN"
    elif [ -n "${QWAN_SHA256:-}" ]; then
        EXPECTED_SHA="$QWAN_SHA256"
    else
        EXPECTED_SHA=""
    fi
    if [ -n "$EXPECTED_SHA" ]; then
        EXPECTED_SHA="$(normalize_sha "$EXPECTED_SHA")" || die "--sha256/QWAN_SHA256 must be a 64-character hex digest"
    fi

    # Checksum file URL default. For remote/local base URLs, use the base dir.
    if [ -z "$EXPECTED_SHA" ] && [ -z "$CHECKSUM_URL" ]; then
        if [ -z "${ARTIFACT_URL_IN:-}" ] && [ -z "${QWAN_ARTIFACT_URL:-}" ]; then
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
}

normalize_sha() {
    _ns_in="$1"
    _ns_clean="$(printf '%s' "$_ns_in" | tr 'A-F' 'a-f' | tr -d ' \t\r\n')"
    [ "${#_ns_clean}" -eq 64 ] || return 1
    case "$_ns_clean" in
        *[!0-9a-f]*) return 1 ;;
    esac
    printf '%s\n' "$_ns_clean"
}

# ---------------------------------------------------------------------------
# Cleanup, rollback, and file installation helpers
# ---------------------------------------------------------------------------

TMP_DIR=""
ROLLBACK_ACTIVE=0
BACKUP_DIR=""
BACKUP_INDEX=""
BACKUP_COUNT=0
CREATED_DIRS_FILE=""
RC_LIST=""
INSTALLED_MANIFEST_TMP=""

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
    # Record a path before replacing it. Existing paths are copied to a
    # private backup directory; absent paths are marked "new" so rollback can
    # remove them.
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
    # Create a directory and all missing parents, recording created dirs so
    # rollback can remove empty ones. Implemented iteratively (no recursion) to
    # stay POSIX-sh safe.
    _ed_input="$1"
    [ -n "$_ed_input" ] || die "internal error: empty directory path"
    if [ -d "$_ed_input" ]; then
        return 0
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
            mkdir "$_ed_line" 2>/dev/null || die "failed to create directory: $_ed_line"
            printf '%s\n' "$_ed_line" >> "$CREATED_DIRS_FILE" || true
            debug "created directory $_ed_line"
        fi
    done < "$TMP_DIR/ensure-dirs.list"
}

rollback_install() {
    printf 'Rolling back incomplete installation...\n' >&2
    ROLLBACK_ACTIVE=0

    # Restore/remove recorded targets in reverse order.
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

    # Remove directories created by this attempt if they are now empty.
    if [ -f "$CREATED_DIRS_FILE" ]; then
        awk '{ lines[NR] = $0 } END { for (i = NR; i >= 1; i--) print lines[i] }' "$CREATED_DIRS_FILE" > "$TMP_DIR/created.reverse" 2>/dev/null || : > "$TMP_DIR/created.reverse"
        while IFS= read -r _cd_dir; do
            [ -n "$_cd_dir" ] || continue
            rmdir "$_cd_dir" 2>/dev/null || true
        done < "$TMP_DIR/created.reverse"
    fi
}

copy_payload_dir() {
    # copy_payload_dir SRC DEST: replace DEST with a copy of SRC.
    _cp_src="$1"
    _cp_dest="$2"
    _cp_parent="${_cp_dest%/*}"
    [ -n "$_cp_parent" ] || _cp_parent="/"
    ensure_dir "$_cp_parent"
    backup_target "$_cp_dest"
    rm -rf -- "$_cp_dest" 2>/dev/null || true
    cp -R "$_cp_src" "$_cp_dest" || die "failed to install payload directory $_cp_dest"
    verbose "installed payload tree $_cp_dest"
}

install_executable() {
    # install_executable SRC DEST
    _ie_src="$1"
    _ie_dest="$2"
    _ie_parent="${_ie_dest%/*}"
    [ -n "$_ie_parent" ] || _ie_parent="/"
    ensure_dir "$_ie_parent"
    backup_target "$_ie_dest"
    cp "$_ie_src" "$_ie_dest" || die "failed to copy executable to $_ie_dest"
    chmod 0755 "$_ie_dest" 2>/dev/null || chmod u+x "$_ie_dest" 2>/dev/null || die "failed to mark $_ie_dest executable"
    verbose "installed executable $_ie_dest"
}

# ---------------------------------------------------------------------------
# Download and checksum helpers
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
        die "curl or wget is required to download release assets"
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
                # Support BSD-style "SHA256 (file) = digest" lines.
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
    verbose "SHA-256 verified: $_va_actual"
}

# ---------------------------------------------------------------------------
# Archive handling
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
}

locate_archive_root() {
    _la_archive_dir="$1"
    _la_extract="$_la_archive_dir/extract"
    _la_root="$_la_extract"
    if [ ! -f "$_la_extract/qwan" ] && [ ! -f "$_la_extract/bin/qwan" ]; then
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
    [ -f "$_la_root/qwan" ] || [ -f "$_la_root/bin/qwan" ] || die "release archive does not contain a qwan executable (expected qwan or bin/qwan)"
    ARCHIVE_ROOT="$_la_root"
}

# ---------------------------------------------------------------------------
# Shell rc PATH management
# ---------------------------------------------------------------------------

collect_rc_targets() {
    : > "$RC_LIST"
    _ct_shell=""
    if [ -n "${SHELL:-}" ]; then
        _ct_shell="${SHELL##*/}"
    fi

    # bash: target an existing ~/.bashrc, or ~/.bash_profile on macOS if the
    # user has one; otherwise create ~/.bashrc when running under bash.
    if [ -f "$HOME/.bashrc" ]; then
        printf 'bash\t%s\n' "$HOME/.bashrc" >> "$RC_LIST"
    elif [ "$OS" = "darwin" ] && [ -f "$HOME/.bash_profile" ]; then
        printf 'bash\t%s\n' "$HOME/.bash_profile" >> "$RC_LIST"
    elif [ "$_ct_shell" = "bash" ]; then
        printf 'bash\t%s\n' "$HOME/.bashrc" >> "$RC_LIST"
    fi

    # zsh: existing ~/.zshrc, or create when running under zsh.
    if [ -f "$HOME/.zshrc" ] || [ "$_ct_shell" = "zsh" ]; then
        printf 'zsh\t%s\n' "$HOME/.zshrc" >> "$RC_LIST"
    fi

    # fish: existing config.fish, fish installed, or running under fish.
    _ct_fish_rc="${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
    if [ -f "$_ct_fish_rc" ] || command -v fish >/dev/null 2>&1 || [ "$_ct_shell" = "fish" ]; then
        printf 'fish\t%s\n' "$_ct_fish_rc" >> "$RC_LIST"
    fi
}

rc_list_has() {
    # rc_list_has TYPE PATH
    _rl_type="$1"
    _rl_path="$2"
    [ -f "$RC_LIST" ] || return 1
    while IFS="$TAB" read -r _rl_t _rl_p; do
        if [ "$_rl_t" = "$_rl_type" ] && [ "$_rl_p" = "$_rl_path" ]; then
            return 0
        fi
    done < "$RC_LIST"
    return 1
}

rc_file_has_marker() {
    [ -f "$1" ] || return 1
    grep -q '^# >>> qwan initialize >>>$' "$1" 2>/dev/null
}

strip_rc_block_to() {
    # strip_rc_block_to RC_FILE OUT_FILE: copy RC_FILE with all managed
    # QWAN blocks removed.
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
    # write_rc_path_block TYPE RC_FILE BIN_DIR
    _wr_type="$1"
    _wr_rc="$2"
    _wr_dir="$3"
    _wr_tmp="$TMP_DIR/rc.new"
    _wr_cleaned="$TMP_DIR/rc.clean"

    strip_rc_block_to "$_wr_rc" "$_wr_cleaned"
    cp "$_wr_cleaned" "$_wr_tmp" || die "failed to prepare shell rc update"

    {
        printf '# >>> qwan initialize >>>\n'
        case "$_wr_type" in
            bash|zsh)
                printf '# Managed by the QWAN installer; remove this block manually or\n'
                printf '# rerun the installer with --uninstall.\n'
                _wr_esc="$(double_quote_escape "$_wr_dir")"
                printf 'case ":${PATH}:" in\n'
                printf '  *:"%s":*) ;;\n' "$_wr_esc"
                printf '  *) PATH="%s:${PATH}"; export PATH ;;\n' "$_wr_esc"
                printf 'esac\n'
                ;;
            fish)
                _wr_fq="$(fish_quote "$_wr_dir")"
                printf '# Managed by the QWAN installer; remove this block manually or\n'
                printf '# rerun the installer with --uninstall.\n'
                printf 'if not contains -- %s $PATH\n' "$_wr_fq"
                printf '    set -gx PATH %s $PATH\n' "$_wr_fq"
                printf 'end\n'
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
    # Preserve symlinks and permissions by writing through the existing file.
    cat "$_wr_tmp" > "$_wr_rc" || die "failed to update shell rc file: $_wr_rc"
    verbose "updated PATH block in $_wr_rc"
}

remove_rc_path_block() {
    _rr_rc="$1"
    [ -f "$_rr_rc" ] || return 0
    rc_file_has_marker "$_rr_rc" || return 0
    _rr_tmp="$TMP_DIR/rc.remove.$$"
    strip_rc_block_to "$_rr_rc" "$_rr_tmp"
    cat "$_rr_tmp" > "$_rr_rc" || warn "could not update shell rc file: $_rr_rc"
    rm -f -- "$_rr_tmp" 2>/dev/null || true
    verbose "removed PATH block from $_rr_rc"
}

apply_path_configuration() {
    if [ "$NO_MODIFY_PATH" -eq 1 ]; then
        verbose "skipping shell rc edits (--no-modify-path)"
        return 0
    fi
    if path_has_dir "$BIN_DIR"; then
        verbose "$BIN_DIR is already on PATH"
        return 0
    fi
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
        # Record the rc path (type is not needed during uninstall).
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
    if [ "$NO_MODIFY_PATH" -eq 1 ] || [ ! -s "$RC_LIST" ]; then
        log "Add the QWAN executable directory to your PATH:"
        log "  export PATH=\"$BIN_DIR:\$PATH\""
    else
        log "The installer updated your shell rc file(s) to add:"
        log "  export PATH=\"$BIN_DIR:\$PATH\""
        log "Open a new terminal or run the export above in this shell."
    fi
}

# ---------------------------------------------------------------------------
# Manifest helpers
# ---------------------------------------------------------------------------

manifest_begin() {
    {
        printf '# qwan-install-manifest v1\n'
        printf 'manifest_version\t1\n'
        printf 'installer_version\t%s\n' "$SCRIPT_VERSION"
        printf 'version\t%s\n' "$VERSION"
        printf 'os\t%s\n' "$OS"
        printf 'arch\t%s\n' "$ARCH"
        printf 'bin_dir\t%s\n' "$BIN_DIR"
        printf 'data_dir\t%s\n' "$DATA_DIR"
        printf 'config_dir\t%s\n' "$CONFIG_DIR"
    } > "$INSTALLED_MANIFEST_TMP" || die "failed to write install manifest"
}

manifest_add() {
    # manifest_add KEY VALUE (tab-separated; values are paths or flags)
    printf '%s\t%s\n' "$1" "$2" >> "$INSTALLED_MANIFEST_TMP" || die "failed to write install manifest"
}

# ---------------------------------------------------------------------------
# Install flow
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

plan_dry_run() {
    log "QWAN install plan (dry run; no changes will be made)"
    info "installer version: $SCRIPT_VERSION"
    info "target release:    $VERSION ($TAG)"
    info "platform:          $OS/$ARCH"
    if [ "$ACTION" = "uninstall" ]; then
        info "action:            uninstall"
    elif [ "$UPGRADE_FLAG" -eq 1 ]; then
        info "action:            upgrade/reinstall"
    else
        info "action:            install"
    fi
    info "bin dir:           $BIN_DIR"
    info "data dir:          $DATA_DIR"
    info "config dir:        $CONFIG_DIR"
    info "manifest:          $MANIFEST"

    if [ "$ACTION" = "uninstall" ]; then
        if [ -f "$MANIFEST" ]; then
            info "manifest found:    $MANIFEST"
            _dr_bin=""
            _dr_data=""
            _dr_config=""
            _dr_created="0"
            while IFS="$TAB" read -r _dr_key _dr_val; do
                case "$_dr_key" in
                    \#*|"") continue ;;
                    bin_dir) _dr_bin="$_dr_val" ;;
                    data_dir) _dr_data="$_dr_val" ;;
                    config_dir) _dr_config="$_dr_val" ;;
                    created_config_dir) _dr_created="$_dr_val" ;;
                esac
            done < "$MANIFEST"
            info "would remove files recorded in manifest under:"
            info "  bin:    ${_dr_bin:-$BIN_DIR}"
            info "  data:   ${_dr_data:-$DATA_DIR}"
            info "  config: ${_dr_config:-$CONFIG_DIR} (created=$_dr_created)"
            info "would remove QWAN PATH blocks from recorded shell rc files"
        else
            info "no manifest at $MANIFEST"
            info "would remove known qwan launchers from $BIN_DIR and QWAN PATH blocks"
        fi
        info "dry run complete"
        return 0
    fi

    info "release base:      $RELEASE_URL"
    info "archive URL:       $ARTIFACT_URL"
    info "expected SHA-256:  ${EXPECTED_SHA:-from $CHECKSUM_URL}"
    if [ -f "$MANIFEST" ]; then
        _old_ver="$(awk -F "$TAB" '$1 == "version" { print $2; exit }' "$MANIFEST" 2>/dev/null || true)"
        info "existing install:  ${_old_ver:-unknown} (will be upgraded/replaced)"
    else
        info "existing install:  none"
    fi
    if [ "$NO_MODIFY_PATH" -eq 1 ]; then
        info "PATH handling:     --no-modify-path (instructions only)"
    elif path_has_dir "$BIN_DIR"; then
        info "PATH handling:     $BIN_DIR is already on PATH"
    else
        collect_rc_targets
        if [ -s "$RC_LIST" ]; then
            _dr_targets=""
            while IFS="$TAB" read -r _dr_type _dr_rc; do
                if [ -z "$_dr_targets" ]; then
                    _dr_targets="$_dr_rc"
                else
                    _dr_targets="$_dr_targets, $_dr_rc"
                fi
            done < "$RC_LIST"
            info "PATH handling:     would update: $_dr_targets"
        else
            info "PATH handling:     no supported shell rc detected; instructions only"
        fi
    fi
    info "would create/ensure: $BIN_DIR, $DATA_DIR, $CONFIG_DIR"
    info "would install qwan into $BIN_DIR and optional payload into $DATA_DIR"
    info "would write manifest: $MANIFEST"
    info "dry run complete"
    return 0
}

install_from_archive() {
    stage "Fetching release archive"
    info "$ARTIFACT_URL"
    fetch_to "$ARTIFACT_URL" "$TMP_DIR/archive.tar.gz"

    stage "Verifying SHA-256 checksum"
    resolve_expected_sha
    info "expected: $EXPECTED_SHA"
    verify_archive_checksum "$TMP_DIR/archive.tar.gz"

    stage "Extracting release archive"
    extract_and_validate_archive "$TMP_DIR" "$TMP_DIR/archive.tar.gz"
    locate_archive_root "$TMP_DIR"
    verbose "archive root: $ARCHIVE_ROOT"

    stage "Preparing installation"
    ROLLBACK_ACTIVE=1

    ensure_dir "$BIN_DIR"
    ensure_dir "$DATA_DIR"
    _config_created="0"
    if [ -d "$CONFIG_DIR" ]; then
        _config_created="0"
    else
        ensure_dir "$CONFIG_DIR"
        _config_created="1"
    fi

    manifest_begin
    manifest_add "created_config_dir" "$_config_created"

    # Install executable files. Accept both flat and bin/ archive layouts.
    if [ -f "$ARCHIVE_ROOT/bin/qwan" ]; then
        _src_bin_dir="$ARCHIVE_ROOT/bin"
        _qwan_src="$ARCHIVE_ROOT/bin/qwan"
    else
        _src_bin_dir="$ARCHIVE_ROOT"
        _qwan_src="$ARCHIVE_ROOT/qwan"
    fi
    install_executable "$_qwan_src" "$BIN_DIR/qwan"
    manifest_add "file" "$BIN_DIR/qwan"

    for _bin_name in qwan-compile qwan-run; do
        if [ -f "$_src_bin_dir/$_bin_name" ]; then
            install_executable "$_src_bin_dir/$_bin_name" "$BIN_DIR/$_bin_name"
            manifest_add "file" "$BIN_DIR/$_bin_name"
        elif [ "$_src_bin_dir" != "$ARCHIVE_ROOT" ] && [ -f "$ARCHIVE_ROOT/$_bin_name" ]; then
            install_executable "$ARCHIVE_ROOT/$_bin_name" "$BIN_DIR/$_bin_name"
            manifest_add "file" "$BIN_DIR/$_bin_name"
        fi
    done

    # Copy optional payload trees into the data dir.
    for _payload in share lib libexec include python; do
        if [ -d "$ARCHIVE_ROOT/$_payload" ]; then
            copy_payload_dir "$ARCHIVE_ROOT/$_payload" "$DATA_DIR/$_payload"
            manifest_add "tree" "$DATA_DIR/$_payload"
        fi
    done

    stage "Configuring shell PATH"
    apply_path_configuration

    stage "Writing install manifest"
    backup_target "$MANIFEST"
    cp "$INSTALLED_MANIFEST_TMP" "$MANIFEST" || die "failed to write install manifest: $MANIFEST"
    verbose "wrote $MANIFEST"

    stage "Verifying installed command"
    _installed_qwan="$BIN_DIR/qwan"
    [ -f "$_installed_qwan" ] || die "expected installed command is missing: $_installed_qwan"
    [ -x "$_installed_qwan" ] || chmod 0755 "$_installed_qwan" 2>/dev/null || die "installed qwan is not executable"
    if ! _verify_out="$("$_installed_qwan" --version 2>&1)"; then
        die "installed qwan failed verification ('qwan --version' exited non-zero): ${_verify_out:-no output}"
    fi
    [ -n "${_verify_out:-}" ] || die "installed qwan --version produced no output"
    verbose "qwan --version: $_verify_out"

    # Installation succeeded: commit, then clean stale files from an older
    # manifest (safe best-effort; rollback is disabled before cleanup).
    ROLLBACK_ACTIVE=0

    if [ "$OLD_PRESENT" -eq 1 ] && [ -f "$OLD_MANIFEST" ]; then
        cleanup_stale_from_old_manifest
    fi

    if [ "$OLD_PRESENT" -eq 1 ]; then
        if [ -n "$OLD_VERSION" ] && [ "$OLD_VERSION" != "$VERSION" ]; then
            log ""
            log "Upgraded QWAN $OLD_VERSION -> $VERSION"
        elif [ -n "$OLD_VERSION" ]; then
            log ""
            log "Reinstalled QWAN $VERSION"
        fi
    fi

    log ""
    log "QWAN $VERSION installed successfully ($OS/$ARCH)."
    info "command:  $BIN_DIR/qwan"
    info "data:     $DATA_DIR"
    info "config:   $CONFIG_DIR"
    info "manifest: $MANIFEST"
    info "verified: $_verify_out"
    print_path_instructions
    log ""
    log "Try:  qwan --version"
}

cleanup_stale_from_old_manifest() {
    # Remove files/trees listed in the old manifest that are not part of the
    # new manifest. Only paths inside old/new managed roots are touched.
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

    while IFS="$TAB" read -r _st_kind _st_path; do
        [ -n "${_st_kind:-}" ] || continue
        case "$_st_kind" in
            file|tree) ;;
            *) continue ;;
        esac
        [ -n "${_st_path:-}" ] || continue
        # Skip anything still present in the new manifest.
        if awk -F "$TAB" -v k="$_st_kind" -v p="$_st_path" '
            $1 == k && $2 == p { found = 1; exit 0 }
            END { exit(found ? 0 : 1) }
        ' "$INSTALLED_MANIFEST_TMP"; then
            continue
        fi
        _st_allowed=0
        for _st_root in "${_st_old_bin:-}" "${_st_old_data:-}" "${_st_old_config:-}" "$BIN_DIR" "$DATA_DIR" "$CONFIG_DIR"; do
            [ -n "$_st_root" ] || continue
            if is_within "$_st_path" "$_st_root"; then
                _st_allowed=1
                break
            fi
        done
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

    # Remove managed PATH blocks from old rc files that are no longer managed
    # by the new installation (for example after changing --dir or shell).
    while IFS="$TAB" read -r _st_key _st_rc; do
        [ "$_st_key" = "rc" ] || continue
        [ -n "${_st_rc:-}" ] || continue
        if [ -f "$RC_LIST" ] && awk -F "$TAB" -v p="$_st_rc" '$1 == "rc" && $2 == p { found = 1; exit 0 } END { exit(found ? 0 : 1) }' "$INSTALLED_MANIFEST_TMP"; then
            continue
        fi
        remove_rc_path_block "$_st_rc"
    done < "$OLD_MANIFEST"
}

# ---------------------------------------------------------------------------
# Uninstall flow
# ---------------------------------------------------------------------------

uninstall_qwan() {
    stage "Uninstalling QWAN"
    if [ ! -f "$MANIFEST" ]; then
        warn "no install manifest found at $MANIFEST"
        if [ "$DRY_RUN" -eq 1 ]; then
            info "would remove known launchers from $BIN_DIR: qwan, qwan-compile, qwan-run"
            info "would remove QWAN PATH blocks from existing shell rc files"
            info "dry run complete"
            return 0
        fi
        for _un_known in qwan qwan-compile qwan-run; do
            _un_file="$BIN_DIR/$_un_known"
            if [ -e "$_un_file" ] || [ -L "$_un_file" ]; then
                rm -f -- "$_un_file" && verbose "removed $_un_file"
            fi
        done
        collect_rc_targets
        # Always also check the common rc locations for stale managed blocks.
        _un_common_rc=""
        for _un_rc in "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.zshrc" "${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"; do
            if [ -f "$_un_rc" ] && rc_file_has_marker "$_un_rc"; then
                remove_rc_path_block "$_un_rc"
            fi
        done
        log "Removed known QWAN launchers and PATH blocks (no manifest was present)."
        log "Left $DATA_DIR and $CONFIG_DIR untouched because no manifest recorded them."
        return 0
    fi

    _un_manifest_copy="$TMP_DIR/uninstall-manifest"
    cp "$MANIFEST" "$_un_manifest_copy" || die "failed to read manifest: $MANIFEST"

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

    # Remove files and payload trees recorded in the manifest.
    while IFS="$TAB" read -r _un_kind _un_path; do
        [ -n "${_un_kind:-}" ] || continue
        case "$_un_kind" in
            file|tree) ;;
            *) continue ;;
        esac
        [ -n "${_un_path:-}" ] || continue
        _un_allowed=0
        for _un_root in "$UN_BIN_DIR" "$UN_DATA_DIR" "$UN_CONFIG_DIR"; do
            if is_within "$_un_path" "$_un_root"; then
                _un_allowed=1
                break
            fi
        done
        if [ "$_un_allowed" -ne 1 ]; then
            warn "skipping manifest path outside managed directories: $_un_path"
            continue
        fi
        # Never remove the data/config/bin directory itself via a file entry.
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

    # Remove managed PATH blocks from all recorded rc files and common rc
    # locations. The block markers make this safe for user rc contents.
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
        info "would remove empty install directories: $UN_DATA_DIR, $UN_CONFIG_DIR, $UN_BIN_DIR"
        info "dry run complete"
        return 0
    fi

    # Remove installer-created rc files if they are now empty.
    while IFS="$TAB" read -r _un_kind _un_rc; do
        [ "$_un_kind" = "rc_created" ] || continue
        [ -n "${_un_rc:-}" ] || continue
        if [ -f "$_un_rc" ] && [ ! -s "$_un_rc" ]; then
            rm -f -- "$_un_rc" 2>/dev/null || true
            verbose "removed empty installer-created rc file $_un_rc"
        fi
    done < "$_un_manifest_copy"

    # Remove manifest, then prune empty directories (rmdir never removes
    # non-empty user directories).
    if [ -f "$MANIFEST" ]; then
        rm -f -- "$MANIFEST" || warn "could not remove manifest: $MANIFEST"
    fi
    rmdir "$UN_DATA_DIR" 2>/dev/null || true
    rmdir "$UN_CONFIG_DIR" 2>/dev/null || true
    rmdir "$UN_BIN_DIR" 2>/dev/null || true

    log ""
    log "QWAN ${UN_VERSION:-} uninstalled."
    if [ -d "$UN_DATA_DIR" ]; then
        info "kept non-empty data directory: $UN_DATA_DIR"
    fi
    if [ -d "$UN_CONFIG_DIR" ]; then
        info "kept non-empty config directory: $UN_CONFIG_DIR"
    fi
    log "Restart your shell (or hash -r) to refresh command lookup."
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

main() {
    BIN_DIR_IN=""
    DATA_DIR_IN=""
    CONFIG_DIR_IN=""
    RELEASE_URL_IN=""
    ARTIFACT_URL_IN=""
    ASSET_NAME_IN=""
    CHECKSUMS_URL_IN=""
    SHA256_IN=""

    parse_args "$@"

    [ -n "${HOME:-}" ] || die "HOME is not set; cannot determine install directories"

    # Detect platform before resolving release asset names (which include OS
    # and architecture).
    detect_platform
    resolve_config

    # Preconditions independent of action.
    if [ "$ACTION" = "install" ]; then
        if [ -n "$EXPECTED_SHA" ]; then
            debug "expected SHA-256 supplied directly"
        else
            [ -n "$CHECKSUM_URL" ] || die "no checksum source available; pass --sha256 or --checksum-url"
        fi
        case "$ARTIFACT_URL" in
            http://*|https://*)
                if [ "$DRY_RUN" -eq 1 ]; then
                    if command -v curl >/dev/null 2>&1 || command -v wget >/dev/null 2>&1 || [ -n "${QWAN_DOWNLOADER:-}" ]; then
                        :
                    else
                        debug "no HTTP downloader found; dry-run can still print the plan"
                    fi
                else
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
    fi

    init_temp

    if [ "$DRY_RUN" -eq 1 ]; then
        plan_dry_run
        return 0
    fi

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
