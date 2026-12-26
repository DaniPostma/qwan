# QWAN CLI — Package Layout, Contracts, and Agent Ownership

Status: **normative** for Run 2. Owner: A01. This file is the authoritative
source-tree and ownership map for the Python CLI under `cli/`. It implements
the stack lock in `cli-stack.md` and the behavior in the other seven
`docs/spec/cli-*.md` files.

> **Ownership note:** older provisional wave notes in
> `docs/swarm/coordination.md` / `claims.md` suggest generic `cli/src/design/`,
> `cli/src/shell/`, `cli/src/studio/`, and top-level `cli/src/commands/`
> folders. Those were placeholders before the stack gate; the package layout
> and A02–A45 map below are the CLI implementation contract. A44 reconciles
> the ledger/claims. No agent writes outside its listed `cli/` paths.

---

## 1. Repository tree

```text
cli/
  pyproject.toml                         # packaging, deps, console scripts (A44)
  README.md                              # CLI package/developer README (A44)
  src/qwan_cli/
    __init__.py                          # version + public package metadata (A02)
    __main__.py                          # python -m qwan_cli entry (A02)
    main.py                              # composition root + exit mapping (A02)
    version.py                           # CLI version constants (A02)

    core/
      __init__.py                        # public core re-exports (A03)
      exit_codes.py                      # ExitCode enum + helpers (A03)
      errors.py                          # QwanError hierarchy + code->exit (A03)
      models.py                          # shared dataclasses/types (A03)
      result.py                          # CommandResult/Event helpers (A03)
      atomic.py                          # atomic write/read/lock-safe I/O (A03)
      context.py                         # RunContext/CommandContext (A02)
      clock.py                           # monotonic/wall-clock abstraction (A02)
      ids.py                             # deterministic/ULID-like IDs (A02)

    config/
      __init__.py                        # config public surface (A04)
      schema.py                          # ConfigField/Schema validation (A04)
      loader.py                          # file loading/TOML selection (A04)
      validation.py                      # defaults + type diagnostics (A04)
      merge.py                           # deep-merge + precedence (A05)
      profiles.py                        # profile expansion/selection (A05)
      writer.py                          # atomic set/unset/edit helpers (A05)
      explain.py                         # provenance/candidate tracing (A05)
      fallback_toml.py                   # stdlib QWAN TOML subset (A05)

    platform/
      __init__.py                        # platform exports (A06)
      paths.py                           # PlatformPaths resolution (A06)
      terminal.py                        # TTY/TERM/color/width probe (A06)
      env.py                             # env lookup/parse helpers (A06)
      process.py                         # subprocess runner/capture/timeout (A07)
      locks.py                           # cross-platform file locks (A07)
      jobs.py                            # job/run record store + locking (A07)
      signals.py                         # signal/cancel bridging (A07)
      editor.py                          # VISUAL/EDITOR launch helper (A07)

    cli/
      __init__.py                        # parser/dispatch public surface (A08)
      args.py                            # FlagSpec/ArgumentSpec values (A08)
      parser.py                          # tokenizer, global/local flags (A08)
      registry.py                        # CommandRegistry + aliases (A08)
      dispatch.py                        # resolution + command invocation (A08)
      aliases.py                         # alias/conflict tables (A08)
      help.py                            # CommandSpec -> help text model (A09)
      completion_meta.py                 # metadata projection for shells (A08)

    output/
      __init__.py                        # renderer factory (A10)
      mode.py                            # OutputMode selection (A10)
      capabilities.py                    # TerminalProfile + tier logic (A10)
      sink.py                            # OutputSink + progress interfaces (A10)
      style.py                           # semantic SGR/style token emitter (A11)
      plain.py                           # stdlib plain renderer (A11)
      human.py                           # stdlib linear human renderer (A11)
      fallback.py                        # degraded/no-Rich renderer (A11)
      json_envelope.py                   # single-result JSON serializer (A12)
      ndjson.py                          # stream start/middle/terminal events (A12)
      serialize.py                       # deterministic JSON encoding helpers (A12)
      rich_console.py                    # lazy Rich console/style adapter (A13)
      rich_tables.py                     # tables/cards/responsive columns (A13)
      rich_boxes.py                      # panels/boxes/screen excerpts (A13)
      rich_progress.py                   # bars/spinners/stage output (A13)
      diagnostics.py                     # Diagnostic rendering helpers (A14)
      logging.py                         # logger, log-file JSONL, verbosity (A14)
      redact.py                          # secret/field redaction (A14)

    tui/
      __init__.py                        # lazy Textual exports (A15)
      app.py                             # QwanApp, screen stack, run loop (A15)
      screen.py                          # BaseScreen + lifecycle hooks (A15)
      services.py                        # TUI service container/bridge (A15)
      theme.py                           # ThemeSpec, apply_theme, CSS vars (A16)
      motion.py                          # easing/animator/timing policy (A16)
      tcss.py                            # generated Textual CSS helpers (A16)
      keymap.py                          # key parser/resolver/action table (A17)
      focus.py                           # focus stack/region traversal (A17)
      actions.py                         # built-in TUI action handlers (A17)
      widgets/
        __init__.py                      # widget exports (A18)
        base.py                          # Focusable/DataWidget contracts (A18)
        topbar.py                        # top bar + brand/rule (A18)
        sidebar.py                       # navigation sidebar/rail (A18)
        breadcrumbs.py                   # breadcrumb bar (A18)
        tabs.py                          # tab bar (A18)
        panes.py                         # splittable panes/dividers (A18)
        status.py                        # status bar + hints integration (A18)
        hints.py                         # key-hint row (A18)
        inputs.py                        # text input/checkbox/button wrappers (A18)
        table.py                         # virtualized data table (A20)
        tree.py                          # tree viewer (A20)
        logs.py                          # log pane (A20)
        progress.py                      # progress/bar/meter widgets (A20)
        chart.py                         # line/bar/spark charts (A20)
        badge.py                         # status glyph/word badges (A20)
        empty.py                         # empty/loading/error states (A20)
      overlays/
        __init__.py                      # overlay exports (A19)
        base.py                          # modal base + focus trap/scrim (A19)
        palette.py                       # command palette (A19)
        confirm.py                       # confirm dialog (A19)
        input.py                         # input prompt dialog (A19)
        toast.py                         # toast stack (A19)
        notifications.py                 # notification history overlay (A19)
        help.py                          # help overlay/tabs (A19)

    backends/
      __init__.py                        # backend public surface (A21)
      protocol.py                        # backend Protocols/events/errors (A21)
      registry.py                        # provider registry by kind/id (A21)
      native.py                          # shared native subprocess adapter (A21)
      compiler.py                        # compile backend service (A22)
      runtime.py                         # run/chat runtime costream service (A23)
      trainer.py                         # training loop/checkpoint service (A24)
      inspector.py                       # inspect/verify/model data service (A25)
      doctor.py                          # environment/project check service (A26)
      bench.py                           # benchmark runner/percentiles (A26)
      serve.py                           # loopback HTTP/bridge service (A26)

    commands/
      __init__.py                        # ordered built-in module list (A02)
      help.py                            # help command registration (A09)
      version.py                         # version command registration (A02)
      project.py                         # init, new (A27)
      compile.py                         # compile (A28)
      train.py                           # train (A29)
      run.py                             # run (A30)
      chat.py                            # chat (A30)
      inspect.py                         # inspect (A31)
      artifacts.py                       # ls, info, rm, pack, unpack (A31)
      doctor.py                          # doctor (A32)
      bench.py                           # bench (A32)
      toolchain.py                       # install, update, uninstall (A33)
      config.py                          # config (A34)
      serve.py                           # serve (A34)
      studio.py                          # studio (A35)
      plugins.py                         # plugins (A45)
      completions.py                     # completions (A42)

    views/
      __init__.py                        # screen registry/factories (A15)
      base.py                            # ViewContext/ViewSpec base (A15)
      studio.py                          # studio home + compiler monitor (A35)
      doctor.py                          # doctor dashboard (A36)
      train.py                           # train dashboard (A37)
      inspect.py                         # inspect explorer (A38)
      run.py                             # run/playground screen (A39)
      chat.py                            # chat screen (A39)
      plugins.py                         # plugin manager TUI (A45)

    plugins/
      __init__.py                        # plugin package marker (A40)
      manifest.py                        # qwan-plugin/1 parse/validate (A40)
      discovery.py                       # path scan/order/duplicates (A40)
      trust.py                           # digest + trust store I/O (A40)
      manager.py                         # list/info/install/enable services (A40)
      api.py                             # public PluginApi/context/result types (A41)
      permissions.py                     # PermissionSet + gated services (A41)
      isolation.py                       # guarded import/stdout capture/rollback (A41)
      loader.py                          # lazy ensure_loaded/lifecycle (A41)
      doctor_child.py                    # isolated registration child (A41)
      builtin/__init__.py                # bundled plugin namespace (A40)

    completions/
      __init__.py                        # generator dispatch (A42)
      bash.py                            # bash completion script (A42)
      zsh.py                             # zsh completion script (A42)
      fish.py                            # fish completion script (A42)
      powershell.py                      # PowerShell script (A42)

    data/
      __init__.py                        # package-data path helper (A43)
      themes/qwan-dark.toml              # default theme (A43)
      themes/qwan-light.toml             # light theme (A43)
      themes/qwan-high-contrast.toml     # high-contrast theme (A43)
      themes/qwan-mono.toml              # monochrome theme (A43)
      schemas/config.schema.json         # Config JSON schema (A43)
      schemas/plugin.schema.json         # qwan-plugin/1 JSON schema (A43)
      schemas/qwanpack.schema.json       # qwanpack/1 JSON schema (A43)
      schemas/envelope.schema.json       # result/error/event schema (A43)
      templates/project-minimal.json     # init/new templates (A43)
      templates/project-chat.json        # init/new templates (A43)
      templates/project-retrieval.json   # init/new templates (A43)
      templates/plugin/                  # plugins scaffold files (A43)

    testing/                             # not imported by production code (A44)
      __init__.py
      harness.py                         # static/hand-run fixture loader
      fixtures/                          # JSON command/result fixtures
      static_review.py                   # inspection checklist helpers

  tests/                                 # integrator/smoke suite, not run by swarm (A44)
    smoke/                               # fixture-driven command cases
```

`pyproject.toml` package discovery includes `qwan_cli` and package data under
`data/`. `version.py` is the single runtime version source (`__version__ =
"2.0.0"`, `SCHEMA_VERSION = "1.0"`, `PLUGIN_API_VERSION = 1`).

---

## 2. Layer graph and import rules

### 2.1 Dependency direction

```text
                    main.py (composition root)
                 /            |              \
             cli/           commands/       views/
              |            /   |    \          |
              v           v    v     v         v
          core/ <--- output/  backends/ <--- tui/
            ^          ^          ^
            |          |          |
         config/    platform/  plugins/ (API inversion: loaded by composition,
            \          /         never imported by core/config/platform/backends)
             v        v
               data/ (package data only)
```

Allowed imports (module-level unless noted):

| Package | May import | Must not import |
|---|---|---|
| `core/` | stdlib, `core/` | `config`, `platform`, `cli`, `output`, `tui`, `backends`, `commands`, `views`, `plugins`, `rich`, `textual` |
| `config/` | stdlib, `core/`; `tomllib` on 3.11+, `tomli` on 3.10 | `platform`, `cli`, `output`, `tui`, `backends`, `commands`, `views`, `plugins`, `rich`, `textual` |
| `platform/` | stdlib, `core/` | `config`, `cli`, `output`, `tui`, `backends`, `commands`, `views`, `plugins`, `rich`, `textual` |
| `data/` | package data only (no runtime imports) | everything |
| `output/` | stdlib, `core/`, `platform/terminal.py`, `config` types only via parameters | `tui`, `commands`, `views`, `plugins`, `backends`; Textual never imported in `output/`; Rich only lazily in `rich_*` modules/functions; `plain.py`/`json_envelope.py`/`ndjson.py`/`fallback.py`/`style.py` never import Rich/Textual |
| `cli/` | stdlib, `core/`, `cli/`; `help.py` may build plain text via `output` callbacks passed in | `tui`, `views`, `commands` (except composition via `main.py`); no Rich/Textual |
| `backends/` | stdlib, `core/`, `platform/`, `config` model types via params | `tui`, `views`, `commands`, `output` (writes via sink passed in), `plugins` (receives provider objects from registry), Rich/Textual |
| `tui/` | stdlib, `core/`, `output/style.py` and `output` sink types; `textual` imported lazily here and in `views/` | `config`, `backends`, `commands`, `plugins`, `cli`; no direct `rich` console construction outside Textual |
| `views/` | `tui/`, `core/`, `output/` sinks, backend service protocols from `backends/protocol.py` | `commands/`, `config/loader`, `plugins/api` direct mutation; `views` must not print or parse CLI args |
| `commands/` | stdlib, `core/`, `config/`, `platform/`, `output/`, `backends/`; lazily imports `views` only in TUI branch | `plugins` (use plugin manager via `commands/plugins.py` only); no `rich`/`textual` at module import |
| `plugins/` | stdlib, documented public `core`/`backends.protocol`/`tui.theme` model types, `config` values via context | private `_` modules, `commands`/`views` internals; plugin contributions register through API into staging registry |
| `completions/` | stdlib, `core/`, `cli/registry.py` metadata | `tui`, `views`, `backends`, `plugins` runtime, Rich/Textual |
| `testing/` | any (manual/harness only) | imported by any production module |

Additional hard rules:

1. **No direct output writes.** Only `output/` and `tui/` touch
   `sys.stdout`/`sys.stderr`/terminal streams. Services, commands, views, and
   plugins return typed data/events or use `OutputSink`/`Logger`. Plugin direct
   writes are captured by `plugins/isolation.py`.
2. **No direct exits.** Only `main.py` calls `sys.exit`. Handlers return
   `CommandResult` or raise `QwanError`; `ExitCode` mapping is centralized in
   `core/exit_codes.py`/`core/errors.py`.
3. **Lazy UI imports.** `main.py`, `core/`, `config/`, `platform/`, `backends/`,
   `output/plain.py`, `output/json_envelope.py`, `output/ndjson.py`,
   `commands/`, and `plugins/` import no `rich`/`textual` at module import
   time. `qwan --version`, `--help`, `--plain`, `--json`, and fallback paths
   must work when Textual/Rich are missing.
4. **No shell execution.** `platform/process.py` and plugin gated process API
   use argument arrays, never `shell=True`; `platform/editor.py` splits editor
   commands via POSIX `shlex` rules with documented limits.
5. **Pure formatting.** Renderers never mutate `CommandResult`, config, or
   registry state. Views never mutate config/artifacts/services outside service
   methods.
6. **Determinism.** All collections exposed in machine output have documented
   sort keys in their command/service owner; `data/`/fixtures use deterministic
   JSON with sorted map keys.
7. **No forbidden dependencies or placeholders.** The allowed dependency list
   is exactly `cli-stack.md` §4. No `TODO`, `FIXME`, `pass`-only handlers,
   `NotImplementedError` for advertised behavior, or fabricated output.

### 2.2 Cross-layer data flow

```text
argv -> main.py -> core.RunContext (config/profile/caps)
               -> cli.parser (CommandSpec rules)
               -> commands.<module>.handler(CommandContext, ParsedArgs)
                    -> backends.<service> (native adapter/subprocess)
                    -> core.CommandResult (data + diagnostics)
               -> output.emit(mode, result, caps, theme) -> stdout/stderr
               -> exit code from result/error mapping

TUI: main.py -> views.<screen>.create(ctx) -> tui.QwanApp(view_spec)
             -> services (same backend/processor methods as commands)
             -> widgets/overlays -> Textual -> terminal
```

Commands and TUI screens are peers over the same backend/service layer; a
screen never invokes a command handler just to get data.

---

## 3. Ownership map (A02–A45)

Every path in Section 1 has exactly one owner. An agent may add new files only
inside its owned directories, and must update its report; cross-owner needs go
through `docs/swarm/coordination.md`. Reports list actual shipped files and
state that verification was by inspection only.

| Agent | CLI ownership (all under `cli/`) | Responsibilities / required contracts |
|---|---|---|
| **A02** | `src/qwan_cli/__init__.py`, `__main__.py`, `main.py`, `version.py`, `core/context.py`, `core/clock.py`, `core/ids.py`, `commands/__init__.py`, `commands/version.py` | Composition root, entry-point behavior (`qwan`, `qwan-tui`, `python -m`), `RunContext` construction, service container, lazy imports, version/schema/plugin-api constants, `version` command + `--version`, built-in command module list, deterministic ID/time helpers. Must not import Rich/Textual at module import. |
| **A03** | `src/qwan_cli/core/__init__.py`, `core/exit_codes.py`, `core/errors.py`, `core/models.py`, `core/result.py`, `core/atomic.py` | Normative shared models/enums, `QwanError` hierarchy, all exit-code mappings (0–14 + signal), `CommandResult`/event helpers, atomic write/fsync/rename, path-safe read helpers. Owns contract dataclasses used by all layers (§4). |
| **A04** | `src/qwan_cli/config/__init__.py`, `config/schema.py`, `config/loader.py`, `config/validation.py` | Config schema matching `cli-precedence.md` §7, TOML reader selection (3.11 `tomllib`, 3.10 `tomli` if present else fallback reader interface), strict file loading and validation diagnostics, `Config` typed access, package schema JSON alignment with A43. |
| **A05** | `src/qwan_cli/config/merge.py`, `config/profiles.py`, `config/writer.py`, `config/explain.py`, `config/fallback_toml.py` | Deep-merge precedence and provenance, profile selection/expansion, config set/unset/profile-use atomic writing, `explain` candidate data, restricted stdlib TOML subset reader for QWAN config grammar (arrays/tables/scalars/dotted keys; clear errors for unsupported syntax). |
| **A06** | `src/qwan_cli/platform/__init__.py`, `platform/paths.py`, `platform/terminal.py`, `platform/env.py` | `PlatformPaths` for Linux/macOS/Windows + QWAN/XGD overrides, TTY/TERM/COLORTERM/NO_COLOR/FORCE_COLOR/CI terminal probe and width, environment parse/validation helpers. No config imports. |
| **A07** | `src/qwan_cli/platform/process.py`, `platform/locks.py`, `platform/jobs.py`, `platform/signals.py`, `platform/editor.py` | Argument-array subprocess runner with capture/timeouts/signal forwarding, file lock acquisition/stale PID detection, append-only JSONL job/run records + state transitions, graceful cancel/SIGINT/SIGTERM bridging, `$VISUAL`/`$EDITOR` launcher. |
| **A08** | `src/qwan_cli/cli/__init__.py`, `cli/args.py`, `cli/parser.py`, `cli/registry.py`, `cli/dispatch.py`, `cli/aliases.py`, `cli/completion_meta.py` | Custom parser for global + command flags/positionals/`--`, last-wins scalars, repeatables, conflicts, aliases, help metadata model (`CommandSpec`/`FlagSpec`/`ArgumentSpec`), command registry and dispatch through `QwanError` mapping; no argparse/Click/Typer. |
| **A09** | `src/qwan_cli/cli/help.py`, `commands/help.py` | `help [COMMAND] [--all]` command and help renderer model from `CommandSpec` (usage, args, flags, examples, exit codes, aliases, see-also); shared with TUI help/command palette metadata; plain/width-aware prose. |
| **A10** | `src/qwan_cli/output/__init__.py`, `output/mode.py`, `output/capabilities.py`, `output/sink.py` | Output mode resolution (human/plain/json, conflicts), `TerminalProfile` capability resolution consistent with `cli-output.md` §5, `OutputSink`/progress/cancel interfaces, renderer factory. No Rich/Textual import. |
| **A11** | `src/qwan_cli/output/style.py`, `output/plain.py`, `output/human.py`, `output/fallback.py` | Stdlib plain renderer (§4), linear human/fallback renderer for non-TTY/ASCII/no-UI-deps, semantic style token emission (ANSI only when allowed; zero ANSI under `--color never`), table/box ASCII/Unicode primitives fallback. No Rich. |
| **A12** | `src/qwan_cli/output/json_envelope.py`, `output/ndjson.py`, `output/serialize.py` | Single-result envelope serializer, NDJSON `start`/middle/terminal event framing, finite-number/UTF-8/sorted-key deterministic JSON helpers, error envelope projection. Stdlib only. |
| **A13** | `src/qwan_cli/output/rich_console.py`, `output/rich_tables.py`, `output/rich_boxes.py`, `output/rich_progress.py` | Lazy Rich adapter for human mode: responsive tables, boxes, cards, progress/stage lines, spinners, syntax/theme style mapping. Must degrade to A11 output when Rich import fails. Consumes `TerminalProfile`/`ThemeSpec`; no Textual. |
| **A14** | `src/qwan_cli/output/diagnostics.py`, `output/logging.py`, `output/redact.py` | Diagnostic rendering (human/plain/JSON agreement), verbosity/quiet/debug conflicts, stderr + JSONL log file writing, component loggers, field-name/secret redaction. |
| **A15** | `src/qwan_cli/tui/__init__.py`, `tui/app.py`, `tui/screen.py`, `tui/services.py`, `views/__init__.py`, `views/base.py` | Lazy Textual app bootstrap, screen stack, TUI service container, ViewContext/ViewSpec/view factory registry, alt-screen/suspend/resume and terminal restore on all exits/signals, view lifecycle; Textual availability errors (`E_TUI_UNAVAILABLE`). |
| **A16** | `src/qwan_cli/tui/theme.py`, `tui/motion.py`, `tui/tcss.py` | `ThemeSpec` loader/apply, CSS variable generation from tokens, built-in/plugin theme selection and cycling, motion/easing engine and reduced-motion zero-duration policy, animation scheduling caps. No hardcoded colors outside theme modules. |
| **A17** | `src/qwan_cli/tui/keymap.py`, `tui/focus.py`, `tui/actions.py` | Canonical key parsing/chord state, mode/screen/global resolution, protected keys, config validation helpers for `[keys.*]`, focus stack/regions/memory/modal traps, built-in action catalog and handlers (palette open, quit, refresh, sidebar/context toggle, screen navigation). |
| **A18** | `src/qwan_cli/tui/widgets/__init__.py`, `widgets/base.py`, `widgets/topbar.py`, `widgets/sidebar.py`, `widgets/breadcrumbs.py`, `widgets/tabs.py`, `widgets/panes.py`, `widgets/status.py`, `widgets/hints.py`, `widgets/inputs.py` | Shell chrome widgets and base contracts, focus/key/click behavior, responsive breakpoints/sidebar rail/panes, input/button/checkbox wrappers, status/hints derived from live keymap. Presentation-only; data via callbacks/specs. |
| **A19** | `src/qwan_cli/tui/overlays/__init__.py`, `overlays/base.py`, `overlays/palette.py`, `overlays/confirm.py`, `overlays/input.py`, `overlays/toast.py`, `overlays/notifications.py`, `overlays/help.py` | Modal base with focus trap/scrim/cancel, command palette (screens/commands/recent, `:` command mode, filtering, selection), confirm/input dialogs defaulting safe, toast stack with dwell/error persistence, notification history, help overlay tabs driven by live keymap/registry. |
| **A20** | `src/qwan_cli/tui/widgets/table.py`, `widgets/tree.py`, `widgets/logs.py`, `widgets/progress.py`, `widgets/chart.py`, `widgets/badge.py`, `widgets/empty.py` | Data widgets: virtualized tables/sorting/selection markers, tree viewer, log pane, progress bars/meters, ASCII/Unicode line/bar charts, status badges, empty/loading/error states. All style from tokens; no color-only meaning. |
| **A21** | `src/qwan_cli/backends/__init__.py`, `backends/protocol.py`, `backends/registry.py`, `backends/native.py` | Backend protocols/event/error types, provider registry by kind/id, shared native subprocess runner (safe env, cwd, args, NDJSON parse, timeout/cancel, capability/version cache), response envelope normalization. No Rich/Textual/plugin imports. |
| **A22** | `src/qwan_cli/backends/compiler.py` | Compiler backend service: compile/check invocation over A21 native runner, flags → backend args (no silent drops), progress/diagnostics events, temp output/lock/atomic finalize hooks, `E_BACKEND_*` mapping, artifact info normalization. |
| **A23** | `src/qwan_cli/backends/runtime.py` | Runtime/chat service: model load validation, prompt/chat generation streaming events, cancellation, token/usage normalization, context/model errors, session-turn streaming contract shared by `run`, `chat`, TUI screens. |
| **A24** | `src/qwan_cli/backends/trainer.py` | Trainer service: run records/events, graceful checkpoint-stop cancellation, checkpoint listing/rotation helpers, resume validation, final output handoff/atomic promote, metrics/checkpoint events. Owns no TUI. |
| **A25** | `src/qwan_cli/backends/inspector.py` | Inspector/artifact metadata service: qbin overview/meta/sections/tensors/graph/tokenizer/index/patterns/strings, pagination/selection models, verify checksum path, `info`-level lightweight reads, unsupported-area errors (`E_BACKEND_UNSUPPORTED`). |
| **A26** | `src/qwan_cli/backends/doctor.py`, `backends/bench.py`, `backends/serve.py` | Doctor checks/service model and safe fix logic, benchmark runner/nearest-rank stats/baseline compare, loopback HTTP bridge/studio server service (routes, auth, CORS, body limits, graceful shutdown) per `cli-commands.md` §9.2/§11. No TUI. |
| **A27** | `src/qwan_cli/commands/project.py` | `init`, `new` commands/handlers: template rendering from A43 data, project scaffold/atomic writes, initialized-project checks, `--force` rules, target discovery/conflict flags. |
| **A28** | `src/qwan_cli/commands/compile.py` | `compile` command spec/flags/validation, invokes A22 compiler service, lock/output/atomic result, `--check`, artifact registry update, diagnostics/dry output, `--tui` handoff to A35 view via view spec (lazy import). |
| **A29** | `src/qwan_cli/commands/train.py` | `train` command spec/flags/validation, invokes A24 trainer service, run record/lock/out behavior, streaming NDJSON event shaping, Ctrl-C graceful cancel semantics, `--tui` handoff to A37 view (lazy import). |
| **A30** | `src/qwan_cli/commands/run.py`, `commands/chat.py` | `run` and `chat` command specs/flags, model/prompt/session resolution, line-mode chat REPL + slash commands, piped stdin turns, NDJSON stream shaping, `--tui` handoff to A39 views (lazy import). |
| **A31** | `src/qwan_cli/commands/inspect.py`, `commands/artifacts.py` | `inspect`, `ls`, `info`, `rm`, `pack`, `unpack` commands/handlers: artifact registry read/write helpers, area/table pagination, TUI inspect handoff (lazy import A38), deterministic `.qwanpack` create/verify/extract, confirmation/safety/partial-batch exit rules. |
| **A32** | `src/qwan_cli/commands/doctor.py`, `commands/bench.py` | `doctor` and `bench` command specs/flags/output: TUI handoff to A36, `--watch` line snapshots/NDJSON, check filtering/strict/exit behavior, benchmark suite/model/spec/baseline resolution and result rendering, `--save`. |
| **A33** | `src/qwan_cli/commands/toolchain.py` | `install`, `update`, `uninstall` command specs and local bundle verification/copy/promote/rollback/purge logic over platform paths/locks, SHA256SUMS verification, confirmation rules, restart hints. No network/pip execution. |
| **A34** | `src/qwan_cli/commands/config.py`, `commands/serve.py` | `config` subcommands (list/get/set/unset/explain/validate/path/edit/profile) over A04/A05 services/editor, `serve` CLI flag/auth/CORS validation/startup output/service lifecycle over A26 serve service. |
| **A35** | `src/qwan_cli/commands/studio.py`, `views/studio.py` | `studio` command flags/routes/plain summary/persistence and studio home + compiler build-monitor screens, view specs, navigation/palette bindings for those screens. |
| **A36** | `src/qwan_cli/views/doctor.py` | Doctor dashboard screen (check list/status/detail/fix/recheck/watch/pause), view specs/actions `doctor.recheck`, `doctor.toggle_watch`, `doctor.fix_safe`, error/empty states. |
| **A37** | `src/qwan_cli/views/train.py` | Train dashboard screen (run summary, metrics table, loss chart, checkpoints, logs panes; actions `train.focus_logs`, `train.focus_checkpoints`, cancel behavior/quit confirm), uses A24/A20. |
| **A38** | `src/qwan_cli/views/inspect.py` | Inspect explorer screen (area tabs, tensor/section/graph/tokenizer/index trees/tables, detail pane, pagination/search, verify/preview actions), uses A25/A20. |
| **A39** | `src/qwan_cli/views/run.py`, `views/chat.py` | Run/playground and chat screens (prompt composer, streaming response, session sidebar/header, slash-command palette integration, cancel/quit/focus behavior), uses A23/A20/A19. |
| **A40** | `src/qwan_cli/plugins/__init__.py`, `plugins/manifest.py`, `plugins/discovery.py`, `plugins/trust.py`, `plugins/manager.py`, `plugins/builtin/__init__.py` | Manifest TOML parsing/static validation, package discovery/priority/duplicates, deterministic digest + atomic trust store, static plugin manager service (list/info/validate/install/scaffold/enable/disable/uninstall/doctor orchestration data). Never imports plugin entry code in parent process. |
| **A41** | `src/qwan_cli/plugins/api.py`, `plugins/permissions.py`, `plugins/isolation.py`, `plugins/loader.py`, `plugins/doctor_child.py` | Public API major 1 surface, permission checks/gated services, guarded import/registration/rollback/stdout capture/exception isolation, lazy loader/lifecycle/callback containment, isolated doctor child entry point, manifest-vs-registration validation. |
| **A42** | `src/qwan_cli/completions/__init__.py`, `completions/bash.py`, `completions/zsh.py`, `completions/fish.py`, `completions/powershell.py`, `commands/completions.py` | `completions` command and shell script generators from registry metadata/aliases/global flags (no plugin code import), atomic `--install` under data completions dir, strict quoting/escaping and deterministic output. |
| **A43** | `src/qwan_cli/data/**` (all files listed in Section 1) | All theme TOML data (palette hex/256/16, glyph maps, durations, gradients matching `cli-theme.md`), project/plugin templates, JSON schemas for config/plugin/qwanpack/envelope. Must stay schema-consistent with code owners; no executable code. |
| **A44** | `cli/pyproject.toml`, `cli/README.md`, `src/qwan_cli/testing/**`, `cli/tests/**` | Packaging metadata/entry points/package data matching `cli-stack.md` §3, fixture JSON and static-review harness (never run/imported in production), CLI README, smoke fixture definitions for later integrator. Also integration-captain reconciliation outside these CLI files per coordination ledger. **Does not implement product features owned by others.** |
| **A45** | `src/qwan_cli/commands/plugins.py`, `src/qwan_cli/views/plugins.py` | `qwan plugins` CLI command family flags/confirmations/table output over A40/A41 services, and plugin manager TUI screen (list/detail/enable/disable/doctor/uninstall/recheck, permission/digest confirmation modals), view specs/actions. |

### 3.1 Ownership rules

- A file has one owner. Shared types belong in `core/models.py` (A03); changes
  requested by another agent go through A03/A44, not by editing the file.
- Do not create duplicate packages under `cli/src/` outside this tree (no
  parallel `design/`, `shell/`, `studio/`, `commands/train/` implementation
  trees). A44 marks the older provisional claims superseded for CLI code.
- UI styling changes belong to A16 + A43 themes/widget owners; screen owners
  compose widgets and never hardcode color/style literals.
- Command owners own their flag validation and result shape; backend owners own
  native protocol/argument mapping. A command must pass every supported flag
  through and surface backend unsupported-capability errors honestly.
- `commands/__init__.py` lists command modules explicitly in deterministic
  registration order; adding a command module requires coordinating with A02
  rather than implicit directory scanning. Plugin commands are never added to
  this list.
- A44 must not "fix" product code silently; gaps go to the owning agent or are
  resolved by the integrator with a recorded note. No agent compiles, builds,
  runs, tests, checks, lints, or uses git during the swarm pass.

---

## 4. Shared contracts (normative names and shapes)

The dataclasses below live in `qwan_cli/core/models.py` (or the module noted)
and are imported by all layers. Implementers may add helper methods, but field
names/meanings are fixed. All containers use `tuple`/`list` per schema and are
deterministically ordered.

### 4.1 Exit codes and errors (`core/exit_codes.py`, `core/errors.py`)

```python
class ExitCode(IntEnum):
    OK = 0
    FAILED = 1
    USAGE = 2
    CONFIG = 3
    NOT_FOUND = 4
    CONFLICT = 5
    PERMISSION = 6
    BACKEND = 7
    INTEGRITY = 8
    CANCELLED = 9
    TRANSPORT = 10
    PARTIAL = 11
    TUI_UNAVAILABLE = 12
    RESERVED = 13
    PLATFORM = 14

@dataclass(frozen=True)
class Diagnostic:
    severity: Literal["error", "warning", "info"]
    code: str                   # E_* or backend code verbatim
    message: str
    source: str | None = None   # cli|compiler|runtime|trainer|plugin:<id>
    file: str | None = None
    line: int | None = None
    column: int | None = None
    end_line: int | None = None
    end_column: int | None = None
    hint: str | None = None
    detail: str | None = None

class QwanError(Exception):
    code: str                   # ^E_[A-Z0-9_]+$
    message: str                # one-line, no trailing period/ANSI
    exit_code: ExitCode
    hint: str | None = None
    detail: str | None = None
    retryable: bool = False
    context: dict[str, object] = field(default_factory=dict)
    diagnostics: tuple[Diagnostic, ...] = ()
    # optional cause chain kept for --debug; never JSON-serialized raw

class UsageError(QwanError): ...            # exit 2 (E_USAGE / E_FLAG_CONFLICT / E_CONFIRMATION_REQUIRED)
class ConfigError(QwanError): ...           # exit 3
class NotFoundError(QwanError): ...         # exit 4
class ConflictError(QwanError): ...         # exit 5
class PermissionError_(QwanError): ...      # exit 6 (name avoids builtin shadow in module)
class BackendError(QwanError): ...          # exit 7 (E_BACKEND_*)
class IntegrityError_(QwanError): ...       # exit 8
class CancelledError_(QwanError): ...       # exit 9
class TransportError(QwanError): ...        # exit 10
class PartialError(QwanError): ...          # exit 11 (data preserved)
class TuiUnavailableError(QwanError): ...   # exit 12
class PlatformError(QwanError): ...         # exit 14
```

`core/errors.py` exposes `error_for_code(code, message, **fields) ->
QwanError` for code-based mapping (e.g., plugin/backend codes), plus
`exit_code_for_exception(exc)`. Backend `diagnostics` with `severity="error"`
force exit 1 unless a more specific `QwanError` exit class is already raised.
Handlers never instantiate arbitrary subclasses with mismatched exit codes.

### 4.2 Command and parser contracts

```python
@dataclass(frozen=True)
class ArgumentSpec:
    name: str
    kind: Literal["value", "path", "int", "float", "enum", "rest"]
    required: bool = False
    choices: tuple[str, ...] = ()
    metavar: str | None = None
    help: str = ""

@dataclass(frozen=True)
class FlagSpec:
    names: tuple[str, ...]          # e.g. ("-o", "--out"); first long canonical
    dest: str                       # config/args key
    kind: Literal["bool", "count", "value", "path", "int", "float", "enum", "repeat"]
    default: object = None
    choices: tuple[str, ...] = ()
    negates: str | None = None      # e.g. "--no-index" -> dest index False
    conflicts: tuple[str, ...] = () # dests, symmetry validated at registration
    metavar: str | None = None
    help: str = ""

@dataclass(frozen=True)
class CommandSpec:
    name: str                       # canonical top-level or plugin-id:name
    group: str
    summary: str
    description: str = ""
    aliases: tuple[str, ...] = ()
    arguments: tuple[ArgumentSpec, ...] = ()
    flags: tuple[FlagSpec, ...] = ()
    examples: tuple[str, ...] = ()
    output_kind: Literal["record", "table", "stream", "script", "prose"] = "record"
    tui_mode: Literal["none", "optional", "default", "always"] = "none"
    tui_route: str | None = None
    handler: Callable[["CommandContext", "ParsedArgs"], "CommandResult"] | None = None
    plugin_id: str | None = None
    hidden: bool = False

@dataclass
class ParsedArgs:
    command: str
    positionals: tuple[str, ...]
    values: dict[str, object]
    provided: frozenset[str]         # dest names explicitly set by flags
    argv_rest: tuple[str, ...] = ()

@dataclass
class CommandResult:
    data: object                     # dict/list per command schema, or None on error
    diagnostics: tuple[Diagnostic, ...] = ()
    status: Literal["ok", "partial", "error"] = "ok"
    ok: bool = True                  # invariant: ok == (status == "ok")
    # envelope metadata (elapsed/profile/mode/version) is added by main/output
```

`CommandContext` (owned A02 in `core/context.py`) carries `runtime: RunContext`,
`output: OutputSink`, `cancel: CancelToken`, `services` accessors for backend
services/plugin manager/artifact store, `plugin: PluginContext | None`, and
`started_monotonic`. Commands access services only through it; no globals.

### 4.3 Runtime/config/platform contracts

```python
@dataclass(frozen=True)
class PlatformPaths:
    config_file: Path
    system_config_files: tuple[Path, ...]
    data_home: Path
    state_home: Path
    cache_home: Path
    runtime_dir: Path
    logs_dir: Path
    toolchain_dir: Path
    plugins_dir: Path
    completions_dir: Path
    catalog_file: Path
    trust_file: Path
    completions_installed_dir: Path

@dataclass(frozen=True)
class TerminalProfile:
    tier: Literal["truecolor", "256", "16", "ascii"]
    color_depth: Literal["24", "8", "4", "none"]
    color_enabled: bool
    unicode: bool
    ascii: bool
    tty_in: bool
    tty_out: bool
    tty_err: bool
    width: int                       # resolved 20..1000
    height: int | None
    motion: bool                     # False = reduced motion
    screen_reader: bool
    theme_name: str
    platform: str                    # linux|darwin|windows

@dataclass(frozen=True)
class OutputMode:
    name: Literal["human", "plain", "json"]
    stream: bool = False             # NDJSON stream for documented commands
    interactive: bool = False
    color: bool = True
    width: int = 80
```

`Config` (A04) is an immutable typed view over validated TOML with attribute
access for documented sections (`output.mode`, `compile.threads`, etc.),
`get(key) -> ConfigValue`, `source(key) -> Provenance`, `raw` mapping, and
`plugin_section(id) -> Mapping[str, object]`. `Provenance` matches
`cli-precedence.md` §2/§8 (`type`, `path`, `env_name`, `profile`). Unknown
config keys fail validation; `x-` extensions are preserved in raw layers only.

### 4.4 Output and diagnostics contracts

```python
class OutputSink(Protocol):
    mode: OutputMode
    caps: TerminalProfile
    def emit_result(self, result: CommandResult, *, command: str,
                    meta: Mapping[str, object]) -> None: ...
    def emit_event(self, event: Mapping[str, object]) -> None: ...  # NDJSON/TUI
    def emit_diagnostic(self, diag: Diagnostic) -> None: ...
    def progress(self, *, stage: str, current: int | None, total: int | None,
                 message: str | None = None) -> None: ...
    def log(self, level: str, component: str, message: str,
            fields: Mapping[str, object] | None = None) -> None: ...
    def close(self) -> None: ...    # flush/defensive erase, never exits
```

- `render_mode` selection and tier resolution happen only in `output`; commands
  receive the resolved sink.
- JSON envelope/event objects are constructed by A12 from `CommandResult` and
  `Diagnostic`; nobody hand-builds envelope JSON in command modules.
- Progress/stage output goes through `OutputSink.progress`, implemented by A11
  (plain/fallback) or A13 (Rich) and no-op in JSON.

### 4.5 TUI contracts

```python
@dataclass(frozen=True)
class ViewSpec:
    id: str                          # home|compiler|doctor|train|inspect|run|chat|plugin:<id>:<screen>
    title: str
    route: str                       # initial route key
    screen_factory: Callable[[ViewContext], Screen]
    actions: tuple[ActionSpec, ...] = ()
    key_hints: tuple[str, ...] = ()  # action ids, rendered via keymap
    breadcrumb: tuple[str, ...] = ()

@dataclass
class ViewContext:
    runtime: RunContext
    view: ViewSpec
    services: ServiceContainer       # backend services, managers
    output: OutputSink
    cancel: CancelToken
    keymap: Keymap
    theme: ThemeSpec
    focus: FocusAPI
    palette: PaletteAPI
    toast: ToastAPI
    close_requested: bool = False
    def run_worker(self, fn, *args, **kwargs) -> WorkerHandle: ...
    def request_screen(self, view_id: str, **params) -> None: ...

@dataclass(frozen=True)
class ActionSpec:
    id: str                          # built-in or plugin:<id>:<action>
    title: str
    handler_name: str | None = None  # bound by view/action runtime
    screen: str | None = None
    protected: bool = False
    default_keys: tuple[str, ...] = ()

@dataclass(frozen=True)
class ThemeSpec:
    name: str
    base: str | None                 # e.g. "qwan-dark" for plugin partial themes
    mode: Literal["dark", "light"]
    palette: Mapping[str, ColorToken]     # token -> {hex, x256, ansi16}
    glyphs: Mapping[str, str]             # semantic glyph name -> Unicode glyph
    durations_ms: Mapping[str, int]
    gradients: tuple[GradientSpec, ...] = ()

@dataclass(frozen=True)
class ColorToken:
    hex: str
    x256: int
    ansi16: str

@dataclass(frozen=True)
class Keymap:
    profile: Literal["default", "vim"]
    chord_timeout_ms: int
    confirm_y: bool
    global_bindings: Mapping[str, str]       # canonical key -> action id
    screen_bindings: Mapping[str, Mapping[str, str]]
    # resolution helpers: resolve(key_event, mode, screen, in_input) -> action id|None
```

Widget base (`tui/widgets/base.py`) extends Textual widgets with QWAN
lifecycle hooks (`on_view_enter`, `on_view_leave`, `apply_theme(theme)`) and
exposes accessible labels/summary; factories are pure with respect to config.
Screen classes live in `views/` and are constructed only by `tui/app.py`
through `ViewSpec.screen_factory`.

### 4.6 Backend contracts

```python
class BackendKind(str, Enum):
    COMPILER = "compiler"
    RUNTIME = "runtime"
    TRAINER = "trainer"
    INSPECTOR = "inspector"
    DOCTOR = "doctor"
    BENCH = "bench"

@dataclass(frozen=True)
class BackendEvent:
    type: Literal["progress", "log", "diagnostic", "token", "checkpoint",
                  "snapshot", "result", "error"]
    data: Mapping[str, object]
    seq: int = 0

@dataclass(frozen=True)
class BackendCapabilities:
    kind: BackendKind
    provider_id: str
    version: str | None = None
    flags: frozenset[str] = frozenset()
    areas: frozenset[str] = frozenset()
    notes: tuple[str, ...] = ()

class CompilerBackend(Protocol):
    def capabilities(self) -> BackendCapabilities: ...
    def compile(self, request: CompileRequest, ctx: ProviderContext) -> Iterator[BackendEvent]: ...
    def check(self, request: CompileRequest, ctx: ProviderContext) -> Iterator[BackendEvent]: ...
```

Equivalent runtime (`generate`, `chat`), trainer (`start`, `resume`,
`list_checkpoints`), inspector (`overview`, `query_area`, `verify`), doctor
(`checks`, `fix`), bench (`bench`) protocols live in `backends/protocol.py`.
Requests are frozen dataclasses; results are yielded as `BackendEvent` or
returned frozen result models (`CompileOutcome`, `InspectPage`,
`BenchOutcome`, etc.). Native adapter A21 maps NDJSON events exactly into
`BackendEvent`; it never prints. Plugin providers implement the same
protocols via `PluginApi.providers.register`; canonical provider id is
`plugin:<plugin-id>:<provider-id>`, built-in id is `native`.

### 4.7 Artifact and pack contracts

```python
@dataclass(frozen=True)
class ArtifactRecord:
    id: str
    name: str
    kind: Literal["model", "run", "bench", "session", "checkpoint", "cache"]
    path: str                       # absolute path at registration
    size_bytes: int | None = None
    updated_at: str | None = None   # UTC ISO-8601 with Z
    status: str = "ok"
    source: str = "project"         # project|global

@dataclass(frozen=True)
class PackFile:
    path: str                       # POSIX relative path
    size: int
    sha256: str
    mode: int

@dataclass(frozen=True)
class PackManifest:
    schema: Literal["qwanpack/1"]
    name: str
    created_by: Mapping[str, str]   # {"qwan_cli": "2.0.0"}
    files: tuple[PackFile, ...]
    includes: tuple[str, ...]
    entrypoint: Mapping[str, str] | None = None
    source: Mapping[str, str] | None = None
```

Artifact registry JSON (`.qwan/artifacts.json`) uses
`{"schema_version":"1.0","artifacts":[ArtifactRecord...]}` sorted by
`(kind, name, id)`; global catalog at `<data>/catalog.json` uses the same
shape with `"source":"global"` records. Writes are atomic via `core.atomic`;
`ls/info/rm/inspect` (A31) and `compile/train` (A28/A29) share the registry
helpers exported by `commands/artifacts.py`. Low-level artifact registry access
lives in `backends/inspector.py` for reads and `commands/artifacts.py` exposes
`ArtifactStore` used by A28/A29/A31 via explicit import; A28/A29 must not import
command handlers, only the `ArtifactStore` class. (A31 owns `ArtifactStore` in
`commands/artifacts.py`; it is a documented public helper with no handler
coupling.)

### 4.8 Plugin contracts (`plugins/manifest.py`, `plugins/api.py`)

```python
@dataclass(frozen=True)
class PluginManifest:
    schema: str                     # "qwan-plugin/1"
    id: str
    name: str
    version: str
    description: str
    qwan: str                       # version constraint string
    api: int                        # 1
    entry: str                      # relative POSIX path
    schema_file: str | None = None
    authors: tuple[str, ...] = ()
    license: str | None = None
    homepage: str | None = None
    permissions: PermissionSet = ...
    contributes: PluginContributions = ...

@dataclass(frozen=True)
class PermissionSet:
    commands: bool = False
    widgets: bool = False
    themes: bool = False
    screens: bool = False
    actions: bool = False
    providers: tuple[str, ...] = ()
    fs: tuple[str, ...] = ()
    process: bool = False
    network: bool = False
    clipboard: bool = False

@dataclass(frozen=True)
class TrustRecord:
    version: str
    digest: str                     # "sha256:<64 hex>"
    permissions: PermissionSet
    enabled: bool                   # trusted_at only on enabled records
    source: str
    trusted_at: str | None = None

class PluginApi(Protocol):
    manifest: PluginManifest
    commands: CommandRegistrar
    widgets: WidgetRegistrar
    screens: ScreenRegistrar
    themes: ThemeRegistrar
    actions: ActionRegistrar
    providers: ProviderRegistrar
    fs: GatedFS
    process: GatedProcess
    network: GatedNetwork
    clipboard: GatedClipboard
    events: EventBus
    def config(self) -> Mapping[str, object]: ...
    def on_startup(self, callback: Callable[[PluginContext], None]) -> None: ...
    def on_shutdown(self, callback: Callable[[PluginContext], None]) -> None: ...
```

Exact manifest TOML mapping, digest algorithm, trust store schema, permission
gating, and CLI behavior are normative in `cli-plugins.md`. `PluginContext`,
`CommandContext`, `PluginArgs`, `PluginResult`, registrar return/error types
are defined/exported by `plugins/api.py` (A41) and must use the core dataclasses
above rather than redefining competing shapes.

### 4.9 Data schemas (`data/`)

A43 ships JSON Schema files matching the Python dataclasses:

- `config.schema.json`: all sections/keys/types/defaults/ranges from
  `cli-precedence.md` §7, `profiles` overlay map, `keys`/`plugins.config`
  extension points validated by A04/A17.
- `plugin.schema.json`: `qwan-plugin/1` manifest structure, permission enums,
  contribution table shapes (TOML parsed to JSON-compatible mapping before
  validation).
- `qwanpack.schema.json`: `qwanpack/1` manifest fields (`files`, `includes`,
  `entrypoint`, `source`).
- `envelope.schema.json`: single-result envelope, error envelope, NDJSON
  event/terminal unions.
- Templates under `data/templates/`: valid project/plugin starter files with
  no placeholder commands or fake data. `minimal` spec must target the grammar
  in `model-spec-language.md`; compile may fail honestly if native backend lacks
  capability, but templates must be syntactically valid.

---

## 5. Implementation order and integration notes

1. **Wave A (foundations):** A03 contracts → A02 skeleton/composition → A04/A05
   config → A06/A07 platform → A08 parser/registry. These have no Rich/Textual
   dependency and unblock everything.
2. **Wave B (surfaces):** A10/A11/A12/A14 output core (plain/JSON/fallback
   complete before Rich) → A13 Rich renderer; A09 help; A42 completions.
   A15/A16/A17 TUI foundation → A18/A19/A20 widgets/overlays → views A35–A39,
   A45.
3. **Wave C (domain):** A21 protocols/runner → A22–A26 backend services →
   command modules A27–A34, A45 → plugin A40/A41; A43 data schemas/templates
   can land early in parallel and must be updated with any contract change.
4. **Wave D (hardening):** A44 fixtures/static review, A44/A45 integration
   pass outside swarm rules (install in venv, run plain/JSON smoke, pty TUI,
   measure `cli-stack.md` §11 budgets). Swarm agents do not execute these.

Integration checks the integrator must run later (not by swarm agents):

- Import each module with `rich`/`textual` removed from `sys.path` (plain/JSON
  and core/commands must still work; TUI returns exit 12 with remediation).
- Run `qwan version --json`, `qwan help --json`, `qwan doctor --json`,
  `qwan compile --check --json`, `qwan ls --json`, `qwan config explain ...`,
  `qwan plugins list --json` in human/plain/JSON/ASCII/narrow-width variants
  against fixture projects; verify exit codes/envelopes/determinism.
- Verify every `cli-commands.md` command is registered with matching flags,
  aliases, conflicts, and exit behavior; `qwan help --all` and shell
  completions include aliases and built-ins.
- Verify zero ANSI under `--color never`/`NO_COLOR`, zero color reliance in
  ASCII/16-color tiers, reduced-motion zero durations, and TUI keyboard-only
  reachability for every action.
- Verify plugin validation never executes code; install/enable/disable/trust
  digest changes, permission diffs, direct-stdout capture, handler exception
  isolation, and offline gating; no plugin is imported by `--help`,
  `--version`, `completions`, or `plugins list/info/validate`.
- Verify native subprocess invocation never uses `shell=True` and backend
  missing/unsupported paths return exit 7 with no fabricated values.
