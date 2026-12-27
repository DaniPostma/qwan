# Installer UX & Output Style Specification

**Owner:** A01  
**Status:** published  
**Companion to:** [`installer-spec.md`](installer-spec.md), [`installer-curl-sh.md`](installer-curl-sh.md)

## 1. Design goals

The QWAN installer should feel as calm and trustworthy as Homebrew or rustup:
short, legible, confident, and never noisy. It installs **both** `qwan`
(primary CLI) and `qwan-studio` (Studio TUI), and the final screen makes both
discoverable immediately.

Principles:

- **Quiet by default, verbose on demand.** Show only the phases the user
  cares about; `--verbose` adds commands, URLs, timings, and decisions.
- **Never hide failure.** Errors are always visible, colored, and paired with
  a single actionable hint; no raw stack traces unless `QWAN_DEBUG=1`.
- **TTY-aware, never TTY-dependent.** All functionality works identically on
  dumb terminals, CI logs, and piped output; only ornament is dropped.
- **ASCII-safe.** Symbols have ASCII fallbacks; Unicode box-drawing/spinners
  only when locale is UTF-8 and `TERM` is not `dumb`.
- **No cursor games on non-TTY.** No `\r` rewriting, clear-screen, or
  animation frames when stdout/stderr is not a TTY or `CI=true`.
- **Fast path feels instant.** Cached/verified artifacts report `cached` and
  skip download spinner entirely.

## 2. Color and glyph policy

- Colors: cyan/bold for headings/accents, green for success, yellow for
  warnings, red for errors, dim for secondary text. Default to 16-color-safe
  ANSI (`\033[36m`, `\033[32m`, etc.); honor `NO_COLOR`, `TERM=dumb`,
  `--no-color`, and non-TTY (auto-disable).
- Glyphs on UTF-8 TTY: `▸` steps, `✓` success, `!` warning, `✗` error,
  `•` details. ASCII fallback: `>`, `+`, `!`, `x`, `-`. No emoji.
- Spinner: only on interactive TTY for downloads/extraction; single-line
  updates (`⠋⠙⠹...` or `|/-\`) at ≤10 fps; cleared before any log line.
  Non-TTY prints one `Downloading ...` line then `Downloaded ...` on finish.
- Errors always red `error:` label plus code in brackets and indented hint.

## 3. Screen flow

### 3.1 Fresh install (TTY)

```
  QWAN installer 1.0.0

  Detected     linux amd64 (glibc)
  Version      2.0.0 (stable)
  Prefix       /home/user/.local

  [1/6] Fetching release manifest          ok
  [2/6] Downloading qwan-studio-2.0.0-linux-amd64.tar.gz  12.3 MiB  ok
  [3/6] Verifying SHA-256 + signature      ok
  [4/6] Extracting payload                  ok
  [5/6] Installing commands                 qwan, qwan-studio  ok
  [6/6] Configuring shell                   PATH + completions  ok

  Installed QWAN 2.0.0

  Commands
    qwan          Full CLI        qwan --help
    qwan-studio   Studio TUI      qwan-studio

  Next steps
    source ~/.bashrc    # or open a new terminal
    qwan --help
    qwan init
    qwan-studio

  Installed to /home/user/.local
```

Numbered steps are used when ≥4 phases run interactively; non-TTY output
uses `==>` lines:

```
==> Detected linux amd64 (glibc)
==> Resolving qwan 2.0.0 (stable)
==> Downloading qwan-studio-2.0.0-linux-amd64.tar.gz (12.3 MiB)
==> Verifying SHA-256 ... ok
==> Verifying signature ... ok
==> Extracting payload to /home/user/.local/share/qwan/versions/2.0.0
==> Installing commands /home/user/.local/bin/qwan and /home/user/.local/bin/qwan-studio
==> Updating PATH in /home/user/.bashrc
==> Installing completions for bash, zsh, fish, powershell
Installed qwan 2.0.0 to /home/user/.local
Run 'qwan --help' to get started, or 'qwan-studio' to open Studio.
```

### 3.2 Idempotent rerun

```
  QWAN 2.0.0 is already installed at /home/user/.local

  - shims up to date
  - PATH block present in /home/user/.bashrc
  - completions up to date (bash, zsh, fish, powershell)

  Nothing to do.
```

`--quiet`: `qwan 2.0.0 already installed at /home/user/.local` (exit 0).

### 3.3 Upgrade

```
  QWAN updater 1.0.0

  Current      2.0.0
  Available    2.1.0 (stable)

  [1/5] Fetching release manifest          ok
  [2/5] Downloading ...                    ok
  [3/5] Verifying SHA-256 + signature      ok
  [4/5] Extracting payload                  ok
  [5/5] Switching to 2.1.0                  ok

  Updated QWAN 2.0.0 -> 2.1.0
  Previous version kept for rollback: qwan-studio --update --rollback
```

### 3.4 Uninstall

Shows the plan before removal; with `--dry-run` no writes occur and the plan
is the entire output.

```
  QWAN uninstaller

  This will remove:
    /home/user/.local/bin/qwan
    /home/user/.local/bin/qwan-studio
    /home/user/.local/share/qwan/
    PATH blocks in /home/user/.bashrc, /home/user/.zshrc
    completions in /home/user/.local/share/qwan/completions/

  This will keep:
    /home/user/my-project/
    /home/user/.config/qwan/studio.toml

  Removed QWAN 2.0.0 from /home/user/.local
```

With `--keep-state`, the keep list includes `${XDG_STATE_HOME:-~/.local/state}/qwan`.
Non-interactive without `--yes` exits 2 with a hint (`Re-run with --yes to
confirm uninstall, or --dry-run to preview`).

### 3.5 Failure

```
  ✗ Installation failed

  error [E_CHECKSUM_MISMATCH]: SHA-256 mismatch for qwan-studio-2.0.0-linux-amd64.tar.gz
  expected  <hex>
  actual    <hex>
  hint: Re-download from https://github.com/DaniPostma/qwan/releases; the download may be corrupted.
```

Existing installations remain usable; state that explicitly on verification/
activation errors (`Your existing QWAN installation was not modified.`).

## 4. Verbosity matrix

| Mode | stdout/stderr | Banner | Steps | Colors/spinner | Final summary |
|---|---|---|---|---|---|
| Default TTY | human | yes | numbered/step spinners | yes | success card with next steps |
| `--quiet` | human | no | no | no | one line |
| `--verbose` | human | yes | step + commands/URLs/timing | yes | success card + config paths |
| Non-TTY / CI | line-oriented | yes (plain) | `==>` lines | no | plain summary |
| `--json` | JSON envelope stdout; errors/progress stderr (quiet unless verbose) | stderr only | stderr only if verbose | no | single JSON object stdout |
| `--dry-run` | plan only | yes | plan lines | yes on TTY | plan summary; exit 0 |

## 5. Accessibility and determinism

- No reliance on color alone: success/warn/error words and symbols always
  present.
- All progress lines are prefixed consistently so log scrapers can filter;
  JSON mode writes exactly one JSON document to stdout with no ANSI or other
  text on stdout.
- Locale-independent number formatting; sizes in `B/KiB/MiB/GiB` with one
  decimal above KiB.
- Network downloads never print credentials or full query strings with
  tokens; URLs printed are safe release URLs.
- Prompts (only for confirmation of destructive actions) use plain
  `Proceed? [y/N]` on stdin and default to No; non-TTY requires `--yes`.
