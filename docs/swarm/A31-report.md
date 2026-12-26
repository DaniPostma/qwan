# A31 Report — Studio Graph Viewer TUI

## Scope

Built the complete Python graph viewer under `cli/src/studio/graph/`, with a
dependency-free model/parser/validator/layout/render core and a Textual
`GraphScreen` + standalone app. Writes were limited to `cli/src/studio/graph/`
and this report. No compile/build/run/test/check/lint or git command was run.

## Files

| File | Purpose |
| --- | --- |
| `cli/src/studio/graph/model.py` | Dataclasses (`GraphDocument`, `ModelNode`, `ModelEdge`, `PortSpec`, `NodePorts`, `AttrDef`, `OpDef`, `ValidationIssue`, `GraphValidationResult`); 39-op registry across 7 categories with typed ports/attrs and color palette; port compatibility; node box sizing helpers; demo document (`tiny-attention-lm`); loose dict normalization (`graph_document_from_dict`). |
| `cli/src/studio/graph/parser.py` | Model-spec parser/printer matching the Studio format (`model`, `meta`, `node` blocks with `name`/`pos`/`ports = custom`/`in`/`out`/`attr`, `edge` and `edge id:` forms). Typed value parser (ints, floats, bools, strings with escapes, arrays, objects, bare enums), line-numbered `SpecError`s, deterministic `print_spec`, flexible `load_document` accepting `GraphDocument`, dict, JSON, spec text, bytes or path. |
| `cli/src/studio/graph/validation.py` | Full semantic validation and `format_issue`: duplicate nodes, empty names, unknown/empty ops, missing/unknown attrs, attr type/range/enum validation, unnamed/duplicate ports, dangling edges, unknown ports, port type mismatches, duplicate edges, multiple input feeds, unconnected required inputs, deterministic DFS cycle detection. |
| `cli/src/studio/graph/layout.py` | Deterministic layered DAG layout in character cells: cycle breaking (sorted DFS), longest-path ranking, barycentre crossing-reduction sweeps with best-order retention, layer packing, `LR`/`TB`/`RL`/`BT` directions, reversed/ignored edge tracking, topological order, edge-length metric, `layout_graph`, `layout_document`, `rank_summary`. |
| `cli/src/studio/graph/render.py` | Character-cell `Canvas` with box-drawing (Unicode and pure ASCII), orthogonal edge routing with junctions and arrowheads, category-colored node borders/headers, focus/search/selection highlighting, reverse-edge color, ANSI and Rich output. Exports: `render_ascii`/`render_unicode`/`render_text`/`render_rich`/`render_canvas`/`render_minimap`, `export_layers`, `export_topology`, `export_mermaid`, `export_json`, `export_all`. |
| `cli/src/studio/graph/state.py` | UI-independent `GraphViewerState`: document lifecycle, focus node/edge navigation, spatial move, topological next/prev, multi-select, pan/zoom/fit/center, node hit-testing, search + category/op filters, view modes (`graph`, `layers`, `topology`, `validation`, `wiring`), inspector text, minimap, wiring preview, validation navigation, export formatting and filenames. |
| `cli/src/studio/graph/screen.py` | Textual `GraphScreen(Screen)` with header, focusable canvas widget, inspector/sidebar, search `Input`, status bar; keyboard bindings, mouse click-to-focus, drag-to-pan, wheel zoom, mode switches, export save/format cycling. `GraphViewerApp` standalone app and `run_graph_viewer`. Safe import when Textual/Rich are absent (state/render core still works; constructing the screen raises a clear `RuntimeError`). |
| `cli/src/studio/graph/__main__.py` | Standalone runner: `python -m studio.graph [path] [--demo] [--rankdir LR|TB|RL|BT] [--ascii|--unicode|--color] [--validate] [--export FORMAT]`, with plain-text fallback when Textual is unavailable. |
| `cli/src/studio/graph/__init__.py` | Public barrel (`__all__`), `export_spec` alias, `__version__`. |

## Public contracts

### Core (no Textual/Rich dependency)

```python
from studio.graph import (
    GraphDocument, ModelNode, ModelEdge, PortSpec, OpDef,
    OP_LIST, OP_DEFS, create_demo_document, create_empty_document,
    parse_spec, print_spec, load_document,
    validate_graph, validate_document, summarize_validation,
    layout_graph, layout_document, LayoutOptions, LayoutResult,
    render_ascii, render_unicode, render_rich, render_canvas,
    export_layers, export_topology, export_mermaid, export_json, export_all,
    GraphViewerState, GraphScreen, GraphViewerApp, run_graph_viewer,
)
```

- `parse_spec(text) -> ParseSpecResult(ok, document, errors, line_count)`;
  call `.raise_for_errors()` for document-or-`ValueError`.
- `load_document(source)` accepts a `GraphDocument`, mapping, JSON string,
  model-spec text, bytes, or a filesystem path.
- `validate_graph(doc) -> list[ValidationIssue]`; codes:
  `duplicate-node`, `empty-name`, `unknown-op`, `missing-attr`,
  `unknown-attr`, `attr-type`, `empty-port`, `duplicate-port`,
  `dangling-edge`, `unknown-port`, `type-mismatch`, `duplicate-edge`,
  `multiple-input`, `unconnected-input`, `cycle`.
- `layout_graph(doc, options=None, rankdir=None)` returns
  `LayoutResult` with `positions` (character-cell top-left), `node_sizes`,
  `ranks`, `layers`, `width`, `height`, `reversed_edge_ids`,
  `ignored_edge_ids`, `total_edge_length`, `topological_order`,
  `rank_edges`, plus `rect()`, `center()`, `rank_summary()`, `as_dict()`.
  Identical input → identical layout (all ties broken by node id).
- `render_ascii(doc, layout=None, *, unicode=True, color=False, ...)` returns
  text; `unicode=False` gives pure ASCII (`+ - |`); `color=True` emits ANSI
  24-bit color. `render_rich(...)` returns a `rich.text.Text`.
- `export_all(doc)` returns a dict with `unicode`, `ascii`, `spec`, `json`,
  `mermaid`, `layers`, `topology`.

### State (`GraphViewerState`)

Key methods: `set_document`, `load_spec`, `set_rankdir`, `cycle_rankdir`,
`set_mode`, `cycle_mode`, `focus_node`, `focus_edge`, `cycle_edge`,
`next_node`, `move_focus`, `select_toggle`, `begin_node_at`, `set_search`,
`next_match`, `set_filter`, `clear_filters`, `pan_by`, `zoom_by`, `fit`,
`reset_zoom`, `center_on_focus`, `render_plain`, `render_rich`,
`viewport_canvas`, `inspector_text`, `sidebar_text`, `wiring_preview`,
`header_text`, `status_text`, `validate`, `next_issue`, `export`,
`export_current`, `export_filename`.

### Integration with A30 (`cli/src/commands/studio/`)

```python
from studio.graph import GraphScreen, GraphViewerState, load_document

# Inside the Studio App (A30):
doc = load_document(path_or_text_or_dict)       # or create_demo_document()
self.push_screen(GraphScreen(doc))              # or GraphScreen(source=...)
# or: self.push_screen(GraphScreen(state=GraphViewerState(doc), standalone=False))

# Plain/non-TUI fallback:
state = GraphViewerState(doc)
print(state.export("unicode"))                  # unicode | ascii | spec | json | mermaid | layers | topology
```

`GraphScreen` exposes `state`, `load_document(doc)`, `load_spec(text)`,
`set_mode(mode)`, `focus_node(id)` and `refresh_graph()`. `standalone=False`
(the default) makes `q` dismiss/pop the screen instead of exiting the host
app. Standalone launch:

```bash
python -m studio.graph --demo
python -m studio.graph model.qms --rankdir TB
python -m studio.graph model.qms --export ascii
```

## Controls (Textual screen)

| Input | Action |
| --- | --- |
| Arrow keys / `h j k l` | Move focus to nearest visible node in that direction (in list modes, cycles list selection) |
| `Tab` / `Shift+Tab` | Next / previous node in topological order |
| `e` / `E` | Cycle edge focus forward / backward (opens edge inspector) |
| `Space` | Toggle focused node in multi-selection |
| `g` | Center viewport on focused node |
| `/` or `s`, then type, `Enter` | Live search on id/name/op/category/attrs (all tokens must match); `Esc` closes |
| `n` / `N` | Next / previous search match |
| `c` | Clear search and filters |
| `Esc` | Close search → leave list mode → clear edge focus → clear filters → clear selection |
| `Shift+arrows` / `H J K L` / `PgUp`/`PgDn` | Pan |
| Mouse click node | Focus node |
| Mouse drag | Pan canvas |
| Mouse wheel | Zoom in / out |
| `+`/`=` / `-` / `0` | Zoom in / out / reset zoom to 1.0 |
| `f` | Fit whole graph in viewport |
| `r` | Cycle layout direction `LR → TB → RL → BT` |
| `m` | Cycle view mode `graph → layers → topology → validation → wiring` |
| `y` / `t` / `v` / `w` | Jump directly to layers / topology / validation / wiring views |
| `x` | Cycle export format (unicode, ascii, spec, json, mermaid, layers, topology) |
| `Ctrl+S` | Write current export to `export_path + extension` (default `qwan-graph-export.*`) |
| `q` | Quit standalone app / dismiss or pop embedded screen |

## Feature notes

- **Inspector:** sidebar shows focused node (id, name, op/label, category,
  rank, position, description, typed inputs with connected source edges,
  typed outputs with destinations, sorted attrs) or focused edge (id,
  endpoints/port types, wiring, cycle/layout notes), followed by a 32×7
  minimap and key help.
- **Topological / layers views:** list rank layers or full topological order
  with op and rank, plus cycles broken by layout.
- **Validation view:** issue count summary and selectable list with line,
  code, severity and node/edge target; navigation focuses the offending node
  or edge.
- **Wiring preview:** per-port input/output wiring of the focused node,
  unconnected required/optional inputs, unknown ports, upstream/downstream
  node sets and attrs.
- **Pan/zoom:** layout is rendered in character cells; zoom scales the visible
  cell span (`viewport / zoom`, 0.25×–8×), drag/keys pan the crop, fit shows
  the whole drawing. Mouse clicks hit-test nodes in world coordinates.
- **Search/filter:** tokens match across id/name/op/label/category/attrs;
  filters can be set programmatically via `state.set_filter(categories=...,
  ops=...)`; hidden nodes and their edges are omitted from the canvas while
  layout stays stable.
- **Colors:** node borders/titles use the 7-category palette from the Run 1
  Studio graph view; focused node uses bold white border; search hits use
  gold; reversed layout edges use pink; edges use gray. Plain output strips
  color; ANSI/Rich output carries it.

## Open items / notes

- Textual/Rich were not available in this agent's environment to execute the
  screen; `screen.py` imports Textual/Rich lazily/optionally and was verified
  by reading only, per the swarm no-run rule.
- The screen uses standard Textual primitives (`Screen`, `Widget`, `Static`,
  `Input`, `Horizontal`, `Binding`) and no custom theme dependency, so A30 can
  push it directly into any Textual Studio app. Design-token theming can be
  layered by A30 via CSS if desired.
- Edge mouse hit-testing is not implemented; edge inspection is via `e`/`E`
  or selecting an issue in validation mode. Node click/drag pan/wheel zoom
  are implemented.
