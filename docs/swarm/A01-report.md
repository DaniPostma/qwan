# A01 (Architect / Spec) — Run 2 Report

## Scope and verification

Run 2 A01 published the complete normative CLI specification set for the
QWAN `qwan` product under `docs/spec/cli-*.md`.

All work was limited to `docs/spec/cli-*.md` and this report. Verification was
by manual inspection and cross-reference only. **No compile, build, run, test,
check, lint, or git command was executed by A01.**

## Locked stack and constraints

- Python `>= 3.10`; packaging via `setuptools` and `pyproject.toml`.
- `textual>=1.0,<4.0` and `rich>=13.7,<15.0` are optional runtime UI layers,
  imported lazily; raw/plain/JSON paths never require them.
- `tomllib` on Python 3.11+; conditional `tomli` on Python 3.10; restricted
  stdlib TOML subset fallback for QWAN config.
- Console entry points: `qwan` and `qwan-tui`, plus `python -m qwan_cli`.
- No network/registry services, no external AI/model APIs, no argparse/Click/
  Typer dependency; all persistent writes are atomic.
- Repo layout rooted at `cli/src/qwan_cli/` with packages `core`, `config`,
  `platform`, `cli`, `output`, `tui`, `backends`, `commands`, `views`,
  `plugins`, `completions`, `data`, and `testing`, plus `cli/tests`.

## Shipped files

| File | Contents |
|---|---|
| `docs/spec/cli-stack.md` | Stack lock, allowed dependencies, Python version floors, packaging/entry points, package layout, lazy import tiers, fallback tiers, performance budgets (unmeasured targets), testing/release workflow, and verification rules. |
| `docs/spec/cli-commands.md` | Invocation grammar, 24 top-level commands with aliases/groups/TUI modes, global flags and conflicts, exit codes 0–14 plus `128+N`, target resolution, per-command flags/arguments/output/exit contracts, TUI handoff table, and per-command JSON shapes. |
| `docs/spec/cli-output.md` | Human/plain/JSON mode contracts, single-result envelope, NDJSON event stream, plain TSV/key-value rules, color/tier/environment resolution, error/diagnostic rendering, verbosity/logging, deterministic ordering and path/byte formatting, accessibility, and reduced motion. |
| `docs/spec/cli-precedence.md` | Full precedence chain (flags > env > project-local > project > user > system > defaults), path resolution by source, platform config/data/state/cache paths on Linux/macOS/Windows with `QWAN_*` overrides, project root discovery, all `QWAN_*` variables, config schema/defaults/validation, profiles, `explain` provenance, and `config` write semantics. |
| `docs/spec/cli-theme.md` | Dark/light/high-contrast/mono palettes with hex/256/16-color mappings, semantic tokens, icon/glyph sets and ASCII replacements, motion/easing durations and reduced-motion policy, all component specifications, five screen mockups (studio home, doctor, train, inspect, chat), responsive breakpoints, and theme contract for implementers. |
| `docs/spec/cli-keybinds.md` | Canonical key notation, resolution layers, global bindings, protected keys, `Ctrl-C` semantics, screen navigation chords, default-mode bindings, vim Normal/Insert/Visual/command-line bindings, non-vim fallback matrix, focus model, mouse behavior, help overlay, keymap config schema/validation, and action catalog. |
| `docs/spec/cli-plugins.md` | Plugin model/trust boundary, package layout and discovery order, `qwan-plugin/1` TOML manifest and permissions, deterministic content digest, trust-store schema, public API major 1, gated services, provider protocols, lazy guarded loading/rollback/stdout capture, isolated `doctor` child, full `qwan plugins` command family, TUI plugin manager contract, and plugin error codes. |
| `docs/spec/cli-layout.md` | Authoritative repository tree, dependency/import rules, A02–A45 CLI ownership map by package/file role, shared contracts and dataclasses, data schemas, implementation waves, and integrator checks. Supersedes older provisional CLI folder claims; A44 to reconcile ledger/claims. |

## Key decisions

- **Stack:** Python `>=3.10` + Textual + Rich, with a stdlib plain/fallback
  path that must work when Rich/Textual are unavailable.
- **Exit codes:** 0 ok, 1 failed, 2 usage, 3 config, 4 not found, 5 conflict,
  6 permission, 7 backend, 8 integrity, 9 cancelled, 10 transport, 11 partial,
  12 TUI unavailable, 13 reserved, 14 platform; signals use `128+N`. Error
  codes follow `E_*` except backend-native diagnostic codes preserved in
  diagnostics where specified.
- **Config:** explicit flag > env > project-local `qwan.local.toml` > project
  `qwan.toml` > user > system > defaults; profiles overlay each layer; project
  discovery stops at nearest `qwan.toml` or `.git`.
- **Palette:** QWAN dark base tokens (`#080c12` canvas, `#57e3c2` accent, etc.)
  with theme variants and 256/16-color fallbacks; ASCII and reduced-motion
  policies are normative.
- **Keybinds:** default mode uses arrows; vim mode adds `j/k/h/l`, `gg/G`,
  visual mode, and `:` command mode; `Ctrl-K` opens the palette in both modes;
  protected keys cannot be remapped or unbound; `Ctrl-B` remains the global
  sidebar toggle in both profiles and vim page-up uses `Ctrl-U`/`PageUp`.
- **Plugins:** declarative `qwan-plugin/1` manifest, API major 1, deterministic
  tree digest bound to exact id/digest/permission set, lazy guarded
  in-process loading after explicit user trust, no network registry, and an
  isolated child process for `plugins doctor`. `plugins disable` sets
  `enabled=false` while retaining the trust record; changed digest/permissions
  yield `E_PLUGIN_UNTRUSTED` (exit 8). Plugin runtime errors map to
  `E_PLUGIN_HANDLER` (exit 1), permission failures to `E_PLUGIN_PERMISSION`
  (exit 6), and invalid/disabled/untrusted/conflict cases to exit 8.
- **Init safety:** `init --force` may initialize an existing non-empty
  non-QWAN directory but never overwrites existing files; already-initialized
  `qwan.toml` remains exit 5.
- **Ownership:** A02–A45 map to feature-role packages/files in
  `cli-layout.md`; older provisional `design/`, `shell/`, `studio/`, and
  top-level `commands/` CLI folder claims are superseded for CLI and are noted
  for A44 to reconcile in the coordination ledger.

## Open / integration notes

- Performance budgets in `cli-stack.md` are design targets and have not been
  measured (no execution was permitted).
- Native compiler/runtime/trainer/inspector/doctor/bench backend implementation
  must conform to `cli-layout.md` §4.6; capability gaps must return
  `E_BACKEND_UNSUPPORTED` (exit 7) rather than fabricate results.
- The visibility of the keymap screen action examples in mockups was aligned
  with global/default keybinding contracts; screen-specific action ids and
  config override validation are defined in `cli-keybinds.md` §9.
- A44 should reconcile the CLI ownership map and provisional claims in
  `docs/swarm/coordination.md` / `claims.md`; A01 did not edit those files.
- Final integrator validation remains future work outside the swarm rules:
  import-without-Rich/Textual checks, fixture-driven plain/JSON/ASCII runs,
  TTY/TUI behavior, plugin trust/isolation checks, and performance
  measurements.
