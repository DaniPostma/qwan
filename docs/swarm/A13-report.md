# A13 — Shell Errors / Diagnostics UX Report (Run 2)

Scope: `cli/src/shell/errors/` and this report only. No compile, build, run,
test, check, lint, or git commands were used. All modules are pure Python
3.10+ with `rich`/`textual` as the only third-party dependencies (Textual is
imported lazily and only by `textual_ui.py`).

## Shipped files

| file | contents |
|---|---|
| `cli/src/shell/errors/__init__.py` | Public API re-exports and lazy Textual exports via `__getattr__`; `__all__` and package version. |
| `cli/src/shell/errors/models.py` | `ErrorCategory`, `Severity`, `SourceSpan`, `ErrorCause`, `FixHint`, `QwanError` with stable code lookup, context, causes, hints, docs URL, `to_dict`/`from_dict`, and `from_exception` wrapping/mapping for built-in errors. |
| `cli/src/shell/errors/registry.py` | Immutable `ErrorCodeInfo` registry (`ERROR_REGISTRY`), `register_code`, `lookup_code`, `has_code`, `docs_url_for`, `all_codes`, `codes_by_category`, `search_codes`. Pre-registers `CLIxxxx` CLI codes, all `QMSxxxx` diagnostics from `docs/spec/model-spec-language.md` §10.3, and all snake_case `.qbin` error codes from `docs/spec/qbin-v2.md`. Docs links point at repository docs. |
| `cli/src/shell/errors/suggestions.py` | `levenshtein_distance` (optional cutoff), `subsequence_score`, combined `similarity_score`, `rank_suggestions`, `did_you_mean`, `format_did_you_mean`, `suggest_flag`, `suggest_command`. |
| `cli/src/shell/errors/source.py` | `SnippetView`/`SnippetRow`, `snippet_from_source`, `snippet_from_file` (bounded read), `render_plain`, tab expansion, display-width-aware caret positioning (`caret_for_span`), Unicode/CJK width handling. |
| `cli/src/shell/errors/stack.py` | `Frame`, `StackFold`, `CollapsedStack`, `StackTraceData`; traceback extraction, current-stack capture, chain extraction, traceback-text parsing, repetition folding (recursive/same-line runs), library-frame collapsing, max-frame folding preserving first/last/origin, `format_stack`. |
| `cli/src/shell/errors/box.py` | Rich error box: `ErrorTheme`/`DEFAULT_THEME` (injectable design tokens/styles), `build_error_box`, `build_error_group`, `render_error_box_to_str`, `print_error_box`. Shows severity/code/title, location, source snippet with caret, context, causes/notes, fix hints, collapsed stack, docs link. |
| `cli/src/shell/errors/renderers.py` | `HumanRenderer` (Rich boxes, optional colour), `PlainRenderer` (QMS-compatible `file:line:col: severity[CODE]: message` + notes/hints/docs/source/stack, summary line), `JsonRenderer` (structured JSON and QMS diagnostic JSON mode, JSONL for collections, optional redactor), `render_error`, `render_diagnostics`, `make_renderer`, format aliases. |
| `cli/src/shell/errors/diagnostics.py` | `Redactor` scrubbing secret keys, bearer/authorization headers, secret assignments/CLI flags, URL credentials, common token literals, and user-home paths with a redaction report; `ErrorHistory` bounded thread-safe ring buffer + `record_error`; env/version/system/config collectors; `DiagnosticBundle` (`DiagBundle`) with `schema_version`, `generated_at`, `versions`, `env`, `system`, `config`, `recent_errors`, `redaction`; `to_dict`, `to_json`, `to_text`, `write`; `collect_diagnostics`, `export_diagnostics`. |
| `cli/src/shell/errors/hooks.py` | `install_exception_hook`, `install_thread_exception_hook`, `install_uncaught_hooks`, matching uninstall helpers, `handle_exception`, `QwanErrorContext`/`qwan_error_context` (wraps arbitrary exceptions, enriches existing `QwanError`, preserves `KeyboardInterrupt`/`SystemExit`, optional recording), `format_exception_text`. |
| `cli/src/shell/errors/textual_ui.py` | Textual `ErrorScreen` modal (rich error box, expandable stack details, Copy/Quit/Dismiss actions, keyboard bindings, optional diagnostics text in copy payload) and `CrashScreen` for uncaught exceptions (stack shown upfront), plus `push_error_screen`/`push_crash_screen`. |

## Contracts exposed

- **Error model:** construct with `QwanError(code, message, category=...,
  severity=..., source=SourceSpan(...), context={...}, causes=[...],
  fix_hints=[...])`. Registry fields (category/severity/summary/hints) are
  filled automatically when omitted. `str(error)` matches
  `path:line:col: severity[CODE]: message`.
- **Rendering:** `render_error(error, format="human"|"plain"|"json")`;
  `render_diagnostics(errors, format="plain", summary=True)`; Rich boxes via
  `build_error_box(...)`; `JsonRenderer(diagnostic=True)` emits the exact
  diagnostic fields required by the language spec (`severity`, `code`,
  `file`, `line`, `column`, `message`, `notes`).
- **Did-you-mean:** pass candidate command/flag/attribute lists to
  `did_you_mean`/`format_did_you_mean`, or use `suggest_flag`/`suggest_command`.
- **Diagnostics export:** `collect_diagnostics(config=..., history=...,
  limit=..., environ=...)` returns a redacted `DiagnosticBundle`;
  `export_diagnostics(path, format="json"|"text", ...)` writes JSON/text or
  returns the rendered string when `path=None`. `DiagnosticBundle.write` is
  available for direct use by the `qwan diag` command.
- **Exception handling:** install hooks from `qwan_cli.main` entrypoint;
  wrap command/service work with `with qwan_error_context("CLI0301",
  context={"path": p}): ...`. Unknown exceptions are wrapped as `CLI0001`
  with the original exception chain as causes. `handle_exception` returns the
  rendered `QwanError` and records it in `GLOBAL_HISTORY` by default.
- **Textual:** use `CrashScreen(exception, diagnostics=bundle)` directly or
  `push_crash_screen(app, exc)`; `ErrorScreen(error, stack=...)` for
  recoverable errors. Textual is not imported by `shell.errors.__init__`.

## Integration notes

- `ErrorTheme` centralises styles so A02–A08 design tokens can be mapped onto
  `ErrorTheme` fields without editing rendering logic; defaults use Rich named
  styles and no glyph library.
- `PlainRenderer` and `HumanRenderer.render_many` emit a summary line
  (`N error(s), M warning(s)`) suitable for compiler/CLI exit-code handling.
- `ErrorHistory`/`GLOBAL_HISTORY` hold only structured error dictionaries,
  never tracebacks or raw secret values; `Redactor` runs over the whole bundle
  including env/config/recent-error context at export time.
- Bundle schema version is `"1.0"`; `versions` includes Python/platform,
  qwan package metadata (or `"unknown"` if not installed), Rich and Textual.
- Config snapshot reads `QWAN_CONFIG` paths plus XDG/`~/.config/qwan` and
  `~/.qwan` TOML/JSON candidates only when `config` is not explicitly passed;
  JSON is stdlib, TOML uses `tomllib` (Python 3.11+) with optional `tomli` on
  3.10. Missing files are ignored, parse errors are captured in the bundle.

## Open items / notes

- `docs/spec/cli-stack.md` was not present at implementation time; provisional
  Run 2 conventions from `docs/swarm/coordination.md` were followed
  (`cli/src` root, `shell/errors` path, Rich/Textual).
- No `cli/src/shell/__init__.py` was created because path ownership is limited
  to `cli/src/shell/errors/`; namespace-package import works, and the
  integrator may add shell package init files.
- `--help`/command integration for `qwan diag` and error rendering is owned by
  the command/integrator agents; this package provides the bundle model,
  collectors, redaction and renderers they should call.
- This report replaces the Run 1 A13 attention report file at
  `docs/swarm/A13-report.md` per the prompt's report path.
