# A30 Report — Run 3: Web Scraping Fetch + Parse Subsystem

Owner: A30. Owned paths written: `src/scrape/fetch/`, `src/scrape/parse/`,
`docs/swarm/A30-report.md`.

This Run 3 report replaces the earlier Run 1/2 A30 Studio report (Studio is not
part of this assignment). No compile, build, run, test, check, lint, or git
command was executed for this pass; verification was limited to file inspection
and manual review. See "Verification limitations" below.

## What shipped

The implementation is dependency-free C++17 (standard library plus POSIX
sockets/poll in the plain TCP transport), under namespace
`qwan::scrape::fetch` (HTTP layer) and `qwan::scrape` (parsing/dedup/quality/
document/pipeline).

### Fetch layer — `src/scrape/fetch/`

| File | Contents |
|------|----------|
| `url.hpp/.cpp` | RFC 3986-style URL parsing/normalization (`Url`, `parse_url`, `normalize_url`, `resolve_url`, `resolve_url_string`), IPv6 bracket and port handling, default ports, dot-segment removal, percent encode/decode, fragment/query stripping. |
| `transport.hpp` | Abstract `Transport` byte stream and pluggable `TlsBackend` interface; `connect_tcp` declaration; `TransportError` classification. |
| `transport_posix.cpp` | Real non-blocking POSIX socket TCP transport using `getaddrinfo`, `socket`, `connect`, and `poll` with connect/IO timeouts; DNS/connect/timeout errors are classified as retryable where appropriate. Contains no TLS implementation. |
| `http.hpp/.cpp` | HTTP/1.1 request serialization (`serialize_http_request`), header lookup helpers, `ContentType` parsing, incremental `HttpResponseParser` supporting status line/headers, 1xx interim responses, Content-Length, chunked transfer coding, close-delimited bodies, header/body size limits, truncation flags, and incomplete-response detection. |
| `fetcher.hpp/.cpp` | `Fetcher` / `FetchOptions` / `FetchResult`. Performs redirect following (scheme checks, HTTPS→HTTP downgrade blocked by default, redirect loop/limit), request timeouts, body/decompressed size limits, gzip/deflate Content-Encoding decoding via the bundled inflater, media-type allow-list, Retry-After parsing, retryability classification (`is_retryable_error`, `retry_delay_ms`), and `FetchErrorCode` categories. HTTPS requires an injected `TlsBackend`; otherwise it fails with `FetchErrorCode::TlsUnavailable` (no fake crypto or handshake). |

### Parse / document layer — `src/scrape/parse/`

| File | Contents |
|------|----------|
| `deflate.hpp/.cpp` | Self-contained RFC 1951 raw DEFLATE decoder (stored, fixed Huffman, dynamic Huffman, puff-style canonical decoding), plus RFC 1950 zlib and RFC 1952 gzip wrappers with optional CRC/length checks and bounded output (`raw_inflate`, `zlib_inflate`, `gzip_inflate`). Used by HTTP content decoding, PDF Flate streams, and DOCX ZIP entries. |
| `encoding.hpp/.cpp` | BOM detection, HTTP charset hint handling, HTML/XML meta charset sniffing, UTF-8 validation/sanitization (`U+FFFD` replacement), conversion from UTF-16LE/BE and UTF-32LE/BE, windows-1252/latin1/us-ascii compatibility, unsupported-label fallback reporting (`DecodedText`). |
| `html.hpp/.cpp` | Tolerant tokenizer/tree-lite HTML parser with depth/node caps, HTML entity decoding (named + numeric), script/style/template removal, title/meta/canonical/language/site-name extraction, heading/link extraction with URL resolution, boilerplate stripping, hidden/negative-class handling, and main-content heuristics (`HtmlParseResult`, `parse_html`, `html_fragment_to_text`, `normalize_html_text`). |
| `pdf.hpp/.cpp` | Safe PDF text extractor: object scanner, PDF value parser (dict/array/name/string/number/ref), stream filters FlateDecode/ASCIIHexDecode/ASCII85Decode/RunLengthDecode, PNG/TIFF predictors, `/ObjStm` object stream expansion, page-tree traversal with inherited resources, ToUnicode CMap handling, content text extraction (`Tj`, `TJ`, `'`, `"`, text/font/positioning operators), metadata extraction, encryption detection, and a fallback text scan. Encrypted/unsupported filter cases return clean errors/warnings instead of guessing. |
| `docx.hpp/.cpp` | Safe DOCX (OOXML) extractor: direct ZIP central-directory/local-header parsing for stored and raw-DEFLATE entries, CRC32 verification, entry-count/uncompressed-size limits, ZIP64/encryption rejection, WordprocessingML text extraction (paragraphs/tabs/breaks/entities), footnotes optional, headers/footers optional, core-properties title/author/created/modified. |
| `extract.hpp/.cpp` | `DocumentFormat` detection (magic bytes, content type, URL extension, HTML/text sniffing) and dispatch to HTML/PDF/DOCX/plain-text extraction; returns `ExtractedContent` with text, metadata, links, headings, encoding details, warnings, truncation flags. |
| `dedup.hpp/.cpp` | Self-contained SHA-256 (FIPS 180-4) hex hashing; normalized-text hashing; tokenization (ASCII alphanumeric + UTF-8 non-Latin runs); 3-word-shingle MinHash with LSH banding; 64-bit SimHash; `Deduplicator` combining exact raw/normalized matches with near-duplicate candidate verification (`jaccard_threshold`, SimHash Hamming threshold). Returns `DedupDecision` (exact/normalized/near, matched id, similarity). |
| `quality.hpp/.cpp` | Heuristic quality scorer producing a 0..1 `QualityReport` with explicit components (length, lexical diversity, sentence structure, character balance, repetition, metadata/structure), metrics, penalties and notes: thin/empty pages, link density, all-caps, control/replacement characters, low diversity, repetition, missing title, etc. Configurable `QualityConfig` and pass threshold. |
| `document.hpp/.cpp` | `StructuredDocument`, `DocumentChunk`, `ChunkOptions`; sentence/paragraph/word-boundary-aware UTF-8-safe chunking with overlap and min non-final size; fingerprint/quality fields; deterministic JSON/JSONL serialization (`document_to_json`, `document_to_jsonl`, `documents_to_jsonl`) and legacy flat corpus JSON (`document_to_legacy_json`). |
| `pipeline.hpp/.cpp` | `ScrapePipeline` integrating `Fetcher` → `extract_content` → `score_quality` → `Deduplicator` → `StructuredDocument`. Provides `run(url)` and offline `process_bytes(...)` (with optional dedup indexing), returning `PipelineResult` with fetch/extraction/quality/dedup status and kept flag. |

## Public APIs (entry points)

- Fetch: `fetch::Fetcher::fetch(url)` / `get(url)`;
  `fetch::parse_url`, `fetch::normalize_url`, `fetch::resolve_url`;
  `fetch::connect_tcp`; inject a `fetch::TlsBackend` to enable HTTPS.
- Parsing: `qwan::scrape::detect_format`, `extract_content`; lower-level
  `parse_html`, `extract_pdf_text`, `extract_docx_text`, `decode_bytes`,
  `raw_inflate`/`zlib_inflate`/`gzip_inflate`.
- Dedup: `compute_fingerprint`, `sha256_hex`, `normalize_text_for_hash`,
  `Deduplicator::{check, check_text, add, add_text, clear}`.
- Quality: `score_quality(text, context, config)`.
- Documents: `chunk_text`, `finalize_document`, `document_to_json`,
  `document_to_jsonl`, `documents_to_jsonl`, `document_to_legacy_json`.
- Pipeline: `ScrapePipeline::{run, process_bytes}`, with `deduplicator()`,
  `reset_dedup()`, `set_config()`.

## Supported formats and limits (defaults)

- **Formats:** HTML/XHTML, PDF (uncompressed, Flate, ASCIIHex, ASCII85,
  RunLength; object streams; ToUnicode; encrypted PDFs detected and rejected),
  DOCX (stored + DEFLATE ZIP entries, CRC validated), plain text/UTF-8-decoded
  textual payloads. Unsupported/binary content types fail extraction cleanly.
- **Encodings:** UTF-8, UTF-16LE/BE, UTF-32LE/BE, windows-1252/latin1/us-ascii;
  BOM > HTTP charset > HTML/XML meta > UTF-8 validation > fallback.
- **Fetch defaults:** connect timeout 10s, IO timeout 15s, total 30s; max 5
  redirects; max header bytes 64 KiB / 256 headers; max response body 8 MiB;
  max decompressed body 16 MiB; oversize body/decompressed truncation enabled by
  default (configurable).
- **HTML defaults:** 200,000 nodes, depth 256, 2,000 links; script/style
  stripped; main-content text selected with full stripped text also retained.
- **PDF defaults:** max input 64 MiB, max stream 16 MiB, max total decompressed
  64 MiB, max output 4M chars, 200,000 objects, 10,000 pages.
- **DOCX defaults:** 2,048 entries, 32 MiB per entry, 64 MiB total
  uncompressed, 4M text chars; ZIP64 and encrypted entries rejected.
- **Plain text:** up to 4M chars by default.
- **Chunking defaults:** 1,200 chars max, 80 min, 120 overlap, UTF-8 safe,
  prefers paragraph/sentence/word boundaries.
- **Dedup defaults:** 3-word shingles, 32 MinHash hashes, 8 LSH bands × 4 rows
  (clamped to hash count), Jaccard ≥ 0.82, SimHash similarity ≥ 0.88; exact
  SHA-256 and normalized SHA-256 matches always checked.
- **Quality defaults:** pass threshold 0.45, min 120 chars / 20 words, max link
  density 0.45, min alpha ratio 0.35, max replacement ratio 0.02, min lexical
  diversity 0.20, repetition limit 0.35, max uppercase ratio 0.60.

## A31 integration notes

- `document_to_json` emits schema `qwan.scrape.document.v1` with
  stable fields: `id`, `title`, `description`, `author`, `language`, `format`,
  `url`/`requested_url`/`final_url`/`canonical_url`/`source_url`, `category`
  (host), `text`, `context` (alias of `text`), optional `full_text`,
  `metadata`, `headings`, `links`, `encoding*`, `char_count`, `word_count`,
  `fingerprint` (`content_sha256`, `text_sha256`, `normalized_sha256`,
  `simhash`, `simhash_hex`, `minhash`), `quality` (score/pass/components/
  penalties/metrics), and `chunks` (index/id/start_char/end_char/char_count/
  word_count/sha256/text).
- `document_to_legacy_json` also produces the existing flat corpus shape:
  `kind`, `title`, `question`, `answer`, `context`, `category`, `source`,
  `language`.
- `ScrapePipeline::process_bytes(...)` lets A31 feed already-fetched bytes
  (e.g. from its own queue/fetcher) and produces the same structured document
  without network access. `PipelineResult::kept` is true only when extraction
  succeeded, quality passed, and the document is not a duplicate; duplicates
  report `duplicate`, `dedup.reason`, `dedup.matched_id`, `dedup.similarity`.
- The pipeline's dedup index is in-memory per `ScrapePipeline` instance; A31
  can reuse one instance across a crawl or supply its own index using
  `compute_fingerprint`/`Deduplicator` directly.

## Build integration

No CMake/Makefile/build files may be modified in this scope, so these new
translation units are not yet wired into the project build. Expected compile
sources:

```
src/scrape/fetch/url.cpp
src/scrape/fetch/transport_posix.cpp
src/scrape/fetch/http.cpp
src/scrape/fetch/fetcher.cpp
src/scrape/parse/deflate.cpp
src/scrape/parse/encoding.cpp
src/scrape/parse/html.cpp
src/scrape/parse/pdf.cpp
src/scrape/parse/docx.cpp
src/scrape/parse/extract.cpp
src/scrape/parse/dedup.cpp
src/scrape/parse/quality.cpp
src/scrape/parse/document.cpp
src/scrape/parse/pipeline.cpp
```

Dependencies are C++17 standard library plus POSIX networking headers used by
`transport_posix.cpp` (`sys/socket.h`, `netdb.h`, `poll.h`, etc.). On non-POSIX
targets only `transport_posix.cpp` needs replacement behind the `Transport`
interface.

## Verification limitations and known caveats

- Per task hard rules, nothing was compiled, executed, or tested and no linter
  or build system was run. All files are hand-written and manually reviewed;
  compile/link correctness is therefore unverified.
- The fetch layer was not exercised against real servers. HTTPS behavior
  depends on an external `TlsBackend` implementation that is not included; TLS
  certificate validation is the backend's responsibility.
- PDF/DOCX/HTML parsers target common real-world structures and use tolerant
  fallbacks, but edge cases (unusual PDF fonts/encodings, malformed ZIP
  structures, pathological HTML nesting) may still produce partial or missing
  text; such cases surface warnings/errors rather than throwing.
- Encoding conversion covers the listed single-byte and UTF families only; other
  legacy multibyte encodings fall back to UTF-8/windows-1252 and flag
  `encoding_fallback` rather than claiming full support.
- Heuristic main-content extraction, quality scoring, and near-duplicate
  thresholds are tunable defaults, not learned models; adjust `ExtractOptions`,
  `QualityConfig`, and `DedupConfig` for a corpus.
- Known minor implementation review points: the PDF text cleanup path may leave
  an incomplete UTF-8 sequence when truncating exactly at a multi-byte
  character boundary; unused helper variables exist in a few parse routines.
  These should be addressed during the first compile/QA pass.
