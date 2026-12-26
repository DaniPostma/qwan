# A04 Report — Qbin Index Layer

## Scope and files

Owned path: `src/qbin/index/` (plus this report). C++17 standard library only;
no third-party or external AI/runtime dependencies; no edits outside owned
paths. Per swarm rules no compile, build, run, test, check, lint, or git command
was executed.

| File | Contents |
|---|---|
| `types.hpp` | `DocId`/`TermId` (`u32`), `Posting`, `SkipEntry`, `TermInfo`, `DocRec`, `DocIdEntry`, `BM25Stats`, `IndexHeader`, `DocIdMapHeader`, `Document`, `IndexErrorCode`, `IndexError`, `IndexException`. |
| `analyzer.hpp` | Pluggable `Analyzer` callback (`void(std::string_view, const TokenSink&)`), `AnalyzerConfig` flags (`lowercase`, `ascii_fold`), default `make_analyzer`, `analyze_to_vector`, `tokenize_query`. |
| `codec.hpp/.cpp` | Little-endian scalar helpers, checked arithmetic, CRC32C/CRC32, canonical LEB128 `uvarint`/ZigZag `ivarint`, posting block encode/decode, skip record encode/decode. |
| `inverted_index.hpp/.cpp` | `InvertedIndex`, `PostingCursor`; compressed postings, skip metadata, term dictionary, doc-id map, document content/metadata blob, prefix enumeration, intersection via skip jumps. |
| `bm25.hpp/.cpp` | `BM25Config`, `QueryTerm`, `SearchHit`, `TermContribution`, `ScoreBreakdown`, `BM25` search/explain with top-k heap. |
| `index_io.hpp/.cpp` | Self-contained payload serialize/load/validate, file and qbin view load, `build_index_bytes_from_raw`. |

## Public API summary

### Analyzer (decoupled from A07)

- `AnalyzerConfig { bool lowercase = true; bool ascii_fold = true; }`
- `using Analyzer = std::function<void(std::string_view, const TokenSink&)>`
- `make_analyzer(cfg)` produces a deterministic byte-oriented analyzer:
  - ASCII alphanumerics are token characters; other ASCII bytes separate.
  - `lowercase` folds ASCII `A-Z`.
  - `ascii_fold` maps common Latin-1 UTF-8 letters (U+00C0..U+00FF) to ASCII
    base letters (`é -> e`, `ß -> ss`, `Æ -> ae`, etc.); `×`/`÷` separate;
    unmapped valid UTF-8 scalars are preserved; invalid UTF-8 bytes separate.
- Callers (A07/A10) may instead pass their own `Analyzer` to
  `InvertedIndex::build_from_documents` by using the lower-level builders, or
  align A07 tokenization with these flags. The index stores only the two flag
  bits in its header, so an externally supplied analyzer can be used for build
  while queries use `BM25::search_terms` with pre-analyzed terms or the caller
  can pre-tokenize documents. `BM25::parse_query(query, AnalyzerConfig)` uses
  the default analyzer; `search_terms` bypasses analysis entirely.

### InvertedIndex

- `build_from_documents(vector<Document>, AnalyzerConfig = {})` /
  `build_from_raw(...)`:
  - Internal doc ids are `0..n-1` in input order.
  - Rejects empty or duplicate external ids; document lengths are token counts.
  - Terms are sorted byte-lexicographically; term id = position in that order
    (`0..term_count-1`), deterministic across builds.
  - Posting lists are delta-varint compressed with blocks of up to 128 postings
    and one `SkipEntry` per block.
  - Computes `doc_freq`, `total_terms`, `avgdl`, per-document content CRC32C.
- `lookup(string_view)` -> `const TermInfo*` (binary search, no allocation).
- `term_info(TermId)`, `term_string(TermId)`, `doc_freq(TermId)`.
- `decode_postings(TermId|string_view)` -> `vector<Posting>`;
  `for_each_posting(term, fn)` streams via `PostingCursor`.
- `skip_entries(TermId, count&)` exposes block skip records.
- `posting_cursor(term|TermId)`; `PostingCursor::next()`, `PostingCursor::seek(doc)`
  (binary search over skip `last_doc_id` then in-block scan).
- `intersect(term_ids)` intersects posting lists using cursor seeks (skip jumps).
- `terms_with_prefix(prefix, max_results=64)` for prefix expansion.
- `doc_length`, `external_id`, `document_content`, `document_metadata`,
  `fetch_document`, `internal_id_for(external_id)` (binary search over sorted
  doc-id map), `doc_count`, `term_count`, `block_count`, `total_terms`, `avgdl`,
  `bm25_stats`, `analyzer_config`.
- Raw accessors for serialization/tests: `doc_records`, `content_blob`,
  `term_string_blob`, `terms`, `skips`, `doc_map`, `postings_bytes`.
- Phrase queries are not implemented because the v2 postings store term
  frequencies only (no positions). Prefix lookup is provided instead.

### BM25

- `BM25Config { k1=1.2, b=0.75, use_query_tf=true }`; constructor validates
  finite `k1 >= 0`, `b in [0,1]`.
- `idf(df) = log(1 + (N - df + 0.5) / (df + 0.5))` (0 when `df == 0` or empty).
- `term_score(tf, dl, df) = idf(df) * tf*(k1+1) / (tf + k1*(1-b+b*dl/avgdl))`.
- `parse_query(query)` (static with `AnalyzerConfig`, or member using index
  config) returns byte-lexicographically sorted `QueryTerm{term, qtf}`.
- `search(query, top_k=10)` / `search_terms(vector<string>, top_k)` /
  `search_query(vector<QueryTerm>, top_k)`:
  - OR over query terms; duplicate query terms weight contributions by `qtf`
    when `use_query_tf` is enabled (otherwise weight 1).
  - Unknown terms are skipped.
  - Scores accumulated per doc, then a bounded min-heap of size `top_k` keeps
    the best hits. `HitBetter` orders score descending, then internal doc id
    ascending; this total order gives deterministic results independent of hash
    map iteration order.
- `explain(query, top_k)` returns ordered `ScoreBreakdown`s;
  `explain_document(doc_id, query)` returns `total`, `external_id`, and
  per-term `TermContribution` (`tf`, `doc_freq`, `doc_len`, `idf`,
  `bm25_score`, `query_weight`, `contribution`). Explain uses `PostingCursor::seek`
  to jump to the document via skip metadata.

## Codec details

- Canonical unsigned LEB128: 7 bits/byte, shortest form; rejects >10 bytes,
  overlong trailing zero, 10th byte != 1, and overflow.
- ZigZag signed varint implemented per qbin-v2 section 8.
- CRC32C reflected polynomial `0x82F63B78`; CRC32 IEEE `0xEDB88320`.
  Test vectors targeted per spec: CRC32C("123456789") = `0xE3069283`,
  CRC32("123456789") = `0xCBF43926` (computed by table lookup at runtime).
- Posting block (also stored verbatim in memory and in the serialized payload):
  - 16-byte header: `last_doc_id u32`, `count u16`, `reserved u16=0`,
    `payload_bytes u32`, `payload_crc32c u32`.
  - Payload: for each posting `[doc_delta uvarint][term_freq uvarint]`; first
    delta = doc id, later delta = `doc_id - prev_doc_id - 1` (strictly ascending
    doc ids); term frequencies must be `>= 1`.
  - Decoder rejects non-canonical varints, overflow, zero tf, out-of-order doc
    ids, count mismatch, trailing bytes, header `last_doc_id` mismatch, and
    optional CRC mismatch.
- Skip record (24 bytes): `term_id u32`, `block_index u32`, `last_doc_id u32`,
  `prefix_count u32`, `postings_off u64` (offset relative to postings blob).

## Serialized "index" section layout (assumed; spec pending)

`docs/spec/qbin-v2.md` currently ends at section 9 with an append marker and
defines section IDs 64–70 (`IndexConfig`, `IndexDocs`, `IndexDocContent`,
`IndexTerms`, `IndexPostings`, `IndexSkip`, `IndexDocMap`) without byte-level
record layouts. `include/qbin/` and `src/qbin/io/` were also empty at
implementation time. This layer therefore defines one self-contained payload
that maps 1:1 onto those logical sections, with its own magic/version/checksums
so it can be embedded as the qbin Index section group or stored as a single
blob. Assumption: A02/A03/A20 can either wrap this whole payload as the index
section payload or split the sub-tables using the offsets below.

All fields little-endian, no implicit padding. Payload = 128-byte header followed
by the sub-tables in this exact order:

| Order | Logical section | Size | Record layout |
|---:|---|---|---|
| 0 | IndexConfig/header | 128 B | table below |
| 1 | IndexDocs | `doc_count * 64` | `DocRec` below |
| 2 | IndexDocContent | `content_bytes` | concatenated external ids, texts, metadata |
| 3 | term strings | `termstr_bytes` | concatenated term bytes (referenced by `TermInfo`) |
| 4 | IndexTerms | `term_count * 32` | `TermInfo` below |
| 5 | IndexPostings | `postings_bytes` | sequence of posting blocks (header+payload) |
| 6 | IndexSkip | `skip_count * 24` | `SkipEntry` below |
| 7 | IndexDocMap | `32 + docmap_count * 32` | `DocIdMapHeader` + `DocIdEntry[]` |

Header (128 bytes) offsets:

| off | size | field |
|---:|---:|---|
| 0 | 8 | magic `"QBIDX2\0\0"` |
| 8 | 2 | `version_major = 2` |
| 10 | 2 | `version_minor = 0` |
| 12 | 4 | `header_size = 128` |
| 16 | 4 | `flags` bit0 lowercase, bit1 ascii_fold; other bits rejected |
| 20 | 4 | `doc_count` |
| 24 | 4 | `term_count` |
| 28 | 4 | `block_count` |
| 32 | 4 | `skip_count` |
| 36 | 4 | `docmap_count` (= `doc_count`) |
| 40 | 8 | reserved0/reserved1 (two u32 zeros) |
| 48 | 8 | `total_terms` (sum of doc lengths) |
| 56 | 8 | `content_bytes` |
| 64 | 8 | `docs_bytes` |
| 72 | 8 | `termstr_bytes` |
| 80 | 8 | `terms_bytes` |
| 88 | 8 | `postings_bytes` |
| 96 | 8 | `skips_bytes` |
| 104 | 8 | `docmap_bytes` |
| 112 | 4 | `payload_crc32c` over bytes `[128, size)` |
| 116 | 4 | `header_crc32c` over 128 header bytes with this field zeroed |
| 120 | 8 | reserved2 (zero) |

Record layouts:

- `DocRec` (64 B): `internal_id u32`, `flags u32=0`, `id_off u64`, `id_len u64`,
  `content_off u64`, `content_len u64`, `meta_off u64`, `meta_len u64`,
  `content_crc32c u32` (over document text bytes), `doc_len u32`.
  All offsets are relative to the document content blob.
- `TermInfo` (32 B): `term_id u32`, `doc_freq u32`, `postings_off u64`,
  `block_start u32`, `block_count u32`, `term_off u32` (into term strings),
  `term_len u32`.
- `DocIdMapHeader` (32 B): magic `"QBDM2\0\0\0"` (8), `entry_count u32`,
  reserved `u32=0`, `entries_bytes u64`, `entries_crc32c u32` (over entries),
  reserved2 `u32=0`.
- `DocIdEntry` (32 B): `internal_id u32`, `id_len u32`, `id_off u64`,
  `content_off u64`, `content_len u64`. Entries sorted strictly ascending by
  external id bytes and form a permutation of all internal doc ids.

Load validation checks: header magic/version/header size/flags, header CRC and
payload CRC, exact size-table arithmetic with overflow checks, sub-table offset
bounds, per-document offsets and content CRCs, `total_terms` consistency,
strictly sorted term dictionary, contiguous skip/postings coverage, each
posting block's CRC/decoding/doc-id bounds/prefix counts, docmap magic/count/CRC,
and docmap consistency/uniqueness/sorted order. Checksum or layout mismatch is a
hard error (`IndexException` or `false` + `IndexError`).

## API usage sketch

```cpp
using namespace qbin::index;

std::vector<Document> docs = {
    {"d1", "The quick brown fox", "path=/docs/1"},
    {"d2", "Quick brown foxes jump", "path=/docs/2"},
};
InvertedIndex idx;
idx.build_from_documents(docs, AnalyzerConfig{true, true});

BM25 scorer(idx);
auto hits = scorer.search("quick fox", 5);
auto breakdowns = scorer.explain("quick fox", 5);
auto postings = idx.decode_postings("quick");
auto matches = idx.intersect({idx.lookup("quick")->term_id,
                              idx.lookup("brown")->term_id});

std::vector<uint8_t> section = serialize_index(idx);
InvertedIndex loaded = load_index_from_bytes(section);          // or file/view
```

## Performance notes

- Memory: in-memory index keeps one encoded postings byte buffer, one skip
  vector (24 B per 128 postings), fixed 64 B doc records, 32 B term records,
  32 B docmap entries, and the raw document blob; text/metadata/id are exposed
  as `string_view` into the blob (no per-document string copies except
  `fetch_document`). Building uses temporary `unordered_map` term frequencies
  per document and doc-list postings; peak memory is O(corpus tokens + index).
- Lookup: term lookup is binary search over sorted term strings O(log T);
  document external-id lookup is binary search over sorted docmap O(log N).
- Decoding: `PostingCursor` streams one block (<=128 postings) at a time; it
  does not allocate a full list unless `decode_postings` is used. `seek` uses
  binary search over skip records to jump blocks. Block CRC is verified on each
  block decode as a defensive check (can be removed later if profiling shows it
  matters on hot query paths).
- BM25 search: O(total postings of matched query terms * block decode) with one
  hash-map accumulator and a bounded `top_k` heap; IDF computed once per query
  term. Deterministic ties by internal doc id.
- Serialization: single allocation and linear copies; load parses and fully
  validates all blocks/CRCs (linear in payload size) and copies sub-tables into
  in-memory structures. A future zero-copy variant could wrap the mmap payload
  and decode blocks directly from the mapped bytes; the codec is already
  pointer/span based.

## Integration notes

- **A10 (compiler backend):** construct `Document{id, text, metadata}` for each
  corpus record, call `InvertedIndex::build_from_documents` (or
  `build_index_bytes_from_raw` for a one-shot section payload), and embed the
  bytes as the Index section payload (or split per sub-table offsets if the
  final spec defines separate section payloads). Section ID group is 64–70,
  kind 6; this payload is already deterministic for identical input order and
  analyzer flags. Default analyzer flags are stored in the payload header.
- **A14 (runtime loader/scheduler):** mmap the qbin file, locate the index
  section, and call `load_from_qbin_view({ptr, size})`. Catch `IndexException`
  and surface `code()`/`what()`; wrap in the loader's validation/error path.
  Query with `BM25(index).search(...)`/`explain(...)`, resolve external ids to
  internal via `internal_id_for`, and retrieve source text/metadata via
  `document_content`/`document_metadata` or `fetch_document`. All returned
  views are valid for the lifetime of the `InvertedIndex`.
- **A02/A03:** no coupling was introduced; if section 64–70 records differ from
  the assumed layouts above, `index_io.cpp` is the single adaptation point
  (sub-table packing/parsing), while `types.hpp` and `codec.hpp` hold the
  record/block definitions. The payload header magic/version and CRC rules can
  be reused as-is.
- **A07:** no hard dependency; analyzer callback/flags can be replaced or
  aligned. If A07 uses a different tokenization, either pass a matching custom
  build analyzer (and query with pre-tokenized terms via `BM25::search_terms`)
  or update `analyzer.hpp`'s default implementation.
- **Checksums:** the payload carries its own CRC32C for header, payload,
  document content, posting blocks, and docmap. The outer qbin section entry
  CRC32C/CRC32 over this payload (A03) remains independent and compatible.

## Open items / assumptions

- qbin-v2 section 64–70 byte layouts were not present in `docs/spec/qbin-v2.md`;
  the self-contained layout above is documented as the A04 assumption.
- No phrase/positional index: posting records carry only term frequency.
- No explicit test run per swarm rules; integration build will be the first
  compile of these files.
