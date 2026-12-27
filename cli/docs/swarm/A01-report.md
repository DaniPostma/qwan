# A01 Report — Installer Spec, Global Shims, PATH, Completions

**Owner:** A01  
**Status:** complete  
**Owned paths:** `cli/docs/spec/installer-*.md`, `cli/scripts/install/shim/`, `cli/src/studio/entry/`, `cli/docs/swarm/claims.md` (A01 line), `cli/docs/swarm/A01-report.md`

## Summary

Completed the installer and global-command specification plus authoring-only
implementation assets for **both** global commands:

- **`qwan`** — primary full CLI (`python -m qwan_cli`), with `--help`,
  `--version`, `doctor`, `update`, `uninstall`, and all existing CLI
  subcommands/aliases.
- **`qwan-studio`** — full-screen Studio entrypoint (`python -m studio.entry`),
  supporting `--project`/positional project, `--version`, `--help`,
  `--doctor`, `--update`, `--uninstall`, JSON/plain fallbacks, and hidden
  completion callback.

The documented one-liner now sources the GitHub repository script:

```sh
curl -fsSL https://raw.githubusercontent.com/DaniPostma/qwan/main/cli/scripts/install/install.sh | sh
```

Release artifacts resolve from GitHub Releases
(`https://github.com/DaniPostma/qwan/releases`). The UX spec defines a
brew/rustup-style banner, numbered/phase progress, verification lines, success
card with next steps for both commands, quiet/CI/JSON modes, and ASCII/TTY
fallbacks.

No build, compile, run, test, check, or lint command was executed for these
deliverables. No third-party AI was used. No files outside `cli/` were touched.

## Specification deliverables (`cli/docs/spec/`)

| File | Contents |
|---|---|
| `installer-spec.md` | Master contract, document map, layout/PATH/artifact/platform/curl/completions/entrypoint summaries, idempotency + no-compile rules, global `qwan` + `qwan-studio` coverage. |
| `installer-layout.md` | Prefix resolution, `<prefix>/bin/{qwan,qwan-studio}`, immutable version payloads, atomic `current`, XDG/Windows dirs, `install.json` schema, permissions, ownership boundaries, source fallback. |
| `installer-path.md` | Preferred bin probe, bash/zsh/fish/PowerShell rc targets, marker blocks `# >>> qwan-studio >>>`, idempotent replacement/removal algorithm, conflict handling, current-session activation, `--no-path`. |
| `installer-artifacts.md` | Prebuilt tarball naming/layout containing both shim sets and both completion sets, deterministic archive rules, release manifest, sidecars, staging/extraction, provenance, strict no-compile rule. |
| `installer-security.md` | Mandatory SHA-256 verification, detached OpenPGP signature with pinned fingerprint, key cache/temp GNUPGHOME, failure modes, explicit bypass policy (`--no-signature`, dev `--insecure` never skips SHA-256), path traversal/archive-bomb guards, rollback and doctor checks. |
| `installer-lifecycle.md` | Fresh install, idempotent rerun, upgrade/downgrade/repair/rollback/uninstall, lock protocol, atomic ordering + pending reconciliation, retentions, dry-run contract, signals. |
| `installer-platforms.md` | Linux glibc/musl, macOS Intel/Apple Silicon, WSL2, Windows tier 2 PowerShell/cmd, FreeBSD tier 2, detection logic, Rosetta/WSL/macOS notes, required tools, unsupported-target exit 14. |
| `installer-curl-sh.md` | GitHub raw `curl -fsSL ... | sh` flow, all flags/env vars, install/update/rollback/repair/uninstall flows, progress UX summary, exit codes, safety properties. |
| `installer-completions.md` | Static completion scripts for both `qwan` and `qwan-studio` across bash/zsh/fish/PowerShell, callback protocols (`qwan completions __complete` vs `qwan-studio __complete`), TSV format, candidate rules, destinations, activation snippets, idempotency, uninstall, doctor. |
| `installer-entrypoint.md` | Shim files and markers, POSIX/PowerShell/cmd payload+Python resolution, Python 3.10+ enforcement, `qwan` route table, `qwan-studio` parser/routes/TUI launch, lifecycle bridge, JSON envelopes, env vars, module entry. |
| `installer-ux.md` | Brew/rustup-style visual and behavioral spec: color/glyph policy, install/rerun/upgrade/uninstall/failure screens, verbosity matrix, accessibility/determinism rules. |

## Shim/PATH/completion deliverables (`cli/scripts/install/shim/`)

- POSIX shims: `qwan`, `qwan-studio` — portable symlink resolution, payload
  discovery (`QWAN_CLI_SRC`, `QWAN_HOME`, installed `current` layout, source
  checkout), Python selection (`QWAN_STUDIO_PYTHON`/`QWAN_PYTHON`, bundled
  venv, `python3`/`python`), version check, vendor path, `exec` with preserved
  signals/exit codes, markers `QWAN_SHIM`/`QWAN_STUDIO_SHIM`.
- PowerShell shims: `qwan.ps1`, `qwan-studio.ps1` — same resolution and
  version enforcement with `$LASTEXITCODE` propagation.
- Windows wrappers: `qwan.cmd`, `qwan-studio.cmd` — bundled runtime / `py -3`
  / `python3` / `python` / PowerShell delegation.
- PATH helpers: `path.sh`, `path.fish`, `path.ps1` — idempotent marked block
  install/remove/check/print/dry-run for bash/zsh/fish/PowerShell exposing
  `<prefix>/bin` and both commands; sourceable activation helpers.
- Completions: static `qwan.bash`, `_qwan`, `qwan.fish`, `qwan.ps1` and
  `qwan-studio.bash`, `_qwan-studio`, `qwan-studio.fish`,
  `qwan-studio.ps1`, plus `completions/install-completions.sh` (install/remove
  both commands per shell, dry-run, skips non-QWAN-managed user files).
- `README.md` documents assets, manual source-checkout usage, and env vars.

## Entrypoint deliverables (`cli/src/studio/entry/`)

- Existing stdlib-only entrypoint package extended for the global-command
  contract:
  - `doctor.py` now checks all eight completion files for both commands,
    probes both `qwan` and `qwan-studio` on PATH, and adds
    `QWAN_PREFIX`/fish/PowerShell completion locations.
  - `completions.py` now exports CLI completion filenames and combined
    per-shell filename pairs alongside the Studio generators/callback.
  - `README.md` documents routes, modules, global `qwan` relationship, and
    spec links.
- Existing parser/TUI/lifecycle bridge already provides full-screen TUI
  launch, `--project`/positional project resolution, `--version`, `--help`,
  `--doctor`, `--update`, `--uninstall`, JSON/plain fallbacks, and route
  conflict diagnostics; verified by inspection only.

## Integration notes for other agents

- **A02 (`install.sh`)**: use the GitHub raw URL and GitHub Releases defaults
  from `installer-curl-sh.md`; install both `qwan` and `qwan-studio` shims
  atomically; install both completion sets; call `path.sh`-equivalent marker
  logic; write `install.json` with `shims` object; follow `installer-ux.md`.
- **A04 packaging**: artifact root must include `qwan`, `qwan.ps1`, `qwan.cmd`,
  `qwan-studio`, `qwan-studio.ps1`, `qwan-studio.cmd`, both completion sets,
  `VERSION`, `manifest.json` with `commands: ["qwan","qwan-studio"]`.
- **A05 lifecycle/update/uninstall**: remove both shims, both completion sets,
  marked PATH blocks from both commands, and state per `--keep-state`; surface
  doctor checks for both commands.
- **A03/A06**: the existing `studio.entry` files were extended in place; no
  contract-breaking parser changes were made. `qwan --doctor`/`qwan update`/
  `qwan uninstall` remain the primary CLI paths and are used by lifecycle
  fallbacks.

## Known limitations / follow-ups

- Per the run rules, no installer script was executed and no Python syntax or
  shellcheck run was performed; release validation must run these assets in a
  real environment.
- `cli/scripts/install/install.sh` itself is not created here (owned by A02);
  this run delivers the spec, shim assets, and entrypoint only.
- Windows PowerShell/cmd shims are authored by inspection and need validation
  on Windows/PowerShell 5+/7 in a later QA run.

## Run commit trace (A01, this consolidated run)

Commits prefixed `A01:` cover claim, master spec, every companion spec
(layout, PATH, artifacts, security, lifecycle, platforms, curl-sh,
completions, entrypoint, UX), both POSIX shims, PowerShell shims, cmd
wrappers, all three PATH helpers, all eight completion scripts, completion
installer, shim README, entry doctor/completions updates, entry README, this
report, and claim completion.
