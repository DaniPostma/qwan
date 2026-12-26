# Migration: QWAN `.qbin` v1 / v1.1 to v2

Status: normative migration note, version 1.0.
Audience: A20 (legacy purge/integration), A03/A04/A05/A06/A10/A14, anyone
converting existing compiled banks.

This document describes the legacy v1/v1.1 on-disk format as implemented in
`include/qwan/qbin.hpp` and `include/qwan/qbin_v1_1_format.hpp`, why v2
replaces it, exactly how legacy concepts map onto v2 sections, which external
dependencies are removed, and the procedure for migrating an existing tagged
`.qbin` or rebuilding from source. It is the only document allowed to name
the removed third-party inference dependencies, because those names are the
migration record.

---

## 1. Legacy v1 format (as it exists in `include/qwan/qbin.hpp`)

### 1.1 Container

- Magic: `QWANBIN\0` (8 bytes at offset 0).
- Version: `kQbinVersion = 1` (`u32`).
- `QbinHeader` is 64 bytes, packed, little-endian:
  - `magic[8]`, `version u32`, `header_size u32` (`64`),
    `section_count u32`, `flags u32`, `file_size u64`, `created_unix u64`,
    `doc_count u64`, `posting_count u64`, `reserved[1] u64`.
- Immediately after the header is `SectionEntry[section_count]`, each entry
  40 bytes packed:
  - `id u32`, `type u32`, `offset u64`, `size u64`, `count u64`,
    `crc32 u32`, `flags u32`.
- Section payloads follow, nominally 8-byte aligned. No footer, no directory
  CRC, no header CRC, no whole-file checksum. Only one IEEE CRC32 per
  section.
- Records are C++ packed POD structs with fixed widths. Strings are
  referenced by `StrRef { u32 off; u32 len; }` into the `Strings` section's
  raw concatenated bytes (no header, no table, no deduplication requirement,
  no embedded NUL).
- All integers are little-endian; there is no version negotiation beyond the
  `version` field and optional section presence.

### 1.2 Section IDs in v1

| id | name | payload |
|---:|---|---|
| 1 | Meta | `MetaRec[]` key/value `StrRef`s |
| 2 | Strings | concatenated raw bytes |
| 3 | Patterns | `PatternRec[]` (5 `StrRef`s: intent, act, move, reg, text) |
| 4 | Aliases | `AliasRec[]` (alias, intent) |
| 5 | Pins | `PinRec[]` (id, domain, rule, weight f32, hard u32) |
| 6 | Docs | `DocRec[]` (7 `StrRef`s + content slice + tokens + flags) |
| 7 | Content | concatenated document bytes |
| 8 | Vocab | `VocabRec[] { hash u64, df, post_off, post_count, reserved }` sorted by hash |
| 9 | Postings | `PostingRec[] { doc u32, tf u32 }` flat |
| 10 | DocLen | `u32[]` tokens per document |
| 11 | Symbols | `SymbolRec[]` declaration/evidence index |
| 12 | Sym | `SymRec[]` reasoning symbols (terms hash + docs) |
| 13 | SymSpan | `SymSpanRec[]` CSR row per symbol |
| 14 | Post | `SymPostRec[] { doc, tf }` |
| 15 | EdgeOff | `u32[sym_count+1]` |
| 16 | Edge | `EdgeRec[] { dst, rel, weight i16 }` |
| 17 | Rule | `RuleRec[]` |
| 18 | RuleCond | `u32[]` (high bit `0x80000000` = negated) |
| 19 | Templates | legacy output templates (retired; not model data) |
| 20 | StateRules | `v1_1::QbinStateRuleV1_1[]` |
| 21 | LogicRules | `v1_1::QbinLogicRuleV1_1[]` |
| 22 | Evidence | `v1_1::QbinEvidenceLink[]` |
| 24 | NativeCode | raw machine-code bytes |
| 25 | NativeMeta | `v1_1::QbinNativeKernelMeta[]` |
| 26 | ChunkTable | `v1_1::QbinChunkMetaV1_1[]` |
| 27 | GenVocab | `v1_1::GenVocabEntry[]` (off, len, merge_rank, flags) |
| 28 | CtxIndex | `v1_1::GenCtxBucket[]` |
| 29 | TransOff | `u32[node_count+1]` |
| 30 | TransData | `v1_1::GenTransition[]` |
| 31 | TernaryOff | `u32[node_count+1]` |
| 32 | Ternary | `v1_1::GenTernaryBlock16[]` |
| 33 | Mtp | `v1_1::GenMtpEntry[]` |
| 34 | Hv | `HvRec[]` (512-bit bipolar hypervectors) |
| 35 | Rop | `HvRec[]` rule operators |
| 36 | Intent | `IntentSeedRec[]` (384-d f32 embeddings inline) |
| 37 | TypeSchema | `TypeRec[]` |
| 38 | Cues | `CueRec[]` |
| 39 | TernWOff | `u32[node_count+1]` |
| 40 | TernW | `v1_1::GenTernWRow[]` |
| 41 | TernRepeat | `v1_1::GenTernaryBlock16[]` |

### 1.3 Legacy v1.1 variant

`include/qwan/qbin_v1_1_format.hpp` defines a second header, `QbinHeaderV1_1`
(168 bytes, magic `QWANB11\0`, major 1, minor 1) with explicit offsets for
many tables, an optional `QbinSectionEntryV1_1` (32 bytes) internal index, a
`QbinFooterTrailer` (24 bytes, magic `QBIN_END` / `QBIN_END\0` variants) with
FNV-1a hashes, and fixed-size generative structures (`GenVocabEntry`,
`GenCtxBucket`, `GenTransition`, `GenTernaryBlock16`, `GenTernWRow`,
`GenMtpEntry`). Constants include `PAGE_ALIGN=4096`, `CACHE_ALIGN=64`,
`kHvDim=512`, and a `GenToken` enum with special IDs 0–9 (`GEN_PAD` through
`GEN_SP`). Some v1.1 files reuse v1 section IDs for the classic tables while
adding the new ones.

Other legacy runtime pieces in `qbin.hpp`:

- `kEmbedDim = 384` feature-hashing embedding fallback (`embed_text`,
  `embed_cosine`), tokenization with lowercased alphanumeric/underscore
  runs, length 2–64, and a fixed stopword list.
- Dense 384-d `EmbRec` inline in `IntentSeedRec`.
- Sparse reasoning layer: `SymKind`, `RelId`, `EdgeRec`, `RuleRec`, and a
  bipolar VSA `HvRec` with splitmix64 generation.
- `ProofNode` / `ProofCertificate` in-memory proof structures (not on disk).
- Optional external neural embedding and composition hooks declared as
  `detail::neural_embed_available`, `neural_embed`, `neural_embed_path`,
  `llm_composer_available`, `llm_composer_path`.

### 1.4 Problems that motivate v2

1. **No real neural graph.** v1 stores retrieval tables and a statistical
   transition prior, but cannot represent a typed computation graph, weights
   with quantization schemes, or a self-contained tokenizer model.
2. **Weak integrity.** Only per-section IEEE CRC32; no header/footer CRC, no
   directory CRC, no whole-file digest, no strict bounds format, and padding
   is unspecified. Silent truncation/bit-rot in headers is not detected.
3. **Fragile offset/string model.** `StrRef{off,len}` is a raw slice into an
   undeduplicated blob; every record duplicates references and there is no
   ID indirection, sorted lookup, or bounds-safe string accessor.
4. **External inference dependencies.** The v1 runtime could lazily call
   third-party inference runtimes and model files shipped outside the
   `.qbin`; that contradicts the single-file self-contained promise.
5. **Packed host structs as ABI.** On-disk layouts are C++ structs without
   explicit versioning, and several v1.1 tables have overlapping/inconsistent
   header descriptions (for example the 168-byte header vs. a prose claim of
   128 bytes).
6. **No tokenizer model.** v1 hashing tokenization plus a separate
   generative vocab table (`GenVocabEntry` merge ranks) with different
   special IDs; there is no unified byte-level vocabulary with unigram
   scores, normalization policy, or deterministic encode/decode contract.
7. **Legacy-only sections.** Templates (19), native code (24/25), MTP (33),
   and the ternary transition machinery (31/32, 39/41) are not portable
   general model data and complicate validation.
8. **Posting format.** Flat `{doc u32, tf u32}` arrays and hash-sorted vocab
   cannot be random-accessed or decoded compactly; no skip lists, no doc-id
   map, no BM25 parameter block.

v2 resolves all of these with the layouts in `qbin-v2.md`, the op semantics
in `neural-ir.md`, and the tokenizer in `tokenizer.md`.

---

## 2. Removal of external inference dependencies

v1/v1.1 optionally depended on external neural inference components for
embeddings and composition:

- **ONNX Runtime** (`third_party/onnxruntime`, and embedding hooks in
  `src/qwan_neural.cpp` / `qbin.hpp`):
  removed. v2 executes its own neural IR graph with native kernels in
  `src/runtime/`; there is no ONNX graph import, runtime library, or
  prebuilt binary in the build.
- **all-MiniLM-L6-v2** (`sentence-transformers/all-MiniLM-L6-v2`, 384-d
  embedding model, and the `kEmbedDim=384` embedding path):
  removed. Embeddings are now tensors in the `.qbin` produced by compiling a
  model spec, and no specific third-party checkpoint is referenced.
- **sentence-transformers** and **Hugging Face** model/dataset loading:
  removed. The compiler consumes local dataset files and `.qms` specs only;
  there is no remote model hub access, no Python transformer dependency, and
  no tokenizer download.
- **llama.cpp** small-LLM composer hook
  (`detail::llm_composer_available/path`, `llm_compose` option):
  removed. Composition/reasoning in v2 is driven by the compiled graph plus
  the deterministic runtime; no external completion binary is invoked.
- Any other hosted/remote inference endpoint is removed. The runtime opens
  one `.qbin` and uses only CPU/native code shipped in this repository.

The migration procedure below does not require those dependencies. An old
`.qbin` that contains inline 384-d embeddings in section 36 still has its
numeric vectors available as opaque bytes; they can be imported as an `f32`
tensor if the migrator can decode the legacy record layout, but the original
model that produced them is never called.

---

## 3. Concept mapping v1/v1.1 → v2

### 3.1 Container and strings

| v1/v1.1 concept | v2 concept |
|---|---|
| `QbinHeader` 64 B, magic `QWANBIN\0`, version 1 | 128 B header, magic `QWBIN2\0\0`, version 2.0, plus 64 B footer |
| `SectionEntry` 40 B, 8-byte payload alignment | `SectionEntry` 64 B, 64-byte payload alignment, `kind`, `payload_version`, both CRC32C and CRC32 |
| Per-section CRC32 only | Header CRC32C + directory CRC32C + footer CRC32C + section CRC32C/CRC32 + whole-file CRC32C |
| `StrRef{off,len}` into raw Strings blob | 32-bit string ID into sorted, deduplicated `StringPool` (section 2) with CRC per string |
| Offsets implicit in packed records | Explicit table sections; offsets relative to section, LEB128 varints in postings |
| `MetaRec` (`StrRef` key/value) | `MetaRec` 32 B typed key/value (u64/i64/f64/bool/string/bytes) |

### 3.2 Index and documents

| v1 concept | v2 concept |
|---|---|
| Docs (6) `DocRec` 80 B with 7 `StrRef` | IndexDocs (65) `DocRec` 64 B with string IDs, external ID, content slice, CRC |
| Content (7) | IndexDocContent (66) |
| Vocab (8) hash-sorted `VocabRec` | IndexTerms (67) `TermRec` sorted by `(hash, bytes)` with token string ID, df, posting/skip slices |
| Postings (9) flat `{doc,tf}` | IndexPostings (68) block-encoded varint postings with 64-entry blocks |
| (none) | IndexSkip (69) skip list per block |
| DocLen (10) | `DocRec.token_count` (no separate section) |
| (none) | IndexDocMap (70) external ID → dense doc ID map |
| BM25 constants hardcoded in runtime | IndexConfig (64) with `k1`, `b`, `avgdl`, tokenizer fingerprint, block size |

### 3.3 Tokenizer and generative tables

| v1/v1.1 concept | v2 concept |
|---|---|
| Hashed tokenizer in `qbin::detail::tokenize_hashed` | Normative byte-level BPE + unigram tokenizer, sections 16–19 (`tokenizer.md`) |
| `GenVocabEntry` (section 27) merge ranks, off/len into pool | `TokenizerVocab` + `TokenizerMerges` + `TokenizerScores` with fixed special/byte/learned layout |
| `GenToken` IDs 0–9 | Fixed 12 special IDs 0–11 plus byte tokens 12–267 and learned 268+ |
| `GenCtxBucket`, `GenTransition`, `GenMtpEntry` | Not carried forward; replace with a compiled neural graph if the behavior is needed |
| `GenTernaryBlock16`/`TernW`/`TernRepeat` trit blocks | Not carried forward; int4/int8 tensors with scales/zero points in TensorDirectory/Data if a migrated model is desired |
| `HvRec`/`Rop` bipolar hypervectors | Optional reasoning metadata only; no tensor/graph guarantee; dropped by default |
| `IntentSeedRec` with inline 384 f32 | IntentSeeds (103) referencing an f32/f16 embedding tensor row; vectors can be re-imported as tensors if desired |
| `TypeRec`, `CueRec` | TypeSchema (102), Cues (84) with string IDs and the same semantic fields |
| Templates (19) | Dropped: templates are not model data (already retired in v1.1) |
| `NativeCode`/`NativeMeta` (24/25) | Dropped: v2 executes portable op graphs; no native kernel bytes |
| `QbinChunkMetaV1_1` (26) | Folded into Doc records/content slices by the migrator |
| `QbinStateRuleV1_1`, `QbinLogicRuleV1_1`, `QbinEvidenceLink` (20–22) | Rules/RuleConds/EvidenceLinks (99–101) where representable; state rules have no direct v2 rule schema and are dropped unless encoded as graph logic |

### 3.4 Graph, tensors, patterns, reasoning

| v1 concept | v2 concept |
|---|---|
| No neural tensors | TensorDirectory (32) + TensorData (33) with f32/f16/i8/i4/i32/u8, layouts, per-tensor/per-channel/per-group scales and zero points |
| Sparse symbol graph (Sym, SymSpan, EdgeOff, Edge) | Symbols (96), SymbolEdgeOff (97), SymbolEdges (98) — optional reasoning layer |
| Rules (17) + RuleCond (18) | Rules (99) + RuleConds (100) |
| Symbols (11) evidence index | Symbols (96) or drop; no direct separate section |
| Patterns (3), Aliases (4), Pins (5), Cues (38) | PatternTable (80), Aliases (82), Pins (83), Cues (84) |
| No executable computation graph | GraphMeta/Nodes/Edges/Attrs/AttrData (48–52) per `neural-ir.md` |
| No model declaration | `model-spec-language.md` `.qms` compiled to graph/tensor/tokenizer/index |

### 3.5 Not carried forward

The following v1/v1.1 data has no v2 runtime consumer and MUST be dropped by
a migrator unless the user explicitly chooses to reconstruct it as a neural
graph:

- Section 19 Templates (retired).
- Sections 24 NativeCode, 25 NativeMeta.
- Sections 20 StateRules (state-rule semantics were specific to the old
  engine state machine; no v2 schema).
- Generative transition tables 27–33 and 39–41 (`GenVocab`, `CtxIndex`,
  `TransOff`/`TransData`, `TernaryOff`/`Ternary`, `Mtp`, `TernWOff`/`TernW`,
  `TernRepeat`) and 34/35 (`Hv`, `Rop`) unless imported as tensors by a
  custom converter for a newly authored graph. The old `GenVocab` must not
  be written as a v2 tokenizer.
- Any inline embedding produced by the removed external embedding model is
  just numeric data; v2 does not depend on its origin. If imported as a
  tensor, tag it in `Meta` as legacy data.

---

## 4. Incompatible changes (summary)

A v1/v1.1 reader cannot open a v2 file, and a v2 reader rejects v1 files with
a clear diagnostic. Specifically:

1. Magic, header size (64 → 128), version encoding (`u32` 1 → two `u16`s
   2.0), footer added, directory entry size (40 → 64), section IDs remapped,
   payloads aligned to 64 bytes, padding zeroed and checked.
2. All string references become 32-bit IDs into a sorted deduplicated pool,
   not `{off,len}` slices.
3. Every section has a `kind` and `payload_version`; unknown required
   sections or unknown `flags` bits cause rejection.
4. Checksums changed from per-section IEEE CRC32 only to CRC32C (all levels)
   plus CRC32 per section; header/footer/directory/file CRCs are mandatory.
5. Postings changed from flat `{doc,tf}` records to varint block encoding
   with skip lists; document IDs/maps and BM25 parameters are explicit.
6. Tokenizer is a normative byte-level BPE + unigram model with fixed special
   and byte IDs; old hash tokenization and generative vocab are gone.
7. Tensors, quantization metadata, and a typed neural IR graph exist in v2;
   v1 has no equivalent and a migrator must synthesize them from a `.qms`
   spec or leave them absent for retrieval-only banks.
8. Native kernel bytes, templates, MTP, ternary transition prior, and state
   rules are removed.
9. FNV-1a 64 in v2 uses the standard offset basis
   `14695981039346656037` (`0xcbf29ce484222325`). The legacy helper in
   `include/qwan/qbin.hpp` used `1469598103934665603`, which is not the
   standard value; hashes from legacy tables MUST be recomputed during
   migration rather than copied.
10. Host-ABI packed structs are no longer the wire contract; v2 records are
    specified byte-by-byte and readers do not rely on compiler packing.

---

## 5. Migration procedure

There are two supported paths. Path A rebuilds from source (recommended and
the only path that yields tokenizer/tensor/graph content). Path B converts a
legacy `.qbin` into a v2 retrieval/pattern bank without a source dataset.

### 5.1 Path A — rebuild from source (recommended)

1. **Inventory sources.** Keep `dataset/` inputs (corpus, reasoning,
   dialogue, code, personality, metadata) and any authored `.qms` model
   spec. These are the source of truth.
2. **Drop legacy dependencies.** Remove references to the removed external
   inference packages, model weights, and hook binaries from build files,
   scripts, and runtime configuration. No legacy non-QWAN model weights are
   needed for a v2 build.
3. **Define model spec.** Write or port a `.qms` file per
   `model-spec-language.md` (at minimum a `model` block with tokenizer and,
   optionally, tensor/graph/train sections). A retrieval-only model may omit
   tensor/graph sections; a neural model adds them.
4. **Train/derive tokenizer.** Run the v2 tokenizer trainer (section 5 of
   `tokenizer.md`) over the normalized corpus to produce sections 16–19 with
   the chosen vocabulary size and merge budget. Record its fingerprint.
5. **Build index.** Tokenize documents with the v2 tokenizer (default
   unigram mode), compute term statistics, and write sections 64–70 (BM25
   parameters, docs/content, terms, posting blocks, skip lists, doc map).
   Document external IDs must be stable and unique; internal doc IDs dense.
6. **Compile graph/tensors (if any).** Parse `.qms` (A08), lower to IR (A09),
   validate/fold/fuse (A09/A10), and serialize tensors (32–33) and graph
   (48–52) per `neural-ir.md` and `qbin-v2.md`. Quantize weights to i8/i4
   with explicit scales/zero points if desired.
7. **Emit pattern/reasoning tables.** Convert patterns, aliases, pins, cues,
   type schema, and (optionally) symbols/rules/evidence to sections 80–84
   and 96–103. Copy only data that has a valid v2 mapping; drop items listed
   in 3.5.
8. **Write `.qbin` v2** using the deterministic writer rules (section 23 of
   `qbin-v2.md`). Validate all section CRCs, header/directory/footer CRCs,
   and whole-file CRC; run the full validation list in section 19.
9. **Validate runtime behavior.** Open with the v2 loader in full validation
   mode; run index parity checks against the source corpus, tokenizer
   encode/decode vectors, and graph numeric conformance tests. If anything
   fails, fix sources/spec and rebuild; do not patch a v2 file by hand.

### 5.2 Path B — convert a legacy `.qbin`

Use this only for retrieval/pattern content when the original dataset is
unavailable and no neural graph/tokenizer is required. The converter must be
a separate offline tool; the v2 runtime never reads v1 files.

1. **Parse legacy container strictly.** Verify `QWANBIN\0` or `QWANB11\0`,
   header size, section bounds, `section_count`, file size, and each legacy
   section CRC32. Reject truncated or overlapping sections. Do not trust
   `section_count` without bounds checks.
2. **Extract strings and tables.** Read legacy section 2 bytes; resolve
   `StrRef`s; validate each `(off,len)` is in range and UTF-8 where the field
   is text (paths, titles, text, question/answer; document content may be
   arbitrary bytes). Build a new string pool sorted/deduplicated; remap every
   string reference to a v2 string ID.
3. **Convert metadata/patterns/aliases/pins/cues.** Map fields in the order
   of the v1 record to v2 records (section 16). Preserve numeric weights,
   flags, and priorities; use v2 defaults for new fields (`priority = 0`,
   flags 0) and record `Meta` `migration.source = "v1"` plus source version.
4. **Convert documents.** Create dense doc IDs `0..n-1` in legacy DocRec
   order. Copy content bytes to section 66; compute `content_crc32c`,
   `token_count`, flags, external ID (use legacy path if no stable ID; ensure
   uniqueness), title/kind/path. Build section 70 map sorted by hash/bytes.
   Convert legacy `DocLen` and cross-check against `token_count`.
5. **Rebuild the inverted index.** Legacy `Vocab`/`Postings` use the old
   hash tokenizer and IEEE CRC32; hashes are not reusable in v2. Re-tokenize
   each document's content with the v2 tokenizer tables compiled alongside
   the migration (run trainer on the extracted corpus) or, if a tokenizer is
   unavailable, use a minimal byte-token-only model; then build sections 64–
   70. This is intentional: v1 term hashes and the legacy tokenizer are not
   part of v2.
6. **Convert optional Cues/TypeSchema/Reasoning.** `CueRec` (curated corpus
   cues) maps to section 84; `TypeRec` maps to section 102; `Sym`/`Edge`/
   `Rule`/`RuleCond`/`Evidence` can map to sections 96–101 if their symbol
   IDs/edges remain acyclic/valid and all referenced strings/IDs resolve.
   If a mapping is lossy or references dropped sections (state rules,
   ternary rows), omit it and record the omission in
   `Meta` (`migration.dropped = "..."`).
7. **Do not copy** templates, native code/metadata, generative vocab,
   context/transition tables, MTP, ternary blocks, HV/ROP, intent embeddings
   from the old external model, or state rules. Optionally preserve legacy
   intent seeds as an `f32` tensor (rows × 384) referenced from section 103
   only if the exact legacy `EmbRec` layout is decoded and documented as
   legacy data; otherwise omit them.
8. **Write v2 with deterministic ordering**, compute all CRCs, and validate
   with the v2 loader. Spot-check a sample of doc IDs against content and
   BM25 scores against a reference calculation.

### 5.3 Converter acceptance tests

A migrated bank is accepted when:

- The v2 reader opens it in strict/full-validation mode with no warnings.
- Counts (`doc_count`, `term_count`, `posting_count`, pattern/rule counts)
  match the source and are recorded in `inspect`.
- Every document content slice is byte-identical to the converted source
  content, and `content_crc32c` matches.
- Every posting list decodes to sorted, unique doc IDs with `tf >= 1`
  consistent with `doc_freq`/`posting_count`.
- Tokenizer encode/decode round-trips (byte mode) and text encode matches
  the documented normalization/pretokenization vectors.
- If a graph/tensor migration was performed (Path A), numeric conformance
  tests pass within `neural-ir.md` section 8 tolerances and the tokenizer
  fingerprint in `IndexConfig` equals `TokenizerConfig` and metadata.
- No v1/v1.1 magic, native code, templates, or removed dependency
  configuration remains in the output or build.

### 5.4 Rollback and coexistence

- Keep original v1 source files and compiled artifacts tagged outside the
  v2 output path; v2 files use magic `QWBIN2\0\0` and cannot be mistaken for
  v1.
- The v2 runtime can report a clear `legacy_v1` diagnostic if asked to open a
  v1 file, including the migration path; it must not silently fall back to a
  v1 parser (the legacy parser is removed with the rest of the v1 purge).
- During transition, a project may keep a v1 reader binary separately, but no
  v2 source file may depend on it or on the removed external inference
  components listed in section 2.
