# A38 Report — Uninstaller / Cleanup

Owned paths written: `scripts/uninstall/uninstall.sh`,
`cli/src/commands/uninstall/**`, and this report. No other paths were modified
and no git command was run.

## What shipped

| File | Purpose |
|------|---------|
| `scripts/uninstall/uninstall.sh` | Bash launcher: validates Python >= 3.10, locates the `commands.uninstall` module (source checkout or installed prefix), sets `PYTHONPATH`, and `exec`s `python -m commands.uninstall "$@"`. Supports `QWAN_PYTHON`, `QWAN_CLI_SRC`, `QWAN_UNINSTALL_MODULE`. |
| `cli/src/commands/uninstall/__init__.py` | Public API exports (`run_uninstall`, `main`, `build_plan`, `execute_plan`, `build_report`, `compute_leftovers`, `write_report_json`, `register_parser`, models/constants). |
| `cli/src/commands/uninstall/__main__.py` | `python -m commands.uninstall` entry point. |
| `cli/src/commands/uninstall/cli.py` | argparse CLI, confirmation prompt, non-interactive guard, dry-run, JSON/report output, exit codes, `register_parser()` for integrator wiring, and `run_uninstall(argv, env=..., stdin=..., stdout=..., stderr=...)` for embedding. |
| `cli/src/commands/uninstall/models.py` | Dataclasses: `Action`, `PreservedItem`, `Leftover`, `ManifestInfo`, `UninstallPlan`. |
| `cli/src/commands/uninstall/safety.py` | Path normalisation, containment checks, safe prefix/directory validation, protected artifact predicates, symlink-safe tree walking/sizing, human sizes. |
| `cli/src/commands/uninstall/shell_snippets.py` | Marker-block parser/remover for shell profiles and atomic text rewrite preserving mode/ownership; unbalanced markers are never guessed at. |
| `cli/src/commands/uninstall/manifest.py` | Manifest discovery and tolerant parsing for multiple schema aliases; canonical schema documented in the module docstring. |
| `cli/src/commands/uninstall/discovery.py` | Combines manifests with known install/config/state/cache/completion/shell locations into a deduplicated, sized, safety-filtered plan. |
| `cli/src/commands/uninstall/execute.py` | Defensive execution: missing paths reported, per-action errors isolated, symlinks unlinked (never followed), protected/unowned files preserved, partial directories reported. |
| `cli/src/commands/uninstall/report.py` | Leftover sweep, JSON report schema `qwan.uninstall-report/1`, atomic report writer, plain-text plan/result rendering. |

All code is Python 3.10+ standard library only (no Rich/Textual dependency, so
the uninstaller still runs when the CLI runtime dependencies are gone). No TODO
stubs or placeholder handlers.

## Behavior

### CLI

```sh
scripts/uninstall/uninstall.sh --dry-run                 # preview plan + sizes, no writes
scripts/uninstall/uninstall.sh                           # interactive confirmation
scripts/uninstall/uninstall.sh --yes                     # non-interactive uninstall
scripts/uninstall/uninstall.sh --purge-config --yes      # also remove config
scripts/uninstall/uninstall.sh --dry-run --json --report /tmp/uninstall.json
```

Options: `--dry-run/-n`, `--yes/-y`, `--force/-f`, `--keep-config` (default),
`--purge-config`, `--json`, `--report PATH`, `--manifest PATH` (repeatable),
`--prefix DIR` (repeatable), `--rc-file PATH` (repeatable), `--quiet/-q`,
`--version`.

- **Config default is KEEP.** User config (`$XDG_CONFIG_HOME/qwan`, default
  `~/.config/qwan`; overridable with `QWAN_CONFIG_DIR`) is preserved and
  reported as a leftover with its size unless `--purge-config` is passed.
  `--keep-config` and `--purge-config` are mutually exclusive.
- **State/cache/data are always removed** when present: state
  (`$XDG_STATE_HOME/qwan` and `~/.local/state/qwan`), cache
  (`$XDG_CACHE_HOME/qwan` and `~/.cache/qwan`), data/install data
  (`$XDG_DATA_HOME/qwan` and `~/.local/share/qwan`). Env overrides
  `QWAN_STATE_DIR`, `QWAN_CACHE_DIR`, `QWAN_DATA_DIR`, `QWAN_PREFIX` are
  honoured.
- **Confirmation:** interactive `y/yes` on a TTY; non-TTY sessions require
  `--yes`/`--force` and abort with exit code 2 instead of hanging. `--force`
  also skips confirmation and allows removing extra non-protected files inside
  QWAN-named manifest directories.
- **Dry-run** executes the same planner and a no-write execution pass (so shell
  block counts and statuses are accurate), prints every planned removal/edit
  with size, and reports what would remain.
- **Sizes** are computed recursively without following symlinks; directories
  report removable bytes excluding preserved/protected entries. Dry-run reports
  planned bytes; real runs report bytes actually freed.
- **Exit codes:** `0` clean/dry-run planned, `1` partial/errors, `2`
  usage/aborted/declined/non-interactive without `--yes`, `130` interrupt.

### Discovery

1. **Install manifests** are searched at explicit `--manifest` paths, then
   `$QWAN_MANIFEST`, `<prefix>/share/qwan/install-manifest.json`,
   `<prefix>/lib/qwan{, -cli}/...`, data dir, state dir, and
   `~/.config/qwan`, using names `install-manifest.json`, `manifest.json`,
   `installed-files.json`, `install.json`. Canonical schema
   (`qwan.install-manifest/1`) is in `manifest.py`; aliases such as
   `installed_files`/`owned_files`/`entries`, `dirs`/`created_dirs`,
   `completions`, `config_files`, `shell_rc_blocks`/`path_snippets`, `paths`,
   and `config_dir`/`state_dir`/`cache_dir`/`data_dir` are accepted. Relative
   paths resolve against the manifest `prefix`. Invalid explicit manifests are
   fatal; invalid auto-discovered candidates warn and are skipped.
2. **Known install locations** under every prefix (`~/.local`, `/usr/local`,
   plus `QWAN_PREFIX`, `--prefix`, manifest prefixes): `bin/qwan`,
   `bin/qwan-compile`, `bin/qwan-run`, `bin/qwan-uninstall`,
   `lib/libqwan.a`, `lib/pkgconfig/qwan.pc`, `lib/cmake/qwan`,
   `include/qbin`, `share/qwan`, `lib/qwan`, `lib/qwan-cli`,
   `share/doc/qwan`, man pages `share/man/man1/qwan*.1`, and Python
   `site-packages/qwan_cli*` / `qwan_cli-*.dist-info` / `*.egg-info`.
3. **Completions:** bash (`bash-completion/completions/qwan`,
   `bash_completion.d/qwan`), zsh (`_qwan` in `~/.zsh/completions`,
   `~/.zfunc`, XDG `zsh/site-functions`, prefix `share/zsh/site-functions`),
   fish (`qwan.fish` under XDG/legacy config completions and vendor
   completions), plus fish drop-in `conf.d/qwan.fish`.
4. **Shell PATH/snippets:** `~/.bashrc`, `~/.bash_profile`, `~/.bash_login`,
   `~/.bash_aliases`, `~/.profile`, `~/.zshrc`, `~/.zprofile`, `~/.zshenv`,
   fish `config.fish`. Only blocks bounded by paired QWAN markers are removed:
   canonical `# >>> qwan >>>` / `# <<< qwan <<<` plus tagged variants (`init`,
   `initialize`, `path`, `shell`, `completions`), and manifest-declared marker
   pairs. Unbalanced markers are left untouched, warned about, and reported as
   leftovers. Removal is atomic (`mkstemp` + `fsync` + `os.replace`) and
   preserves file mode/ownership.

### Safety — never deletes user project/model files

- Protected directories/names are never removed: `models`, `dataset`,
  `datasets`, `projects`, `workspace`, `drafts`, `checkpoints`, `user_data`,
  `.git`; protected extensions/patterns include `.qbin*`, `.qstate`,
  `.qstate.weights`, `.qms`, `.gguf`, `.safetensors`, `.pt`, `.pth`, `.onnx`,
  `.ckpt`, `.weights`, `chat history`, `the-vault.md`. These checks apply
  inside recursive directory removal as well as file actions.
- The source repository root, current working directory root, `$HOME`, `/`,
  protected-named prefixes, and prefixes that contain the home/cwd/repo are
  refused. Paths outside recognised QWAN product locations are preserved with
  a warning even if a manifest lists them. Prefixes inside `$HOME` are only
  accepted for `~/.local` and below, or a QWAN-named leaf directory.
- Manifest files/prefixes must resolve to recognised product paths (product
  dirs, `qwan`-named basenames, `site-packages/qwan_cli*`, config/state/cache/
  data dirs, or safe system completion/profile locations).
- Dedicated product directories (`share/qwan`, `lib/qwan`, state, cache, data,
  purged config) remove non-protected contents; arbitrary manifest directories
  remove only manifest-listed paths unless `--force` and the directory is
  QWAN-named (`~/.local/bin` is never wholesale removed). Unowned files are
  preserved and reported. Symlinks are unlinked, never followed.
- Every preserved/refused path is surfaced in the plan, warnings, preserved
  list, leftover report, and JSON.

### Leftover report and JSON

`--json` prints one JSON object to stdout (prompts go to stderr); `--report
PATH` atomically writes the same object. Schema `qwan.uninstall-report/1`
includes status (`planned|completed|partial|aborted|error`), dry-run/confirmed/
force/keep-config flags, paths/prefixes/manifests, `summary` (counts, planned/
freed bytes, preserved/leftover/error counts), `actions[]` (path, kind,
category, reason, sources, planned size, bytes freed, status), `preserved[]`,
`leftovers[]` (path, kind, category, size, reason), `warnings`, `errors`,
`notes`, and `shell.profiles` block details. Leftovers cover kept config,
protected/unowned files inside product dirs, failed/partial removals, remaining
manifests, remaining completion/install paths, and remaining shell marker
blocks/unbalanced markers.

### Launcher details

`uninstall.sh` never performs deletion itself; it only resolves Python and the
module. Candidate `PYTHONPATH` entries: `QWAN_CLI_SRC`, `<repo>/cli/src`,
`<repo>/lib/qwan/cli/src`, `<repo>/lib/qwan/src`, and sibling prefix layouts;
then uses an already-importable module (e.g. installed package). Missing Python
3.10+ exits 127; unresolved module exits 2 with instructions.

## Integration handoff

- **Integrator / A44:** wire `qwan uninstall` to
  `commands.uninstall.register_parser(subparsers)` or
  `commands.uninstall.run_uninstall(argv)`; package discovery must expose
  `commands.uninstall` under `cli/src` (namespace parent package works without
  `commands/__init__.py`). `python -m commands.uninstall` also works from a
  checkout with `PYTHONPATH=cli/src`.
- **A35 (install scripts):** emit the canonical manifest at
  `<prefix>/share/qwan/install-manifest.json` with absolute or prefix-relative
  `files`/`directories`, marker `shell_rc_blocks` for PATH edits using
  `# >>> qwan >>>` / `# <<< qwan <<<`, and optional `config_dir`/`state_dir`/
  `cache_dir`/`data_dir`. Install completions at one of the recognised paths;
  keep PATH/PYTHONPATH edits inside marker blocks so removal is safe.
- **A36 (packaging):** if wheel installs `qwan_cli` into site-packages, the
  uninstaller discovers `qwan_cli` / `qwan_cli-*.dist-info`; if the install
  script copies `cli/src` under `lib/qwan/...`, keep it inside that product
  dir.
- **A37 (platform):** paths mirror XDG conventions and `QWAN_*` env overrides;
  no platform module import is required, so uninstall works standalone.

## Open items / notes

- `docs/spec/cli-stack.md` and the A23/A35/A36 modules were not present in the
  tree during this pass; path/manifest/flag conventions above are the contract
  A35/A36/integrator should meet (or reconcile via A44).
- Config default is keep; `--purge-config` is explicit. Repository-local
  `.qwan/` workspaces/drafts are **not** discovered or deleted (they are user
  project state), and `~/.qwan` is only touched if an install manifest
  explicitly lists allowed QWAN paths there.
- No external AI/model/network calls exist in any uninstaller file.
- Files were verified by inspection only. No build, compile, test, lint, or
  git command was run. A static syntax parse (`ast.parse` on Python files and
  `bash -n` on the launcher) was performed earlier in the pass; no uninstaller
  code path was executed against real installs.
