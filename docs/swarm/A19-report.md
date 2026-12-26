# A19 Report — Studio Compiler Bridge

Owner: A19 (Studio Compiler Integration). Paths owned: `studio/src/compiler-bridge/`,
`docs/swarm/A19-report.md`.

## What shipped

All files are zero-dependency TypeScript ES modules + DOM/WHATWG APIs (no npm
libraries, no third-party AI/inference code).

| File | Purpose |
|------|---------|
| `studio/src/compiler-bridge/protocol.ts` | Wire protocol types (compile request, progress, diagnostic, log, result, error, cancel/canceled), `BuildState` enum (`queued`, `running`, `ok`, `error`, `canceled`), option defaults, and hand-written JSON-schema-ish validators for every client/server message, options, manifests, sections, checksums, and diagnostics. |
| `studio/src/compiler-bridge/spec_preflight.ts` | Pure client-side preflight checker: `version` directive, model/tensor/graph/train and related declarations, block/delimiter balance, duplicate names, obvious unresolved references (`ref(x)`, `@x`, `input = a`, `uses = [...]`, `a -> b`, qualified `node.port` refs), with line/column diagnostics. Also understands A17's line-oriented `model "name"` / `node id: op` / `edge a.p -> b.q` graph-spec dialect without false unresolved-port errors. |
| `studio/src/compiler-bridge/job_queue.ts` | Pure deterministic build queue state machine: `enqueue`, `start`, `pump`, `reportProgress`, `cancel`, `retry`, `clearCompleted`, concurrency limit, observable subscription (`subscribe` / `getSnapshot`), per-job logs and diagnostics, and optional serialization (`serialize`/`loadSerialized`, `saveToStorage`/`loadFromStorage`) using an injectable storage interface. |
| `studio/src/compiler-bridge/transport.ts` | `CompileTransport` interface + `LocalHttpTransport` (POST `/api/compile`, streaming NDJSON or SSE parsing over `fetch` + `ReadableStream`, HTTP/network error handling, inactivity timeout, AbortController cancellation + best-effort cancel POST, malformed-frame tolerance), `StdioBridgeTransport` (real NDJSON framing over WebSocket to a local stdio bridge daemon, cancel/timeout/close handling), and `InProcessPreviewTransport` (deterministic preflight + estimated manifest preview, explicitly labelled preview, never claims native compile). Also exports CRC32C/CRC32 helpers and frame decoders. |
| `studio/src/compiler-bridge/ui.ts` | Compiler view: model-spec textarea with line gutter/cursor status/click-to-line diagnostics, options panel (output name, output path, quantization fp32/int8/int4, alignment, tokenizer/index/patterns includes, optional dataset path), Compile/Cancel/Check spec/Export spec buttons, transport selector, build queue list with status/progress/actions, diagnostics/draft checks, result + sections + checksum + manifest JSON viewer, logs, localStorage draft/options/queue persistence. Exports `mount(root, ctx): ViewHandle` plus `default { mount }`. |
| `studio/src/compiler-bridge/styles.css` | Scoped `qcb-` styles; consumes A16 `--qw-*` design tokens with fallbacks; responsive two-column layout. Injected by `ui.ts` as a `<link data-qcb-styles>` (relative to `import.meta.url`). |

No compile/build/run/test/check/lint/git commands were executed in this pass.
Verification was limited to file inspection and careful manual review.

## Protocol (version 1)

Every frame is a single JSON object with a `type` discriminator. Transport is
NDJSON (`application/x-ndjson`) or SSE (`text/event-stream`) over the local HTTP
bridge; the stdio bridge uses NDJSON lines over a WebSocket.

Client → bridge:

- `compile-request`: `{ type, protocolVersion: 1, jobId, specSource, options, submittedUnix? }`
  where `options` is `CompileOptions`:
  `{ modelName, quantization: "fp32"|"int8"|"int4", alignment: power-of-two 64..65536,
     includeTokenizer, includeIndex, includePatterns, outputPath, datasetPath?, tokenizerPath?, threads? }`.
- `cancel`: `{ type: "cancel", jobId, reason? }`.

Bridge → client:

- `progress`: `{ type: "progress", jobId, stage, progress: 0..1, message?, seq?, timestamp? }`.
- `diagnostic`: `{ type: "diagnostic", jobId, diagnostic }`.
- `log`: `{ type: "log", jobId, level: "debug"|"info"|"warning"|"error", message, timestamp? }`.
- `result`: `{ type: "result", jobId, status: "ok", preview, backend, outputPath, size,
  sections[], checksums, manifest, diagnostics[], logs?, previewLabel? }`.
  `manifest` is `qbin-v2`-shaped: format/version/flags/featureBits/sectionCount/
  fileSize/footerOffset/alignment/model/quantization/includes/sections/notes.
  `sections[]` are `{ id, kind, name, offset, size, count, alignment, crc32c,
  crc32, payloadVersion, flags? }` matching qbin v2 section directory semantics.
  `checksums` carries `fileCrc32c`, `fileCrc32`, and optional header/directory/
  footer CRC32C values (8 lowercase hex digits).
- `error`: `{ type: "error", jobId, error: { code, message, diagnostics?, retryable?, detail? } }`.
- `canceled`: `{ type: "canceled", jobId, reason? }`.

`protocol.ts` exports validators for each message plus
`validateCompileRequest`, `validateServerMessage`, `validateClientMessage`,
`parseServerMessageJson`, `createCompileRequest`, and `defaultCompileOptions`.
Diagnostics are `{ severity: "error"|"warning"|"info", code, message, file?, line?, column? }`
(1-based line/column; validator also tolerates an external `col` alias and
normalizes it to `column`).

Job states: `queued → running → ok | error | canceled`, with `cancel` allowed
from `queued`/`running` and `retry` allowed from `error`/`canceled` (re-queues the
same request, clears prior diagnostics/result/error, preserves log history).
Concurrency defaults to 1 and is configurable via `setMaxConcurrency`.
Queued/running jobs after a reload: running jobs are restored as canceled
("Interrupted before the studio was reloaded"); queued jobs remain queued and
are not auto-started until the user clicks Start or a new job pumps the queue.

## Integration notes

### A16 (Studio Design System + Shell)

- `#/compiler` dynamically imports `../compiler-bridge/ui.js` (confirmed in
  `studio/src/shell/router.ts` and resolved by `mount`/`default.mount`).
- `mount(root, ctx)` accepts the A16 `ShellContext` structurally; it only reads
  optional `ctx.storage`, `ctx.transport`/`ctx.transportId`, `ctx.setStatus`,
  and `ctx.notify` (runtime-guarded). Status updates prefer
  `ctx.setStatus(text, tone)`, else `ctx.notify(text, { tone, toast })`.
- Returned handle implements the A16 `ViewHandle.unmount()` contract (and
  aliases `destroy`/`dispose`), plus `getSpec`/`setSpec`, `getOptions`/
  `setOptions`, `exportModelSpec`, `queue`, `element`, `root`, `transportKind`.
- Styles use A16 `--qw-*` tokens with fallbacks and only `qcb-`-prefixed
  selectors. If the shell prefers to link `styles.css` itself, the injected link
  is guarded by `link[data-qcb-styles="1"]` so there is at most one copy.
- Transport defaults to the honest in-process preview. The header badge shows
  `PREVIEW ONLY` until the user selects the HTTP or stdio bridge.

### A08–A10 (Compiler pipeline)

The bridge does not parse/compile natively; it invokes A08–A10 exclusively
through a transport. The HTTP bridge must map `compile-request` to the native
`qwan-compile` pipeline (frontend A08 → IR/passes A09 → backend/qbin emission
A10) and stream the frames above. Preview transport checks are client-side
approximations and never masquerade as A08–A10 output. The preview manifest
mirrors qbin v2 section IDs/kinds (Meta 1, Strings 2, Tokenizer 16–19, Tensors
32–33, Graph 48–52, Index 64–70, Patterns 80/82/83/84) and section-directory
fields/alignment rules from `docs/spec/qbin-v2.md`, with clearly marked
deterministic estimates.

### A20 (Integration Captain)

- Root build ignores `studio/` (TS is served as static ES modules); no build
  config changes required from A19.
- `docs/swarm/A19-report.md` is the only non-owned path written.
- No external-AI / third-party dependency references were introduced.

### A17 (Graph / Model view export bridge)

- `ui.ts` exports `publishModelSpec(spec, options?, win?, storage?)` and
  `readModelSpec()`. Publishing writes raw spec text to localStorage key
  `qwan.modelSpec` and dispatches CustomEvent `qwan:spec-export` with
  `detail: { source: "compiler-bridge", spec, options }`.
- The compiler view keeps `qwan.modelSpec` in sync on every editor change.
- Incoming `qwan:spec-export` events (from A17 or others) with a string detail
  or `{ spec, options? }` are imported into the editor and re-saved; an event
  with no spec payload is treated as an export request and publishes the
  current spec. Events tagged `source: "compiler-bridge"` are ignored to avoid
  loops. The A17 graph spec dialect (`model "name"`, `node id: op`,
  `edge a.port -> b.port`) is accepted by preflight without false port-reference
  errors.

## What requires the native backend

The preview transport and client preflight cannot and do not:

- Run the authoritative A08 frontend parser or produce real compile errors.
- Lower specs through A09 IR/passes or run A10 backend layout/emission.
- Write an actual `.qbin` v2 file or compute real payload/file CRCs.
- Read/validate dataset, tokenizer, index, or pattern sources on disk.
- Produce real compiled tensors/graph/index/pattern sections or enforce actual
  quantization behavior.
- Execute/cancel native compiler processes; real cancellation needs the HTTP or
  stdio bridge daemon to accept the `cancel` frame and terminate its worker.

The HTTP bridge (`POST /api/compile`, optional `${endpoint}/cancel`) and the
stdio bridge daemon over WebSocket are the required backend integration points
for real compilation.
