# Studio Command Palette (`studio.shell.palette`)

Run 4 Ctrl-K / `:` command palette for the QWAN Studio shell. Implements the
normative contract in `docs/spec/studio-design.md` §10.2 (palette schema,
groups, search, keyboard/mouse, execution safety, truth, plain fallback) and
the retrieval-network controls in §9.6.

Every module is stdlib-only at import time. Rich and Textual are optional;
the plain renderer and `PaletteSession` are always available.

## Module map

| Module | Responsibility |
|---|---|
| `models.py` | `PaletteCommand` (§10.2 entry schema), `PaletteEntry` (Run 3 compatibility), `PaletteState`, preview/argument/confirmation/history models, group order, routes, retrieval stations. |
| `fuzzy.py` | Case/diacritic-insensitive prefix-first fuzzy matching with subsequence fallback, multi-token AND, highlight positions, did-you-mean. |
| `history.py` | Last-5 recent commands, frecency counts, per-command argument memory, atomic JSON persistence under the shell state dir. |
| `registry.py` | `StudioPaletteRegistry`, built-in Go/Retrieval/Project/Compile/Train/Inspect/Run/Chat/Plugins/Settings/View/Help catalog, plugin namespacing, Run 3 shell/legacy adapters. |
| `preview.py` | Preview pane content builder (description, keys, route, arguments, confirmation, CLI parity, metadata) plus plain formatter and async plugin preview hook. |
| `arguments.py` | Argument specs, coercion/validation, inline `name=value` parsing, prefilled argument prompts, route template resolution, confirmation templates. |
| `dispatch.py` | `PaletteDispatcher`, `HookRegistry` (before/after/error/veto/confirm/argument hooks), destructive confirmation gate, argument prompt flow, execution with sticky error reporting. |
| `controller.py` | `PaletteModel`, `PaletteController`, `PaletteHook`: grouping, scope cycling, page/selection, enablement refresh preserving selection, keyboard and mouse routing, plugin registration. |
| `enablement.py` | Truthful `disabled: <reason>` rules from host snapshots (no project, no index, query/ingest/compile/training running, no model, read-only). |
| `plugins.py` | `qwan-plugin/1` manifest command/action conversion, callable command registration, atomic load with loading/error state. |
| `hooks.py` | Audit log, veto hook, confirmation gate, error notifier helpers over `HookRegistry`. |
| `discoverability.py` | Catalog export, CLI parity index, effective keys/remaps, completeness report, inline tips, group counts. |
| `render.py` | Deterministic plain/ASCII renderer (empty/loading/error, preview pane, confirmation, argument prompt, inline help, keycap + ASCII hints) and optional Rich builder. |
| `theme.py` | Palette token fallback for `qwan-dark`, `qwan-light`, `qwan-high-contrast`, `qwan-mono` with aliases and color tiers. |
| `widget.py` | Optional Textual modal, headless `PaletteSession`, bindings, and plain interactive `launch_palette` fallback. |
| `integration.py` | `attach_to_engine`, context refresh, engine action handler with pending-action queue, help entries, status hints. |
| `fixtures.py` | Deterministic fixtures (`default`, `query`, `retrieval`, `no-matches`, `loading`, `error`, `disabled`, `destructive`, `arguments`, `plugin`, `narrow`, `ascii`) for gate evidence. |

## Usage

```python
from studio.shell.palette import (
    PaletteController,
    attach_to_engine,
    install_audit_hooks,
    render_fixture,
)

controller = attach_to_engine(engine)      # or PaletteController(context)
audit = install_audit_hooks(controller)
controller.open()                          # Ctrl-K search mode
controller.open(prefix=":")                # command mode
controller.handle_key("Down")
controller.handle_key("Enter")             # runs, prompts args, or asks confirm
controller.handle_mouse("row_click", 2)    # mouse parity
controller.register_plugin_commands("notes", commands)
```

Existing Run 3 shell imports (`PaletteController`, `PaletteEntry`,
`PaletteMatch`, `PaletteModel`, `PaletteState`, `PaletteHook`, `PaletteGroup`,
`fuzzy_match`, `palette_entries_from_registry`,
`palette_commands_from_legacy`) remain available unchanged.

## Palette behavior

- **Groups in order**: Recent, Go, Retrieval, Project, Compile, Train, Inspect,
  Run, Chat, Plugins, Settings, View, Help.
- **Empty query**: last 5 successful commands (Recent) + Go + Help.
- **Non-empty query**: prefix-first fuzzy matching across title, id, group,
  route, keywords, aliases; disabled rows appear with a concrete reason when
  matched and never execute.
- **Scope chip**: `All` → `Commands` → `Go` → `Retrieval` → `Plugins`,
  cycled with Tab/Shift-Tab (`handle_key`).
- **Keyboard**: printable keys edit query; Up/Down, Ctrl-P/Ctrl-N, PageUp/PageDown,
  Home/End move; Enter runs; Ctrl-U clears; Esc closes; Ctrl-K toggles; `:`
  opens command mode (`<id> arg=value` supported).
- **Mouse**: hover selects, click selects and runs, scrim click closes, scroll
  moves selection, confirm click resolves confirmations.
- **Safety**: destructive commands raise a `ConfirmationRequest` (default
  Cancel) and never run directly from the palette; argument commands open a
  prefilled `ArgumentPrompt`; failures raise a sticky toast with a code while
  keeping the app responsive.
- **Neural retrieval network commands**: all nine stations
  (`source`, `ingest`, `chunk`, `index`, `query`, `candidates`, `score`,
  `rag`, `explain`) plus per-stage controls for sources, ingest queue,
  chunking, index build/verify/rebuild/delete/rename/export, query
  run/cancel/rerun/clear history, score breakdown/debug/weights, RAG
  toggle/choose-model/regenerate/stop/copy/citations, and explain
  trace/copy/export/feedback.

## Plain fallback

`format_palette_plain` renders the full palette (header, grouped results,
preview side pane when width ≥ 72, inline help, confirmation/argument prompts,
key hints in both keycap and ASCII forms) without Rich or Textual.
`launch_palette` is a blocking plain loop for non-TUI invocations, and
`render_fixture("ascii")` / `render_fixture("narrow")` exercise ASCII and
48×16 layout.
