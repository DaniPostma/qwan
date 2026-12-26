# A17 Report — Studio Graph / Model View

## Scope

Built the complete, self-contained Model Graph view under
`studio/src/views/graph/` using zero-dependency TypeScript ES modules and
DOM/Canvas 2D APIs. No build, compile, test, lint, or git command was run.

## Files

| File | Purpose |
| --- | --- |
| `model/graph_types.ts` | Core types (`ModelNode`, `ModelEdge`, `GraphDocument`, `Selection`, `GraphSnapshot`, `ValidationIssue`), 38-op registry across 7 categories with typed ports/attributes and color vars, port geometry helpers, pure node/edge CRUD (`addNode`, `removeNodes`, `updateNode`, `setNodeAttr`, `changeNodeOp`, `moveNodes`, `connect`, `canConnect`, `removeEdges`, `duplicateNodes`, clipboard extract/paste), full validation (unknown op/attr, attr type/range, dangling edges, unknown ports, port type mismatch, duplicate feeds, cycles, unconnected required inputs), demo document. |
| `state/spec_format.ts` | Declarative model-spec parser/printer. Line-oriented format: `model "name"`, `meta key = value`, `node <id>: <op>` blocks (`name`, `pos`, `ports = custom`, `in`/`out` port overrides, `attr key = value`), `edge from.port -> to.port`. Typed literal parser (ints, floats, bools, strings with escapes, arrays, objects, bare enums), syntax errors with 1-based line numbers, source line map, deterministic canonical printer. |
| `state/graph_store.ts` | Observable `GraphStore` with subscribe/getState, snapshot undo/redo (limit 200), drag transactions (`beginTransaction` / `commitTransaction` / `cancelTransaction`), add/remove/connect/disconnect/move/setAttr/setName/setOp, port add/remove/rename/type/optional with edge rewiring/pruning, duplicate, internal clipboard, auto-layout, document load/new/demo, spec load/print with edge-id preservation on round-trip, validation cache, synchronous event emission. Re-exports spec helpers. |
| `layout/dagre_layout.ts` | Self-based layered DAG layout: deterministic DFS cycle breaking, longest-path ranking + network-simplex-lite rank tightening, alternating barycenter/median crossing-reduction sweeps, neighbor-aligned coordinate packing with edge-length objective, `LR`/`TB`/`RL`/`BT` rank directions, deterministic tie-breaking by node id. Exports `layoutGraph`, `layoutDocument`, `rankSummary`. |
| `canvas/graph_canvas.ts` | Canvas 2D infinite canvas: DPR scaling, `ResizeObserver`, theme mutation observer, adaptive grid, op-colored nodes with headers + typed ports + connected/hover/compat rings, bezier edges with arrowheads, selection/multi-select, marquee, node dragging with snap (Alt disables) and history transactions, wire dragging out→in or in→out with live validation/tooltip, hover tooltip, pan (middle mouse / Space+drag, shift+wheel horizontal), wheel zoom around cursor, clickable minimap, zoom-to-fit/selection/reset, palette drop target, double-click background fit, validation badges, empty state, error-node/edge highlighting. |
| `ui/palette.ts` | Operator palette grouped by category with color-coded dots, counts, live multi-token search, click-to-add, HTML5 drag payload `application/x-qwan-op`, Enter adds first match, Escape clears. |
| `ui/inspector.ts` | Model name editor; node inspector (name, grouped op dropdown, description, X/Y position, duplicate/delete, input/output port rows with rename/type/optional/remove/add/reset-to-defaults, typed attribute editors for int/float/string/bool/enum/arrays/json plus custom attributes); multi-select inspector with selectable member list; edge inspector with endpoints/disconnect/select-source; live validation issue list sorted by severity and line, clickable to select node/edge and reveal spec line. Focus/caret preserved across rebuilds; rebuilds skipped when signature unchanged. |
| `ui/spec_editor.ts` | Monospace spec editor with synced line-number gutter and error-line highlighting, Apply (button or Ctrl/Cmd+Enter), Revert (history-free canonical reload), Format (canonical deterministic print), Tab-to-indent, dirty tracking, out-of-sync banner with "Reload from graph", parse-error and semantic-issue lists with clickable line jump. |
| `index.ts` | View entry: `mount(root, ctx?)`; toolbar (Add menu, Delete, Undo, Redo, Layout + direction select, Zoom fit, Validate, Export spec download, Palette/Inspector/Spec panel toggles, counts), canvas host, status bar (message, selection, cursor world coords, zoom, validation badge), responsive 3-column layout with overlay drawers below 1040px, right-panel Inspector/Spec tabs, shortcut handling, status/notify bridging, optional initial spec/document from context, no-shell graceful fallback. |

## Export contract

`studio/src/views/graph/index.ts`:

```ts
export function mount(root: HTMLElement, ctx?: ShellContext): ViewHandle;
export default mount;
export const VIEW_ID = 'graph';

interface ViewHandle {
  id: 'graph';
  element: HTMLElement;
  unmount(): void;
  destroy(): void;
  getStore(): GraphStore;
  getSpec(): string;
  applySpec(text: string): boolean;
  zoomToFit(): void;
  refresh(): void;
}
```

`ShellContext` is a loose structural interface (`theme?`, `notify?`, `toast?`,
`storage?`, `initialSpec?`, `initialDocument?`, index signature) so A16's real
shell context is assignable without importing A16 modules. The view only reads
CSS custom properties from `studio/src/design/tokens.css`
(`--qw-*`, graph node colors, fonts) with hard-coded dark fallbacks, so it
renders standalone or under any A16 theme (dark/light via `data-theme`).

Convenience re-exports from `index.ts` for A19 / embedding: `GraphStore`,
`GraphCanvas`, `layoutGraph`, `parseSpec`, `printSpec`, and graph model types.

## Features delivered

- Op palette: data (input, tokens, label, constant), dense (embedding, linear,
  matmul, add, mul, scale, bias_add, lm_head), norm (layernorm, rmsnorm,
  batchnorm, softmax, dropout), activation (relu, gelu, silu, sigmoid, tanh,
  leaky_relu), attention (attention, mha, rope, kv_cache, flash_attention),
  loss (cross_entropy, mse, kl_div), shape (reshape, transpose, concat, split,
  flatten, squeeze, unsqueeze, slice).
- Canvas: pan/zoom, grid, minimap, marquee, multi-select, drag nodes, drag
  wires, hover tooltips, validation highlights, zoom fit/selection, drop from
  palette.
- Editing: full undo/redo, copy/paste/duplicate/delete, auto-layout,
  typed attributes, explicit port overrides, spec text round-trip.
- Validation: cycles, dangling edges, unknown ops/ports, port direction and
  tensor type mismatches, duplicate input feeds, invalid attr types/ranges,
  unconnected required inputs, with spec line references after parse.
- Model-spec format sample (what `printSpec` emits):

```text
# qwan model spec v1
model "tiny-attention-lm"

node tokens_1: tokens
  name = "tokens"
  pos = 80, 200
  attr vocab_size = 32000
  attr max_seq = 256
  attr pad_id = 0

edge tokens_1.ids -> embedding_1.ids
```

## Keyboard shortcuts (view scoped; ignored while typing in inputs/textarea)

- `Delete` / `Backspace`: delete selection
- `Ctrl/Cmd+Z`: undo; `Ctrl/Cmd+Shift+Z` or `Ctrl/Cmd+Y`: redo
- `Ctrl/Cmd+D`: duplicate selection; `Ctrl/Cmd+C` / `Ctrl/Cmd+V`: copy/paste
  (internal clipboard, offset paste)
- `Ctrl/Cmd+A`: select all
- `F`: zoom to fit; `L`: auto-layout; `Shift+1`: zoom to selection
- `Space`+drag or middle mouse: pan; wheel: zoom at cursor; `Alt`+drag: no snap
- `Escape`: cancel drag, close menus/drawers, clear selection
- `Ctrl/Cmd+Enter` in spec editor: apply; `Tab`: indent two spaces
- `?` or `/`: status-bar shortcut hint

## Integration notes

### A16 (shell)

- Call `const handle = mount(container, ctx)` where `container` is a sized flex
  child (the view fills `100%` width/height; `min-height: 480px`).
- `unmount()` (alias `destroy()`) removes the wrapper, listeners, observers,
  and store subscriptions. The injected `<style id="qw-graph-view-styles">`
  is idempotent and intentionally shared across remounts.
- `ctx.notify(message, kind)` / `ctx.toast(message, kind)` are used for
  success/error feedback when present; `ctx.storage` is optional and used with
  a `localStorage` fallback on "Export spec" (`qwan.studio.graph.spec.v1`).
  `ctx.initialSpec` (string) or `ctx.initialDocument` (GraphDocument-like)
  seed the view; otherwise a small demo LM graph loads.
- CSS variables consumed: `--qw-bg-*`, `--qw-border*`, `--qw-text*`,
  `--qw-accent*`, `--qw-danger`, `--qw-warning`, `--qw-success`, `--qw-focus-ring`,
  `--qw-graph-*`, `--qw-code-*`, `--qw-font-sans`, `--qw-font-mono`. All have
  fallbacks, so no A16 import is required. Theme changes via `data-theme` on
  `<html>` are picked up by a `MutationObserver` (canvas recolors, DOM panels
  use CSS vars).
- On narrow viewports the palette and right panel render as overlay drawers;
  the toolbar's Palette / Inspector / Spec buttons toggle them.

### A19 (bridge / compiler)

- `handle.getSpec()` returns the deterministic canonical spec text.
- `handle.applySpec(text)` parses and applies text through the store (single
  undo step) and returns `boolean`; parse errors remain in the spec editor.
- `handle.getStore()` exposes `GraphStore`: `getDocument()`, `subscribe()`,
  `loadSpec()`, `toSpec()`, `validate()`, `getState()`, plus all mutations for
  programmatic/compiler-driven updates. `validate()` returns
  `{ issues, errorCount, warningCount, valid }`; issues carry `code`, `nodeId`,
  `edgeId`, and optional `line`.
- Spec grammar is intentionally a compact graph subset (`model` / `meta` /
  `node` / `edge` blocks); a compiler preflight can use `parseSpec` /
  `printSpec` directly from `state/spec_format.ts` without the DOM.
- No external libraries, network calls, or model/runtime dependencies exist in
  this view.

## Verification

Per swarm rules no compiler, build, test, linter, or git command was executed.
Verification was limited to file inspection and manual consistency checks of
imports, exports, types, and event flows across the view modules.
