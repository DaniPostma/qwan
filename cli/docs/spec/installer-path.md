# Installer PATH Integration Specification

**Owner:** A01  
**Status:** published  
**Companion to:** [`installer-spec.md`](installer-spec.md)

## 1. Goal

Make both `qwan` (primary CLI) and `qwan-studio` (Studio TUI) invocable as
bare global commands from a new interactive shell without duplicating PATH
entries, clobbering user configuration, or requiring a shell restart when the
user sources a documented helper. Both shims live in the same `<prefix>/bin`
directory, so a single PATH entry exposes both commands.

The installer owns exactly one marked block per shell rc file:

```sh
# >>> qwan-studio >>>
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) export PATH="$HOME/.local/bin:$PATH" ;;
esac
# <<< qwan-studio <<<
```

The concrete path inside the block is `<prefix>/bin` with `$HOME` preserved
as a literal when `<prefix>` is under the target user's home (so the block
stays valid if `$HOME` is stable and avoids hardcoding a username). If
`<prefix>/bin` is outside `$HOME`, the absolute path is written and shell
quoted.

## 2. Preferred binary directory probe

When choosing the shim destination directory (unless `--prefix` explicitly
sets one), the installer probes in this order:

1. `<prefix>/bin` from `--prefix`/`QWAN_PREFIX`/default.
2. If default is `~/.local`: `~/.local/bin` (create with `mkdir -p`).
3. `~/.bin` (only if it already exists and is on PATH).
4. `/usr/local/bin` (only when running as root or when the prefix is
   `/usr/local`).

If a previously installed `qwan` or `qwan-studio` shim is found earlier on
`PATH` than the chosen target, the installer reports a conflict and exits 5
unless `--force` is supplied; with `--force` it replaces the old shim only
when the old file is a QWAN-managed shim (contains the `QWAN_SHIM` /
`QWAN_STUDIO_SHIM` marker) or `install.json` lists it. Otherwise it warns and
leaves the unrelated file untouched.

## 3. Shell rc files

| Shell | Files edited (in order) | Condition |
|---|---|---|
| bash | `~/.bashrc`, `~/.profile` | Edit `~/.bashrc` always; edit `~/.profile` when it exists or when login shells are detected and `.bashrc` may not be sourced. Deduplicate via marker. |
| zsh | `~/.zshrc`, `~/.zprofile` | Edit `~/.zshrc` always; edit `~/.zprofile` when `ZDOTDIR` is set or `~/.zprofile` exists. |
| fish | `${XDG_CONFIG_HOME:-~/.config}/fish/config.fish` | Create parent dir if fish config dir exists or `--shell fish` is forced. Fish block uses `fish_add_path` or a `contains` guard: `fish_add_path -m <prefix>/bin` (idempotent in fish ≥3.2) with fallback `if not contains ...; set -gx PATH ...; end`. |
| PowerShell | `$PROFILE.CurrentUserAllHosts` (default `~/.config/powershell/profile.ps1` on POSIX, `Documents\PowerShell\profile.ps1` on Windows) | Only when `pwsh`/`powershell` is detected or `--shell powershell` is forced. Block uses a guard that checks `[Environment]::GetEnvironmentVariable('Path','Process')` segments, case-insensitively on Windows. |

`--shell <bash|zsh|fish|powershell>` restricts edits to that one shell.
`--no-path` disables all rc edits and reports which files would have been
edited under `--dry-run`.

### 3.1 Marker algorithm (idempotent, POSIX)

The implementation MUST NOT use naive `>>` appends. Algorithm per rc file:

1. If file does not exist: create parent dirs, create file with the block
   preceded by a blank line (unless empty).
2. If file exists and contains exactly one complete block
   (`# >>> qwan-studio >>>` through `# <<< qwan-studio <<<`):
   - if the block body is byte-identical to the desired body, do nothing and
     record `unchanged`;
   - otherwise replace the block in place (the inline state check preserves
     any other PATH handling) and record `updated`.
3. If a start marker exists with no end marker, or multiple blocks exist:
   - previous versions from this installer are treated as managed only when
     every start has a matching end; malformed markers abort with exit 3 and
     a hint to inspect/remove the block manually (never delete user config).
   - multiple complete blocks are collapsed to one at the first block's
     location and the remainder removed.
4. If no marker exists: append a single block prefixed by one blank line.
5. Write via temporary file in the same directory and rename, preserving the
   original file mode, symlink target, and (if possible) ownership. If the
   file is not writable, exit 6 with the failing path and `--no-path` hint.

Inline blocks (inside the rc file) are preferred over `source` shims so that
uninstall can remove them cleanly. The optional helper scripts under
`cli/scripts/install/shim/path.sh`, `path.fish`, and `path.ps1` implement the
same marker contract for manual use and for tests; the installer invokes the
same logic.

### 3.2 PATH block forms

POSIX shells (bash/zsh/sh):

```sh
# >>> qwan-studio >>>
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) export PATH="$HOME/.local/bin:$PATH" ;;
esac
# <<< qwan-studio <<<
```

If prefix is absolute outside `$HOME` (for example `/opt/qwan`):

```sh
# >>> qwan-studio >>>
case ":$PATH:" in
  *":/opt/qwan/bin:"*) ;;
  *) export PATH="/opt/qwan/bin:$PATH" ;;
esac
# <<< qwan-studio <<<
```

Fish:

```fish
# >>> qwan-studio >>>
if test -d "$HOME/.local/bin"
    contains $HOME/.local/bin $PATH; or set -gx PATH $HOME/.local/bin $PATH
end
# <<< qwan-studio <<<
```

PowerShell:

```powershell
# >>> qwan-studio >>>
$qwanBin = Join-Path $HOME '.local/bin'
if ((Test-Path -LiteralPath $qwanBin) -and (($env:Path -split [IO.Path]::PathSeparator) -notcontains $qwanBin)) {
    $env:Path = "$qwanBin$([IO.Path]::PathSeparator)$env:Path"
}
# <<< qwan-studio <<<
```

The block is guarded on both sides: it checks whether the directory is
already present and the installer checks whether the block is already
present. Repeated installs remain idempotent even if the user manually added
the directory to PATH.

## 4. Duplicate detection and conflict handling

- An existing directory entry in PATH is not treated as an error; the shim is
  still installed, and the rc block is still written if absent because a
  fresh shell may not inherit the current session's PATH. The runtime guard
  inside the block prevents the directory from being appended twice.
- If another executable named `qwan` or `qwan-studio` resolves earlier on
  PATH, warn. `--force` overrides only QWAN-managed shims.
- If `--no-path` is given, existing QWAN PATH blocks are left untouched
  (fresh install) unless `--uninstall` is in progress, in which case
  uninstall always removes QWAN blocks regardless of `--no-path`.

## 5. Current-session activation

Installing cannot change the parent shell's environment. On success the
installer prints:

```
Add qwan and qwan-studio to your current shell:
  . "<prefix>/share/qwan/env.sh"          # bash/zsh/sh
  source "<prefix>/share/qwan/env.fish"   # fish
  . "<prefix>/share/qwan/env.ps1"         # PowerShell
```

For convenience the payload also installs a tiny environment helper; the
shell-specific helper under `cli/scripts/install/shim/` can be sourced
directly from a checkout:

- `shim/path.sh` — `qwan_studio_path_init [prefix]`, `--install`,
  `--remove`, `--check`, `--print`, `--dry-run`; the bin directory exposes
  both `qwan` and `qwan-studio`;
- `shim/path.fish` — fish equivalent sourced in `config.fish`;
- `shim/path.ps1` — PowerShell equivalent.

## 6. Uninstall

Uninstall removes every complete block between the QWAN markers from each rc
file recorded in `install.json` and re-scans the default rc-file set for
leftovers (covering both `qwan` and `qwan-studio`). Removal strips at most one surrounding blank line introduced by
the installer, preserves all other content byte-for-byte, and never deletes
the rc file even if it becomes empty. Non-existent files and files where the
user already removed the block are skipped without error. Malformed markers
cause a warning and a manual-cleanup hint rather than destructive edits.
