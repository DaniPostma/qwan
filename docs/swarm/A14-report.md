# A14 Report — Run 4 Studio Command Palette (Ctrl-K / `:`)

Status: **complete** · Role: **Studio Command Palette** ·
Owned paths: `cli/src/studio/shell/palette/`, `docs/swarm/A14-report.md` ·
Claim updated in `docs/swarm/claims.md` Run 4 table.

> This Run 4 report supersedes the Run 3 A14 "Sub-Second Optimization" report
> that previously occupied this shared path, per the Run 4 dispatch. The Run 4
> claim for this task is `cli/src/studio/shell/palette/`; the Run 3 studio
> shell module `cli/src/studio/shell/palette.py` was migrated into the package
> `__init__.py` and its Run 3 public names remain import-compatible.
>
> Verification was by inspection and static reasoning only. Per swarm hard
> rules, no compile, build, run, test, check, lint, or third-party AI command
> was executed. The pre-existing untracked/modified files of other agents
> (`cli/src/studio/lifecycle/*`, `cli/src/studio/design/widgets/*`,
> `cli/src/qwan_cli.egg-info/`) were not touched or staged.

## 1. Deliverable summary

Replaced the single-file Run 3 palette module with the Run 4 package
`cli/src/studio/shell/palette/` implementing the Ctrl-K command palette
contract from `docs/spec/studio-design.md` §10.2, §8 empty/loading/error/help
standards, §4 keyboard/mouse parity, §9.1/§9.6 neural retrieval network
stations and controls, and §5.2 `overlay.palette` widget states.

| File | Purpose |
|---|---|
| `models.py` | `PaletteCommand` §10.2 entry schema, `PaletteEntry` Run 3 compatibility, `PaletteState`, `PaletteMatch`, `PaletteGroup`, `PreviewContent`, `ArgumentSpec`, `ArgumentPrompt`, `ConfirmationRequest`, `ExecutionResult`, `HistoryEntry`, canonical `GROUP_ORDER`, `STUDIO_ROUTES`, `RETRIEVAL_STATIONS`. |
| `fuzzy.py` | NFKD case/diacritic-insensitive fuzzy matching, prefix-first scoring, subsequence fallback, multi-token AND, highlight positions mapped to original text, Damerau-Levenshtein did-you-mean. |
| `history.py` | Last-5 recent commands, frequency/frecency, per-command argument memory, atomic JSON persistence under the shell state directory, plain history formatter. |
| `registry.py` | `StudioPaletteRegistry`; built-in Go/Retrieval/Project/Compile/Train/Inspect/Run/Chat/Plugins/Settings/View/Help command catalog; atomic plugin registration namespacing; Run 3 shell/legacy adapters; pending-action request helper. |
| `preview.py` | Preview pane content builder (title, group, description, keys, route, aliases, arguments, confirmation, destructive marker, plugin/source, CLI parity, help topic, run count/status) with plain formatter and async plugin preview hook. |
| `arguments.py` | Argument coercion/validation, inline `name=value`/positional parsing, prefilled argument prompt construction with history suggestions, route template resolution, destruction confirmation construction. |
| `dispatch.py` | `PaletteDispatcher` + `HookRegistry` lifecycle hooks, disabled guard, destructive confirmation gate (default Cancel), argument prompt gate, execution with sticky error toast/code/log, history recording. |
| `controller.py` | `PaletteModel`, `PaletteController`, `PaletteHook`: grouping/ordering, scope cycling, selection/page scroll, enablement refresh preserving selection, plugin registration, history replay, keyboard/mouse routing, Run 3-compatible `open/close/set_query/move/complete/execute_selected/cancel`. |
| `enablement.py` | Truthful `disabled: <reason>` rules from host snapshots (no project, no index, no model, query/ingest/compile/training running, read-only) with selection-preserving refresh. |
| `plugins.py` | `qwan-plugin/1` manifest command/action conversion, callable command registration, atomic load with loading/error state (`PluginLoadState`). |
| `hooks.py` | Audit log, veto predicate, confirmation gate, error notifier, plain audit summary helpers over `HookRegistry`. |
| `discoverability.py` | Command catalog export (§10.2 schema), CLI parity index, effective keys/remaps/binding index, completeness report, contextual inline tips, group counts, plain catalog. |
| `render.py` | Deterministic plain/ASCII renderer covering empty/loading/error states, inline help, keycap + ASCII hints, preview side pane, confirmation prompt, argument prompt, overflow note; optional Rich renderable with plain fallback. |
| `theme.py` | Palette visual tokens for `qwan-dark`, `qwan-light`, `qwan-high-contrast`, `qwan-mono`, aliases, color tiers and Rich style mapping. |
| `widget.py` | Optional Textual modal (`CommandPaletteModal`), bindings, headless `PaletteSession` keyboard/mouse driver, plain interactive `launch_palette` fallback; placeholder guard when Textual is absent. |
| `integration.py` | `attach_to_engine`, engine action handler wiring, pending-action queue consume, context refresh, help overlay entries, status-bar hints, fallback `SimplePaletteContext`. |
| `fixtures.py` | Deterministic isolated fixtures: `default`, `query`, `retrieval`, `no-matches`, `loading`, `error`, `disabled`, `destructive`, `arguments`, `plugin`, `narrow`, `ascii`; no filesystem or terminal side effects. |
| `README.md` | Package architecture, usage, behavior, neural retrieval commands, plain fallback notes. |

## 2. Requirement coverage

- **Ctrl-K command palette**: `PaletteController.open/toggle/handle_key` and
  `PaletteHook`; `:` opens command mode with `<id> arg=value` resolution;
  `Ctrl-K` toggles closed while open; modal/confirm/argument states intercept
  keys safely.
- **Fuzzy search**: prefix-first title/id/group/route/keyword/alias matching
  with diacritic folding and highlight positions; multi-token AND; exact
  substring and compact (whitespace-insensitive) paths; did-you-mean on zero
  results.
- **Recent commands**: last 5 successful commands in the `Recent` group, plus
  persisted store recents, usage counters, and argument-value memory.
- **Plugin command registration**: `StudioPaletteRegistry.register_plugin_commands`,
  `controller.register_plugin_commands/unregister_plugin_commands`, manifest
  helper `register_manifest_contributions`, callable helper
  `register_callable_commands`, and loading/error-aware
  `load_plugin_commands`; ids are plugin-namespaced and partial failures roll
  back.
- **Preview pane**: `build_preview` / `controller.preview()` and
  `format_preview_plain`; rendered side-by-side at width ≥ 72; shows disabled
  reason, destructive confirmation template, required arguments, keys, route,
  CLI equivalent, help topic, plugin provenance, and run count.
- **Execute hooks**: `HookRegistry` with `before_execute`, `after_execute`,
  `on_error`, `on_veto`, `on_confirm_required`, `on_argument_required`,
  `on_execute`; veto on `False`/string/`ExecutionResult`; audit helpers.
- **Argument prompts**: commands with required arguments open a prefilled
  `ArgumentPrompt` (defaults + remembered history values) instead of running;
  `submit_arguments` validates/coerces and continues; optional-only commands
  use defaults directly; inline `name=value` supported in command mode.
- **History**: `CommandHistory` JSON persistence (`palette-history.json`),
  bounded entries/counts/argument values, clear, replay last, formatting.
- **Discoverability hints**: inline state-aware help line, keycap + ASCII
  footer hints, did-you-mean guidance, `inline_tips`, `catalog_plain`,
  `cli_parity_index`, `effective_keys`/`binding_index`, `completeness_report`,
  `help_entries`, `status_hint`, and the Help group commands.
- **Keyboard + mouse**: `handle_key` (all §10.2 keys plus Home/End/Ctrl-P/N),
  `handle_mouse` (`row_hover`, `row_click`, `scrim_click`, `scroll`,
  `confirm_click`, `help_click`), Textual `on_key`/`on_click`, and
  `PaletteSession`.
- **Empty/loading/error states**: `PaletteState` empty title/guidance, loading
  label, error code/message, inline help; renderer displays each explicitly;
  errors report sticky toast/code while keeping the palette usable.
- **Inline help**: computed from selection/query/state (disabled reason,
  destructive warning, argument names, route, zero-match guidance, shortcut
  row).
- **Plain fallback**: `format_palette_plain`, `format_palette_row_plain`,
  `PaletteRenderer` no-Rich path, `launch_palette`, ASCII fixture, optional
  Rich/Textual imports guarded with no hard dependency.
- **Neural retrieval network commands**: all nine stations as
  `Retrieval: Go to <station>` (`g s/i/c/x/q/a/= /R/e` hints, route
  `retrieval`), plus stage controls — sources add/remove/rescan/inspect
  changed; ingest start/pause/resume/retry/cancel/clear; chunk
  browse/preview/filter/change preset; index build/verify/rebuild/delete/rename/
  export metadata; query run/cancel/rerun/clear history; score
  inspect/toggle debug/copy breakdown/view weights; RAG toggle/choose
  model/regenerate/stop/copy answer/open citations; explain
  trace/copy/export/feedback — each with confirmation/destructive metadata and
  argument specs where applicable.

## 3. Compatibility and integration notes

- The Run 3 exports previously imported from `studio.shell.palette`
  (`PaletteController`, `PaletteEntry`, `PaletteGroup`, `PaletteHook`,
  `PaletteMatch`, `PaletteModel`, `PaletteState`, `fuzzy_match`,
  `palette_commands_from_legacy`, `palette_entries_from_registry`) are
  re-exported by the package; existing `studio.shell.components`, `help`,
  `screens`, and `__init__` imports remain satisfied. `PaletteHook(context,
  controller)` positional construction is preserved.
- `PaletteEntry` keeps `title/subtitle/group/icon/keys/keywords/enabled/
  dangerous/action/source` and adds Run 4 fields (`command`, `disabled_reason`,
  `route`, `destructive`, `aliases`, `arguments`, `plugin`, `cli_hint`).
- Shell `CommandRegistry` actions are adapted and mapped to canonical Run 4
  ids/aliases (e.g. `palette.open` → `view.palette`, `view.home` → `go.home`)
  to avoid duplicate rows; unknown plugin actions remain executable through
  `context.invoke`.
- Hosts wire retrieval/job actions either through
  `context.extra["palette_action_handler"]` or through `attach_to_engine`
  (engine methods matched by normalized action id, then shell command
  invocation, then `pending_palette_action` queue).
- Plugin commands are registered only after trust/explicit host action; the
  palette never imports plugin code, never performs network calls, and all
  state/history lives locally.
- Background state changes call `controller.apply_state(snapshot)` or
  `model.refresh_enablement()` to refresh availability without closing the
  palette or moving selection.

## 4. Commits (all prefixed `A14:`)

1. `A14: claim Run 4 Studio command palette paths`
2. `A14: replace studio palette module with Run 3-compatible package skeleton`
3. `A14: guard Textual fallback and route shell entries through safety hooks`
4. `A14: add shell engine integration bridge and palette help adapters`
5. `A14: add manifest and callable plugin command registration with load states`
6. `A14: persist palette recents and alias shell view actions to Go routes`
7. `A14: add catalog export, completeness report, CLI parity and discoverability tips`
8. `A14: derive truthful disabled reasons from host enablement snapshots`
9. `A14: add reusable audit, veto, confirmation gate and error hooks`
10. `A14: add deterministic palette state fixtures for visual gates`
11. `A14: add history listing, clear and safe replay of recent commands`
12. `A14: document palette architecture, commands, states and plain fallback`
13. `A14: normalize mapping arguments and only prompt for required fields`
14. `A14: report Run 4 command palette delivery and mark claim complete`

(Floor: 12 commits; 14 delivered including claim and report.)

## 5. Verification limitations and open items

- No code was compiled, executed, imported, tested, linted, or checked in this
  pass. Correctness was reviewed statically for module wiring, dataclass field
  ordering, optional dependency guards, and Run 3 import compatibility.
- Rich/Textual rendering paths were authored against the existing Run 3
  guarded-import pattern but were not exercised at runtime; the plain renderer
  is the normative fallback and should be the first target for the A49/A50
  fixture pass.
- `PaletteController` mutates `store.state.recent_commands` and calls
  `store.save()` defensively when present; if the Run 3 state schema later
  adds a dedicated palette-history field, `history.py` already persists
  independently and can be pointed at it without API changes.
- The `PendingAction` queue (`pending_palette_action`) is consumed by whichever
  screen owns the requested station/operation; screens not yet migrated to
  `attach_to_engine` should call `consume_pending_action(context)` or provide
  a `palette_action_handler` to turn queued requests into live operations.
