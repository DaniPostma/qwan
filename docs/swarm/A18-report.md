# A18 Report — Studio Training Dashboard + qbin Inspector

Owner: A18 (Studio Train + Inspect). Paths owned:
`studio/src/views/train/`, `studio/src/views/inspect/`, `docs/swarm/A18-report.md`.

All code is zero-dependency TypeScript ES modules using DOM / Canvas / SVG /
DataView / Web APIs only. No npm packages, chart libraries, external AI/inference
dependencies, TODO stubs, or build tooling were added.

**Verification:** Per swarm rules, no compiler, build, run, test, check, linter,
or git command was executed for this work. Verification was limited to file
inspection and manual review, so the code has **not** been type-checked or
runtime-tested. See "Known limits / follow-ups" below.

## Files shipped

### Training dashboard — `studio/src/views/train/`

| File | Purpose |
|------|---------|
| `types.ts` | Data contracts: `RunStatus`, `MetricKind`, `MetricPoint`, `LossSeries`, `RunSummary`, `TrainConfig`, `CheckpointInfo`, `TrainRunState`, `TrainStoreState`, `TrainBridgeEvent`, `TrainCommand`, `DEMO_BADGE`. Includes status/type guards. |
| `util.ts` | Shared formatting/DOM helpers: `fmtNumber`, `fmtInt`, `fmtPercent`, `fmtBytes`, `fmtDuration`, `fmtClock`, `fmtShortClock`, `clamp`, `escapeHtml`, `h` (typed element builder), `makeRng` (deterministic PRNG), `gaussian`, `cssVar`. Also reused by the inspect view. |
| `store/run_store.ts` | Observable `RunStore`: state snapshot/subscription, selection, metric ingestion, checkpoint selection/compare, run controls, deterministic demo generator (`generateDemoRun`, `defaultDemoRuns`), local animation ticker, and optional bridge event ingestion/command forwarding. Exports helpers (`baseConfig`, `emptySummary`, `seriesColor`, `createDefaultSeries`, `lrAtStep`, `recomputeSummary`, `getSharedRunStore`, `resetSharedRunStore`). |
| `charts/line_chart.ts` | Zero-dependency `LineChart` on Canvas: multi-series, axes + grid + ticks, linear/log scales, linear/smooth/step interpolation, legend toggle, hover tooltip (mouse/touch/keyboard), responsive resize via `ResizeObserver`, reduced-motion awareness, and accessible fallback table/details when Canvas is unavailable. |
| `components/run_list.ts` | Sidebar run list with search + status filter, status badges, progress bars, headline metrics, and deterministic sparklines. |
| `components/metric_panels.ts` | KPI cards (step/progress, loss, best loss, LR, grad norm, tokens/sec, elapsed/ETA, tokens seen) and loss/LR/grad-norm chart cards, log/linear and interpolation switches, diagnostic surfacing for diverged runs. |
| `components/checkpoint_browser.ts` | Checkpoint table for the selected run: select, load (resume), download (Blob when available), compare up to two checkpoints, kind badges (`step` / `epoch` / `best` / `final`), and selected/compared metadata. |
| `components/run_controls.ts` | Run identity + controls: Start, Pause, Resume, Stop, and New demo run; surfaces bridge/demo state and config/status facts. |
| `index.ts` | View entry: `mount(root, ctx?) -> ViewHandle` (+ default export). Injects scoped CSS (`#qw-a18-train-styles`, `qw-train-` / `qt-` selectors using A16 `--qw-*` tokens with fallbacks), builds header/notice/sidebar/main/footer layout, wires store subscriptions and ticker, cleans up on `unmount()`. |

### qbin Inspector — `studio/src/views/inspect/`

| File | Purpose |
|------|---------|
| `types.ts` | Contracts and tables: `QbinSectionInfo`, `TensorInfo`, `TensorStats`, `HistogramData`, `TensorSample`, `GraphInspectInfo` (nodes/edges/attrs/op counts/topo order/IO), `QbinBankInfo`, header/footer/meta/string-pool info, `SECTION_ID_TABLE`, `SECTION_KIND_LABELS`, dtype code/name maps. |
| `qbin_model.ts` | Pure-TS qbin v2 parser over `DataView` (+ `parseQbinFile(File)` via `file.arrayBuffer()`): `QWBIN2` header, version, section directory, section bounds/alignment/overlap checks, CRC32C (`0x82F63B78`) and CRC32 (`0xEDB88320`) tables, header/directory/footer/file checksums, metadata records, string pool (UTF-8 + hash checks), tensor descriptors with f32 stats (min/max/mean/std/RMS/zeros/NaN/Inf + histogram), quantized sample dequantization, graph meta/nodes/edges/attrs with op counts and Kahn topological sort/cycle detection, structured warnings/errors, deferred large-payload CRC limits, and a deterministic valid demo qbin generator (`makeDemoQbin`). Also exports `crcHex`, `crc32`, `crc32c`, `computeTensorStats`, `sampleTensor`, `tensorMatches`, `parseQbin`, `parseQbinFile`, `crcSelfTest`. |
| `components/section_viewer.ts` | Section directory table (offset/size/count/alignment/CRC/status), selected-section validation detail, and virtualized hex + ASCII preview with jump-to-offset (hex/decimal), section-start button, and capped preview window. |
| `components/tensor_inspector.ts` | Searchable/dtype-filterable tensor list, descriptor metadata (shape, dtype, offsets, scale/zero-point, group size, CRC), computed value statistics cards, SVG histogram, and payload preview modes (samples/dequantized, raw hex, raw little-endian f32 view). |
| `components/graph_inspector.ts` | Graph presence check, node/edge/attr/IO counts, DAG/topological status, op-count bars with click-to-filter, topological-order strip, filterable node table, edges table (all or touching selected node), and per-node attribute viewer with formatted values. |
| `index.ts` | View entry: `mount(root, ctx?) -> ViewHandle` (+ default export). Injects scoped CSS (`#qw-a18-inspect-styles`, `qw-inspect-` selectors using A16 `--qw-*` tokens with fallbacks). Toolbar (Open `.qbin` via file input, Load demo qbin), drag/drop zone, loading/error/warning surfaces, overview cards (validity, format, sections, tensors, graph, strings, checksum summary) plus header/footer/metadata panels, and keyboard-accessible tabs: Sections / Tensors / Graph / Strings (string search + metadata table). Empty state on mount. |

## Training data contracts and behavior

- **State:** `TrainStoreState` = `{ runs, selectedRunId, demoMode, bridgeConnected, notice, revision }`.
  Each `TrainRunState` carries config, summary, series, checkpoints, status,
  error, source (`demo` | `bridge` | `import`), and `isDemo`.
- **Metrics:** `MetricPoint { step, epoch, value, timestamp?, split? }` inside
  `LossSeries { id, label, kind, split?, color?, points }`.
  `RunStore.ingestMetric` / bridge ingestion accept metric events and recompute
  summaries deterministically.
- **Demo mode:** Three seeded runs are generated locally (`demo-tiny-001`
  completed, `demo-small-002` running, `demo-sweep-003` failed divergence) with
  deterministic PRNG traces. Every demo surface is explicitly labelled
  `DEMO DATA`; a running demo is advanced by a local ticker solely for UI
  simulation. No server/training process is implied.
- **Controls:** Start/Pause/Resume/Stop/load-checkpoint emit `TrainCommand`s
  (`start`, `pause`, `resume`, `stop`, `loadCheckpoint`, `subscribe`). Without a
  bridge, they update the local run/demo state.
- **Checkpoints:** `CheckpointInfo` stores kind, step/epoch, losses, LR, tokens,
  size, path, timestamps, optional Blob/handle/tags. Compare state lives in
  `compareCheckpointIds`; selection in `selectedCheckpointId`.

## qbin parser contracts and assumptions

- Checksums follow `docs/spec/qbin-v2.md`: header 128 B, directory entries 64 B,
  footer 64 B with `QWBIN2` / `QWFTR2` / `QEND2` magics and CRC32C polynomial
  `0x82F63B78` (`CRC32` polynomial `0xEDB88320`).
- The normative spec available in the repo is truncated after section 9
  (`<!-- APPEND MARKER -->`), so payload layouts for sections beyond the
  directory/header/footer are **assumed** and documented at the top of
  `qbin_model.ts`: MetaRec 32 B, StringPool header 32 B + entries 16 B,
  TensorDirHeader 64 B + TensorDesc 128 B, GraphMeta 32 B, GraphNode 48 B,
  GraphEdge 16 B, GraphAttrRec 24 B. The parser performs bounds checks and
  includes fallback stride/layout detection; mismatches become structured
  warnings rather than crashes, and unknown/missing sections are skipped
  gracefully.
- Parsing is entirely client-side; nothing is uploaded. `parseQbin` accepts
  `ArrayBuffer | ArrayBufferView | Uint8Array`; `parseQbinFile` reads a `File`.
- Tensor stats are computed from real f32 payloads when available (bounded
  element sampling) and clearly flag `fromPayload`; quantized paths dequantize
  with stored scales when present.

## Integration notes

### A16 (Studio design system + shell)

- The router lazy-loads `../views/train/index.js` and
  `../views/inspect/index.js` and mounts with `mount(root, ctx)`. Both views
  export `mount(root, ctx?: unknown): ViewHandle` and `default { mount }`; the
  local `ViewHandle` (`{ element?, unmount(), refresh?() }`) is structurally
  compatible with A16's `ViewHandle`.
- `ctx` is treated structurally: views look for optional
  `ctx.emit` / `ctx.events.emit` / `ctx.bus.emit` and ignore incompatible
  shapes. No hard import of shell types is required.
- Styles are injected locally once per document (unique style IDs) and use
  A16 `--qw-*` CSS custom properties with fallbacks, so they inherit theme
  tokens without requiring A16 primitive JS APIs.
- Both views remove listeners, destroy child components, and remove their root
  shell in `unmount()`.

### A17 (Graph view)

- No direct coupling. The inspector's graph tab is a separate read-only
  inspection of qbin graph sections; it shares neither state nor types with
  A17's graph view. If A17 later wants deep-link/selection interop, the
  inspector's selected node/tab state is local and can be exposed via an
  optional event/command without changing parser contracts.

### A19 (Compiler bridge / transport)

- A19 currently ships compile protocol/transport/queue and no train-specific
  bridge module. The training view therefore works fully in local demo mode and
  integrates optionally:
  - **Inbound events:** listens on `window` for `CustomEvent`s named
    `qwan:bridge:message` (and `qwan:train:event`) carrying a
    `TrainBridgeEvent`-shaped `detail`
    (`type`: `train.status` | `train.metric` | `train.checkpoint` |
    `train.run` | `train.log`, plus optional `runId`/`payload`/`source`/
    `timestamp`). Events flip the view out of demo mode only when a bridge
    reports availability.
  - **Outbound commands:** dispatches `qwan:train:command` and
    `qwan:bridge:command` `CustomEvent`s with the `TrainCommand` as `detail`.
  - **Optional module hook:** attempts a guarded dynamic import of
    `../../../compiler-bridge/index.js`; if present and exporting
    `sendTrainCommand`, commands are also forwarded there. Missing module or
    absent export is treated as "no bridge" and does not error.
- Recommended future A19 additions: export `sendTrainCommand` and emit
  `qwan:bridge:message` train events from the bridge transport; optionally
  provide checkpoint blob downloads over the bridge (downloads already use a
  `Blob` when `CheckpointInfo.blob` is present, otherwise the action is
  disabled/explained in the UI).

## Known limits / follow-ups

- Delivery is **unverified by compiler/build/tests** due to swarm rules; run a
  real type-check/build in integration when permitted, especially around
  `import.meta.url` dynamic import typing and DOM lib settings.
- `qbin_model.ts` payload layouts beyond section 9 are inferred; reconcile with
  the final appended `docs/spec/qbin-v2.md` when available and adjust the
  documented offsets if the spec differs.
- Inspect components import shared DOM/format helpers from
  `../train/util` (`../../train/util` from inspect components). If the studio
  wants fully independent view folders, move `util.ts` to a shared module and
  update imports.
- Large-file CRCs and tensor statistics are bounded/deferred for responsiveness;
  the UI labels deferred checks rather than silently reporting success.
