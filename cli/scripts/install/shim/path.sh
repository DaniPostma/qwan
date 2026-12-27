#!/bin/sh
# QWAN PATH integration helper for bash/zsh (and mkdir-safe with any POSIX sh).
# Marker block: # >>> qwan-studio >>> ... # <<< qwan-studio <<<
# Exposes both `qwan` and `qwan-studio` via <prefix>/bin.
set -eu

QWAN_PATH_START="# >>> qwan-studio >>>"
QWAN_PATH_END="# <<< qwan-studio <<<"

qwan_path_home() {
  printf '%s' "${HOME:-~}"
}

qwan_path_default_prefix() {
  if [ -n "${QWAN_PREFIX:-}" ]; then
    printf '%s' "$QWAN_PREFIX"
  elif [ "$(id -u 2>/dev/null || printf 1000)" = "0" ]; then
    printf '%s' "/usr/local"
  else
    printf '%s/.local' "$(qwan_path_home)"
  fi
}

qwan_path_display() {
  _bin="$1"
  _home="$(qwan_path_home)"
  case "$_bin" in
    "$_home"/*) printf '%s' '$HOME'"${_bin#"$_home"}" ;;
    *) printf '%s' "$_bin" ;;
  esac
}

qwan_path_block() {
  _shell="$1"
  _bin="$2"
  _home="$(qwan_path_home)"
  case "$_shell" in
    fish)
      printf '%s\n' "$QWAN_PATH_START"
      printf '%s\n' "if test -d \"$_bin\""
      printf '%s\n' "    contains \"$_bin\" \$PATH; or set -gx PATH \"$_bin\" \$PATH"
      printf '%s\n' "end"
      printf '%s\n' "$QWAN_PATH_END"
      ;;
    powershell|pwsh|ps1)
      printf '%s\n' "$QWAN_PATH_START"
      printf '%s\n' "\$qwanBin = '$_bin'"
      printf '%s\n' "if ((Test-Path -LiteralPath \$qwanBin) -and ((\$env:Path -split [IO.Path]::PathSeparator) -notcontains \$qwanBin)) {"
      printf '%s\n' "    \$env:Path = \"\$qwanBin\$([IO.Path]::PathSeparator)\$env:Path\""
      printf '%s\n' "}"
      printf '%s\n' "$QWAN_PATH_END"
      ;;
    *)
      _disp="$(qwan_path_display "$_bin")"
      case "$_disp" in
        '$HOME'*) _needle='$HOME'"${_disp#\$HOME}" ;;
        *) _needle="$_disp" ;;
      esac
      printf '%s\n' "$QWAN_PATH_START"
      printf '%s\n' "case \":\$PATH:\" in"
      printf '%s\n' "  *\":${_needle}:\"*) ;;"
      printf '%s\n' "  *) export PATH=\"${_disp}:\$PATH\" ;;"
      printf '%s\n' "esac"
      printf '%s\n' "$QWAN_PATH_END"
      ;;
  esac
}

qwan_path_rc_for_shell() {
  _shell="$1"
  _home="$(qwan_path_home)"
  _config="${XDG_CONFIG_HOME:-$_home/.config}"
  case "$_shell" in
    bash) printf '%s/.bashrc' "$_home" ;;
    zsh) printf '%s/.zshrc' "$_home" ;;
    fish) printf '%s/fish/config.fish' "$_config" ;;
    powershell|pwsh|ps1) printf '%s/powershell/profile.ps1' "$_config" ;;
    *) return 1 ;;
  esac
}

qwan_path_install_rc() {
  _file="$1"
  _block="$2"
  _dry_run="$3"
  _dir="$(dirname "$_file")"
  if [ "$_dry_run" = "1" ]; then
    printf 'would update PATH block in %s\n' "$_file"
    return 0
  fi
  mkdir -p "$_dir"
  [ -f "$_file" ] || : > "$_file"
  _tmp="$_file.qwan.tmp.$$"
  cp -p "$_file" "$_tmp" 2>/dev/null || : > "$_tmp"
  if grep -F "$QWAN_PATH_START" "$_file" >/dev/null 2>&1; then
    awk -v start="$QWAN_PATH_START" -v end="$QWAN_PATH_END" -v block="$_block" '
      function emit_block() { print block; done=1 }
      $0 == start { skipping=1; if (!done) emit_block(); next }
      skipping == 1 { if ($0 == end) skipping=0; next }
      { print }
      END {
        if (!done) {
          if (NR > 0) print ""
          emit_block()
        }
      }
    ' "$_file" > "$_tmp"
  else
    {
      cat "$_file"
      if [ -s "$_file" ]; then printf '\n'; fi
      printf '%s\n' "$_block"
    } > "$_tmp"
  fi
  mv "$_tmp" "$_file"
  printf 'updated PATH block in %s\n' "$_file"
}

qwan_path_remove_rc() {
  _file="$1"
  _dry_run="$2"
  [ -f "$_file" ] || { printf 'no PATH block in %s\n' "$_file"; return 0; }
  if ! grep -F "$QWAN_PATH_START" "$_file" >/dev/null 2>&1; then
    printf 'no PATH block in %s\n' "$_file"
    return 0
  fi
  if [ "$_dry_run" = "1" ]; then
    printf 'would remove PATH block from %s\n' "$_file"
    return 0
  fi
  _tmp="$_file.qwan.tmp.$$"
  cp -p "$_file" "$_tmp" 2>/dev/null || : > "$_tmp"
  awk -v start="$QWAN_PATH_START" -v end="$QWAN_PATH_END" '
    function flush() { if (have) print buf }
    $0 == start { skipping=1; if (have && buf == "") have=0; next }
    skipping == 1 { if ($0 == end) skipping=0; next }
    { if (have) print buf; buf=$0; have=1 }
    END { flush() }
  ' "$_file" > "$_tmp"
  mv "$_tmp" "$_file"
  printf 'removed PATH block from %s\n' "$_file"
}

# Sourceable helper: qwan_studio_path_init [prefix-or-bin] [--dry-run]
qwan_studio_path_init() {
  _prefix="${1:-$(qwan_path_default_prefix)}"
  _bin="$_prefix"
  case "$_prefix" in
    */bin) ;;
    *) _bin="$_prefix/bin" ;;
  esac
  case ":${PATH:-}:" in
    *":$_bin:"*) ;;
    *) PATH="$_bin:${PATH:-}"; export PATH ;;
  esac
}

qwan_path_usage() {
  cat <<'EOF'
Usage: path.sh [options]
  --install          Install the marked PATH block into a shell rc file
  --remove           Remove the marked PATH block from a shell rc file
  --check            Exit 0 when the block is present in the rc file
  --print            Print the marked PATH block for the selected shell
  --shell NAME       bash|zsh|fish|powershell (default: from $SHELL, else bash)
  --rc FILE          Explicit rc/profile file (overrides --shell file)
  --prefix PATH      Install prefix (block adds <prefix>/bin); default ~/.local or /usr/local as root
  --bin DIR          Explicit bin directory (overrides --prefix)
  --dry-run          Print actions without modifying files
  --help, -h         Show this help

Source this file to use: qwan_studio_path_init [prefix-or-bin]
EOF
}

qwan_path_main() {
  _action=""
  _shell=""
  _rc=""
  _prefix=""
  _bin=""
  _dry="0"
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --install) _action="install" ;;
      --remove) _action="remove" ;;
      --check) _action="check" ;;
      --print) _action="print" ;;
      --shell) [ "$#" -ge 2 ] || { qwan_path_usage >&2; return 2; }; _shell="$2"; shift ;;
      --rc) [ "$#" -ge 2 ] || { qwan_path_usage >&2; return 2; }; _rc="$2"; shift ;;
      --prefix) [ "$#" -ge 2 ] || { qwan_path_usage >&2; return 2; }; _prefix="$2"; shift ;;
      --bin) [ "$#" -ge 2 ] || { qwan_path_usage >&2; return 2; }; _bin="$2"; shift ;;
      --dry-run) _dry="1" ;;
      --help|-h) qwan_path_usage; return 0 ;;
      *) printf 'path.sh: unknown argument: %s\n' "$1" >&2; return 2 ;;
    esac
    shift
  done
  if [ -z "$_shell" ]; then
    _base="$(basename "${SHELL:-bash}")"
    case "$_base" in
      zsh|fish|bash|pwsh|powershell) _shell="$_base" ;;
      *) _shell="bash" ;;
    esac
  fi
  case "$_shell" in
    pwsh) _shell="powershell" ;;
    ps|ps1) _shell="powershell" ;;
  esac
  if [ -z "$_bin" ]; then
    [ -n "$_prefix" ] || _prefix="$(qwan_path_default_prefix)"
    case "$_prefix" in
      */bin) _bin="$_prefix" ;;
      *) _bin="$_prefix/bin" ;;
    esac
  fi
  if [ -z "$_rc" ]; then
    if ! _rc="$(qwan_path_rc_for_shell "$_shell")"; then
      printf 'path.sh: unsupported shell: %s\n' "$_shell" >&2
      return 2
    fi
  fi
  _block="$(qwan_path_block "$_shell" "$_bin")"
  [ -n "$_action" ] || _action="print"
  case "$_action" in
    print) printf '%s\n' "$_block" ;;
    check)
      if [ -f "$_rc" ] && grep -F "$QWAN_PATH_START" "$_rc" >/dev/null 2>&1; then
        printf 'PATH block present in %s\n' "$_rc"; return 0
      fi
      printf 'PATH block missing from %s\n' "$_rc"; return 1
      ;;
    install) qwan_path_install_rc "$_rc" "$_block" "$_dry" ;;
    remove) qwan_path_remove_rc "$_rc" "$_dry" ;;
  esac
}

if [ "${0##*/}" = "path.sh" ]; then
  qwan_path_main "$@"
fi
