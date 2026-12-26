# QWAN CLI — Precedence, Environment, and Config Locations

Status: **normative** for Run 2. Owner: A01. Complemented by `cli-output.md`
(rendering resolution) and `cli-commands.md` (`config` command behavior).

---

## 1. Precedence chain

For every configurable value, the effective value is chosen by this chain,
highest priority first:

```text
1. Command-line flags
2. Environment variables (QWAN_* and standard terminal/CI variables)
3. Project-local config      <project root>/qwan.local.toml
4. Project config            <project root>/qwan.toml
5. User config               platform user config path (Section 3)
6. System config             platform system config path (Section 3)
7. Built-in defaults
```

The user's required chain (`flags > env > project config > user config >
system config > defaults`) is preserved; `qwan.local.toml` is an explicit
higher sub-layer **inside the project layer** for machine-specific overrides
(it is intended to be gitignored). There are no other implicit layers: no
shell-profile parsing, no `.env` loading, no environment-variable expansion
inside TOML, no hidden parent-directory configs beyond project-root discovery,
and no remote config.

Within the environment layer, specific standard variables are ordered as
documented in `cli-output.md` §5 (for color: `NO_COLOR` beats `FORCE_COLOR`;
for color-capability `TERM=dumb` beats config when no explicit flag/FORCE_COLOR
is present).

### 1.1 Merge semantics

- **Maps/tables:** deep-merged key by key. A higher-priority table does not
  erase unrelated keys in a lower-priority table.
- **Scalars:** replaced wholesale.
- **Arrays:** replaced wholesale (never concatenated or deduplicated), except
  `plugins.paths` discovery, where `QWAN_PLUGIN_PATH` replaces the config list
  and `--plugin-dir` appends higher-priority directories (Section 6).
- **Absent keys:** inherit from the next lower layer.
- **Removing defaults:** TOML has no `null`; use `qwan config unset KEY` in a
  layer to delete the key, or set an explicit neutral value (`""` for "no
  path", `0` for auto where the schema defines it, `false` for a boolean).
- **`profiles` and `defaults`:** `profiles` exists only in files and is
  expanded/removed before the final effective view; `defaults.profile` is
  itself a normal config value resolved by the chain below (used only to pick
  the active profile when no flag/env selects one).
- **Unknown keys:** any key not in the schema and not prefixed `x-`/`x_` is a
  config error (exit 3, `E_CONFIG_INVALID`) in every layer, including files
  that are shadowed. Typos never fail silently. Keys starting with `x-` or
  `x_` are extension metadata: ignored by core, preserved by `config set`/
  `unset` writes, and allowed at any table depth.
- **Type errors:** a value of the wrong TOML type, out of range, or not in an
  enum is exit 3 (`E_CONFIG_INVALID`) with the file path, key path, and
  source layer. No coercion except the explicit environment/flag parsing rules.

### 1.2 Profiles

Profiles are named overlays stored in the same file under
`[profiles.<name>.<section>]` (or `[profiles.<name>]` followed by standard
tables). They never create a new config file.

**Selecting the active profile** (first match):

1. `--profile NAME`
2. `QWAN_PROFILE`
3. `defaults.profile` resolved from base config files (system → user →
   project → project-local, last present wins; profile overlays do not change
   which profile is selected)
4. no profile

`--no-profile` or `QWAN_NO_PROFILE=1` forces "no profile" (overrides
`defaults.profile`; `--profile` + `--no-profile` is a flag conflict, exit 2;
`QWAN_PROFILE` + `QWAN_NO_PROFILE=1` at env level is a config/env error,
exit 3 unless a flag resolves it by being higher priority). A selected
profile that is not defined in any loaded file is exit 3
(`E_PROFILE_NOT_FOUND`).

**Layer expansion order:** for each loaded file (system, user, project,
project-local), form a layer view:

```text
layer_view = deep_merge(layer_base_without_profiles_and_defaults_profile_untouched, layer.profiles[active])
```

i.e. the profile table's sections overlay that file's base sections
(tables merge, scalars/arrays replace). Then merge layer views by the normal
chain: project-local > project > user > system > built-in defaults. A
profile overlay in a **lower** layer never overrides a base key in a **higher**
layer: project base beats user profile, as required by layer precedence.

From highest to lowest the full effective order is therefore:

```text
flags > env > project-local profile > project-local base
      > project profile > project base
      > user profile > user base
      > system profile > system base
      > built-in defaults
```

**Writing profiles:** `qwan config set KEY VALUE --profile NAME` and
`qwan config unset KEY --profile NAME` edit
`[profiles.<name>.<section>]`. Without `--profile`, they edit the base
section even if a profile is currently active (an ambient `QWAN_PROFILE` or
`defaults.profile` never redirects writes). A global `--profile` passed to
`config set`/`unset` is the target profile, not merely a read selector.
`qwan config profile use NAME [--scope user|project]` sets `defaults.profile`
in the chosen layer and requires the profile to exist in the merged stack or
that layer. Profiles are validated even when inactive: all profile tables
must satisfy the schema.

Example (`qwan.toml`):

```toml
defaults.profile = "dev"

[project]
name = "assistant"
spec = "model.qms"

[compile]
quantization = "fp32"
threads = 0

[profiles.dev.compile]
quantization = "int8"
threads = 4

[profiles.dev.output]
color = "always"
```

`qwan --profile dev compile` compiles with `int8`, 4 threads, and forced color
unless a flag/env overrides those keys.

---

## 2. Resolution algorithm

```text
effective(key) =
  flag value                                  if the flag maps to key
  else env value                              if a documented QWAN_/standard env maps to key
  else project-local layer_view[key]          if present
  else project layer_view[key]                if present
  else user layer_view[key]                   if present
  else system layer_view[key]                 if present
  else built-in default[key]
```

- The source of each effective key is tracked in metadata (`source.type` ∈
  `flag | env | project-local | project | user | system | default`, plus
  `path`/`env_name`/`profile` when applicable). `qwan config explain KEY`
  prints this provenance and all shadowed candidates (`cli-commands.md`
  §11.3).
- Loading is **strict and eager for all four config files** (even if a higher
  layer overrides a key, the lower file is still parsed/validated and errors
  remain errors unless the higher-precedence `--config`/`--no-config` excludes
  that layer entirely).
- Config files are data only: TOML parsed by `tomllib` (3.11+), `tomli`
  (3.10 with dependency), or the restricted fallback reader for the QWAN
  schema subset. No code execution, includes, env interpolation, or anchors.
  `~` at the start of a path value is expanded to the user's home directory;
  `$VAR` inside TOML is literal text. Config paths must not contain NUL; a
  non-UTF-8 file is a config error.
- Option files > 1 MiB are rejected (`E_CONFIG_TOO_LARGE`, exit 3).
- Duplicate keys/tables in a TOML file are parse errors (exit 3). File
  permissions are not silently "fixed"; an unreadable user/system file is
  exit 3 (`E_CONFIG_UNREADABLE` wrapping the OS error class), even when the
  user can fix permissions, because config failures share the config class.
- CLI flags that are not command options never appear in config (`--json`,
  `--plain`, `--yes`, `--no-input`, `--tui`, `--no-tui`, `--no-plugins`,
  `--plugin-dir`, `--cwd`, `--debug`, `--fix`, etc.). Flags map to config
  keys only where `cli-commands.md` says so (color, width, theme, profile,
  project, config, verbosity, timing, offline; command flags map to
  `compile.*`, `train.*`, etc.).

### 2.1 Path resolution by source

| Source | Relative path values resolve against |
|---|---|
| Config file (project / project-local / user / system) | Directory containing that config file (project configs live at the project root, so this is the project root). `~` expanded for all. |
| Environment variable (path-valued) | Current working directory after `--cwd`. `~` expanded for user convenience. |
| Command-line path flag | Current working directory after `--cwd`, except flags whose contract in `cli-commands.md` explicitly says "relative to project root" (`--out` for `compile`/`train`, `--checkpoint-dir`, `--assets`), and `--profile`/key names which are not paths. |
| Built-in defaults | Project root when the value is a project artifact path; otherwise QWAN platform dirs. |

Normalized absolute paths are stored internally and emitted in JSON/plain.
Human output may shorten paths under `$HOME` to `~/...` for display only.

---

## 3. Config file locations

Project files (all platforms, at the discovered project root):

```text
<project>/qwan.toml          committed project config
<project>/qwan.local.toml    optional machine-local overlay (higher, gitignore recommended)
```

User and system config files:

| Platform | System config | User config |
|---|---|---|
| Linux | `/etc/qwan/config.toml`; then (lower) each `$XDG_CONFIG_DIRS` dir in listed order → `<dir>/qwan/config.toml`. If `XDG_CONFIG_DIRS` unset, `/etc/qwan/config.toml` only. | `$XDG_CONFIG_HOME/qwan/config.toml`, default `~/.config/qwan/config.toml` |
| macOS | `/Library/Application Support/QWAN/config.toml` | `~/Library/Application Support/QWAN/config.toml` |
| Windows | `%PROGRAMDATA%\QWAN\config.toml` | `%APPDATA%\QWAN\config.toml` |

- Linux system layer merge order (highest to lowest within the system layer):
  `/etc/qwan/config.toml`, then `$XDG_CONFIG_DIRS` entries first-to-last. If
  `XDG_CONFIG_DIRS` includes `/etc/xdg`, `<dir>/qwan/config.toml` is that
  entry; it never duplicates `/etc/qwan/config.toml` (different path).
- `XDG_*` variables only apply on Linux/BSD; empty or relative values are
  ignored per the XDG spec, falling back to the default path. Paths are
  absolute. On macOS/Windows, `XDG_*` are ignored.
- Windows uses `%PROGRAMDATA%` (default `C:\ProgramData`),
  `%APPDATA%` (default `%USERPROFILE%\AppData\Roaming`), and
  `%LOCALAPPDATA%` (default `%USERPROFILE%\AppData\Local`) when set; the CLI
  uses the OS environment (case-insensitive names).
- macOS user paths use the literal directory `QWAN` under
  `~/Library/Application Support`; bundle identifier style names are not used.
- Explicit selection:
  - `--config PATH` or `QWAN_CONFIG=PATH`: load **only** this file as the
    sole config file layer; project-local, project, user, and system files are
    all skipped, but the file still sits below env and flags and above
    defaults. Missing path → exit 4 (`E_CONFIG_NOT_FOUND`); invalid
    TOML/schema → exit 3. Project root discovery still runs for
    paths/artifacts.
  - `--no-config` or `QWAN_NO_CONFIG=1`: skip all config file layers. A flag
    `--no-config` beats `QWAN_CONFIG`; missing/unparseable config is never
    read. Env and flags still apply. `--config` + `--no-config` flags conflict
    (exit 2).
  - `--config` and `QWAN_CONFIG` both given: flag wins (the env path is not
    read). `--no-config` (flag) + `QWAN_CONFIG`: flag wins.
- Empty config files are valid (no overrides). Directories at config file
  paths are config errors (exit 3).
- User/system config files are created only by `qwan config set/unset/edit`
  or an explicit install action; read-only commands never create them.

### 3.1 Other QWAN directories

All non-config paths are QWAN-owned subdirectories, resolved by the platform
layer (A06). Project-local state lives under `<project>/.qwan/` and never
moves to user directories.

| Purpose | Linux | macOS | Windows |
|---|---|---|---|
| Data home (toolchain, plugins, completions, global artifact catalog) | `$XDG_DATA_HOME/qwan` or `~/.local/share/qwan` | `~/Library/Application Support/QWAN/data` | `%LOCALAPPDATA%\QWAN\data` |
| State home (trust store, studio UI state, logs session records, managed state) | `$XDG_STATE_HOME/qwan` or `~/.local/state/qwan` | `~/Library/Application Support/QWAN/state` | `%LOCALAPPDATA%\QWAN\state` |
| Logs | `<state>/logs` | `~/Library/Logs/QWAN` | `%LOCALAPPDATA%\QWAN\logs` |
| Cache | `$XDG_CACHE_HOME/qwan` or `~/.cache/qwan` | `~/Library/Caches/QWAN` | `%LOCALAPPDATA%\QWAN\cache` |
| Runtime (locks/sockets) | `$XDG_RUNTIME_DIR/qwan` if set, else `<state>/run` (0700) | `<state>/run` (0700) | `%LOCALAPPDATA%\QWAN\run` |
| Managed toolchain | `<data>/toolchain` | `<data>/toolchain` | `<data>\toolchain` |
| Installed plugins | `<data>/plugins` | `<data>/plugins` | `<data>\plugins` |
| Completion installs | `<data>/completions` | `<data>/completions` | `<data>\completions` |
| Global artifact catalog | `<data>/catalog.json` | `<data>/catalog.json` | `<data>\catalog.json` |
| Plugin trust store | `<state>/plugin-trust.json` (0600) | `<state>/plugin-trust.json` (0600) | `<state>\plugin-trust.json` (ACL user-only) |

Project-local directories (fixed names): `<root>/.qwan/` for
`artifacts.json`, `runs/`, `sessions/`, `checkpoints/`, `bench/`, `plugins/`,
`cache/`; `<root>/compiled/` default output; `<root>/models/` and
`<root>/data/` user-facing content. `.qwan/` is never packed.

**QWAN path overrides** (all platforms, resolved before platform defaults):

| Env var | Effect |
|---|---|
| `QWAN_CONFIG_HOME` | XDG-style parent for user config: user config becomes `$QWAN_CONFIG_HOME/qwan/config.toml` |
| `QWAN_DATA_HOME` | parent for data: data home becomes `$QWAN_DATA_HOME/qwan` |
| `QWAN_STATE_HOME` | parent for state: state home becomes `$QWAN_STATE_HOME/qwan` |
| `QWAN_CACHE_HOME` | parent for cache: cache home becomes `$QWAN_CACHE_HOME/qwan` |
| `QWAN_RUNTIME_DIR` | runtime directory becomes `$QWAN_RUNTIME_DIR/qwan` (must be absolute; created 0700) |

These override platform/XDG defaults and apply on Windows/macOS too (for
tests and portable installs); they do not override the system config path.
Relative override values are rejected with exit 3 (`E_CONFIG_ENV_INVALID`);
empty means unset.

---

## 4. Project root discovery

Project context is resolved once per invocation before config files load.
`ProjectContext = {root, initialized, marker, start}`.

1. **Explicit root:** `--project PATH` then `QWAN_PROJECT`, first present.
   - Must exist and be a directory (else exit 4 `E_PROJECT_NOT_FOUND`).
   - Canonicalized absolute path (symlinks resolved).
   - No `qwan.toml` required; `initialized=false` if absent. Commands that
     require an initialized project (`new`, `config --scope project`, project
     pack expectations, `studio` actions that need config) exit 3
     `E_NO_PROJECT` with hint `qwan init`. `qwan init` with no PATH and
     `--project DIR` initializes DIR.
2. **Upward discovery:** starting from `--cwd PATH` if given, else process
   cwd; canonicalized. Walk from start toward filesystem root:
   - At each directory `D`, if `D/qwan.toml` exists:
     - if it is a regular file (or symlink to regular file), root = `D`,
       `initialized=true`, marker=`qwan.toml`; stop.
     - if it is a directory or unreadable special file, root = `D`,
       `initialized=true`, but config loading fails with exit 3
       `E_CONFIG_INVALID` (do not continue upward).
   - Else if `D/.git` exists (directory or file for worktrees/submodules)
     and no `qwan.toml` was found at `D`: root = `D`, `initialized=false`,
     marker=`.git`; stop (never use a parent repository's `qwan.toml`).
   - Else move to `parent(D)`. At the filesystem root with no marker: root =
     starting directory, `initialized=false`, marker=null (never `/` or `C:\`
     as an implicit project unless cwd itself is the root).
3. Project config files loaded from root: `qwan.toml` (if initialized) and
   `qwan.local.toml` (if present, even when `qwan.toml` is absent, as long as
   root was fixed by steps 1–2; loading `qwan.local.toml` without `qwan.toml`
   in an uninitialized root is allowed and yields config values but
   `initialized` stays false). `.qwan/` presence alone is not a marker.
4. Commands not requiring a project (e.g. `version`, `doctor`, `install`,
   `plugins list`, `help`, `info` with no target) still compute a context for
   path defaults and provenance display; `doctor` reports whether a project
   was found/initialized as checks rather than failing.
5. Nested projects: the nearest `qwan.toml` wins. A `qwan.toml` in a
   subdirectory of an initialized project is a separate project; the CLI
   does not inherit the parent project's config. Explicit `--project` never
   ascends.
6. Symlinked working directories are resolved to their real path before
   walking; project-relative paths are emitted relative to the real root.
   A symlinked `qwan.toml` is read; its `file` diagnostics path uses the
   project-relative name.

Examples:

| Start / flags | Discovery result |
|---|---|
| `/repo/app/src` with `/repo/app/qwan.toml` and `/repo/.git` | root `/repo/app`, initialized, marker `qwan.toml` |
| `/repo/src` with only `/repo/.git` | root `/repo`, initialized=false, marker `.git`; `qwan compile` without an explicit spec fails with 3 `E_NO_PROJECT`, while an explicit spec path and defaults may allow compilation without project config; `qwan new` requires an initialized project. |
| `/tmp/work` with nothing, cwd there | root `/tmp/work`, initialized=false, marker=null |
| `--project /tmp/x` (no marker) | root `/tmp/x`, initialized=false |
| `/repo/app` with `/repo/app/qwan.toml` and `/tmp` parent irrelevant | root `/repo/app` |

---

## 5. Environment variables

### 5.1 Parsing rules

- Environment names are uppercase ASCII with underscores. On Windows lookup
  is case-insensitive (OS behavior); on POSIX exact.
- Empty string is treated as **unset** for all `QWAN_*` variables (except
  `NO_COLOR`, where non-empty presence disables color, and `FORCE_COLOR`,
  where empty is false). Set-and-empty therefore does not accidentally enable
  booleans or blank paths.
- Booleans accept `1|true|yes|on` (case-insensitive) as true and
  `0|false|no|off` as false. Any other non-empty value is exit 3
  (`E_CONFIG_ENV_INVALID`).
- Integers are base-10 ASCII with optional leading `+`/`-` where the schema
  allows; no underscores/units. Floats are plain decimal/exponent; finite
  only. Enums are case-insensitive on input, normalized to lower_snake.
- Invalid env value → exit 3 with a message naming the variable and expected
  domain, unless a higher-priority flag supplies that key (then the invalid
  env value is ignored, not an error). Config/environment validation happens
  before command execution; command `doctor` reports it as a failed check
  with exit 3.
- Path-list env (`QWAN_PLUGIN_PATH`) uses `os.pathsep` (`:` POSIX, `;`
  Windows); entries are expanded for `~` and resolved against cwd; empty
  entries are ignored; entries are de-duplicated preserving first occurrence.

### 5.2 QWAN_* variable map

| Env var | Type | Equivalent flag | Config key | Notes |
|---|---|---|---|---|
| `QWAN_CONFIG` | path | `--config` | — | Selects the only config file. |
| `QWAN_NO_CONFIG` | bool | `--no-config` | — | Disables all config files. |
| `QWAN_PROJECT` | path | `--project` | — | Explicit project root. |
| `QWAN_PROFILE` | name | `--profile` | `defaults.profile` (selection only) | Active profile. |
| `QWAN_NO_PROFILE` | bool | `--no-profile` | — | Disable profile overlays. |
| `QWAN_OUTPUT` | `human\|plain\|json` | `--plain` / `--json` | `output.mode` | `--json`/`--plain` flags override. |
| `QWAN_JSON` | bool | `--json` | `output.mode=json` | Compatibility alias; conflicts with `QWAN_PLAIN`/`QWAN_OUTPUT` at env level → 3. |
| `QWAN_PLAIN` | bool | `--plain` | `output.mode=plain` | Compatibility alias; conflicts at env level → 3. |
| `QWAN_COLOR` | `auto\|always\|never` | `--color` / `--no-color` | `output.color` | `never` = `--no-color`. |
| `QWAN_ASCII` | bool | `--ascii` | `ui.ascii` | Force ASCII glyphs. |
| `QWAN_NO_MOTION` | bool | `--no-motion` | `ui.motion=false` | Reduced motion. |
| `QWAN_SCREEN_READER` | bool | — | `ui.screen_reader` | Linear output, no auto-TUI. |
| `QWAN_THEME` | theme id | `--theme` | `ui.theme` | Installed built-in/plugin theme. |
| `QWAN_KEYMAP` | `default\|vim` | — | `ui.keymap` | TUI key profile. |
| `QWAN_TUI` | `auto\|always\|never` | `--tui`/`--no-tui` | `ui.tui` | Default TUI policy. |
| `QWAN_WIDTH` | int `20..1000` | `--width` | `output.width` | `0`/unset = auto; positive range only for env/config (`output.width=0` means auto). |
| `QWAN_VERBOSE` | int `0..3` | `-v` count | `logging.verbose` | `2` ≡ `-vv`. |
| `QWAN_QUIET` | bool | `-q` | `logging.quiet` | Mutually exclusive with verbose/debug when both effective. |
| `QWAN_DEBUG` | bool | `--debug` | `logging.debug` | Implies trace; conflicts with quiet. |
| `QWAN_LOG_FILE` | path | `--log-file` | `logging.file` | JSONL log path. |
| `QWAN_TIMING` | bool | `--timing` | `output.timing` | Phase timings. |
| `QWAN_OFFLINE` | bool | `--offline` | `network.offline` | Forbid outbound network. |
| `QWAN_NO_PLUGINS` | bool | `--no-plugins` | `plugins.disable_all` | Disable non-built-in plugins. |
| `QWAN_PLUGIN_PATH` | path list | `--plugin-dir` (repeated) | `plugins.paths` | Replaces config list; CLI `--plugin-dir` dirs are additional highest priority (Section 6). |
| `QWAN_DATA_HOME`, `QWAN_STATE_HOME`, `QWAN_CACHE_HOME`, `QWAN_CONFIG_HOME`, `QWAN_RUNTIME_DIR` | absolute path | — | — | Path overrides (Section 3.1), not general config keys. |

`QWAN_OUTPUT` and aliases: if more than one of `QWAN_OUTPUT`, `QWAN_JSON=1`,
`QWAN_PLAIN=1` produce different modes at the env layer, exit 3
(`E_CONFIG_ENV_CONFLICT`). A flag (`--json`/`--plain`) always overrides all env
mode selectors; `--json` and `--plain` together remain a flag conflict (exit
2). `--color` conflicts with `--no-color` at flag level (exit 2) even if env
sets a value.

### 5.3 Standard environment variables consumed

| Variable | Use |
|---|---|
| `NO_COLOR` | Non-empty → color off unless explicit `--color always` (or flags). Beats `FORCE_COLOR`. |
| `FORCE_COLOR` | Non-empty and not `0`/`false`/`no`/`off` → color on unless `NO_COLOR` or explicit `--color never`/`--no-color`. |
| `TERM` | `dumb` → ASCII glyphs, no auto color, no animated progress. Contains `256color` → 256-color capability. Unset on non-TTY → no auto color; on a TTY unknown TERM → 16-color. |
| `COLORTERM` | `truecolor`/`24bit` → truecolor capability (when Unicode/ANSI terminal assumed). |
| `CI` | Truthy (`1`, `true`, `yes`, case-insensitive) → auto color off, no TTY animation/spinners, no default TUI. Equivalent to conservative non-interactive auto behavior, not a flag override. |
| `TERM_PROGRAM`, `WT_SESSION` | Platform capability hints (Windows Terminal truecolor, Apple Terminal 256, etc.) used by `terminal.py`. |
| `XDG_CONFIG_HOME`, `XDG_CONFIG_DIRS`, `XDG_DATA_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME`, `XDG_RUNTIME_DIR` | Linux path base resolution only. |
| `APPDATA`, `LOCALAPPDATA`, `PROGRAMDATA`, `USERPROFILE`, `HOME` | Windows/macOS/POSIX base resolution. |
| `VISUAL`, `EDITOR` | `qwan config edit`; `VISUAL` wins. |
| `PYTHONIOENCODING` | If set, respected by Python streams; unsupported encodings trigger ASCII fallback where applicable; JSON still tries UTF-8 via binary writer. |
| `SOURCE_DATE_EPOCH` | Not consumed by CLI; deterministic outputs never contain wall-clock times. |
| `http_proxy`/`https_proxy` | Ignored: built-ins make no outbound calls; plugins need explicit network permission and implement their own transport. |

`QWAN_TELEMETRY`, `DO_NOT_TRACK`, and similar variables are **not** consumed
because there is no telemetry of any kind.

---

## 6. Plugin path precedence

Plugin discovery and trust are specified in `cli-plugins.md`; path order from
highest to lowest:

1. `--plugin-dir` directories in command-line order (flag only, never config).
2. `QWAN_PLUGIN_PATH` entries in listed order (replaces `plugins.paths` from
   config).
3. `plugins.paths` from effective config (project-local > project > user >
   system; arrays replace, so only the highest layer's list is used).
4. Project `<root>/.qwan/plugins/` (if project exists).
5. User `<data>/plugins/`.
6. Bundled plugins shipped in the package (`qwan_cli.plugins.builtin`, none in
   v1 core beyond internal built-ins — core commands are not plugins).

Duplicate plugin ids: first occurrence in this order is loaded; duplicates in
lower-priority locations are skipped with a `warning` diagnostic
(`PLUGIN_DUPLICATE_ID`), never executed. `--no-plugins` or
`plugins.disable_all=true` skips steps 1–5 entirely. Trust is checked
regardless of path priority (`cli-plugins.md`).

---

## 7. Config schema overview

The complete schema lives in `cli/config/schema.py` and is exported to
`cli/src/qwan_cli/data/schemas/config.schema.json` (A04/A43 contract). Keys
and defaults:

| Section | Keys (type, default) |
|---|---|
| `defaults` | `profile` (string, `""`) |
| `project` | `name` (string, `""`), `spec` (string, `"model.qms"`) |
| `output` | `mode` (`human\|plain\|json`, `"human"`), `color` (`auto\|always\|never`, `"auto"`), `width` (int `0` or `20..1000`, `0`), `timing` (bool, `false`) |
| `ui` | `theme` (string, `"qwan-dark"`), `ascii` (bool, `false`), `motion` (bool, `true`), `screen_reader` (bool, `false`), `keymap` (`default\|vim`, `"default"`), `mouse` (bool, `true`), `tui` (`auto\|always\|never`, `"auto"`) |
| `logging` | `verbose` (int `0..3`, `0`), `quiet` (bool, `false`), `debug` (bool, `false`), `file` (string, `""`) |
| `compile` | `out` (string, `""`), `dataset` (string, `""`), `tokenizer` (string, `""`), `quantization` (`fp32\|int8\|int4`, `"fp32"`), `threads` (int `0` or `1..4096`, `0`), `alignment` (int power of two `64..65536`, `64`), `index` (bool, `true`), `patterns` (bool, `true`), `include_tokenizer` (bool, `true`) |
| `train` | `dataset` (string, `""`), `out` (string, `""`), `epochs` (int `1..100000`, `1`), `batch_size` (int `0` or `>=1`, `0`), `seed` (int `>=0`, `0`), `lr` (float `0` or `>0..1`, `0`), `threads` (int `0` or `1..4096`, `0`), `checkpoint_every` (int `0` or `>=1`, `0`), `max_checkpoints` (int `>=0`, `0`), `quantization` (`fp32\|int8\|int4`, `"fp32"`) |
| `run` | `model` (string, `""`), `max_tokens` (int `1..131072`, `256`), `temperature` (float `0..2`, `0.8`), `top_p` (float `>0..1`, `0.95`), `seed` (int `>= -1`, `-1` = backend default), `stream` (bool, `true`), `threads` (int `0` or `1..4096`, `0`) |
| `chat` | `resume` (`never\|latest`, `"never"`), `system` (string, `""`) | inherits `run.*` generation defaults |
| `bench` | `iterations` (int `1..10000`, `20`), `warmup` (int `0..1000`, `3`), `seed` (int `>=0`, `0`), `max_tokens` (int `1..131072`, `32`), `timeout` (float/int `>0..3600`, `300`), `threads` (int `0` or `1..4096`, `0`) |
| `serve` | `host` (string, `"127.0.0.1"`), `port` (int `0..65535`, `8787`), `mode` (`bridge\|studio\|both`, `"both"`), `assets` (string, `""`), `token_file` (string, `""`), `max_workers` (int `0` or `1..64`, `0`), `open` (bool, `false`) |
| `toolchain` | `source` (string, `""`) |
| `backend` | `compiler` (string, `"native"`), `runtime` (string, `"native"`), `trainer` (string, `"native"`), `inspector` (string, `"native"`), `doctor` (string, `"native"`), `bench` (string, `"native"`) — ids may be built-in or `plugin:<plugin-id>:<provider>` |
| `network` | `offline` (bool, `false`) |
| `plugins` | `disable_all` (bool, `false`), `paths` (array of path strings, `[]`) |
| `profiles` | map of `<name>` → profile overlay table with the same sections as above (never nested `profiles`) |

Validation rules shared with commands:

- `logging.quiet` cannot be true when `logging.verbose > 0` or
  `logging.debug` is true. TUI/CLI flag conflicts mirror this: `-q` + `-v` or
  `-q` + `--debug` → exit 2; config/env conflict → exit 3.
- `run.seed = -1` means no seed; env/flag `--seed` requires `>= 0`.
- `train.lr = 0`, `train.batch_size = 0`, `train.checkpoint_every = 0`,
  `compile.threads = 0`, and `serve.max_workers = 0` are invalid; each has an
  explicit documented default/sentinel elsewhere: `bench.timeout` must be
  `> 0` always, `serve.port = 0` means ephemeral, `output.width = 0` means
  auto, and `run.max_tokens` has no sentinel.
- A flag value wins even if the corresponding env/config value is invalid
  (the invalid lower value is ignored and not reported); invalid config file
  lower layers are still validated unless `--config`/`--no-config` excluded
  them (Section 2).
- `qwan config validate` validates files and profiles against this schema and
  emits diagnostics with key paths; exit 0 or 3.

---

## 8. Provenance and diagnostics examples

`qwan config explain compile.threads` (human):

```text
compile.threads = 4
  source: project-local profile "dev" (qwan.local.toml)
  candidates (highest first):
    flag        — not set
    env         — not set
    project-local profile "dev"  4   <- effective
    project-local base           — not set
    project profile "dev"        2
    project base                 0
    user base                    not set
    default                      0
```

Machine `explain` data: `{key, value, source:{type, path?, env_name?, profile?},
candidates:[{type, path?, env_name?, profile?, value, present, effective}]}`.

Invalid config diagnostic (exit 3):

```text
qwan.toml:14:1: error[E_CONFIG_INVALID]: compile.alignment must be a power of two between 64 and 65536 (got 100)
  hint: fix the value or run 'qwan config validate'
```

Environment diagnostic (exit 3):

```text
error[E_CONFIG_ENV_INVALID]: QWAN_WIDTH must be an integer in 20..1000 (got "wide")
```

All config diagnostics are deterministic: files are parsed in the fixed order
system (lowest) → user → project → project-local (highest) or as listed for
multiple system files, and diagnostics are ordered by precedence source order
then file line/key, never by filesystem enumeration.
