# A31 — Data Pipeline / Corpus Builder (Run 3)

## Scope and constraints

Run 3 A31 delivers a self-contained C++17 (standard library only) corpus
construction pipeline under `src/scrape/pipeline/`:

`crawl/discovery -> parse -> clean -> chunk -> dedup -> quality -> corpus`

plus deterministic inspection/export and a corpus -> instant-train handoff
interface for A12/A16/A33.

Hard-rule compliance for this run:

- No compile, build, run, test, lint, or git commands were executed.
- No third-party libraries or third-party AI tooling were used.
- Only `src/scrape/pipeline/` and `docs/swarm/A31-report.md` were written.
- No TODO stubs remain; every header-declared function has a definition.
- Build-system wiring is intentionally untouched (outside A31's write scope).

## File inventory

| File | Responsibility |
| --- | --- |
| `src/scrape/pipeline/types.hpp/.cpp` | Constants/schemas, `Stage`, `Severity`, `Diagnostic`, `PipelineStats`, UTF-8/HTML/string helpers, FNV/SplitMix/hex helpers, self-contained SHA-256 with exportable mid-state, atomic file helpers. |
| `src/scrape/pipeline/json.hpp/.cpp` | Deterministic JSON DOM/parser/serializer. Objects use `std::map`, so key order is lexicographic. Supports ints, doubles, bools, strings, arrays, objects, null. |
| `src/scrape/pipeline/model.hpp/.cpp` | `Document`, `Chunk`, `CleanConfig`, `CleanStats`; scraped/QA/trace/HTML/Markdown/text parsers; deterministic cleaning; document/chunk ids; chunk JSON serde. |
| `src/scrape/pipeline/tokenizer_feed.hpp/.cpp` | Tokenizer-agnostic `TokenizerFeed` hook, `ByteTokenizerFeed`, `CallbackTokenizerFeed`, factories, approximate token/byte mapping. |
| `src/scrape/pipeline/chunker.hpp/.cpp` | `ChunkConfig`, validation, `chunk_document` with token/char budgets, sentence/paragraph snapping, overlap, UTF-8-safe boundaries, forward progress, token-id emission hook. |
| `src/scrape/pipeline/quality.hpp/.cpp` | `QualityConfig`, feature extraction, weighted quality score, hard threshold reject reasons. |
| `src/scrape/pipeline/dedup.hpp/.cpp` | `DedupConfig`, `DedupIndex`: exact document dedup, exact chunk dedup (SHA-256 over normalized text), near-duplicate word shingles + MinHash(64) + LSH bands + SimHash(64), exact Jaccard verification, deterministic tie-breaks, JSON state round-trip. |
| `src/scrape/pipeline/manifest.hpp/.cpp` | `ShardConfig`, `ShardInfo`, `Manifest`, stats serde, shard path naming, corpus id/digest, manifest read/write/validation. |
| `src/scrape/pipeline/corpus.hpp/.cpp` | `CorpusWriterState`, `CorpusWriter` (append/rotate/restore/finalize/state), `CorpusReader` (stream/verify), `inspect_corpus` JSON/text, `export_corpus_jsonl`, `export_corpus_text`, `verify_corpus`. |
| `src/scrape/pipeline/budget.hpp/.cpp` | `BudgetConfig`, `BudgetSnapshot`, `BudgetTracker`, `BudgetHooks` for documents/chunks/tokens/input bytes/output bytes. |
| `src/scrape/pipeline/train_handoff.hpp/.cpp` | `TrainHandoffConfig`, `HandoffSplit`, `TrainingSequence`, `build_train_handoff`, `write_train_handoff`, `load_train_handoff`, trainer sequence adapters, `InstantTrainFeed`. |
| `src/scrape/pipeline/settings.hpp/.cpp` | `PipelineSettings` aggregating all stage configs + tokenizer/vocab/seed/checkpoint/verification knobs; JSON round-trip, QWAN schema-path mapping, validation, fingerprint. |
| `src/scrape/pipeline/checkpoint.hpp/.cpp` | `CheckpointState` (config/source fingerprints, source cursor, stats, budget, writer mid-state, dedup state, terminal flags), atomic checkpoint save/load/remove, budget restore helper. |
| `src/scrape/pipeline/pipeline.hpp/.cpp` | `PipelineOptions`, `PipelineHooks`, `PipelineReport`, `CorpusPipeline::run`, `run_pipeline`, deterministic source discovery. End-to-end crawl/parse/clean/chunk/dedup/quality/corpus orchestration with resume, budgets, diagnostics, optional handoff. |
| `docs/swarm/A31-report.md` | This report. |

## Public API overview

Namespace: `qwan::pipeline`.

### Pipeline driver

```cpp
struct PipelineOptions {
    std::vector<std::string> inputs;   // files or directories
    std::string output_dir;
    PipelineSettings settings;

    bool recursive = true;
    bool follow_symlinks = false;
    std::vector<std::string> extensions; // optional lowercase extension filter

    const TokenizerFeed* tokenizer = nullptr;              // non-owning hook
    std::shared_ptr<TokenizerFeed> tokenizer_holder;       // owning hook

    bool build_handoff = false;
    std::string handoff_dir;           // default: <output_dir>/handoff
    uint64_t created_unix = 0;         // deterministic default
    bool write_initial_manifest = true;
};

struct PipelineHooks {
    std::function<void(Stage, const std::string&)> on_stage;
    std::function<void(const Document&)> on_document;
    std::function<void(const Chunk&)> on_chunk;
    std::function<void(const PipelineStats&)> on_progress;
    std::function<void(const Diagnostic&)> on_diagnostic;
    std::function<void(const BudgetSnapshot&)> on_budget;
    BudgetHooks budget;
};

PipelineReport run_pipeline(PipelineOptions options, PipelineHooks hooks = {});

std::vector<std::string> discover_pipeline_sources(
    const std::vector<std::string>& inputs, bool recursive, bool follow_symlinks,
    const std::vector<std::string>& extensions, const std::string& exclude_dir,
    bool* ok = nullptr, std::string* error = nullptr);
```

`PipelineReport` carries `ok`, `resumed`, `already_finished`, `complete`,
`truncated_by_budget`, cursor fields (`files_discovered`, `source_index`,
`byte_offset`, `record_index`), final `Manifest`, `PipelineStats`,
`BudgetSnapshot`, diagnostics, optional handoff path, and `error`. It provides
`to_json()` (`qwan.pipeline.report.v1`) and `render_text()`.

### Input formats

- `.jsonl`, `.ndjson`: streamed line-by-line, parsed as JSON document objects or
  arrays; each line is checkpointable at byte offset; multi-document lines can
  resume by record ordinal.
- `.json`: object, array of objects, or `{"documents":[...]}`.
- `.html`, `.htm`, `.xhtml`: HTML-to-text extraction then cleaning.
- `.md`, `.markdown`, `.txt`, `.text`, `.csv`, `.tsv`, `.xml`: text blobs.
- Unknown extensions: JSON blob if first non-whitespace byte is `{`/`[`,
  otherwise text blob.
- Directory discovery is sorted lexicographically, skips the output directory
  so corpus artifacts are never re-ingested, and optionally supports symlinks.

### Stage configuration

- `CleanConfig`: HTML stripping, whitespace normalization, CRLF normalization,
  UTF-8 sanitization, control-char removal, boilerplate substring/line removal,
  repeated-line dedupe, optional lowercase, minimum line length.
- `ChunkConfig`: character/token max/min, overlap, sentence-boundary snapping,
  short-tail retention, per-document chunk cap, token-aware chunking.
- `DedupConfig`: exact and near duplicate toggles, document exact dedup,
  shingle size, MinHash permutations, LSH bands/rows, Jaccard threshold,
  optional SimHash Hamming gate.
- `QualityConfig`: min chars/tokens/words, score threshold, unique-word/alpha/
  entropy/symbol/boilerplate/repetition/control/uppercase limits, boilerplate
  phrase list, enable toggle.
- `ShardConfig`: chunk/byte rotation limits, text/token-id storage flags,
  fsync flag, overwrite flag, JSON indent.
- `BudgetConfig`: max documents/chunks/tokens/input bytes/output bytes.
- `TrainHandoffConfig`: max sequence length, validation split, packing, BOS/EOS
  handling, long-sequence splitting/truncation, minimum tokens, seed.

### Corpus writer, reader, inspection, export

- `CorpusWriter::begin/restore/append/flush/state/finalize/abort`
- `CorpusWriter::encode_record` / `estimate_record_bytes`
- `CorpusReader::open/for_each_chunk/verify`
- `inspect_corpus(corpus_dir, verify_checksums)`,
  `inspection_to_json`, `render_inspection_text`
- `export_corpus_jsonl`, `export_corpus_text`, `verify_corpus`

### Tokenizer hook

`TokenizerFeed` requires `name()`, `vocab_size()`, and `encode()`.
`ByteTokenizerFeed` is the deterministic default (raw byte ids shifted by an
optional offset, optional BOS/EOS). `CallbackTokenizerFeed` adapts BPE,
Unigram, WordPiece, or model-specific encoders through a callback; optional
byte offsets enable exact chunk boundaries, otherwise the chunker falls back
to proportional UTF-8-safe boundaries while still respecting token budgets.

## Settings integration

`PipelineSettings::to_json()` emits `qwan.pipeline.settings.v1` with direct
stage objects (`clean`, `chunk`, `dedup`, `quality`, `shard`, `budget`,
`handoff`) and top-level knobs (`tokenizer_name`, `vocab_size`, `bos_token_id`,
`eos_token_id`, `add_bos`, `add_eos`, `seed`, `verify_shards`,
`checkpoint_enabled`, `resume`, `checkpoint_every_documents`).
`from_json()` accepts either that snapshot or a QWAN project configuration
using schema paths. Direct stage objects override schema-mapped values.

Schema mapping (`schema/qwan.schema.json`):

| Schema path | Pipeline knob |
| --- | --- |
| `training.data.max_seq_length` | `handoff.max_seq_length` |
| `training.data.packing` | `handoff.packing` |
| `training.data.validation_split` | `handoff.validation_split` |
| `training.checkpoints.seed` | `seed` (and handoff seed default) |
| `project.behavior.deterministic_seed` | `seed` (overrides training seed if present) |
| `model.vocabulary.tokenizer` | `tokenizer_name` |
| `model.vocabulary.vocab_size` | `vocab_size` |
| `model.vocabulary.bos_token_id` / `eos_token_id` | special token ids + handoff ids |
| `io.safety.fsync_on_write` | `shard.fsync` |
| `io.safety.checksum_verify` | `verify_shards` |
| `io.files.overwrite` | `shard.overwrite` (`never`/`prompt` -> false, `always`/`atomic` -> true) |
| `io.formats.json_indent` | `shard.json_indent` (0..16) |

`PipelineSettings::load_file/save_file/validate/fingerprint` are provided.
Validation checks chunk, dedup, quality, budget, handoff, shard, indent,
checkpoint interval, and special-token ranges. `fingerprint()` is SHA-256 of
the canonical compact settings JSON and is stored in checkpoints to reject
resume with changed settings.

## Checkpoint and resume semantics

Checkpoint file: `<corpus_dir>/checkpoint.json`, schema
`qwan.pipeline.checkpoint.v1`, written atomically (temp sibling + rename).

Fields:

- `pipeline_version`
- `config_fingerprint` (settings SHA-256)
- `source_fingerprint` (SHA-256 of sorted discovered paths + file sizes)
- `source_index`, `byte_offset`, `record_index`, `file_input_counted`
- `finished`, `complete`, `truncated_by_budget`, `created_unix`
- `stats` (`PipelineStats`)
- `budget` (limits + consumed counters)
- `writer` (`CorpusWriterState`: completed shards, open-shard index, chunk/token/
  byte counts, document id set, SHA-256 mid-state)
- `dedup` (`DedupIndex` JSON state: exact hashes, shingles, MinHash, SimHash,
  document hashes)

Resume behavior:

- Saved after each document by default (`checkpoint_every_documents = 1`) and
  forced at file boundaries.
- JSONL: resumes by byte offset; mid-line multi-document checkpoints resume by
  record ordinal within the reapplied line.
- Blob files: resumes by document ordinal after re-parsing the blob; input
  bytes are counted once via `file_input_counted`.
- Writer resume truncates any bytes after the checkpoint's shard byte count and
  reopens the `.partial` shard for append with the checkpoint SHA-256 mid-state.
- Dedup index and budget counters are restored exactly; settings/source
  mismatch returns an explicit error unless `shard.overwrite=true`.
- A finished checkpoint is idempotent: resuming returns the existing manifest
  (with optional verification/handoff) without reprocessing.
- `shard.overwrite=true` starts fresh: stale shards, manifest, and checkpoint
  are ignored/removed.
- If an existing manifest is present without a checkpoint and overwrite is
  disabled, `CorpusWriter::begin` refuses to overwrite it.

## Corpus format

Layout:

```
<corpus_dir>/
  manifest.json
  checkpoint.json
  shards/shard-00000.jsonl
  shards/shard-00001.jsonl
  ...
  handoff/                  (optional)
    handoff.json
    train.u32
    train.idx
    validation.u32
    validation.idx
```

### `manifest.json` — `qwan.corpus.manifest.v1`

Top-level fields:

- `schema`, `format_version` (1), `corpus_id` (`corpus-<24 hex>` derived from
  the canonical manifest payload with `corpus_id` omitted)
- `pipeline_version`, `created_unix`
- `tokenizer` (feed name), `vocab_size`
- `complete`, `truncated_by_budget`
- `document_count`, `chunk_count`, `token_count`, `total_bytes`
- `shard_config` (limits and storage flags)
- `settings` (full `PipelineSettings` snapshot)
- `stats` (`PipelineStats`)
- `shards` array of `ShardInfo`:
  `index`, `path`, `byte_size`, `sha256`, `chunks`, `tokens`, `documents`

An incomplete manifest is written at run start (`complete=false`) for crash
visibility. Terminal runs write via `CorpusWriter::finalize`:
- normal EOF -> `complete=true`, `truncated_by_budget=false`
- budget stop -> `complete=false`, `truncated_by_budget=true`

`Manifest::validate` enforces schema/version, shard index contiguity, safe
relative shard paths, 64-char SHA-256 strings, and totals matching shard sums.

### Chunk records — `qwan.corpus.chunk.v1`

Each shard is JSONL, one chunk object per line:

`schema`, `id`, `doc_id`, `ordinal`, `hash` (SHA-256 of chunk text),
`token_count`, `char_start`, `char_end`, `token_start`, `token_end`,
`quality`, `source`, optional `title`, `language`, `category`, `metadata`,
optional `text` (controlled by `shard.store_text`), optional `token_ids`
(controlled by `shard.store_token_ids` and a tokenizer feed).

Shards rotate on `max_chunks_per_shard` or `max_bytes_per_shard` and are
written as `.partial` then renamed on close. Per-shard SHA-256 is maintained
incrementally across resume.

### Pipeline statistics (`PipelineStats`)

`files_discovered`, `files_processed`, `bytes_read`, `documents_parsed`,
`parse_errors`, `documents_cleaned`, `documents_duplicate`,
`documents_uncleanable`, `documents_kept`, `chunks_emitted`,
`chunks_duplicate`, `chunks_exact_duplicate`, `chunks_near_duplicate`,
`chunks_quality_rejected`, `chunks_kept`, `tokens_in`, `tokens_kept`,
`shards_written`, `bytes_written`, `budget_stops`.

## Budget and error behavior

- Budget limits are checked before consuming input bytes / accepting a
  document / writing a chunk, so no record that would exceed a limit is
  partially written.
- First budget stop increments `budget_stops`, sets `truncated_by_budget`,
  emits a diagnostic, calls `BudgetHooks::on_exhausted`, stops processing, and
  finalizes an incomplete manifest.
- Parser errors increment `parse_errors`, emit an Error diagnostic with path,
  byte offset, and record/line, and processing continues with remaining inputs.
- Empty/uncleanable documents emit Warning diagnostics.
- Fatal errors (corpus write, manifest write, checkpoint write, verification,
  handoff) return `ok=false` with diagnostics; writer is aborted on fatal
  pre-finalize errors.
- Callback hook exceptions are swallowed so instrumentation cannot corrupt
  accounting.
- When `verify_shards` is true (default), the pipeline runs `verify_corpus`
  after finalization (and on idempotent finished resume), verifying shard
  sizes/SHA-256, chunk JSON, chunk hashes, and chunk/token totals.

## Inspection and export

- `inspect_corpus(corpus_dir, verify_checksums)` returns manifest, checked
  shard/chunk/token/byte totals, validity, and issue diagnostics (missing/large
  shards, checksum mismatch, JSON/schema/chunk hash mismatch, count mismatch,
  incomplete manifest warning). `inspection_to_json` uses schema
  `qwan.corpus.inspection.v1`; `render_inspection_text` renders a human summary.
- `export_corpus_jsonl(corpus_dir, output_path, include_text,
  include_token_ids)` streams chunks to atomic JSONL output.
- `export_corpus_text(corpus_dir, output_path)` writes `[chunk_id]`, optional
  title, and text blocks atomically.

## Corpus -> instant-train handoff (A12/A16/A33)

`TrainHandoffConfig` defaults: `max_seq_length=2048`, `validation_split=0.1`,
`packing=true`, `append_eos=true`, `eos_token_id=-1` (ignored unless set),
`add_bos=false`, `truncate_long=false`, `min_sequence_tokens=2`, `seed=42`.

`build_train_handoff(corpus_dir, tokenizer, config, &split)`:

- Streams chunks through `CorpusReader`.
- Uses stored `chunk.token_ids` when present, otherwise tokenizes chunk text
  with the supplied `TokenizerFeed`.
- Assigns validation deterministically by `splitmix64(fnv1a64(chunk_id) ^ seed)`
  compared against `validation_split`, independent of iteration/corpus order.
- Packs tokens into `max_seq_length` sequences per split when `packing=true`,
  or splits/truncates long sequences otherwise; skips sequences shorter than
  `min_sequence_tokens`.
- Applies optional BOS/EOS ids from the handoff config.

`write_train_handoff(output_dir, split, config, tokenizer_name, vocab_size,
corpus_id)` writes atomically:

- `handoff.json` — schema `qwan.train.handoff.v1`, format version 1, corpus id,
  tokenizer/vocab, config fields, sequence/token counts, `chunks_seen`,
  `chunks_skipped_short`, encoding metadata, and per-file path/byte_size/sha256:
  - `train.u32`, `validation.u32`: little-endian int32 token streams
  - `train.idx`, `validation.idx`: little-endian uint64 cumulative sequence
    offsets (`sequence_count + 1` entries; first entry 0)
- `load_train_handoff` reconstructs `HandoffSplit` from the binary files and
  manifest.
- `to_trainer_sequences(split, validation)` returns
  `std::vector<std::vector<int32_t>>` directly compatible with trainer
  train/eval data setters.
- `emit_sequences(split, validation, consumer, &error)` streams sequences via a
  callback without an intermediate copy.
- `InstantTrainFeed` supports `load`, `reset`, `next_train`,
  `next_validation`, batch variants, and remaining counts for training loops
  and studio dashboards.

Integration notes for A12/A16/A33:

- A12/A16/A33 need not link any UI/Studio code: include
  `src/scrape/pipeline/train_handoff.hpp` (plus headers it includes), implement
  or pass a `TokenizerFeed`, call `write_train_handoff`/`InstantTrainFeed`, or
  use the binary `.u32`/`.idx` files directly.
- `truncate_long=false` with `packing=false` splits overlong chunks into
  `max_seq_length` sequences; `truncate_long=true` discards the tail beyond
  `max_seq_length`. With `packing=true`, sequences are packed to exactly
  `max_seq_length` where enough tokens exist, with a shorter final sequence per
  split.
- Sequence provenance is intentionally summary-level when packing is enabled
  (packed sequences concatenate multiple chunks), so packed sequence ids are
  `packed-train`/`packed-validation`; the manifest records corpus id and
  counts. Per-chunk provenance remains available in the corpus shards.

## Determinism

- Deterministic source ordering (sorted set), deterministic JSON object key
  order (`std::map`), deterministic shard names/rotation, deterministic chunk
  ids from doc id + ordinal + text hash, deterministic dedup tie-breaks by
  insertion index.
- Default `created_unix=0` keeps `manifest.json` and `corpus_id` reproducible
  for identical inputs/settings/tokenizer/options. Callers needing wall-clock
  creation time can set `PipelineOptions::created_unix`; it is persisted in the
  checkpoint.
- Checkpoint and settings fingerprints guard against accidental resume with
  changed settings or changed input set.

## Integration / build notes

- All code is C++17 and depends only on the standard library.
- Headers are include-relative (`#include "x.hpp"` inside `src/scrape/pipeline/`).
- To wire into a target, add the implementation units:
  `types.cpp`, `json.cpp`, `model.cpp`, `tokenizer_feed.cpp`, `chunker.cpp`,
  `quality.cpp`, `dedup.cpp`, `manifest.cpp`, `corpus.cpp`, `budget.cpp`,
  `train_handoff.cpp`, `settings.cpp`, `checkpoint.cpp`, `pipeline.cpp`.
- The pipeline can be driven either via `run_pipeline(options, hooks)` or by
  using stage APIs directly (`parse_document_*`, `finalize_document`,
  `chunk_document`, `DedupIndex`, `score_quality`, `CorpusWriter`,
  `CorpusReader`, `inspect_corpus`, export and handoff APIs).

## Verification limitations

Per the Run 3 hard rules, this implementation was **not compiled, built, run,
tested, linted, or checked with any toolchain**. Verification consisted only of
manual code review and cross-checking header declarations against definitions,
include dependencies, and serialization/deserialization field names. Specific
items that remain unverified until built by the build owner:

- C++17 compiler diagnostics (missing includes, warnings-as-errors, platform
  differences in `<filesystem>` / `std::streamoff` conversions).
- Runtime behavior of the JSON parser/serializer, SHA-256, chunker, dedup LSH,
  quality scoring, corpus writer/reader on real data.
- End-to-end resume equivalence (interrupt/restore across shard rotation and
  multi-document JSONL lines) under real filesystem failures.
- `write_file_atomic` and `CorpusWriter` currently use `std::ofstream::flush`
  and atomic rename; the `fsync` flag is plumbed through settings/manifest but
  there is no POSIX `fsync(2)` call (the implementation stays within the C++17
  standard library). Similarly, JSON output is deterministic, but
  `json_sort_keys` from the project schema is always effectively true due to
  the map-backed DOM.
- Handoff binary files use explicit little-endian encoding (not host-endian
  `memcpy`), so they should be portable across endianness, but this has not
  been exercised on a big-endian target.
- The legacy Run 2 A31 Studio Graph report that previously occupied this path
  has been replaced by this Run 3 pipeline report.
