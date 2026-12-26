# QWAN CLI — Plugin Architecture and Contract

Status: **normative** for Run 2. Owner: A01. Implements discovery order from
`cli-precedence.md` §6, command/result contracts from `cli-commands.md` and
`cli-output.md`, visual tokens from `cli-theme.md`, keybindings from
`cli-keybinds.md`, and ownership from `cli-layout.md`.

Plugins extend QWAN locally. There is no registry service, marketplace,
auto-update channel, or network discovery. Installing or validating a plugin
never executes plugin code; enabling one requires explicit user trust of the
exact content digest and declared permissions.

---

## 1. Plugin model and trust boundary

A plugin is a directory (installed copy or local development checkout) with a
`qwan-plugin.toml` manifest at its root and a Python entry file. It contributes
some combination of:

- CLI commands and aliases;
- Textual screens and widgets;
- visual themes (`ThemeSpec`);
- TUI actions/keybindings (in the plugin's own action namespace);
- backend providers (compiler, runtime, trainer, inspector, doctor, bench).

Core commands (`init`, `compile`, `train`, `run`, `chat`, `inspect`, `doctor`,
`serve`, etc.) are not plugins and cannot be replaced by plugins. Providers are
selected explicitly by backend id; plugins cannot replace the built-in path
unless the user configures a provider id.

**Trust model (normative):**

- Enabled plugins run **in-process as trusted Python** after the user enables
  their exact digest. Python cannot provide an in-process security sandbox.
- Declared permissions are enforced by the public API and audited gates; they
  constrain well-behaved plugins and make capability use visible. They are
  **not** a defense against malicious trusted Python code.
- Code from an untrusted source must not be enabled. Users who need hard
  isolation should run untrusted code behind an OS sandbox/container, or expose
  it as an external provider executable bundle and register a thin trusted
  provider adapter that calls that process. v1 does not claim sandboxing.
- Network-outbound code is never needed by built-ins. A plugin declaring
  `network` is blocked by `--offline`/`QWAN_OFFLINE=1`/`network.offline=true`
  and is never loaded during offline execution unless it does not request
  network-gated APIs; any attempted gated network API returns
  `E_OFFLINE`/exit 10.
- Plugin code must not import private `qwan_cli` modules. Only
  `qwan_cli.plugins.api` and documented public model modules are API-stable.

---

## 2. On-disk layout and discovery

### 2.1 Package layout

```text
<plugin-root>/
  qwan-plugin.toml        required manifest (max 256 KiB)
  plugin.py               entry file named by manifest `entry`
  <supporting files>      Python modules, data, templates, assets
```

- The manifest must be a regular file at the package root. Entry and data paths
  are relative to the package root, use `/`, and must not escape it (no `..`,
  absolute paths, drive prefixes, NUL, or symlink traversal).
- Symlinks inside a plugin package are rejected on install/validate; local
  development trees may contain a symlinked manifest only if its resolved
  target stays inside the package root.
- Reserved/hidden cache directories `__pycache__/`, `.git/`, `.mypy_cache/`,
  `.ruff_cache/` are ignored for digest computation and copying. Other dotfiles
  are included in the digest.
- Package size limits: manifest ≤ 256 KiB, all files ≤ 64 MiB total and
  ≤ 4,000 files per plugin. Exceeding limits is a manifest/digest error
  (`E_PLUGIN_INVALID`, exit 8) on install/validate/enable.
- Local archives accepted by `plugins install` are gzip-compressed POSIX tar
  (`.tar.gz`) or plain directories. Extraction follows the same path/link/
  special-file/case-collision rules as `unpack`; no symlinks, devices, or
  hardlinks are extracted.

### 2.2 Discovery order

Discovery is lazy and read-only. At startup, the CLI only locates manifests
(stat + read `qwan-plugin.toml`); it does not import plugin code, execute
plugin hooks, or hash the full package tree. Digest verification and entry
import happen only when a plugin contribution is actually needed or
`plugins enable/doctor` runs.

Path priority, highest first (identical to `cli-precedence.md` §6):

1. `--plugin-dir PATH` flags in command-line order (read-only local checkout;
   still subject to trust by digest).
2. `QWAN_PLUGIN_PATH` entries in listed order (replaces `plugins.paths` config).
3. `plugins.paths` from the effective config (highest layer's array replaces
   lower arrays).
4. `<project-root>/.qwan/plugins/` when a project root is resolved.
5. `<data-home>/plugins/`.
6. Bundled plugins under `qwan_cli.plugins.builtin` (none in v1; internal
   built-ins are core commands, not plugins).

- `--no-plugins` or `plugins.disable_all=true` skips all six steps. Built-ins
  and core commands are unaffected.
- In a scan directory, each immediate child directory with a
  `qwan-plugin.toml` is a candidate. Nested plugins are not scanned
  recursively. An empty/missing directory is not an error.
- Duplicate plugin ids: the first occurrence in priority order wins. Later
  duplicates are ignored with warning diagnostic `PLUGIN_DUPLICATE_ID`
  (`source:"plugin:<id>"`) only when plugins are listed/diagnosed or when the
  duplicate would affect the requested contribution; ordinary commands remain
  quiet about unrelated duplicate plugin folders.
- A malformed manifest is skipped as a candidate with an error diagnostic in
  `plugins list/info/validate/doctor`; it never blocks core commands. If the
  user explicitly invokes that plugin id, the command fails with
  `E_PLUGIN_INVALID` (exit 8) or `E_TARGET_NOT_FOUND` (exit 4) if the id is
  unknown everywhere.
- Plugin directories from `--plugin-dir` or config are never written to by the
  CLI; only `<data>/plugins` and project `.qwan/plugins` receive installs.

### 2.3 Status vocabulary

`plugins list` and TUI manager show one status per candidate:

| Status | Meaning | Loaded? |
|---|---|---|
| `trusted` | Trust record enabled, id/version/digest match, manifest valid | Lazily |
| `disabled` | Trust record exists with `enabled=false` | No |
| `changed` | Trusted record exists but digest/version differs from files | No |
| `untrusted` | No trust record for the id | No |
| `invalid` | Manifest/path/size/version compatibility validation failed | No |
| `duplicate` | A higher-priority copy of the same id was chosen | No |
| `failed` | Trusted, but last guarded registration failed in this process | No |

A `changed`, `disabled`, or `untrusted` plugin is silent during normal
commands. Explicitly invoking `plugin-id:command`, selecting its provider,
theme, screen, or action fails with a specific error (`E_PLUGIN_UNTRUSTED`,
`E_PLUGIN_DISABLED`, `E_PLUGIN_INVALID`, or `E_BACKEND_UNAVAILABLE`) and a
hint to run `qwan plugins enable <id>` or `qwan plugins doctor <id>`.

---

## 3. Manifest: `qwan-plugin/1` (TOML)

Manifest filename is `qwan-plugin.toml`. Unknown keys are errors (forward
compatibility is handled by the schema string); extension metadata keys
starting with `x-`/`x_` are ignored at any table depth, mirroring config
`x-` rules.

### 3.1 Example

```toml
schema = "qwan-plugin/1"
id = "example-notes"
name = "Example Notes"
version = "1.2.0"
description = "Adds a note-taking command and one theme to QWAN."
authors = ["Example Maintainer <maintainer@example.invalid>"]
license = "MIT"
qwan = ">=2.0.0,<3.0.0"      # CLI version constraint (PEP 440-style subset)
api = 1                      # plugin API major version
entry = "plugin.py"
schema_file = "config.schema.json"   # optional JSON schema for plugin section

[permissions]
commands = true
widgets = true
themes = true
screens = false
providers = []
fs = ["read-project"]
process = false
network = false
clipboard = false

[contributes]
commands = [
  { name = "notes", summary = "Manage project notes", aliases = ["nt"] },
]
themes = ["example-paper"]
screens = ["notes"]
widgets = ["note-list"]
providers = []
actions = [
  { id = "notes.open", title = "Open project notes", screen = "notes" },
]
```

### 3.2 Field definitions

| Field | Type | Required | Rules |
|---|---|---|---|
| `schema` | string literal | yes | Exactly `"qwan-plugin/1"`. Any other value → `E_PLUGIN_INVALID` (exit 8); future schemas require CLI upgrade. |
| `id` | string | yes | `^[a-z][a-z0-9_-]{1,47}$`; globally unique among plugins; may not start with `qwan-` or be `core`, `cli`, `qwan`, or a built-in top-level command name (`cli-commands.md` §3). |
| `name` | string | yes | Display name, 1–80 characters, single line, no control characters. |
| `version` | string | yes | Strict SemVer `MAJOR.MINOR.PATCH` with optional `-prerelease`/`+build`; integers have no leading `+`; max 64 chars. |
| `description` | string | yes | 1–240 characters, single line, plain text (no ANSI/markup). Shown in `plugins list/info` and trust prompt. |
| `authors` | array of strings | no | Display metadata, max 16 entries, each ≤ 128 chars. Not used for trust. |
| `license` | string | no | SPDX identifier or short text, ≤ 64 chars; informational only. |
| `homepage` | string | no | Optional `https://`/`http://` URL shown as text only; CLI never fetches it. |
| `qwan` | version specifier string | yes | Comma-separated `>=`, `>`, `<=`, `<`, `==`, `!=` comparators against `qwan_cli.__version__`; no OR/wildcards/environment markers. Unparseable or unsatisfied → `E_PLUGIN_INCOMPATIBLE` (exit 8) with required/current versions. |
| `api` | integer | yes | Must be `1` (the only API major implemented). `0`/other → `E_PLUGIN_INCOMPATIBLE` (exit 8). Minor API additions are additive within `api = 1`. |
| `entry` | string | yes | Relative POSIX path to a `.py` file inside the package (e.g. `plugin.py`, `src/plugin.py`). Must exist, be a regular UTF-8 Python source file ≤ 2 MiB, and its parent is added to `sys.path` only for guarded import (removed afterward). |
| `schema_file` | string | no | Relative path to a JSON Schema (draft 2020-12 subset, no external `$ref`) describing optional plugin config under `[plugins.config.<id>]`; validated by CLI when present. |
| `x-*`/`x_*` | any | no | Ignored extension metadata. |

### 3.3 Permissions table

`[permissions]` is optional; omitted keys are false/empty (default deny).
Names are fixed; unknown permission keys are manifest errors.

| Permission | Type | Gates |
|---|---|---|
| `commands` | bool | Register CLI commands; required to declare/register any command. |
| `widgets` | bool | Register Textual widgets/factories. |
| `themes` | bool | Register `ThemeSpec` themes. |
| `screens` | bool | Register TUI screens. |
| `actions` | bool | Register TUI actions/keybindings. |
| `providers` | array of kind strings | Register backend providers for kinds in `compiler`, `runtime`, `trainer`, `inspector`, `doctor`, `bench`. Unknown kind → manifest error. |
| `fs` | array of strings | Gated filesystem API; allowed values `read-project`, `read-user`, `write-project`, `write-user`. `write-*` implies nothing automatically; declare reads separately. |
| `process` | bool | Gated `api.process.spawn` (argument array, no shell, timeout required). |
| `network` | bool | Declares plugin implements its own network transport via a network-enabled socket API; blocked entirely under offline mode. |
| `clipboard` | bool | Gated TUI internal clipboard access via API. |

Permissions must be a **superset** of what the manifest contributions and
registered API calls require. Registration with a missing permission fails the
plugin load (`E_PLUGIN_PERMISSION`, exit 6 when invoked explicitly; skipped
with diagnostics during discovery). A plugin that declares a permission it
does not use is allowed but is clearly shown at trust time.

There is no environment/secret access permission in v1; plugins should read
configuration through `api.config` (redacted secrets are never exposed; the
config schema currently contains no secret values). Direct `os.environ`
inspection is outside the API contract and not sandboxed because plugins run
trusted in-process.

### 3.4 Contributions table

`[contributes]` is declarative metadata used for discovery, `plugins list/
info`, help/command completion without importing code, and trust summaries.
Each name must match what the plugin actually registers when loaded; missing
or extra registrations fail guarded registration.

| Key | Type | Meaning |
|---|---|---|
| `commands` | array of tables `{name, summary, aliases?}` (or strings) | Command names, max 32. Each name matches `^[a-z][a-z0-9_-]{0,31}$`, no leading `qwan`; summary 1–120 chars; aliases unique, max 4 per command. Invoked as `plugin-id:name`; aliases are accepted as `plugin-id:alias` only (never global top-level aliases). Canonical JSON `command` is `plugin-id:name`. |
| `themes` | array of strings | Theme ids `^[a-z][a-z0-9_-]{1,31}$`, not starting `qwan-` (reserved built-ins). |
| `widgets` | array of strings | Widget ids `^[a-z][a-z0-9_.-]{0,47}$`; namespaced as `plugin-id:widget-id` in registries. |
| `screens` | array of strings | Screen ids `^[a-z][a-z0-9_-]{1,31}$`; registered as `plugin:<id>:<screen-id>`. |
| `providers` | array of tables `{kind, id, title?}` | `kind` as permissions; `id` `^[a-z][a-z0-9_-]{1,31}$`; canonical backend id `plugin:<plugin-id>:<id>`. Max 8 per plugin. |
| `actions` | array of tables `{id, title, screen?}` | Action ids namespace-local `^[a-z][a-z0-9_.-]{0,47}$`; canonical id `plugin:<id>:<action-id>`. `screen` optional built-in or contributed screen id; if built-in screen, action is available there, if omitted available globally via palette/help only. |

Manifest contributions cannot override or remove built-in commands, aliases,
themes, actions, screens, widgets, or providers. Conflicts fail registration
of the plugin with `E_PLUGIN_INVALID`/`E_PLUGIN_CONFLICT`; built-ins always win
and the plugin is quarantined.

---

## 4. Content digest and trust store

### 4.1 Package digest

The package digest is deterministic and independent of install location:

```text
digest = "sha256:" + hex(sha256(canonical_stream))
```

`canonical_stream` is the byte concatenation, sorted by relative POSIX path
using UTF-8 byte order, of for every regular file excluding ignored cache
directories (§2.1):

```text
path_utf8 + b"\0" + decimal_byte_size_ascii + b"\0" + sha256(file_bytes).hexdigest() + b"\n"
```

`path_utf8` is relative to the package root with `/` separators and no leading
`./`. The manifest itself is included like any other file. Two packages with
identical paths and bytes yield the same digest regardless of filesystem mtime,
ownership, permissions, or archive metadata. Any added, removed, renamed, or
modified file changes the digest. Digest computation reads files; it never
executes code. `plugins validate`, `plugins install`, `plugins enable`, load
verification, and `plugins doctor` use the same algorithm.

### 4.2 Trust store

Location: `<state-home>/plugin-trust.json` (`cli-precedence.md` §3.1), file
mode 0600 on POSIX, user-only ACL on Windows. Writes are atomic
(temp + fsync + rename). Invalid/unreadable JSON is not silently reset: trust
is treated as absent for all plugins, a warning diagnostic is emitted on
`plugins` commands/doctor, and `plugins enable` refuses to overwrite the
corrupt store (exit 8, hint to inspect/move the file) until the user repairs
it. Missing store equals no trusted plugins.

```json
{
  "schema_version": "1.0",
  "plugins": {
    "example-notes": {
      "version": "1.2.0",
      "digest": "sha256:2b1e...",
      "permissions": {
        "commands": true,
        "widgets": true,
        "themes": true,
        "screens": false,
        "providers": [],
        "fs": ["read-project"],
        "process": false,
        "network": false,
        "clipboard": false
      },
      "enabled": true,
      "source": "<data>/plugins/example-notes",
      "trusted_at": "2026-12-26T12:00:00Z"
    }
  }
}
```

- Keys in `plugins` are sorted by id; `permissions` mirrors the manifest
  table with all defaults materialized. `source` is the absolute path seen at
  enable time (informational; path changes do not invalidate trust, digest
  does).
- `trusted_at` is UTC ISO-8601 seconds and is omitted in dry-run output; it is
  never part of deterministic command payloads except `plugins info --json`
  if explicitly shown as state metadata. It is not a security timestamp.
- Load checks, in order: record exists; `enabled=true`; manifest `version` and
  declared permissions equal the record; computed digest equals record digest;
  manifest/api/qwan validation passes. Any mismatch except `enabled=false` is
  status `changed`/`invalid` and blocks loading. `enabled=false` is `disabled`.
- `plugins enable ID` always recomputes the digest and shows current
  version/permissions before writing `enabled=true` and refreshed fields. If
  the digest/permissions changed since last enable, an interactive run shows a
  diff summary first and asks for confirmation defaulting No (`--yes` confirms
  the current shown values in non-interactive use). `--yes` never executes
  code before validation completes.
- `plugins disable ID` sets `enabled=false` (keeps digest/permissions for
  display; no code loads).
- `plugins uninstall ID` deletes installed files and removes the trust record.
- The trust store never records approvals for wildcard ids, paths, or
  versions; trust is per exact id + digest + permission set.

---

## 5. Public plugin API (API major 1)

Import surface: `qwan_cli.plugins.api`. The package exports dataclasses/
protocols from public core modules (`qwan_cli.core`, `qwan_cli.backends.protocol`,
`qwan_cli.tui.theme`, `qwan_cli.plugins.manifest`) and a single `PluginApi`
object. Plugin modules must not import `qwan_cli.commands`, `views`,
`config.loader`, `platform`, or any private `_` module. Type-checking may use
these public imports; no plugin is imported by any core module.

### 5.1 Entry contract

```python
from qwan_cli.plugins.api import PluginApi, PluginContext, CommandContext, PluginArgs, PluginResult

def register(api: PluginApi) -> None:
    api.commands.register(
        "notes",
        summary="Manage project notes",
        aliases=("nt",),
        handler=run_notes,
    )
    api.themes.register(MY_THEME)

def run_notes(ctx: CommandContext, args: PluginArgs) -> PluginResult:
    ...
```

- The entry file is imported under a unique module name
  `qwan_cli_plugin_<id>` with the package root temporarily available for
  relative sibling imports only through the package namespace (plugin should
  use absolute imports of its own modules located under its root; the CLI
  inserts the root at the front of a copied import path while loading and
  restores `sys.path` afterward).
- `register(api)` is called exactly once per process per loaded plugin. It
  must be fast (no I/O-heavy work, no network, no spawning long jobs). Register
  contributions; perform lazy work in command handlers/factories.
- Optional `api.on_startup(callback)` callbacks run only for plugins actually
  loaded by the current invocation (not all discovered plugins), after
  registration and only in a guarded block. `api.on_shutdown(callback)` runs in
  reverse registration order on normal command completion/clean TUI exit; a
  failing callback is logged and never changes the command result/exit code.
- A plugin may be imported only on demand. `--version`, `--help`, `version`,
  `help`, `completions`, and `plugins list/info/validate` never import plugin
  entry files. Core startup never imports a plugin just because it is enabled.

### 5.2 Registration methods and permissions

All registration methods validate names, permissions, manifest declarations,
and uniqueness before mutating the staging registry. They raise `PluginError`
subclasses on failure; the loader catches all exceptions and rolls back.

| Method | Permission | Contract |
|---|---|---|
| `api.commands.register(name, handler, *, summary, aliases=(), flags=(), arguments=(), examples=(), tui=None)` | `commands` | `handler(ctx, args) -> PluginResult`; registers a `CommandSpec` identical in shape to built-ins except invocation name `plugin-id:name`. Flags/arguments use the core declarative `FlagSpec`/`ArgumentSpec` dataclasses so parsing/help/completions stay uniform (`cli-layout.md` §5). Flags map to plugin config keys only if declared. `tui` may name a contributed screen id. The command must be declared in `[contributes].commands`. |
| `api.widgets.register(widget_id, factory)` | `widgets` | `factory(view_context) -> textual.widget.Widget`; widget id declared in manifest; returned widget must be composed only of public/built-in widgets or other registered plugin widgets. |
| `api.screens.register(screen_id, factory)` | `screens` | `factory(view_context) -> ScreenSpec` (Textual screen factory wrapper). Screen id declared; canonical route `plugin:<id>:<screen-id>`. |
| `api.themes.register(theme_spec)` | `themes` | Accepts a `ThemeSpec` (same model as built-ins; must define all required semantic tokens or set `base` to a built-in theme). `theme_spec.name` declared in `[contributes].themes`, cannot start `qwan-`. |
| `api.actions.register(action_id, callback, *, title, screen=None)` | `actions` | Callback `(view_context) -> None`; canonical id `plugin:<id>:<action-id>`. Action is listed in palette/help as `Plugin: <title>`. Cannot bind keys itself; users may bind it in `[keys.*]` using canonical id. `screen` must match manifest and existing built-in/contributed screen id. |
| `api.providers.register(kind, provider_id, factory)` | `providers` containing `kind` | Factory returns an object implementing the backend `Protocol` for `kind` (`CompilerBackend`, `RuntimeBackend`, `TrainerBackend`, `InspectorBackend`, `DoctorBackend`, `BenchBackend`; see `cli-layout.md` §5). Canonical provider id `plugin:<id>:<provider_id>`; declared in manifest. |

Duplicate registration in the same plugin is an error; duplicate across
plugins or against built-ins is a conflict. Registering an undeclared
contribution is an error even if permission is true.

### 5.3 Contexts, services, and result types

`PluginContext` gives read-only runtime facts:

```text
PluginContext {
  plugin_id, manifest, package_root, cli_version, api_version
  terminal: TerminalProfile       # resolved tier/color/unicode/tty/width
  mode: OutputMode               # human/plain/json for this invocation
  config: PluginConfigView       # effective config + [plugins.config.<id>] only
  project: ProjectView | None    # root, initialized, name, spec (read via gated fs)
  paths: PlatformPaths           # absolute directories (no write implied)
  output: OutputSink             # render_* helpers; plugins must not print directly
  log: PluginLogger              # component "plugin:<id>"
}
```

`CommandContext` extends the runtime `CommandContext` used by built-ins
(service registry, output sink, cancellation token, project context) with the
owning plugin's `PluginContext` as `.plugin`. `PluginArgs` is the parsed
argument mapping plus `positionals` and `raw_flags` produced by the core
parser. `PluginResult` is either the core `CommandResult` dataclass or a small
wrapper accepted by the plugin output adapter (mapping to `data`,
`diagnostics`, optional `status`), never plain strings or `None`. A handler
that has no payload returns an empty mapping and succeeds. Handlers must honor
`ctx.cancel_event`.

Permission-gated service APIs (all calls are synchronous or return
`asyncio` awaitables as documented; errors raise `PluginError`):

| API | Permission | Behavior |
|---|---|---|
| `api.fs.read(path, *, scope)` | `fs` includes `read-project`/`read-user` | Scope `project` requires a resolved project root; path canonicalized and must stay under that root. Scope `user` may read only under the resolved QWAN user config/data/state/cache dirs (never arbitrary home files). Returns bytes/text with size cap 8 MiB. Direct `open()` calls are not intercepted. |
| `api.fs.write(path, data, *, scope)` | `fs` includes `write-project`/`write-user` | Same containment; atomic temp+rename; refuses symlink escape, existing directory, or paths outside scope. `write-project` allowed only under project root excluding `.git/` and `.qwan/` control files managed by core (`artifacts.json`, locks, trust); plugin data may live under `.qwan/plugin-data/<id>/` (auto-created, 0700). |
| `api.process.spawn(argv, *, cwd, env=None, timeout_s, stdin=None)` | `process` | Argument array only, no shell, scrubbed env (PATH, HOME, platform temp, locale, no QWAN secrets by default), cwd inside project root or toolchain data, timeout `0.1..3600` s, captured stdout/stderr capped 1 MiB, cancellation forwarded. Returns `{returncode, stdout, stderr, timed_out}`; never streams to CLI stdout. Allowed under `--offline` only when the executable is local spawn; offline mode blocks only gated network sockets. |
| `api.network.socket(...)` | `network` | Minimal TCP/UDP/TLS client factory; disabled with `E_OFFLINE`/exit 10 under offline mode. No HTTP convenience client is provided by the CLI. Calls occur only inside command/provider handlers, never during registration/startup. |
| `api.clipboard.copy(text)` | `clipboard` | Copies via TUI clipboard service when a TUI is active; no-op diagnostic in non-TUI. |
| `api.events.subscribe(name, callback)` | none (runtime event bus) | Subscribes to documented service events (`job.progress`, `job.state`, `artifact.changed`, `session.turned`); callbacks run on the UI thread or main loop and should be brief; exceptions isolated and plugin marked failed for future events. |

`PluginConfigView` contains only validated `[plugins.config.<id>]` values and
public non-secret sections; plugins never see trust store contents or raw
environment values through the API.

### 5.4 Provider protocol

Provider factories return implementations of the `Protocol` for their declared
kind. Providers receive a `ProviderContext` with terminal/project/output
sinks, cancellation token, a `PluginContext`, and gated services. They may not
print to stdout/stderr; emitted progress/diagnostics go through sink methods
that the core renderer handles exactly like native backend events. Provider
capability reporting (`capabilities()`) is explicit; if a requested capability
or flag is not implemented, return `E_BACKEND_UNSUPPORTED` (exit 7) rather
than silently ignoring it. Plugin provider errors map through the normal
backend error rules; `source` is `plugin:<id>`.

---

## 6. Loading, isolation, and lifecycle

### 6.1 Lazy load algorithm

```text
ensure_loaded(plugin_id):
  1. resolve candidate from discovery; if none → E_TARGET_NOT_FOUND (4)
  2. validate manifest statically (cached per process)
  3. verify trust record: enabled, version, permissions, digest
     - disabled → E_PLUGIN_DISABLED (8); changed/untrusted → E_PLUGIN_UNTRUSTED (8)
  4. if already loaded → return
  5. if failed_this_process → re-raise recorded error (no retry loop)
  6. guard: snapshot registries, sys.stdout/sys.stderr, sys.path
     import entry; call register(api); run startup hooks
     validate registered contributions equal manifest declarations
  7. on any exception → rollback snapshots, mark failed, capture traceback,
     raise E_PLUGIN_HANDLER (1) or the specific E_PLUGIN_* class
  8. on success → commit registrations atomically; mark loaded
```

- Error exit mapping: invalid/incompatible manifest, untrusted/changed digest,
  disabled plugin, or failed trust store → exit **8** (`E_PLUGIN_INVALID`,
  `E_PLUGIN_INCOMPATIBLE`, `E_PLUGIN_UNTRUSTED`, `E_PLUGIN_DISABLED`,
  `E_PLUGIN_TRUST_STORE`). Missing permission at registration →
  `E_PLUGIN_PERMISSION`, exit **6**. Runtime exception in handler, widget
  callback, or provider → `E_PLUGIN_HANDLER`, exit **1**, with plugin id,
  exception class/message, and `plugin:<id>` source. Provider capability
  mismatch remains `E_BACKEND_*` exit 7.
- If a trusted plugin fails during automatic discovery for a TUI (e.g., not
  explicitly invoked but needed for palette entry), the failure is isolated:
  diagnostic warning/error logged, plugin status `failed`, rest of the app
  continues. Explicitly invoking the failed plugin returns exit 1/6/8 per the
  error above.
- Failed plugins are quarantined for the lifetime of the process: no repeated
  import attempts or partial contributions. A new CLI invocation tries again
  only if the plugin is still trusted and valid.

### 6.2 Captured stdout/stderr

- While plugin entry code, handlers, factories, hooks, and callbacks execute,
  `sys.stdout`/`sys.stderr` are replaced by `PluginCaptureStream` writing to
  the plugin logger as `log` events with component `plugin:<id>`; they never
  reach the CLI's real stdout/stderr. Direct text printed by a plugin is
  never part of the command payload.
- Capture is line-buffered (max 64 KiB per line; long lines split), redacts
  token-like fields using the same redaction rules as `cli-output.md` §9, and
  is restored in `finally` even on failure/cancel. Nested guarded calls (e.g.,
  provider callback invoked from a handler) are idempotent.
- On the first direct stdout write in a command invocation, emit one warning
  diagnostic `PLUGIN_DIRECT_STDOUT` (`source:"plugin:<id>"`); it does not
  alter the exit code by itself. Captured output is shown only with normal
  verbosity/log file, never in `--json` stdout.
- Uncaught exceptions in handlers become `E_PLUGIN_HANDLER` with the original
  message in `error.detail` (sanitized single framework frame chain, no
  secrets) and full traceback only under `--debug`/log file. In TUI, widget
  and action exceptions are caught at the plugin boundary, logged, shown as an
  error toast/inline panel (`Plugin <name> action failed`), and the shell
  continues.

### 6.3 Threads, async, and cancellation

- Plugins run on the CLI main thread for commands; async provider methods may
  use the asyncio loop supplied in context. Synchronous handlers must not
  block the Textual UI thread: TUI action callbacks should schedule work via
  the provided `ctx.run_worker(async_callable)` helper; blocking I/O or
  subprocess use inside workers.
- Cancellation (`Ctrl-C`/cancel action) sets the token; handlers/providers
  should return promptly, checkpoint if applicable, and let core map the
  cancellation to exit 9. A second interrupt hard-terminates per
  `cli-output.md` §6. Plugins that ignore cancellation may be force-stopped in
  TUI via worker cancellation; they must never call `sys.exit`/`os._exit`.
- Plugins must not install signal handlers, mutate global terminal modes, or
  spawn daemon threads. Such behavior violates the API contract; core restores
  streams/terminal/exit handling regardless.

---

## 7. Plugin commands (`qwan plugins`)

All subcommands accept global `--json`, `--plain`, `--verbose`, `--quiet`,
`--log-file`, and standard exit handling. They do not accept `--tui`.

| Subcommand | Behavior | Data (JSON) / output | Exit codes |
|---|---|---|---|
| `plugins list` | Discover candidates (manifests + trust status); no entry imports. Default columns: `ID VERSION STATUS SOURCE TITLE`; sorted by id then priority. `--status trusted\|disabled\|changed\|untrusted\|invalid\|duplicate\|failed` (repeatable) filters. `--verbose` adds permissions/digest prefix. | `{plugins:[{id, name, version, status, source, path, summary, permissions?, trust_digest?, declarations:{commands,themes,screens,widgets,providers,actions}}], count}` | 0 (including invalid candidate entries); 6/8 trust store unreadable/corrupt. |
| `plugins info ID` | Static details for candidate by id (no import): manifest fields, source/path, read-only digest computation, trust comparison, declared contributions and permissions. | `{id, status, manifest:{...}, path, source, digest, trust?:{enabled,version,digest,permissions,trusted_at,source}, compatible:bool, problems:[...]}` | 0; 2 usage; 4 unknown id; 6 package unreadable; 8 corrupt manifest/trust store. |
| `plugins validate PATH` | Static validation of a package directory (archives are validated by `plugins install` which reports the same problems) — schema/fields, entry file exists/UTF-8, `ast.parse` syntax check (no import/exec), schemas parse, duplicate contribution names, permission/contribution consistency, manifest `qwan`/api compatibility, size/path safety, digest computation. Never loads code. | `{path, valid:bool, manifest?:{...}, digest?, problems:[{code,field?,message}], compatible:bool}`; exit 8 if any problem; human prints each problem. | 0; 2; 4 path missing; 6 permission; 8 invalid manifest/entry/path/size/api. |
| `plugins scaffold NAME [--dir DIR]` | Create a new valid sample plugin skeleton at `<dir>/<NAME>/` (default `<project>/plugins/<name>/` when initialized else `./plugins/<name>/`). NAME is slugged/validated per id rules (lowercase). Writes `qwan-plugin.toml`, `plugin.py` with one working example command `hello` (returns `{message:"Hello from <name>"}`), `README.md`, optional `config.schema.json` only if needed. Does not enable/trust it. Refuses an existing non-empty directory (exit 5) without `--force`; with `--force`, replaces existing scaffold files atomically after verifying no symlinks, preserves unrelated files and reports them as skipped. | `{id, dir, files:[relpath...], skipped:[...], next_steps:["qwan plugins validate <dir>", "qwan plugins enable <id>"]}` | 0; 2 invalid name; 5 exists; 6 permission. |
| `plugins install PATH [--scope user\|project] [--force]` | Validate package directory or `.tar.gz` statically (archive extraction safety, size limits, manifest valid, entry present). Copy files into `<scope>/plugins/<id>/` (`project` uses `<project>/.qwan/plugins`, requires initialized project → 3; default `user` → `<data>/plugins`). Never imports/executes. Without `--force`, existing target is exit 5; with `--force`, atomically replace target files and remove any existing trust record so new content is `untrusted` and must be re-enabled. No separate install receipt is written. | `{id, version, scope, target, files:[{path,bytes,sha256}], digest, replaced:bool, trusted:false, next_steps:["qwan plugins enable <id>"]}` | 0; 2; 3 project scope no project; 4 path missing; 5 exists without force / id already built-in; 6; 8 invalid package/archive/integrity. |
| `plugins uninstall ID [--scope user\|project] [-y\|--yes]` | Remove plugin directory matching id in selected scope (default `user`; `--scope project` uses `<project>/.qwan/plugins` and requires an initialized project → 3). Requires confirmation if TTY; without TTY/`--no-input`/`--json` requires `--yes` → else exit 2 `E_CONFIRMATION_REQUIRED`. Removes files atomically per-file and removes the trust record entirely. Built-in plugin ids/core ids rejected exit 2. If files are locked by another process TUI on Windows → exit 5 with locked path; POSIX removal succeeds and the next process no longer finds the plugin. | `{id, scope, target, removed:[relpath], trust_removed:bool}` | 0; 2 confirmation/usage; 3 no project; 4 not found in scope; 5 file locked; 6 permission. |
| `plugins enable ID [-y\|--yes]` | Validate candidate statically, compute digest, compare trust record. Show manifest version, source, digest, and permissions; when changed, show previous digest/permissions diff. Interactive TTY confirm defaults No; non-interactive/`--json` implies no prompt, so requires `--yes` else exit 2 `E_CONFIRMATION_REQUIRED`. On confirm write trust record `enabled=true` atomically (0600). Does **not** import plugin code. Takes effect next CLI/TUI process; reports `takes_effect:"next_start"`. | `{id, version, digest, source, permissions:{...}, changed:bool, previous_digest?, enabled:true, takes_effect:"next_start"}` | 0; 2 usage/confirmation; 4 unknown id; 6 permission; 8 invalid/incompatible/trust store corrupt. |
| `plugins disable ID` | Set `enabled=false` in trust store (record kept for audit/diff). Does not delete files or import code. A known candidate with no trust record is already disabled: return exit 0 with `changed:false`; an unknown id returns 4. Takes effect next process. | `{id, enabled:false, changed:bool, takes_effect:"next_start"}` | 0; 2 usage; 4 unknown id; 6 permission; 8 trust store corrupt. |
| `plugins doctor [ID]` | For selected id or all candidates: static validation + trust check + for trusted enabled valid plugins run guarded registration and manifest-vs-registration check in a child Python process via `python -m qwan_cli.plugins.doctor_child <id> ...` with 10 s timeout, scrubbed env, captured output, and rollback on failure. Child executes `register`/startup hooks only (does not invoke commands/themes visually; validates factories/providers are callable and themes instantiate `ThemeSpec`). Untrusted/disabled plugins are `skip`, invalid are `fail`. Emits per-plugin `{id,status:"ok"|"fail"|"skip",stage,message?,permissions?,digest?,details?}`. Never modifies trust or files. | `{plugins:[...], summary:{ok,fail,skip}}`; exit 1 if any selected plugin `fail`, 0 otherwise; trust store corrupt exits 8 before per-plugin data can be trusted. | 0; 1 plugin registration failed; 2 usage; 4 unknown id; 6 permission; 8 trust store corrupt. |

Common rules:

- `plugins` subcommand names are case-sensitive lowercase; unknown action is
  exit 2 (`E_USAGE`). `ID` is the manifest id, not a path (use
  `validate PATH`/`install PATH` for paths).
- `plugins list/info/doctor` never prompt and never load plugin code in the
  parent process except `doctor`'s isolated child.
- Human output tables follow `cli-theme.md`/`cli-output.md`; plain is TSV for
  `list` and `key: value` for single objects; JSON follows envelope rules.
- Plugin dirs containing invalid manifests appear as `invalid` entries in
  `list` with `id:null` in JSON; human/plain display the directory basename
  with status `invalid`. `info` on a known invalid directory basename reports
  its problems; `enable` on it fails 8.
- New/changed trust takes effect at next process start. There is no hot
  reload/unload of Python plugin modules in v1; the TUI plugin screen reflects
  this and offers `Re-check` after external file changes (which re-runs static
  discovery/trust status without importing changed code).

---

## 8. TUI plugin manager and integration points

The plugin manager screen (route `plugins`, `Alt-7`, `g p`, `qwan studio
--route plugins`, and `qwan plugins` TUI entry only via studio) is owned by
A45 with views under `views/plugins/` and commands under
`commands/plugins.py`; the underlying service is owned by A40/A41.

- Layout: table of plugins with `ID`, `VERSION`, `STATUS`, `PERMISSIONS`,
  `DESCRIPTION`; detail pane shows manifest/trust/source/digest/problems and
  actions `[Enable]`/`[Disable]`, `[Doctor]`, `[Uninstall]`, `[Reveal source]`
  (no external browser), `[Re-check]`. Enable/changed prompts use the standard
  confirmation modal listing permissions and digest diff; destructive
  uninstall uses the danger modal defaulting Cancel.
- No network install/browse actions. No "update plugin" actions.
- Plugin palette actions appear grouped under `Plugins` using manifest title
  and key hint if configured; plugin screens route via
  `plugin:<id>:<screen-id>` and show a breadcrumb
  `Plugins › <Plugin name> › <Screen>`.
- Plugin theme names appear in `theme.cycle` (`F2`) after built-ins only when
  enabled/trusted and successfully loaded; failure skips the theme with a
  toast and preserves the current theme.
- Widgets contributed by plugins are sandboxed only by exception containment
  and the API contract; a broken widget factory removes that widget/screen
  with an error panel; it does not crash the shell. Plugin keybindings only
  take effect when configured in `[keys.*]` by canonical action id.
- Startup never loads plugin modules just to populate the sidebar/palette;
  manifest metadata is enough. Loading occurs when a plugin command/action/
  screen/provider/theme is selected, or when `plugins doctor` runs.

---

## 9. Error codes and diagnostics

Plugin-related CLI error codes (all match `E_[A-Z0-9_]+`):

| Code | Exit | When |
|---|---|---|
| `E_PLUGIN_INVALID` | 8 | Manifest/schema/entry/package fails static validation or registration mismatches declarations. |
| `E_PLUGIN_INCOMPATIBLE` | 8 | `api` not 1 or `qwan` version constraint not satisfied. |
| `E_PLUGIN_UNTRUSTED` | 8 | No trust record, or digest/version/permissions differ from trusted record. |
| `E_PLUGIN_DISABLED` | 8 | Trust record has `enabled=false` and plugin was explicitly requested. |
| `E_PLUGIN_TRUST_STORE` | 8 | Trust store corrupt/unreadable/writable failure while modifying (permission may be 6 for OS permission denied when creating/writing store). |
| `E_PLUGIN_PERMISSION` | 6 | Declared permission missing/denied for a registration or gated service call. |
| `E_PLUGIN_HANDLER` | 1 | Plugin registration/handler/hook/widget/provider raised an uncaught error. |
| `E_PLUGIN_CONFLICT` | 8 | Duplicate contribution id/name within/between plugins or against built-ins, or manifest/registration conflict. |
| `E_OFFLINE` | 10 | Network-gated API called while offline policy active. |
| `E_PLUGIN_UI` | — | Not a CLI exit code; TUI-only diagnostic event for isolated widget/action failures, logged with component `plugin:<id>`. |

Diagnostics carry `source:"plugin:<id>"`; backend provider diagnostics use
`source:"plugin:<id>"` and preserve their own code in `diagnostics` while
envelope `error.code` is a CLI `E_*` code (`E_BACKEND_*` or plugin code)
matching the exit class. Tracebacks are never emitted to stdout and appear
only under `--debug` or log files, with redaction.

---

## 10. Versioning and compatibility

- `schema = "qwan-plugin/1"` version governs manifest syntax; `api = 1`
  governs Python API. Both are independent and must be supported by the CLI.
  Adding optional manifest fields or API methods is a minor change within
  schema/API 1; removing/renaming requires schema/API 2 and a CLI major.
- `qwan = ">=2.0.0,<3.0.0"` is evaluated against the CLI version from
  `qwan_cli/version.py`; native toolchain versions do not affect plugin
  compatibility.
- Plugin semantic versions are compared only as metadata/display; trust is
  bound to the full content digest, so a version-string bump without content
  matching still invalidates trust as `changed`.
- Unknown manifest keys, unknown permissions, unknown contribution kinds, and
  unknown API methods are rejected, not ignored (except `x-` extensions).
- Plugin writers should treat the public modules named in §5 as the complete
  ABI; any need for a new hook/provider method must be raised in
  `docs/swarm/coordination.md` and added to this spec before code relies on it.
