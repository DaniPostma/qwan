# A12 (Run 3) — One-Pass Knowledge Compilation

Owner: A12 (Run 3). Owned paths written: `src/train/onepass/` and this report.
No compile, build, run, test, lint, or git command was executed; verification
was static review only. C++17 stdlib; no third-party AI, hosted calls, or TODO
stubs.

## Shipped files

| File | Responsibility |
| --- | --- |
| `src/train/onepass/types.hpp` | Public configs/results: objectives, curriculum, chunking/objective/model/early-stop/budget/quality configs, `CorpusDocument`, `TokenChunk`, `PredictionRow`, `BudgetState`, `EvaluationMetrics`, `CompiledKnowledge`, `OnePassResult`, `OnePassConfig`, corpus/hook types, `PlateauDetector` declaration. |
| `src/train/onepass/chunking.hpp/.cpp` | `HashingTokenizer` (deterministic word tokenizer with reserved ids 0..3, first-seen vocabulary growth, hash fallback, stopword ids), `chunk_tokens` (fixed windows with overlap, min/max chunk bounds, optional prepend/append ids, difficulty score), `extract_keyword_positions`, chunk config validation. |
| `src/train/onepass/objective.hpp/.cpp` | `build_prediction_rows` for `NextToken` (causal window), `MaskedLM` (deterministic `mask_prob` selection seeded per doc/chunk; context excludes selected positions), and `KnowledgePrediction` (predict extracted keywords from remaining chunk context), plus deterministic per-chunk row subsampling. |
| `src/train/onepass/fast_model.hpp/.cpp` | `FastWeightModel`: flat-parameter linear context model `h = mean(E[context])`, `logits = h*P + bias`, exact cross-entropy forward/backward via `qwan::train::cross_entropy_loss_grad`, top-k softmax prediction, deterministic init (`SplitMix64`), value copy/restore, finite checks. |
| `src/train/onepass/metrics.hpp/.cpp` | `PlateauDetector`, `evaluate_predictions` (loss, perplexity `exp(loss)`, top-1 accuracy, keyword retention at top-k, weighted quality score), `order_chunks_for_training` (sequential, difficulty ascending, Efraimidis-Spirakis weighted sampling without replacement, stage ranks). |
| `src/train/onepass/adapter.hpp/.cpp` | A11-style `KnowledgeAdapter` interface (`name`/`supports`/`compile`), `AdapterOutput`, `FastWeightCodec` (little-endian self-describing container with CRC32C, file save/load), `FastWeightAdapter`, `CallbackAdapter`, `compile_to_adapter`. |
| `src/train/onepass/pipeline.hpp/.cpp` | `BudgetTracker` (steps/microbatches/tokens/rows/documents/chunks + injectable clock), `OnePassKnowledgeCompiler` (ingest document/text/tokens/file/streaming `CorpusSource`, hooks, curriculum, grad accumulation, LR scheduler, optimizer steps, periodic/final eval, early stop/plateau, best restore, budget/time accounting, compiled artifact), one-call APIs `train_on_document`, `train_on_file`, `train_on_this_file`, `train_on_corpus`, `train_on_files`, `train_on_corpus_source`. |
| `src/train/onepass/onepass.hpp` | Umbrella include. |

## Contracts exposed

- **One-pass semantics:** ingestion tokenizes and chunks each document once
  (buffered as chunks for the single ordered training pass). Training visits
  each chunk at most once; there is no epoch loop. `clear_documents()` resets
  corpus state; `train()` can be re-run deterministically on the same chunks.
- **`train on this file`:** `train_on_file(path, cfg, &result, &error)` and the
  explicit alias `train_on_this_file(...)`; also `add_file` on the compiler.
- **Corpus pipeline hooks:** `OnePassConfig::tokenizer` (text -> ids override),
  `on_document`, `on_chunk`, `on_progress` (per chunk and per eval),
  `CorpusSource` streaming source for `add_corpus` / `train_on_corpus_source`.
- **Determinism:** SplitMix64 seeds flow from `seed` into tokenizer/hash-free
  chunk ordering, weighted sampling, MaskedLM selection, eval sampling, and
  model init (`model.init_seed`); no timestamps or host pointers are written
  to artifacts. Wall-clock `BudgetConfig::max_seconds` is the only inherently
  non-deterministic gate; omit it (0) for reproducible cutoff by step/token/
  micro-batch budgets. Best-snapshot restore restores parameter values only
  (optimizer moments continue from the latest step).
- **Objectives:** `NextToken` (causal window of `objective_cfg.context_window`),
  `MaskedLM` (`mask_prob`, deterministic selection with at least one target),
  `KnowledgePrediction` (keyword targets from `extract_keyword_positions`,
  stopwords/special ids excluded).
- **Training controls:** gradient accumulation via existing
  `GradAccumulator` (`grad_accum.accumulation_steps`, loss scale, noise,
  averaging); LR from existing `LRScheduler` (`schedule`); parameter updates
  via existing `Optimizer`; trailing partial accumulation is flushed unless
  stopped by early stop, time budget, or step budget.
- **Early stop/plateau:** `EarlyStopConfig::patience`, `min_delta`,
  `eval_every_steps`, `eval_max_chunks`, `restore_best`; periodic evaluations
  on a deterministic sample of trained chunks, loss plateau stops the pass.
- **Quality metrics:** `EvaluationMetrics` reports loss, perplexity, top-1
  accuracy, keyword retention (fraction of keyword-target rows whose target
  is in top-k), and `quality_score` = weighted mean of accuracy,
  keyword retention (when keyword rows exist), and `1/perplexity` using
  `QualityWeights`.
- **Compile result / fast weights:** `CompiledKnowledge` holds embed/proj/
  bias plus metrics/provenance; `FastWeightCodec` serializes to a
  CRC32C-checked blob (magic `QWFP\0\0\0\1`, container version 1);
  `FastWeightAdapter` emits it; `compile_to(adapter, out)` or
  `compile_to_adapter(knowledge, adapter, out)` delivers to any
  `KnowledgeAdapter` (callback adapter included).
- **Budget/time tracking:** `BudgetTracker` and `BudgetState` expose
  step/microbatch/token/row/document/chunk counters, elapsed seconds, and
  per-limit exhaustion flags; stop reason is recorded in `OnePassResult` and
  `CompiledKnowledge::stop_reason`.

## Infrastructure vs research hypothesis

**Infrastructure (deterministic, testable C++ contracts):** tokenizer/chunking,
keyword extraction, objective row builders, gradient accumulation/optimizer/
scheduler integration, curriculum ordering and weighted sampling, budget/time
tracking, plateau/early-stop mechanics, metric computation, plugin adapter
seam, fast-weight container with checksums, file/corpus ingestion APIs, and
error/validation paths.

**Research hypothesis (needs empirical evaluation, not claimed as validated):**
that a one-pass bag-of-context linear model (mean token embedding -> linear
vocabulary logits) trained with this schedule captures enough keyword/cloze
structure to serve as a compiled fast-weight memory or knowledge adapter.
Domain assumptions that remain to be tested: keyword-frequency extraction
approximates salient knowledge; whole-chunk-context prediction transfers to
query-time recall; top-k keyword retention is a meaningful proxy for
"retained knowledge"; and the chosen default capacity (`vocab_size=512`,
`embedding_dim=32`) is sufficient. Tokenization in the default path is
hash/first-seen word-based, not the repo BPE/unigram tokenizer; an integrator
should inject a tokenizer hook and supply matching vocab/stopword ids.

## Integration notes

- Root `CMakeLists.txt` uses `GLOB_RECURSE src/train/*.cpp`, so the new
  `.cpp` files under `src/train/onepass/` are discovered without build-file
  edits; include `src/train/onepass/onepass.hpp` or individual headers.
- Reuses existing `src/train/` infrastructure (`Parameter`, `SplitMix64`,
  `cross_entropy_loss_grad`, `GradAccumulator`, `Optimizer`, `LRScheduler`,
  `crc32c`) with no changes to those owned files.
- `KnowledgeAdapter` mirrors the pluggable compile-adapter (A11-style) seam:
  runtime/compiler adapters can wrap `CompiledKnowledge` into their own
  artifact, and A10's fast-weight store can consume the serialized weights or
  the flat `embed/proj/bias` vectors through a dedicated adapter without this
  module depending on unfinished sibling symbols.
- For corpus-pipeline integration, drive `add_corpus` with a streaming source
  or call `add_tokens` if the pipeline already tokenizes; if using the repo
  tokenizer, pass `OnePassConfig::tokenizer` and set `vocab_size` to the
  tokenizer's vocabulary size (special ids must be within range and
  `pad_token_id != mask_token_id`).
- `on_chunk` fires during ingestion, before curriculum stage assignment;
  `on_progress` observes training/eval events with final stage and budget
  snapshots.
- Runtime verification (build/unit tests) remains for the integration stage;
  no build/test commands were run here.
