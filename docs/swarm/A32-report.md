# A32 — Run 3 Knowledge Ingestion / Hybrid Retrieval Index Report

## Scope and constraints

This run implements the self-contained C++17 knowledge ingestion and hybrid
retrieval index module under `src/scrape/ingest/`. It has no dependency on the
existing `qbin::index` code, no third-party AI/inference/networking dependency,
and no external model runtime. All artifacts are complete `.hpp/.cpp` files with
no TODO or stub implementations.

Per the Run 3 hard rules, this run performed **static authoring and inspection
only**: no compile, build, run, test, check, lint, or git command was invoked.
Verification is therefore limited to code/layout inspection against
`docs/spec/qbin-v3.md` and `docs/spec/qbin-v2.md`; compilation and runtime
validation remain unverified in this environment.

## Files delivered

All module files live in `src/scrape/ingest/` in namespace `qwan::ingest`:

| File | Responsibility |
|---|---|
| `common.hpp` / `common.cpp` | Status/error codes, byte-order writer/reader, bounds-checked varints, FNV-1a 64, CRC32C and CRC32, deterministic mixers, shared constants, `ByteLess` unsigned byte ordering |
| `chunker.hpp` / `chunker.cpp` | Deterministic analyzer (`AnalyzerConfig`), lowercasing/ASCII folding, optional stopwords/bigrams/min length, term-frequency maps, deterministic character-span chunker |
| `embedding.hpp` / `embedding.cpp` | `EmbeddingEncoder` interface, deterministic `HashingEmbeddingEncoder` and `ProjectionEmbeddingEncoder`, `EmbeddingStore`, cosine similarity/search, encoder factory/parsing |
| `hybrid_index.hpp` / `hybrid_index.cpp` | `HybridIndex` with chunk-level lexical BM25 postings + neural embedding store, add/update/remove/upsert, compaction, budget accounting, stats, state hash, restore validation, version/generation tracking |
| `retrieval.hpp` / `retrieval.cpp` | Lexical, neural and hybrid retrieval, metadata/document filters, weighted and reciprocal-rank fusion, scores, citations, top-k, retrieval statistics |
| `rag.hpp` / `rag.cpp` | Model-agnostic RAG wiring: prompt/context assembly, citations, token-budget clipping, pluggable `TokenEstimator` and model invoker interface |
| `ingest.hpp` / `ingest.cpp` | Corpus ingestion pipeline with deterministic file/directory scanning, change detection via content hashes, upsert/delete/prune, counters and error reporting |
| `qbin_codec.hpp` / `qbin_codec.cpp` | qbin-v3 container writer/reader, CRC/integrity checks, section directory/graph validation, standard index sections 64–70, extension sections 256–261, manifest parsing, canonical export/import, atomic snapshot save/load |

## Hybrid index model

- Documents carry a stable non-empty `external_id`, source metadata, content,
  flags and an analyzed full-content token count.
- Documents are chunked deterministically by character spans. Each live chunk
  has an ID, document ID, ordinal, `[char_start, char_end)`, token count, flags,
  content CRC32C and embedding.
- The lexical index is a chunk-level inverted index with term frequencies and
  BM25 scoring (`k1`, `b`, `avgdl`). Terms are ordered by unsigned byte order.
- The neural index stores one fixed-dimension embedding per chunk using a
  caller-supplied `EmbeddingEncoder` or a built-in deterministic encoder.
- Fusion supports weighted lexical/neural scoring and reciprocal-rank fusion.
- Mutations preserve deterministic ordering and increment the generation.
  Removal tombstones chunks; `compact()` removes tombstones, renumbers documents
  and chunks deterministically, rebuilds postings/embeddings, and bumps the
  generation only when tombstones were actually removed.
- Update ordering writes new embeddings before removing old chunks so failed
  embedding insertion does not leave a partially mutated document.
- Budget limits cover documents, chunks, tokens and estimated index bytes.
  Update accounting subtracts old-document contributions exactly, including
  terms and postings that disappear with the replaced chunks.
- `restore_state()` validates document uniqueness, chunk ownership/bounds,
  embedding presence and orphan embeddings, rebuilds postings from content, and
  restores generation. Snapshots additionally verify the manifest state hash.

## qbin-v3 codec

`QbinCodec` writes and reads full qbin-v3 containers:

- Header: `"QWBIN3\0\0"`, v3.0, 128 bytes, deterministic `created_unix = 0`,
  CRC32C header checksum with the checksum field zeroed, feature bits derived
  from section groups.
- Footer: 64 bytes with `"QWFTR3\0\0"`/`"QEND3\0\0\0"`, duplicated directory
  fields, footer CRC32C and file CRC32C over `[0, footer_offset)`.
- Directory: 64-byte entries, aligned section payloads, zero-filled gaps,
  deterministic ascending-ID/offset layout, per-section CRC32C and CRC32,
  reserved-field checks, bounds/overlap/padding validation.
- Required sections: section 2 Strings and section 5 SectionGraph. Section 5
  is REQUIRED, nodes cover every directory entry, dependency slices are
  contiguous/sorted/acyclic, references are sorted/validated, and padding
  between tables must be zero.
- Decoder verifies header/footer agreement, all checksums, directory
  invariants, string-pool ordering/CRCs, section graph invariants, and
  required-section presence. Signed files (`SIGNED` flag or section 7) are
  rejected as unsupported because signature authentication is not implemented.
- File writes are atomic: write sibling `.tmp`, flush/check, then rename.

### Standard index sections (v2 layouts, payload_version 1)

The bundle includes qbin-v2-compatible document-level index sections:

- 64 IndexConfig (`QIDX`, 64 bytes; BM25 flags, counts, k1/b/avgdl, sizes,
  block size)
- 65 IndexDocs (`DocRec[doc_count]`, 64 bytes each)
- 66 IndexDocContent (raw concatenated content; document metadata is not stored
  here)
- 67 IndexTerms (`TermRec[term_count]`, 40 bytes each)
- 68 IndexPostings (block-encoded postings; first posting `uvarint(tf)`, later
  `uvarint(doc_delta)` + `uvarint(tf)`; terms sorted by hash/bytes; blocks
  padded to 8-byte alignment for aligned skip offsets)
- 69 IndexSkip (`SkipRec[total_skips]`, 16 bytes each)
- 70 IndexDocMap (`QDIM` header + `DocIdEntry[doc_count]`, sorted by
  external hash then bytes)

Document-level `token_count` is the full-content analyzer count; `avgdl` falls
back to `1.0` for an empty/all-zero corpus. Section 71 (`IndexBinding`) and
tokenizer sections are intentionally not emitted because this module does not
build or bind a tokenizer model; `tokenizer_crc` is written as zero.

### Extension sections 256–261

Experimental extension sections use kind `19`, payload_version `1`, and do not
set `REQUIRED`, so generic qbin-v3 readers can skip them while the hybrid
loader requires them together with the standard index sections:

| ID | Name | Layout |
|---:|---|---|
| 256 | ChunkTable | 32-byte header (`QCHK`) + 48-byte `ChunkRec` entries |
| 257 | EmbeddingHeader | 48-byte header (`QEMB`): dimension, encoder kind/seed, vector/data byte counts, CRC32C |
| 258 | EmbeddingData | raw little-endian `f32` values, one embedding per chunk in chunk order |
| 259 | HybridManifest | 160-byte `QHYM` record with config, budget limits, generation, state hash, counts, auxiliary CRCs; trailing CRC32C covers bytes with the CRC field zeroed |
| 260 | DocMetaTable | 32-byte header (`QMET`) + 24-byte metadata slice entries |
| 261 | DocMetaData | raw document metadata byte blob |

The loader validates extension kind/payload versions, manifest CRC, matching
manifest/standard counts and BM25/block settings, chunk table density/sorting
and text CRCs, recomputed chunk token counts, embedding dimensions/finiteness,
metadata slice bounds/CRCs/non-overlap, all auxiliary section CRCs, and finally
the restored `HybridIndex` state hash.

### Canonical export ordering and snapshots

`hybrid_index_to_sections()` exports a deterministic canonical form:

- live documents sorted by unsigned `external_id` bytes, assigned dense
  document IDs;
- chunks ordered by `(new_doc_id, ordinal, old_chunk_id)` with dense chunk IDs;
- embeddings copied in exported chunk order;
- postings/terms rebuilt from document content in deterministic hash/byte order;
- extension and standard index sections derived solely from canonical state.

Snapshot APIs (`save_snapshot`, `load_snapshot`, byte variants,
`export_sections`/`import_sections`) serialize through this canonical section
bundle and qbin-v3 container. The manifest preserves the in-memory generation
and state hash, and load rejects mismatches.

## Build integration note

The repository’s root `CMakeLists.txt` / `Makefile` globs do not currently
include `src/scrape/**`; build files were outside this run’s allowed write
scope and were not modified. The module is self-contained and ready to be
included by a build target once build-file ownership is assigned.

## Verification status

- Static inspection completed for all delivered source files against the v3
  container/header/footer/directory/graph rules and v2 index section layouts.
- No TODO/FIXME/stub markers remain in the delivered module.
- No compilation, build, execution, test, check, lint, or git command was run,
  per Run 3 constraints.
