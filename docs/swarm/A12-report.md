# A12 — Shell Help System (Run 2)

## Scope

Run 2 delivered a complete, self-contained Python help system for the QWAN shell
under `cli/src/shell/help/`. It provides structured help metadata, built-in
command and topic catalogs, a registry with plugin registration, width-aware
rendering with a plain fallback, did-you-mean suggestions, and Markdown, HTML,
and roff man-page exporters.

The implementation is Python 3.10+ and uses only the standard library plus
Rich when available. It does not import command modules, invoke model runtimes,
contact hosted services, or require generated artifacts. Textual UIs can embed
the Rich renderables produced by this package.

## Delivered files

| File | Responsibility |
| --- | --- |
| `cli/src/shell/help/__init__.py` | Public API, package metadata, `export_help`/`format_help` format dispatch. |
| `cli/src/shell/help/model.py` | Immutable `CommandSpec`, `TopicSpec`, `FlagSpec`, `PositionalSpec`, `Example`, `HelpSection`, `HelpError`; mapping builders and validation. |
| `cli/src/shell/help/text.py` | ANSI-aware visible width, truncation, terminal width discovery, width-aware wrapping, slugs, and the lightweight prose block parser. |
| `cli/src/shell/help/suggest.py` | Levenshtein distance, similarity scoring, target/flag ranking, did-you-mean formatting. |
| `cli/src/shell/help/catalog.py` | 24 built-in command specifications and global flags. |
| `cli/src/shell/help/topics.py` | 15 built-in conceptual help topics. |
| `cli/src/shell/help/registry.py` | `HelpRegistry`, case-insensitive command/topic lookup, aliases, overrides, plugin bundles and atomic rollback, suggestions, snapshots. |
| `cli/src/shell/help/overview.py` | Structured no-argument overview model grouped by command family with topics, global flags, quick start, and tips. |
| `cli/src/shell/help/renderer.py` | Rich renderer with rounded panels, colored tables, Markdown prose, and theme roles; width-aware ASCII plain fallback; not-found panel. |
| `cli/src/shell/help/export_markdown.py` | Markdown export for commands, topics, overview, and complete manuals. |
| `cli/src/shell/help/export_html.py` | Standalone HTML5 + embedded responsive CSS export with escaped content. |
| `cli/src/shell/help/export_roff.py` | Portable man(7)-style roff export for commands, overview, topics, and full page maps. |

## Help content model

`CommandSpec` covers the full command page contract:

- command name (including grouped names such as `inspect tensors` and `studio graph`);
- summary and multi-paragraph description;
- explicit or computed usage synopsis;
- aliases, group, plugin ownership, hidden/deprecated flags, sort order;
- positional arguments with type, required state, nargs, default, choices, and metavar;
- flags/options with all spellings, value type, metavar, default, environment variable, choices, required/repeatable state, and grouping;
- examples (string, mapping, tuple, or `Example`);
- related commands, tips, see-also references, and arbitrary extra titled sections.

`TopicSpec` supports prose bodies, titled sections, examples, tips, related
commands, related topics, aliases, grouping, plugin ownership, and hidden/order
metadata. Both specs are frozen dataclasses and validate names, duplicate
arguments/flags, environment variables, and sequence inputs. Single mappings or
strings supplied where a sequence is expected are normalized rather than
iterated character-by-character.

The built-in catalog covers every command in the README command tour:

- Getting Started: `init` (`new`), `doctor`, `help`
- Build & Train: `compile`, `train`
- Inspect & Query: `chat`, `inspect`, `inspect tensors`, `inspect model`, `bench`
- Models & Packages: `install`, `update`, `uninstall`, `models`, `pack`
- Runtime & Studio: `serve`, `studio`, `studio graph`, `studio explorer`, `studio train`, `studio settings`
- Configuration: `config`, `version`, `completions`

Built-in topics: `qbin`, `model-spec`, `tokenizer`, `compiler`, `runtime`,
`training`, `configuration`, `environment`, `exit-codes`, `keyboard`, `themes`,
`completions`, `plugins`, `troubleshooting`, and `studio`.

## Registry and plugin registration

`HelpRegistry` is the single runtime index used by the renderer, exporters,
overview builder, and suggestions.

- Commands and topics are looked up case-insensitively; commands accept
  multi-word names, aliases, and an optional leading program name (`qwan help
  compile` or `help QWAN COMPILE`).
- Commands take precedence over topics when resolving a help target.
- `register_command`, `register_topic`, and `register_plugin` accept either
  frozen specs or plain mappings.
- Duplicate command/topic names, alias conflicts, and duplicate flag names
  inside a command raise `HelpError` unless `replace=True`.
- `register_plugin(name, commands=[...], topics=[...])` validates the entire
  bundle and commits it as one unit. Any conflict or invalid entry restores
  prior commands, aliases, topics, and plugin metadata. It returns a
  `PluginHandle` whose `unregister()` (or context-manager exit) removes the
  plugin's entries together.
- The process-wide default registry is created lazily with all built-ins and
  can be reset for test isolation.
- `snapshot()` returns JSON-serializable command, topic, and plugin state.

## Suggestions

Unknown help targets are handled with deterministic did-you-mean suggestions:

- standard Levenshtein edit distance plus prefix, substring, subsequence, and
  multi-word token matching;
- candidates include commands, aliases, topics, and topic aliases;
- command candidates receive a small tie-breaker over topics;
- unknown flags use the focused helper `suggest_flag` / registry
  `suggest_for_command`;
- suggestions are rendered in Rich not-found panels, plain fallback output, and
  unknown-target exports.

## Rendering and export

### Rich renderer

`build_renderable`, `build_command_renderable`, `build_topic_renderable`,
`build_overview_renderable`, and `build_not_found_renderable` return Rich
renderables built from rounded `Panel` borders, colored tables, styled text,
and Rich Markdown. `HelpTheme` exposes semantic style roles so a host can align
help output with the shell palette.

`render_to_string` / `render_help` produce ANSI text with color enabled or
strip ANSI with `color=False`. When Rich is unavailable or `plain_help_text` is
requested, the width-aware ASCII fallback renders bordered boxes and wrapped
content without third-party imports. `print_help` writes to a supplied or
default Rich console and falls back to plain stdout.

All output respects `width`/`$COLUMNS` through clamped widths and wrapping that
handles bullets, numbered items, indentation, and fenced code blocks.

### Markdown

`export_markdown` renders commands, topics, the overview, or an unknown-target
notice. Command pages include description, usage, arguments table, flags table
with type/default/environment/description, extra sections, examples, related
commands, tips, and see-also. `export_all_markdown` produces a single manual.
Prose can be wrapped to an explicit width while tables and code remain
structural.

### HTML

`export_html` and `export_all_html` emit standalone HTML5 documents with embedded
CSS and automatic light/dark color-scheme support. No external fonts, scripts,
or assets are used. All user content is HTML-escaped; inline backtick code and
bold spans are rendered through escaped markup. `standalone=False` returns
embeddable fragments for docs sites or Textual/Web hosts.

### roff / man pages

`export_roff` (alias `export_man`) emits portable roff man(7) pages:

- commands → section 1 pages;
- overview → `qwan.1`;
- topics → section 7 pages;
- unknown targets → a suggestion-bearing fallback page.

Escaping handles roff control characters, backslashes, hyphens, leading `.`/`'`
lines, typographic punctuation, and inline ``code`` / **bold** markup.
`export_man_pages()` returns a filename-to-source mapping for packaging all
pages, using `man_page_name()` for deterministic names.

## Integration notes

- Command modules can override generated catalog metadata with
  `get_default_registry().register_command(spec, replace=True)`.
- Plugins register help atomically via `register_plugin(...)` or context-managed
  handles.
- A CLI help command can route through `export_help(target, fmt=...)` or call
  `print_help`.
- No sibling shell package is imported; the help system remains independently
  importable under `shell.help` and does not create a dependency cycle.

## Verification performed

Per the swarm rules, no compile, build, run, test, lint, or git commands were
executed. Verification was limited to static inspection of the delivered files,
including import/export consistency, syntax-oriented review, model validation
paths, registry conflict/rollback flows, wrapping logic, and exporter
formatting. Runtime verification remains for the integration stage.
