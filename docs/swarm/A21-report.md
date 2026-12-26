# A21 Report — Reasoning Trace Cache & Distillation Subsystem (Run 3)

> Supersedes the Run 2 report in this file (`qwan inspect model`). Run 2 code was
> left untouched; this report describes the Run 3 A21 deliverables only.

## Scope and rules

Write scope observed:

- `src/reasoning/cache/` (new subsystem)
- `docs/swarm/A21-report.md` (this report)

No build, compile, run, test, lint, or git commands were executed. No third-party
libraries or AI services are used: everything is C++17 standard library only.
The implementation is deterministic (explicit ordering, content SHA-256 IDs,
logical cache ticks, no clock/randomness in canonical bytes) and exposes
accounting and budget hooks throughout. No `TODO` stubs remain.

## Shipped files

| File | Purpose |
|---|---|
| `common.hpp/.cpp` | `CacheError`, canonical `TraceEventKind` mapping, accounting counters + JSON, `BudgetLimits`/`BudgetTracker`, string/UTF-8/control/whitespace/secret-redaction/truncation helpers, deterministic atomic file helpers. |
| `json.hpp/.cpp` | Self-contained deterministic JSON value/parser/writer with int/uint/double preservation and bounded depth/input. |
| `hash.hpp/.cpp` | SHA-256, CRC32C/CRC32 (incremental), FNV-1a 64, splitmix64, tokenizer, n-gram shingle hashing, MinHash signatures/Jaccard, SimHash-64, term vectors and cosine similarity. |
| `binary.hpp` | Bounds-checked little-endian `ByteWriter`/`ByteReader` used by trace objects and qbin bridge. |
| `trace.hpp/.cpp` | `Trace`, `TraceEvent`, `TraceMetadata`; canonical payload, SHA-256 content ID/sealing; `QWTRC001` storage object; `qwan.trace/1` JSON; validation and sanitization. |
| `similarity.hpp/.cpp` | Fingerprints (MinHash, SimHash, TF vector, semantic text hash), inverted term index + exact-content candidate fast path, ranked `SimilarityMatch` lookup, JSON output. |
| `store.hpp/.cpp` | Persistent/memory `TraceStore`: content-addressed objects, index, revision/lineage metadata, filters, history, latest promotion, quality update, deterministic eviction, rebuild, similarity lookup. |
| `replay.hpp/.cpp` | Deterministic event replay, sequence/tool-pairing/ok validation, rolling SHA-256 state hash, sanitize+validate+replay wrapper, distilled/source consistency report. |
| `distill.hpp/.cpp` | Deterministic long-to-short extractive distillation preserving structural anchors/tool pairs, with event/byte/ratio budgets and provenance extensions. |
| `quality.hpp/.cpp` | Composite quality score (length, success, consistency, novelty, redundancy), explanation/report JSON, optional trace-extension application (reseals ID). |
| `share.hpp/.cpp` | `qwan.trace.bundle/1` export/import with sanitize/validate/ID verify-recompute/dedup/budget, atomic file I/O, store export/import helpers. |
| `reasoning_cache.hpp/.cpp` | Exact-keyed cache (`SHA-256(normalized problem, model_id, params)`), trace/quality/TTL/pinned entries, deterministic logical-tick LRU, expiry, similarity query, JSON save/load, stats/accounting. |
| `qbin_bridge.hpp/.cpp` | Normative qbin v3 sections 104–106 (trace) and 107–109 (reasoning cache) record codecs, section pack/unpack, CRC32C and 64-byte alignment, Qbin string-pool ID table adapter. |
| `training_pipeline.hpp/.cpp` | Trace → quality-weighted training sample/dataset (`qwan.reasoning.train/1`, `qwan.reasoning.training/1`), deterministic split/dedup, JSON/JSONL export, A16/A12/A11 hook seams. |
| `qwan_reasoning_cache.hpp` | Umbrella public header. |

## Public APIs (highlights)

Namespace: `qwan::reasoning::cache`.

- **Trace/model:** `Trace`, `TraceEvent`, `TraceMetadata`, `seal_trace`,
  `compute_trace_id`, `serialize_trace_payload`, `serialize_trace_object`,
  `deserialize_trace_object`, `trace_to_json`, `trace_from_json`,
  `trace_to_json_string`, `trace_from_json_string`, `validate_trace`,
  `sanitize_trace`, `sanitize_and_seal_trace`.
- **Store:** `StoreConfig`, `PutOptions`, `StoreFilter`,
  `TraceStore::{open,close,put_trace,put_version,get,exists,list,history,
  latest_for_lineage,remove,set_quality,set_latest,enforce_budget,flush_index,
  rebuild_index,find_similar}`, `StoreWriteResult`, `TraceRecordMeta`.
- **Similarity:** `SimilarityConfig`, `TraceFingerprint`,
  `build_fingerprint`, `trace_semantic_text`, `SimilarityIndex::{add,add_trace,
  remove,clear,find,find_similar,find_similar_trace}`, `SimilarityQueryOptions`,
  `SimilarityMatch`, JSON serializers.
- **Replay:** `ReplayOptions`, `ReplayResult`, `ReplayStep`,
  `replay_trace`, `validate_replay`, `sanitize_validate_replay`,
  `evaluate_consistency`, `replay_state_hash`, `ConsistencyReport`.
- **Distillation:** `DistillOptions`, `DistillReport`, `distill_trace`,
  `build_distill_summary`, `distill_compression_ratio`.
- **Quality:** `QualityWeights`, `QualityOptions`, `QualityReport`,
  `evaluate_quality`, `evaluate_quality_with_index`,
  `apply_quality_to_trace`, `quality_components_to_json`.
- **Share:** `TraceBundle`, `ShareOptions`, `ImportReport`, `make_bundle`,
  `parse_bundle_json`, `trace_bundle_from_json_string`, `export_bundle_file`,
  `import_bundle_file`, `export_store_to_file`, `import_traces_to_store`.
- **Reasoning cache:** `ReasoningCacheConfig`, `ReasoningCacheEntry`,
  `CacheQueryResult`, `CacheStats`, `normalize_cache_field`,
  `make_exact_cache_key`, `ReasoningCache::{put,put_trace,put_exact_trace,
  put_entry,get,get_exact,query,query_key_only,evict_expired,
  evict_to_capacity,clear,rebuild_similarity,to_json,from_json,save,load}`.
- **qbin bridge:** `QbinStringTable`, `TraceConfigRecord`, `TraceEventRecord`,
  `ReasoningCacheConfigRecord`, `ReasoningCacheRecord`, encode/decode helpers,
  `encode_trace_event_payload`/`decode_trace_event_payload`,
  `pack_qbin_trace_sections`/`unpack_qbin_trace_sections`,
  `pack_reasoning_cache_sections`/`pack_reasoning_cache_sections_local`/
  `unpack_reasoning_cache_sections`.
- **Training:** `TrainingSample`, `TrainingPipelineOptions`,
  `TrainingPipelineHooks`, `TrainingReport`, `TrainingDataset`,
  `deterministic_split`, `build_training_sample`, `build_training_dataset`,
  `build_training_dataset_from_store`, `TrainingDataset::{to_json,
  to_json_string,to_jsonl,write_json,write_jsonl}`.

## Formats and semantics

### Trace model and IDs

- Event kinds canonicalize to `system, user, assistant, tool_call, tool_result,
  reasoning, observation, error, final, other`; synonyms are normalized and
  unknown non-empty identifiers are lowercased/sanitized to an identifier.
- Canonical trace ID = lowercase SHA-256 hex of the canonical payload bytes,
  which exclude `id` itself. Fields are length-prefixed/binary ordered; maps
  (`metadata.extra`, `attributes`, `extensions`) are emitted in key order.
- Storage object: `"QWTRC001"` (8 B) + `u32 payload_len` + `u32 CRC32C(payload)`
  + payload. Little-endian.
- Trace JSON schema: `qwan.trace/1` (`format_version`, `id`, `parent_id`,
  `revision`, `metadata`, `events`, `extensions`). Unknown schema versions are
  rejected when present.
- Validation reports machine-readable issues (bad format, revision, UTF-8,
  control chars, canonical kind/tag ordering, limits, IDs, optional secret
  heuristics). Sanitization redacts secret-like tokens, strips control chars,
  UTF-8-repairs, truncates safely, drops empty events, clamps timestamps and
  resequences `seq`.
- Revision/versioning: `put_version(parent_id, trace)` sets `parent_id`;
  store assigns `revision = parent.revision + 1` when needed, marks the parent
  non-latest, propagates `lineage_root`, supports `history()` and
  `latest_for_lineage()`.

### Store on disk

- Root: `index.json` schema `qwan.reasoning.store/1`, sorted record array
  (`TraceRecordMeta`: id, lineage_root, parent_id, revision, latest, source,
  model_id, task, domain, tags, success, reward, quality_score, event_count,
  content_bytes, object_bytes, created_unix).
- `objects/<id>.qtr` holds the sealed object above.
- Writes use sibling temp file + rename (`atomic_write_file`).
- On open: load index (or rebuild from `objects/` if absent), optionally verify
  object CRC/content ID/full validation, rebuild similarity fingerprints.
- Eviction: `enforce_budget` deterministically removes lowest quality, then
  oldest created_unix, then lowest id, never the protected id.
- The store is single-process/single-threaded; callers coordinate concurrent
  access. `memory_only` mode keeps objects in memory and skips disk index.

### Similarity lookup

- Semantic text = task + each event's kind/name/content.
- Fingerprints: MinHash over token 3-gram shingles (`k=64`, configurable),
  SimHash-64, TF cosine vector (capped `max_vector_terms=4096`), exact semantic
  text SHA-256.
- Candidate pruning: inverted term postings plus exact-content fast path; falls
  back to all entries only for empty vectors.
- Score = weighted sum (defaults: MinHash 0.5, cosine 0.4, SimHash 0.1)
  normalized by weight sum, clamped `[0,1]`; results sorted score descending,
  id ascending; `top_k`/`min_score` honored; comparison budget tracked.

### Replay and consistency

- Replay walks events in order, checks optional sequence continuity, `ok`
  flags, optional tool_call/tool_result pairing, and rolling state hash over
  `(prev_hash, index, seq, kind, name, ok, content, attributes)`.
- `sanitize_validate_replay` composes sanitization, validation, and replay.
- `evaluate_consistency(source, target)` grounds each target event in source by
  canonical kind plus normalized content containment/equality in source order;
  score = F1-style precision/recall × order factor (`1.0` ordered, `0.8`
  reordered); extracts missing/introduced counts.

### Extractive distillation

- Deterministic priority by kind (system > user/final > error > assistant >
  tool call > tool result > reasoning > observation > other).
- Preserves anchors (system, first/last user, final/last event, errors),
  deduplicates normalized content, honors `max_events` and ratio-derived cap,
  enforces `max_content_bytes`, and pulls in paired tool calls/results when
  possible. Output events are reindexed `0..N-1` with `qwan.source_index`
  attributes and normalized text.
- Derived trace: `parent_id = source.id`, revision 1, source-preserving metadata
  extras, extensions `qwan.distill.method/source_id/source_hash/summary/kept`.
  Optional summary observation event (`include_summary_event`).

### Quality scoring

Default weights: length 0.15, success 0.25, consistency 0.20, novelty 0.20,
redundancy 0.20. Components are clamped `[0,1]`:

- length: `log1p(bytes/target)/log1p(4)` saturating toward `target_length_bytes`.
- success: 0.7 for metadata.success + 0.3 clamped reward − 0.2 failed-event ratio.
- consistency: validation + event `ok` ratio + replay step success ratio.
- novelty: `1 - max similarity` to reference corpus, else unique-token ratio.
- redundancy: `1 - duplicate_event_ratio`.

`QualityReport` carries score, components, duplicate/reference/replay diagnostics
and JSON. Applying quality to a trace writes extensions and reseals (ID changes).

### Sharing/import/export

- Bundle JSON schema `qwan.trace.bundle/1` (`format_version`, `producer`,
  `exported_unix`, `count`, `traces` array of `qwan.trace/1` objects).
- Import options: sanitize, validate, verify IDs, recompute IDs, dedup,
  reject-on-error, include extensions, max traces, trace limits, budget.
- Duplicate IDs are skipped; ID mismatch either recomputed with warning (when
  `recompute_ids`) or rejected. Store helpers preserve accounting counts.

### Reasoning cache

- Exact key = SHA-256 of normalized lowercase/whitespace-folded
  `problem`, `model_id`, `params` with explicit field labels.
- Entry fields: key, trace_id, quality_score, created/last_access tick, hits,
  ttl/expires, pinned, model_id, task.
- Logical tick model: caller calls `advance_tick`; `get`/`query` update access
  ticks and hits; expiry when `expires_tick != 0 && tick >= expires_tick`.
- Capacity eviction: deterministic LRU by `(last_access_tick, key)`, skipping
  pinned entries; budget rejections accounted.
- Query returns exact hit or similarity matches mapped from cache-key
  fingerprints to trace IDs/quality.
- JSON schema `qwan.reasoning.cache/1` persists config, tick, stats, sorted
  entries. Similarity fingerprints are intentionally not serialized; call
  `rebuild_similarity(key_to_trace)` after load when semantic lookup is needed.

### qbin v3 bridge (normative section 15 layouts)

`docs/spec/qbin-v3.md` section 15 does define normative fields; the bridge
implements those 64-byte records exactly (little-endian, 64-byte aligned
sections/slices, CRC32C over payloads, zero padding):

- Section 104 `TraceConfigRec` (64 B): magic `"QTRC"`, version 1, flags,
  event_count, schema_hash (`CRC32C("qwan.trace/1")`), mode, max_events,
  start/end Unix ns, data_size, reserved 0s.
- Section 105 `TraceEventRec` (64 B each, ascending seq): seq, timestamp_ns,
  event_type, node/tensor/kernel IDs, data_offset, data_size, flags (error/
  truncated), payload_crc32c, thread_id, reserved 0.
- Section 106 `TraceData`: per-event payload slices at 64-byte aligned offsets.
- Section 107 `ReasoningCacheConfigRec` (64 B): magic `"QRCC"`, version 1,
  flags (persistent/ordered/lru), entry_count, bucket_count, cache_format=1,
  max_entry_bytes, model_config_crc32c, key_hash_seed=0, total_data_size,
  created_unix, reserved 0s.
- Section 108 `ReasoningCacheRec` (64 B each): key_hash FNV-1a64, key_str
  (non-empty u32 string-pool ID), flags (valid/pinned/lru), value_offset,
  value_len, value_crc32c, ref_count, created/last_used unix, reserved 0.
  Entries are sorted by `(key_hash, key raw bytes unsigned)`.
- Section 109 `ReasoningCacheData`: cache value blobs at 64-byte aligned
  offsets; optional only when `entry_count == 0`.

Bridge-specific opaque payload conventions (documented in `qbin_bridge.hpp`):

- Trace event payload = `"QTE1"` + `str kind` + `str name` + `str content` +
  `u8 ok` + `f64 score` + `u32 attr_count` + repeated `str key, str value`.
  `event_type` is 6 (custom); node/tensor/kernel IDs are `UINT32_MAX`.
  Timestamps map `timestamp_ms` ↔ `timestamp_ns` (ms×1e6, ns/1e6) and the
  writer clamps nondecreasing ns. Unpacking a third-party zero-length slice
  synthesizes a neutral `"other"` event instead of rejecting.
- Trace unpack reconstructs events and sets minimal metadata
  (`source="qbin.trace"`, `created_unix` from `start_unix_ns/1e9`) and reseals;
  full trace metadata is not carried by sections 104–106.
- Reasoning cache value = compact JSON object matching
  `ReasoningCacheEntry`; key must match the resolved string-pool key.
- `QbinStringTable` models section 2 string IDs (ID 0 = empty). Standalone
  pack builds sorted keys; in a full qbin writer, construct `from_ordered()`
  from the file's global sorted string pool so IDs match section 2.

## Infrastructure vs research hypotheses

**Infrastructure (deterministic plumbing):** file formats, content addressing,
CRC/SHA/hash primitives, JSON/binary codecs, validation/sanitization, store
index/lineage/eviction, replay state hashing, similarity candidate indexing,
bundle import/export, cache LRU/TTL, qbin record/section codecs, training
sample plumbing, accounting/budget hooks.

**Research/quality hypotheses (not empirically validated here):**

- Extractive priority ordering and anchor/dedup policies are heuristic; no
  downstream accuracy/loss benefit was measured.
- Quality component weights, target length, reward mapping, novelty fallback
  and redundancy penalty are configurable priors, not tuned constants.
- Similarity weights (MinHash/cosine/SimHash) and shingle parameters are
  reasonable defaults, not benchmarked against retrieval quality.
- Deterministic train/val/test split ratios and quality-weight scaling are
  pipeline defaults; no training run or held-out evaluation was performed.
- Secret detection/redaction is regex/heuristic best-effort, not a guarantee.

## Integration notes

1. **Build integration:** existing `Makefile`/`CMakeLists.txt` do not include
   `src/reasoning/cache/`. The integrator must add all `.cpp` files
   (`common, json, hash, trace, similarity, store, replay, distill, quality,
   share, reasoning_cache, qbin_bridge, training_pipeline`) to the build and
   add `src/reasoning/cache` to include paths (headers use local includes).
2. **qbin v3 integration:** sections 104–109 are emitted by this bridge as
   record arrays/blobs; the existing qbin container writer must add directory
   entries with IDs 104–109, kind 15, count = event_count/entry_count and
   alignment 64. Reasoning cache packing needs the file's global section 2
   string IDs; use `QbinStringTable::from_ordered` with that pool. Map bridge
   failures to qbin error codes `bad_trace` (104–106) and
   `bad_reasoning_cache` (107–109) plus existing CRC/alignment/string-ID errors.
3. **Conflict found in repo:** `src/train/distill/teacher_cache.{hpp,cpp}`
   claims sections 104–106 with a different custom `QWTD`/config layout that
   does **not** match the normative `docs/spec/qbin-v3.md` section 15 tables
   (`TraceConfigRec` fields/offsets differ; its events store record offsets
   into a QWTD image). This subsystem follows the spec normative layout. The
   integrator/A16 owner must reconcile `teacher_cache` (adapter or migration)
   before emitting a single qbin file from both paths; binaries from the two
   layouts are not interchangeable.
4. **A16 distillation hook:** `build_training_dataset_from_store(...,
   hooks)` fills `hooks.a16_distill_hook` per sample. An A16 adapter can
   accumulate `TrainingSample.prompt/completion/reasoning/weight` into its
   `DistillArtifact`/`TraceRecord`/QWTD or Qbin sections (or consume the
   JSONL export). Because of item 3, have the adapter emit the normative
   bridge layout or convert teacher-cache output explicitly.
5. **A12/A11 hooks:** `a12_onepass_hook` receives prompt/completion/reasoning
   for one-pass objective rows; `a11_adapter_hook` receives the same plus
   `weight`/`split` for adapter training. Hook failure is reported in
   `TrainingReport.hooks/errors`; `stop_on_error` controls abort vs continue.
   Hooks are `std::function` callbacks, so no compile-time dependency on those
   modules is introduced.
6. **Trace producers/consumers:** `TraceStore` and bundle JSON are ready for
   producers; callers should populate `metadata` fields and seal via
   `seal_trace`/sanitize path before storing. `find_similar` and quality
   evaluation share `SimilarityIndex` fingerprints; after cache `load()`,
   rebuild fingerprints from available traces.
7. **Accounting/budget:** pass `BudgetTracker`/`Accounting*` from callers (or
   use subsystem-owned `store.accounting()`/`cache.accounting()`); all limits
   of zero mean unlimited per field, and `BudgetLimits::enabled=false` disables
   enforcement. Rejections increment `budget_rejections`.

## Verification limitations

- Per hard Run 3 rules, no compilation, build, execution, tests, linting, or
  git commands were run. Correctness was checked by manual source inspection
  only; compile errors or runtime issues may remain.
- No end-to-end training, model inference, benchmark, or qbin container
  integration test was executed. Byte-level qbin bridge correctness is based
  on careful transcription of section 15 tables, not a round-trip binary test.
- The report's research hypotheses remain unvalidated until downstream A16/
  A12/A11 experiments and integration builds run.
