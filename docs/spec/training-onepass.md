# QWAN One-Pass Corpus Compilation and Instant Training Workflow

Status: normative, Run 3 schema `training.onepass.v1`.
Authority for the thesis, budgets and acceptance is
[`training-thesis.md`](training-thesis.md); method algorithms are in
[`training-methods.md`](training-methods.md); artifact bytes are in
[`training-adapters.md`](training-adapters.md); C++ interfaces and hooks are in
[`training-api.md`](training-api.md).

This document defines the one-pass corpus compiler (`ONEPASS_COMPILE`), the
bounded pseudo-example/adaptation stage, quality scoring, and the
`qwan train --instant` command contract. "Instant" means a bounded
seconds-scale adaptation or knowledge delta on an immutable base
(`training-thesis.md` section 1.3), never full pretraining or a promise of new
reasoning capability.

Normative keywords are MUST, MUST NOT, SHOULD, SHOULD NOT and MAY. Planning
rates (`LAPTOP_100USD_R0`) are estimates, labelled `source:"estimated"` unless
a measured run attaches hardware and timing evidence. No performance number in
this document is a measured result or evidence for hypotheses H1-H8.

---

## 0. One-pass invariants

The compiler and optional adapter stage MUST satisfy:

1. **Read once.** Each source byte is delivered by the source cursor at most
   once. Reopening a source, seeking backwards, calling `rewind`, or reading a
   file twice to compute length/content is forbidden. Opening a file once and
   stat-ing metadata is allowed before reading.
2. **No hidden read-ahead.** Only a bounded lookahead window (section 6.1)
   may hold records not yet emitted. Holdout split selection uses content
   hashes of records already read; it never re-reads a record.
3. **Content dedup.** Duplicate records are detected by raw content SHA-256
   and skipped in first-seen order; provenance retains source offsets and
   duplicate count.
4. **No network or external model.** Only local files, local stdin, local
   tokenizer and local runtime/base artifacts are used.
5. **Budgeted admission.** Before each record/chunk read the meter checks the
   remaining deadline and byte cap; a block that cannot fit is not started.
6. **No partial publication.** Compilation, optional adapter and evaluation
   happen in a job workspace; only a validated `commit` may publish a
   QTRAIN1/QKND/QADP artifact and registry pointer.

---

## 1. Source model and cursor protocol

### 1.1 Corpus cursor

A `CorpusSource` yields an ordered stream of `CorpusRecord` values through a
read-once cursor with this logical contract (C++ names in `training-api.md`):

```text
open(source_path_or_stdin, SourceOptions) -> CorpusCursor | error
CorpusCursor::next(max_bytes, meter) -> Record | EndOfSource | error
Record {
  source_id           # canonical source identity (relative path or "stdin")
  source_ordinal      # 0-based order of opened source in the run
  byte_offset         # absolute start offset in that source
  byte_size           # raw bytes in this record
  content_crc32c      # CRC32C over raw bytes
  content_sha256[32]  # SHA-256 over raw bytes (before normalization)
  raw_bytes           # length byte_size
  format              # text | jsonl
}
```

Rules:

- `byte_offset` is monotonically nondecreasing and each byte belongs to at
  most one delivered record. `next()` after `EndOfSource` returns
  `EndOfSource` without reading more.
- There is no seek, rewind, peek-beyond-limit or `length()` operation that
  reads content. A cursor's state is a linear offset/generation; attempting to
  reopen the same source in the same job fails `ONEPASS_VIOLATION`.
- `max_bytes` is a hard chunk limit (`1..1 MiB`, default `64 KiB`). A record
  may be assembled from several chunks, but each chunk is read once and every
  chunk read checks the meter first. Bytes consumed by a record dropped due to
  budget are reported as `discarded_partial_bytes`.
- Raw bytes are available to hash/dedup before tokenization. Normalization
  does not change `content_sha256`.

### 1.2 Supported sources

| source | enumeration and read order | record boundaries |
|---|---|---|
| single text file (`.txt`, `.md`, `.text`) | open once read-only | one document per file, split into chunks at <= `max_doc_bytes` (default 2 MiB) on a UTF-8/line boundary when larger |
| directory | recursively enumerate regular files, sorted ascending by relative path raw UTF-8 bytes; symlinks are skipped unless `--follow-symlinks` explicitly requested and cycle detection is on; do not open ignored files | each file as above; hidden files included unless `--exclude PATTERN` supplied |
| JSONL file (`.jsonl`, `.ndjson`) | open once; read physical lines in order | each non-empty line is one record; line length bounded by `max_record_bytes` default 1 MiB; a longer line is a validation error unless `--max-record-bytes` raises it |
| `-` stdin | non-seekable stream in arrival order | plain text chunked by blank line or `max_doc_bytes`; JSONL if `--format jsonl` |
| unsupported/ binary | sniff first chunk for NUL/control-dominated content or extension; reject that file with skip reason `unsupported_binary` | if no usable records remain, `INSUFFICIENT_DATA` |

For JSONL records the schema is:

```json
{"id":"optional stable external id","text":"required UTF-8 text",
 "source":"optional provenance label","split":"optional train|holdout hint",
 "patterns":[],"symbols":[],"edges":[],"rules":[],"evidence":[],
 "cues":[],"aliases":[]}
```

- `text` is required and non-empty after normalization; `id` defaults to
  `<source_id>#<byte_offset>` when absent; duplicate external IDs with
  different content fail `KNOWLEDGE_CONFLICT`; identical content dedups.
- `split` is a hint only; deterministic hash reserve (section 7.1) has final
  authority for training holdout. `--respect-split` may honor explicit labels
  for train/holdout but MUST still record the final assignment.
- Structured `patterns/symbols/edges/rules/evidence/cues/aliases` are optional
  and compile only through the conservative mappings of section 5.3; malformed
  entries fail validation with record/field diagnostics. Plain text never
  invents rules or facts.

Text normalization for compilation and training uses the base tokenizer's
normalization (`tokenizer.md`, `nfkc_v1`, CRLF/CR→LF, byte fallback). The raw
record hash and provenance remain the pre-normalization bytes. Binary files
are not guessed into text.

### 1.3 Input caps and truncation

`--max-bytes` caps total raw bytes read; default is planner-derived
(section 2). When the next record would exceed the cap:
- stop before reading it when a regular-file metadata size or chunk boundary
  proves it would exceed cap; set `truncated=true`, `stop_reason="byte_cap"`,
  and record last `source_id`/`byte_offset`;
- if the limit is discovered mid-record, discard that incomplete record,
  report `discarded_partial_bytes`, and never compile it;
- never read the remainder merely to report a more precise total. A
  pre-read `stat` size for regular files may be reported as
  `source_bytes_declared` labelled metadata, distinct from
  `source_bytes_read`.

---

## 2. Planner and seconds-budget admission

### 2.1 Estimates

The planner uses thesis section 3 constants for the reference hardware profile
(LAPTOP_100USD_R0), or the measured profile supplied by the caller with its
source label. For admitted raw bytes `B`, estimated tokens `Tok`, and chosen
method stages:

```text
T_open      <= 0.2 s (per invocation, not per file)
T_read      = max(B / 200 MB/s, Tok / 2 Mtok/s)      # payload read + tokenize
T_compile   = B / 0.75 MB/s                          # index build constant
T_adapt     = per training-methods.md section 1.3 / planner FLOPs estimate
T_eval      <= 0.6 s
T_write     <= 0.3 s
T_slack     >= 0.2 s
T_total     = T_open + T_read + T_compile + T_adapt + T_eval + T_write + T_slack
```

For a 5 s budget the thesis reserves overhead first (`T_open+T_eval+T_write+
T_slack` <= 1.3 s default caps, leaving <= 3.7 s before adaptation); the
planner MUST cap `B` and examples so the remaining estimate fits `remaining`
with the 0.8 efficiency margin. For a 2 MB corpus, `T_compile` alone is about
2.7 s; the planner labels that estimate and may choose retrieval-only or a
smaller prefix; it MUST NOT claim a full 2 MB adapter run fits 5 s if the
estimate says otherwise. Exact measured throughput can replace constants only
when the report carries `source:"measured"` and hardware details.

### 2.2 Metadata-first planning

- For regular files/directories the planner MAY stat file sizes/count before
  opening any file; this is metadata, not content reading. For stdin the
  planner MUST assume worst-case `--max-bytes` (default 16 MiB for planning)
  or a caller-supplied estimate.
- Default `max_bytes` is:

```text
bytes_time = max(0, budget_seconds - 1.3) * 0.75 MB/s * 0.8
max_bytes  = min(configured_max_bytes or 64 MiB, floor(bytes_time))
```

  with a floor of 64 KiB; if the smallest viable record/probe does not fit,
  fail `BUDGET_INFEASIBLE` before reading. Explicit `--max-bytes` lowers or
  raises the cap but never bypasses the deadline check. `--budget-seconds`
  outside `[0.5, 60]` is rejection in instant mode (batch mode is a different
  command path, not silently relabelled instant).
- Minimum viable plan: at least one readable record yielding at least one
  non-empty document and, for `ONEPASS_COMPILE`, a complete minimal QKND index
  table within the remaining budget. If not, fail `BUDGET_INFEASIBLE` (exit
  8) and read no source bytes.
- `--dry-run` returns the plan and estimated bytes/tokens/time with
  `source:"estimated"`, reads no source bytes, and never creates an artifact.

### 2.3 Stage leases

Before each unit of work (chunk read, compile record, microbatch, validation
batch, write) the orchestrator obtains a budget lease from `BudgetMeter`.
A lease reserves the conservative upper estimate for that unit; if remaining
time/memory/token/step/byte budget is less than the estimate, the unit is not
started and the stage stops at a safe boundary with the documented stop
reason. A lease that overruns still cannot commit after the hard deadline
(`training-thesis.md` AC-B2).

---

## 3. One-pass state machine

Stages are sequential and share one budget; entering a stage never resets the
meter. The only publishing transition is `EVAL -> COMMIT`.

```text
PLAN -> BIND -> OPEN -> INGEST/COMPILE -> CURRICULUM -> ADAPT? -> EVAL -> COMMIT -> CLEANUP
                              |               |            |          |
                              +----------> FAIL/CANCEL <---+----------+
```

| stage | required action | emits (progress phases) | may transition to |
|---|---|---|---|
| `PLAN` | validate request/base path metadata, choose method, compute estimates, check minimum viable plan | `plan` | `BIND` or terminal failure (`BUDGET_INFEASIBLE`, validation) |
| `BIND` | open base read-only, compute/compare `BaseFingerprint`, validate tokenizer/index/capabilities, acquire job temp workspace and locks | `bind` | `OPEN` or terminal (`BASE_MISMATCH`, unsupported) |
| `OPEN` | open cursor(s) once, create deterministic job/session seed, start budget meter | `open` | `INGEST` |
| `INGEST/COMPILE` | stream chunks/records once, hash/dedup, tokenize once, build QKND index/structured tables, reserve holdout, collect validation reserve | `read`, `compile` | `CURRICULUM` (or `EVAL` for retrieval-only) or stop at cap/deadline |
| `CURRICULUM` | bounded curriculum ordering, pseudo-example/example stream, optional microbatch accumulation | `curriculum` | `ADAPT` or `EVAL` (if skip) or failure |
| `ADAPT` | run selected adapter/distillation/few-shot/retrieval method within shared budget; early stop on validation reserve or deadline | `adapt` | `EVAL` or degraded retrieval-only path if allowed and valid |
| `EVAL` | compute base/adapted/retrieval metrics/guards on declared splits, ablations, write reports; apply quality gate | `evaluate` | `COMMIT` or terminal no-commit |
| `COMMIT` | serialize validated artifact package (QADP/QFWP/QKND/QJOB), validate again, atomic store/pointer update | `commit` | `CLEANUP` |
| `CLEANUP` | remove temp/spill files; preserve job report; never delete active/store artifacts | — | done |

Rules:

- Cancellation checks occur before every chunk read, compiler flush, and
  microbatch/optimizer step, and at least every 100 ms during long CPU work.
  A cancellation stops at the next safe boundary within 250 ms, does not
  commit, removes temp files, and reports `cancelled` (exit 130).
- A failure before `COMMIT` leaves the previous active registry pointer and
  base untouched. The diagnostic includes stage, last source offset/hash step,
  budget consumed and partial counters; no partial artifact is active.
- For a retrieval-only job `CURRICULUM`/`ADAPT` may be skipped; the manifest
  and report record `adapter_stage="not_requested"` or reason.
- If optional adapter stage is skipped due to budget after validated retrieval
  compilation and `--allow-degraded-retrieval` is set, proceed to `EVAL` on
  the retrieval-only artifact and mark `degraded_ok` only if guards pass.
- Stage progress events are emitted without blocking the training thread; a
  slow TUI/consumer must never slow the budget path (see `training-api.md`).

---

## 4. Deduplication, chunking and provenance

### 4.1 Dedup

Compute `content_sha256` over raw record bytes before normalization. Keep a
bounded hash set/table in the job workspace, spilling keys to a temp sorted
file if needed under `max_spill_bytes`. First occurrence wins; later identical
records increment `duplicates_skipped` and add an alias
`(source_id, byte_offset, duplicate_of=first_record_id)` to provenance.
A JSONL record with duplicate external `id` and different content fails
`KNOWLEDGE_CONFLICT`; with identical content it is a duplicate. Dedup memory
is charged to the job RSS/state budget.

### 4.2 Chunking

- Each admitted record is a document source. Normalize and tokenize it once;
  if its token count exceeds `max_doc_tokens` (default 512, allowed 64..2048),
  split on token boundaries into child docs `parent_id#c0`, `#c1`, ...
  with no overlap by default. Tokenization of the record is cached for its
  chunks; do not re-read or re-tokenize raw bytes.
- Record/document external IDs default to `<source_id>:<byte_offset>` unless
  JSONL supplied `id`; child chunk IDs append `#c<n>`. Content provenance keeps
  `(source_id, byte_offset, byte_size, content_sha256, chunk_index)` and the
  raw segment offsets for each chunk.
- `max_doc_bytes` (default 2 MiB) bounds a single document's stored bytes;
  documents larger than the cap split at line/byte boundaries before reading
  the next chunk. Document content is held in memory up to the configured
  in-memory cap (default 16 MiB) and spilled to a job temp file beyond it;
  `max_spill_bytes` default 256 MiB; spill files are deleted on all exits.
  Spill I/O failure fails validation/IO without publishing.

### 4.3 Normalization and tokenization

Normalize with the base tokenizer, tokenize once against the base tokenizer
vocabulary, and reject records whose tokenizer fingerprint differs from base
sections 16-19. Terms are token bytes/IDs as defined by `qbin-v3.md`
sections 11/15. Empty-after-normalization records are skipped with reason
`empty`; a corpus with no non-empty record fails `INSUFFICIENT_DATA`.

---

## 5. Knowledge compilation into QKND

### 5.1 Incremental index build

The compiler builds a local delta index matching qbin v3/v2 sections 64-70
and IndexBinding 71 inside a QKND payload (`training-adapters.md` section 5):

- **Documents**: local doc IDs `0..D-1` in admitted first-seen order (chunk
  children ordered by chunk index); section 65 records, section 66 content
  blob (normalized document bytes or tokenized content as qbin-v2 requires;
  stored content CRC matches), section 70 external-ID map.
- **Terms/postings**: term frequency per document counted while tokenizing;
  postings sorted by doc ID; postings blocks flushed at bounded size (block
  size 1..64 per qbin-v2), skip tables generated for blocks above the
  configured threshold; default BM25 config `k1=1.2`, `b=0.75`; vocabulary
  limited by tokenizer vocab size and index limits. Reject overflow or limit
  exceedance with `LIMIT_EXCEEDED`/`VALIDATION_ERROR`, never wrap.
- **IndexBinding**: section 71 binds tokenizer fingerprint/config CRC and
  base model config CRC to the delta index exactly as qbin-v3 section 9.4.
- **Memory**: postings/doc tables use bounds-checked vectors and temp spill
  for document content; no full source re-read. Peak RSS above base is
  metered and must stay within `training-standards` state limit (default
  `min(256 MiB, 20% available RAM)` per thesis 2.4).

### 5.2 Incremental writes and budget checks

The index structures are built in the job workspace, not written over base.
Sections are finalized in canonical qbin order with zero padding, recomputed
CRCs and offsets; QKND header/table are emitted last with counts/sizes. If
the compile stage reaches the byte/deadline cap before a complete index can be
validated, the partial compile is discarded and the job reports
`BUDGET_EXCEEDED` (or commits a previously validated retrieval-only artifact
only through the explicit degraded path, never a half index). Writing temp
spill/index bytes consumes the write budget using the 100 MB/s planning rate.

### 5.3 Structured patterns and reasoning

Plain text produces documents and index postings only. Pattern/reasoning
sections are emitted only from explicit JSONL structured fields and must map
to existing qbin-v3 section record layouts:

| JSONL field | qbin-v3 section | constraints |
|---|---|---|
| `patterns`/`aliases`/`pins`/`cues` | 80, 82, 83, 84 | pattern table present; keys nonempty; string IDs canonicalized; record counts bounded |
| `symbols`/`edges` | 96, 97, 98 | symbol IDs canonical; edges refer valid symbols, sorted by `(src,dst,rel)`, no duplicate triple; doc IDs refer local documents |
| `rules` | 99, 100 | each rule has >=1 condition; condition symbol IDs valid; `cond_off/count` contiguous and ordered; conclusions valid |
| `evidence` | 101 | chunk/doc ID exists locally; premise/support symbol IDs valid; strength `0..1000`; flags reserved zero except verified bit |
| `types`/`intent seeds` | 102, 103 | valid string IDs and referenced 2-D tensor; no implicit embeddings |

If a structured record references a doc/chunk/symbol not present in the delta,
validation fails `VALIDATION_ERROR` (do not emit dangling references). No
free-form natural-language inference or ungrounded rule extraction is
performed; such behavior, if ever added, is a separate research feature and
MUST NOT be silently enabled by this compiler. Every emitted rule/evidence
record retains its source record provenance (JSONL id/offset) so citation
checks are honest. Pattern/reasoning compilation is optional; corpora without
structured fields still produce a valid document index.

### 5.4 Optional retrieval calibration

If `--qrels FILE` supplies query/relevance pairs against the delta (or base)
index and `RETRIEVAL_LEARN` is chosen, run that method within the shared
budget after index build; it produces a `RETRIEVAL_SPARSE` QADP entry/aux
(`training-adapters.md` section 3.5) in the same package as the QKND when
space and evaluation pass. Without qrels, retrieval calibration is skipped
with reason `no_qrels`, not faked with pseudo-qrels unless
`--allow-pseudo-qrels` is explicit and the report labels
`provenance="pseudo"`.

---

## 6. Curriculum, pseudo-examples and optional adaptation

### 6.1 Bounded curriculum

Records/documents are emitted into pseudo-example construction in stream order
by default (`curriculum=stream_order`). If `--curriculum bounded` is selected,
use a fixed lookahead buffer of at most `curriculum_window_records` (default
64) or `curriculum_window_bytes` (default 1 MiB), whichever is reached first;
sort that window deterministically by `(approx_token_length_bucket,
content_sha256, source_id, byte_offset)` and emit it, then refill once. The
buffer never seeks; non-seekable stdin uses the same window semantics; the
final partial window is emitted sorted. Each record is emitted exactly once
and ordering/seed is recorded. H7 (curriculum benefit) remains unverified by
default; no report may claim it without an experiment.

### 6.2 Pseudo-examples

For each non-holdout compiled document/chunk with token IDs `x[0..n-1]`:

- **Causal default:** windows of length `L = min(config.max_seq_len,
  config.window_tokens=256)` and stride `S = config.stride_tokens=128` (both
  positive, `L >= 8`); each window example's targets are shifted by one and
  are bounded by the window; no window crosses document boundaries unless
  `pack_documents` explicitly enabled and then boundaries are masked.
- **Masked (`--objective mlm`):** copy window, choose `round(0.15 * valid)`
  positions (minimum 1 for a window with valid tokens) using SplitMix64
  seeded by `(job_seed, content_sha256, window_index)` without replacement;
  mask token ID `<mask>` (special 5), loss ignores original special/ignored
  positions; deterministic and independent of wall clock.
- Each example carries `record_id`, `source_id`, `byte_offset`, token count,
  and `split` (`train` unless in deterministic reserve). Examples whose
  content hash is in holdout reserve are not used for training.
- Examples are emitted once from the single tokenization pass; no second
  source read. If tokenization/example generation cannot fit remaining budget,
  stop before constructing the next window and record `truncated=true` with
  tokens processed.

### 6.3 Accumulation and optional adapter stage

If adapter training is selected (`ADAPTER_LORA`, `ADAPTER_FEWSHOT`,
`DISTILL_TINY`, or `SECOND_ORDER_HF` wrapping one of these):

- Default AdamW `lr=5e-4`, `beta1=0.9`, `beta2=0.999`, `eps=1e-8`,
  `weight_decay=0`, global grad clip `1.0`; default adapter rank 8 (1..32),
  alpha `rank`, targets selected by deterministic last-layer rule in
  `training-methods.md` section 0.1, subject to parameter cap (default 2% of
  base non-embedding weights and 1,000,000 parameters).
- Microbatch size default 4 examples (or 1 for JSONL labeled examples);
  accumulate gradients in f32 until at least 256 valid tokens or a configured
  microbatch/step boundary; average by valid tokens; one optimizer step per
  accumulation boundary. Budget lease is checked before each microbatch and
  step.
- Validation reserve: deterministic 1/16 of admitted documents (or JSONL
  `holdout`/`split`), selected by hash salt `job_seed` and content SHA-256,
  never trained on. Evaluate every `max(2048 tokens, 250 ms)` of adaptation
  work using the base graph loss (no labels needed) on a bounded reserve
  slice; early stopping patience 2 checks, relative `min_delta = 0.002`; if
  validation loss is non-finite or no reserve exists, report `val_loss=null`
  and rely on budget/task gate (no fabricated validation).
- If the base/teacher output or gradients become non-finite, abort stage with
  `NUMERICAL_DIVERGENCE`; never commit the adapter. If the remaining budget
  cannot cover at least one optimizer step, skip the optional adapter stage
  with `adapter_skipped_budget` (if retrieval artifact validated and degraded
  policy allows, continue; otherwise fail `BUDGET_EXCEEDED` without active
  adapter).
- Few-shot/distillation follow the method contracts in
  `training-methods.md`; their extra teacher pass/cache cost is charged to
  the same budget and estimated before entering the stage.

### 6.4 What is persisted

On a passing job the QTRAIN1 package carries:
- primary payload kind 3 QKND (retrieval knowledge delta) when compilation
  produced an index/pattern/reasoning delta;
- optional kind 1 QADP adapter/few-shot/distilled delta from this job (or a
  retrieval-sparse QADP) in the same package;
- optional kind 5 provenance and kind 6 evaluation documents;
- optionally kind 7 signatures if the caller has a signing backend.

A retrieval-only result is a valid artifact without an adapter. A package
never mixes a failed/invalid adapter with a valid QKND; adapter omission is
explicit in manifest/status.

---

## 7. Quality scoring, gates and degraded policy

### 7.1 Splits and evidence

- A deterministic holdout reserve is selected by content hash and job salt
  before compilation; record membership is a pure function of bytes and salt.
  The same split assignment is used by all variants. Holdout records MUST NOT
  be used in adapter training; if `--holdout-from-index` is set they are also
  excluded from the knowledge index. Otherwise they may be indexed for
  retrieval coverage but remain excluded from adapter example generation.
- External evaluation inputs: `--eval FILE` (JSONL records with `input`,
  `target`/label, optional `relevant_doc_ids` and task type),
  `--qrels FILE` (JSONL `{query, relevant_doc_ids[], split}`, query strings
  tokenized by the same tokenizer), and `--labels FILE` for labeled
  adaptation examples. All record IDs are checked against training data for
  leakage; overlap by hash/ID fails `DATA_LEAKAGE`.
- If no external/labeled evaluation exists, the job MAY compute internal
  diagnostics (coverage, self-retrieval sanity, validation loss) but MUST
  label them `internal=true`/`synthetic=true`. Such diagnostics are not
  evidence for hypotheses H1-H8 and cannot satisfy a quality gate with fewer
  than 30 held-out items.
- Retrieval evaluation against a qrels/eval set reports recall@k (k=1,5,10
  defaults), MRR@5, nDCG@5, grounded-answer accuracy where targets exist,
  citation precision/recall, coverage and out-of-corpus abstention. Cite
  precision requires emitted evidence/source IDs to match the declared source
  doc/chunk; an uncited grounded claim counts as incorrect.

### 7.2 Gate conditions

For `ONEPASS_COMPILE` / `RETRIEVAL_LEARN` retrieval artifact acceptance:

1. **Structural validation**: QKND validates under qbin-v3 section rules and
   QKND overlay/derived export checks; all bases/IDs/tokenizer bindings match;
   no NaN/corruption; artifact size within limits.
2. **Quality**: on a declared held-out qrels/eval set with >=30 items, the
   primary retrieval metric improves over the base/no-adapt baseline by at
   least `min_gain=0.02` absolute (`recall@5`/`MRR@5`) or grounded-answer
   accuracy +0.02 with citation precision >=0.95, with paired bootstrap 95%
   CI not crossing zero. For pure corpus index where no base index exists,
   baseline is empty retrieval (abstention for all) and the same coverage/
   citation requirements apply on the held-out set.
3. **Guards**: base language NLL regression `<= 0.02` nats/token, abstention
   accuracy regression `<= 1.0` percentage point, guard answer accuracy/F1
   regression `<= 1.0` point, no out-of-corpus false-answer increase beyond
   the configured cap; guards run on base and adapted variants with the same
   tokenizer/runtime.
4. **Resources**: wall time within budget+tolerance, memory/artifact limits,
   complete budget/normalization/provenance report.

Adapter acceptance additionally requires the method-specific gate:
adapter/few-shot/distill NLL primary gain >= `0.01` nats/token or task
accuracy/F1 gain >= `0.02` absolute with >=30 heldout items and CI not
crossing zero, guards passing, and no overfit/guard regression. `SECOND_ORDER_HF`
uses the wrapped method's gate; its speedup is never accepted without
equal-FLOP comparisons (H6 unverified). Few-shot support fit is never reported
as held-out generalization.

### 7.3 Outcomes and degraded policy

| observed condition | result status | commit? | exit |
|---|---|---|---|
| all required gates pass | `ok` | yes, atomically | 0 |
| adapter stage skipped/failed, retrieval-only artifact validated and retrieval+guards pass, policy `--allow-degraded-retrieval`/`--degraded-ok` set | `degraded_ok` | yes, retrieval-only artifact only | 0 |
| adapter-only quality gate fails, or quality evidence insufficient (<30 / missing labels) | `quality_gate_failed` or `insufficient_evidence` | no by default; `--save-candidate` may store inactive only | 7 |
| retrieval gate fails even with degraded allowed | `quality_gate_failed` | no | 7 |
| budget reached before complete validated artifact | `budget_exceeded` / `budget_infeasible` | no | 8 |
| invalid base/corpus/config/eval leakage or base mismatch | `validation_error` / `base_mismatch` | no | 4 |
| cancelled/interrupted | `cancelled` | no | 130 |

`degraded_ok` is never a claim of adapter success and the manifest/report MUST
state which stages were omitted and why. `insufficient_evidence` remains
`ok=false` for quality claims even if an active structural artifact is
committed under an explicit policy; the report says `quality_gate_pass=false`.

### 7.4 Required report fields

The evaluation report (payload kind 6, `training-methods.md` section 10.4)
MUST include: `eval_id`, `job_id`, base fingerprint, artifact digests,
variants `base`/`retrieval_only`/`adapter_only` (or `not_run` with reason),
raw numerators/denominators and sample counts, confidence intervals (only
when n >= 30, else `insufficient_sample`), guard metrics and thresholds,
`gates` booleans/reasons, measured resource metrics with source labels,
`ablation_status`, `synthetic` flag and `hypotheses` array with all H1-H8
`unverified` unless an attached experiment report is cited. Timing fields
are excluded from deterministic artifact digest or marked non-deterministic.
A report missing a required split/metric is invalid.

---

## 8. CLI contract: `qwan train --instant`

### 8.1 Invocation

```text
qwan train --instant SOURCE --base BASE.qbin [options]
qwan train --instant --source PATH|- --base BASE.qbin [options]
```

`--instant` switches from the Run 2 full-training command to this workflow.
Without `--instant` the existing `qwan train` behavior is unchanged. Instant
mode reads `BASE.qbin` read-only, uses a seconds budget, and never accepts
full-finetune/all-parameter updates. `SOURCE` and `--source` are mutually
exclusive; one is required (unless `--resume` supplies a complete job whose
source cursor can continue; source identity must still match the checkpoint).

### 8.2 Options

| flag | default | meaning |
|---|---|---|
| `--instant` | off | select instant seconds-scale workflow |
| `--base PATH` | required | base `.qbin` (v2.0 via v3 reader or v3.x), read-only |
| `--source PATH\|-` / positional `SOURCE` | required | file, directory, JSONL, or stdin `-` |
| `--seconds F` | `5.0` | wall budget in seconds, `[0.5,60]`; out-of-range is usage/config error (use non-instant for batch) |
| `--method ID` | `auto` | `auto` or one of the seven method IDs; `auto` follows `training-methods.md` section 8 and records rejected alternatives |
| `--seed N` | `0` | non-negative u64 seed for all deterministic RNG |
| `--out PATH` | `.qwan/artifacts/<job_id>.qtrain` | artifact output path (extension is informative; primary kind determines content) |
| `--registry DIR` | `.qwan/registry` | local registry/active-pointer store; `--no-activate` stores candidate inactive |
| `--no-activate` | off | do not update active pointer; package stored as inactive candidate only (requires passing validation; no degraded active claim) |
| `--dry-run` | off | print estimated plan JSON; read no source bytes; create no artifact/pointer |
| `--max-bytes N` | planner-derived | cap raw source bytes read; `0` = planner-derived |
| `--max-doc-bytes N` | `2097152` | per-document byte cap before chunking |
| `--max-doc-tokens N` | `512` | chunk token cap `64..2048` |
| `--max-tokens N` | budget-derived | training token cap; 0 = budget-derived |
| `--max-steps N` | budget-derived | optimizer step cap; 0 = budget-derived |
| `--rank N`, `--alpha F`, `--targets LIST` | `8`, `rank`, deterministic rule | adapter parameterization (validated per methods) |
| `--lr F` | method default | finite `>0`; instant defaults in `training-methods.md` |
| `--method-option KEY=VALUE` | none | method-specific bounded options; unknown key rejected |
| `--degraded-ok`, `--allow-degraded-retrieval` | off | allow retrieval-only `degraded_ok` commit when guards pass and adapter stage is skipped/failed; both are aliases documented in help |
| `--eval FILE`, `--qrels FILE`, `--labels FILE` | none | local JSONL evaluation/qrels/labeled support inputs |
| `--holdout-frac F` | `0.0625` | deterministic reserve fraction `[0.016,0.25]` (1/64..1/4) |
| `--holdout-from-index` | off | exclude reserve documents from the knowledge index |
| `--curriculum stream_order\|bounded` | `stream_order` | bounded lookahead ordering; optional, hypothesis H7 unverified |
| `--allow-pseudo-qrels` | off | permit deterministic pseudo-qrels for `RETRIEVAL_LEARN` (labelled pseudo, weaker evidence) |
| `--max-trainable-params N`, `--max-state-mb N` | thesis 2.4 defaults | lower limits; raising requires `--allow-large-adaptation` and labels `batch_adaptation`/`instant=false` |
| `--allow-large-adaptation` | off | explicit opt-in; result is not evidence for seconds-scale claims |
| `--session ID` | generated | session scope for fast-weight snapshots/online TTT; required when `--method FAST_WEIGHT_TTT` |
| `--checkpoint-every-seconds F`, `--resume PATH` | off/none | QJOB checkpoint cadence and resume; resume rules in adapters section 6; timed resume labelled |
| `--json`, `--ndjson` | off | emit NDJSON event stream on stdout (aliases) |
| `--tui` | off | interactive Textual dashboard using same events; unavailable falls back/errs per CLI stack |
| `--quiet`, `--verbose`, `--log-format` | defaults | log verbosity/format; progress/spinner to stderr in human mode |
| `--save-candidate` | off | on quality gate failure only, store inactive candidate and still exit 7 |

Validation rules: conflicting `--full-finetune`/`--epochs`-style batch
overrides with `--instant` fail usage (2); unknown method id fails usage (2);
missing base/source/out parent permission maps to 4/6; `--seconds` outside
range fails usage (2) with a message directing to non-instant `qwan train`;
`--method FAST_WEIGHT_TTT` never commits an active model adapter (snapshot is
inactive unless an explicit separate freeze/commit); `--no-activate` never
updates the pointer even on `ok`/`degraded_ok`.

### 8.3 Atomic output and registry behavior

- On success or accepted degradation, write the QTRAIN1 package to a sibling
  temp path, validate by re-reading, fsync best effort, atomically rename to
  `--out` (unless `--no-activate` for the active pointer only), store the
  content-addressed copy if registry enabled, then atomically update pointer.
- Existing `--out` is overwritten only via atomic replace; if the caller sets
  `--no-overwrite` (or the CLI's existing conflict policy), fail conflict 5
  without touching it. Base file bytes/mtime MUST remain unchanged; verify
  before commit and report violation as validation failure, no commit.
- On failure/cancel, temp files under the job workspace are removed; any
  previously active registry pointer remains unchanged. `--out` is not
  created/renamed on failure.
- Human mode prints a concise summary to stdout and progress to stderr; under
  `--json`/`--ndjson`, stdout carries only the NDJSON stream (section 8.4)
  and exactly one terminal `result` or `error` envelope. Empty stdout is
  never a valid completed invocation.

### 8.4 JSON result and NDJSON events

With `--json`, stdout is a stream of lines, each a JSON object with
`schema_version` matching `qwan.train.event.v1` where applicable:

1. one `start` event: `{type:"start", schema:"qwan.train.instant.start.v1", job_id, run_id, base:{path,fingerprint,format}, method:{selected,modifiers}, budget:{seconds}, sources:[...], timestamp/elapsed_ms}`;
2. zero or more `progress` events: `{type:"progress", schema:"qwan.train.progress.v1", job_id, phase, stage_index, seq, elapsed_ms, remaining_ms, budget_seconds, percent_estimate, bytes_read, max_bytes, tokens, steps, source_id, byte_offset, loss?, lr?, grad_norm?, throughput_tok_s?, message?, severity?, time_source:"measured|estimated"}` — `seq` strictly increasing, phase in `plan,bind,open,read,compile,curriculum,adapt,evaluate,commit,cleanup`;
3. optional `log`, `metric`, `checkpoint` events (map to existing TrainEvent payload shape; see `training-api.md`);
4. exactly one terminal envelope:
   `{"schema":"qwan.train.instant.result.v1","ok":true|false,"status":"ok|degraded_ok|quality_gate_failed|insufficient_evidence|budget_infeasible|budget_exceeded|validation_error|base_mismatch|cancelled", ...}` with `exit_code`, `job_id`, `method`, `budget`, `artifact` (or null), `evaluation`, `diagnostics`, `hypotheses`.

`ok` is true iff process exit code is 0 and status is `ok` or `degraded_ok`
(and no required gate failure was hidden). `error` envelope carries
`error:{kind,code,message}` and the same `exit_code`; diagnostics include
stage, field/source offsets and bounded details. Progress events MUST NOT
block the compute thread; under `--quiet` progress/log events may be
suppressed in human mode but the terminal result envelope is always emitted
under `--json`. `--tui` consumes the same event stream through the shared
queue/progress hook (`training-api.md` section 10).

### 8.5 Exit codes for instant mode

| condition | status | exit |
|---|---|---:|
| success or accepted `degraded_ok` | `ok`/`degraded_ok` | 0 |
| invalid CLI values/flags/unknown method | `usage` (before job) | 2 |
| missing/invalid config selection (instant) | `validation_error`/`config` | 3 |
| invalid base/corpus/eval, base mismatch, validation failure | `validation_error`/`base_mismatch` | 4 |
| registry/out conflict (exists/no-overwrite), lock busy | `conflict` | 5 |
| permission/temp/IO setup failure | `io_error` | 6 |
| quality gate failed / insufficient evidence | `quality_gate_failed`/`insufficient_evidence` | 7 |
| budget infeasible or deadline exceeded | `budget_infeasible`/`budget_exceeded` | 8 |
| cancelled/SIGINT graceful stop | `cancelled` | 130 |
| unexpected internal/runtime failure/unsupported required feature | `failure`/`unsupported_feature` | 1 |

Non-instant `qwan train` retains its existing Run 2 exit mapping; the instant
table applies only when `--instant` is present. `validate`/`dry-run` errors
follow the same table (infeasible plan -> 8, no artifact).

### 8.6 Cancellation and signals

First SIGINT/SIGTERM requests graceful cancellation: set the cancel token,
stop at the next safe boundary (within 250 ms), checkpoint only if an explicit
QJOB checkpoint is configured and valid, remove temp files, do not commit, and
exit 130 (SIGINT) or 143 (SIGTERM) with a `cancelled` report. A second signal
may force process termination per CLI stack, but no pointer is changed and no
partial artifact is left at `--out`. TUI Ctrl-C follows the same cancel path.

---

## 9. Acceptance checklist for one-pass jobs

The orchestrator records booleans/evidence for every item:

| id | check |
|---|---|
| OP1 | cursor has no seek/reopen; delivered bytes <= source bytes; `source_bytes_read` equals consumed raw bytes; no hidden second pass |
| OP2 | all duplicate content identified by SHA-256; first-seen wins; duplicate provenance counted |
| OP3 | holdout selection is deterministic from content hash+salt; holdout not used for adapter training; leakage check passed |
| OP4 | every committed index/pattern/reasoning record validates under qbin-v3 rules; offsets/IDs/CRC correct; no dangling refs |
| OP5 | budget meter started before first read; stage leases respected; no work started that exceeds remaining estimate; hard deadline not crossed at commit |
| OP6 | peak RSS/spill/write/artifact limits met and reported; temp/spill cleanup verified |
| OP7 | adapter/pseudo-example budget and early-stop counters (tokens, steps, val checks) reported honestly; null validation not fabricated |
| OP8 | quality gates, guards, ablations and report required fields complete; synthetic/internal labels present; hypotheses unverified unless cited |
| OP9 | failed/cancelled/gate-rejected job leaves active pointer/base unchanged and no partial output; commit atomic |
| OP10 | CLI JSON/NDJSON/exit code agree; progress hook nonblocking; `--dry-run` never reads source bytes |
