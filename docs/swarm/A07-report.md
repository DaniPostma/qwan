# A07 Report — Self-Based Tokenizer

Owner: A07 (Tokenizer). Paths: `src/tokenizer/`, `docs/swarm/A07-report.md`.
No compile/build/test/lint/git commands were run per swarm rules. No external
tokenizer/AI libraries or dependencies are used; C++17 standard library only.
`docs/spec/tokenizer.md` was not present during this pass, so this report is
the authoritative description of the implemented design/API. `qbin-v2.md`
section 7 assigns tokenizer sections 16–19 (kind 3); the exact record layouts
were not yet specified there, so `tokenizer_io` defines a single self-contained
byte section that A10/format can embed or split, as noted below.

## Files

- `tokenizer.hpp` / `tokenizer.cpp`: public `Tokenizer` facade and types.
- `tokenizer_types.hpp`: `TokenizerType`, `TokenType`, `SpecialTokens`,
  `TokenizerConfig`, `Token`, `EncodingResult` (`Document` alias), `ByteSpan`.
- `unicode.hpp` / `unicode.cpp`: UTF-8 decode/encode, coarse classification,
  byte-to-unicode bijection, byte fallback token spelling, stable fallback.
- `vocab_table.hpp` / `vocab_table.cpp`: vocabulary model, dense ids, merges,
  validation, special token binding/remapping.
- `text_utils.hpp` / `text_utils.cpp`: deterministic pre-tokenization and
  special-token scanning/splitting.
- `bpe.hpp` / `bpe.cpp`: byte-level BPE training, encoding, decoding.
- `unigram.hpp` / `unigram.cpp`: unigram LM training (Viterbi EM + pruning),
  Viterbi encoding with byte fallback, decoding.
- `tokenizer_io.hpp` / `tokenizer_io.cpp`: deterministic binary section
  serialization, validation, CRC32C/CRC32.

Namespace: `qwan::tokenizer` (sub-namespaces `unicode`, `text`, `bpe`,
`unigram`, `io`). Include from inside `src/` as `#include "tokenizer/tokenizer.hpp"`
when the build adds `-Isrc`; sources in `src/tokenizer/` use local relative
includes. No `include/qbin/` headers were touched or depended on.

## Public API

### Types

- `enum class TokenizerType { BPE = 0, Unigram = 1 }`
- `enum class TokenType { Normal = 0, Unknown = 1, Control = 2, Byte = 3, UserDefined = 4 }`
- `SpecialTokens`: ids `unk_id/bos_id/eos_id/pad_id/mask_id` and strings
  `unk/bos/eos/pad/mask` (defaults `<unk>`, `<s>`, `</s>`, `<pad>`, `<mask>`).
  Empty string + `id == -1` disables a token; `unk` is always required.
- `TokenizerConfig`: type, special tokens, `vocab_size`, `min_frequency`,
  `max_token_length`, `byte_fallback`, `add_prefix_space`, `lowercase`,
  `use_special_tokens`, `unigram_em_iters`, `unigram_prune_threshold`,
  `unigram_seed_min_freq`, `seed` (deterministic; currently informational).
  `add_prefix_space` and `seed` are serialized/compatibility fields and do not
  alter algorithm behavior in this version.
- `Token { id, text, offset, length, type }`; byte `offset/length` into the
  original input text. `EncodingResult { tokens, ids, original_length,
  finalize(), size(), empty() }`; `using Document = EncodingResult`.

### `Tokenizer`

- Constructors: `Tokenizer()`, `explicit Tokenizer(const TokenizerConfig&)`.
- Training: static `train(corpus, config)`, `train_bpe(corpus, config)`,
  `train_unigram(corpus, config)`; member `train_model(corpus, config)`.
  `corpus` is `std::vector<std::string>`.
- Encoding: `encode(text, add_special_tokens = true)`,
  `encode_ids(text, add_special_tokens = true)`,
  `encode_batch(texts, add_special_tokens = true)` -> `vector<EncodingResult>`.
  When enabled, bos/eos utility control tokens wrap the output if their ids are
  valid. Special-token strings in the text are matched longest-first
  (deterministic tie: smaller id) and emitted as one control token each.
- Decoding: `decode(vector<int32_t>, skip_special_tokens = true)` and
  `decode(EncodingResult, skip_special_tokens = true)`.
- Serialization: `serialize()`, `deserialize(data, size, error*)`,
  `deserialize(ByteSpan, error*)`, static `from_bytes(...)` (throws on error),
  `save(path, error*)`, `load(path, error*)`.
- Vocabulary access: `vocab()` / `vocabulary()` (const and mutable),
  `vocab_size()`, `token_to_id(token)`, `id_to_token(id)` (bool and string
  overloads), `vocabulary_strings()`, `validate(error*)`.
- Introspection/config: `type()`, `config()`, `special_tokens()`,
  `set_special_tokens(st)` (binds/remaps, adds missing entries).

### `VocabTable`

Dense ids `0..size-1`. `entries()` (`VocabEntry { id, token, type, score }`),
`entry(id)`, `token(id)`, `token_type(id)`, `score(id)`, `find(token)`,
`add_token(token, type, score)` (idempotent by string), `set_type`,
`set_score`, `merges()` (`MergeRule { left, right, result, rank }`),
`set_merges`, `add_merge`, `find_merge(left, right, result, rank)`,
`merge_result`, `validate(config, special, error*)`,
`ensure_special_tokens(special)`, `remap_special_tokens(special)`.

`validate` checks dense ids, non-empty unique tokens, finite scores, valid
types, special id/string consistency and uniqueness, dense unique merge ranks,
valid merge endpoint ids, and that each merge result string equals
`left_token + right_token` with a `Normal`/`UserDefined` type.

## Algorithms

### Unicode / byte mapping (`unicode.*`)

- Strict RFC 3629 UTF-8 decoding: invalid bytes/overlong/surrogates/out-of-range
  return `{cp=U+FFFD, bytes=1, valid=false}` so callers advance one byte and
  preserve raw input. Encoding clamps invalid code points to U+FFFD.
- No full NFC tables are bundled (per minimal-dependency requirement).
  `normalize_nfc()` is an explicit byte-preserving identity; callers that need
  canonical composition must normalize upstream. `sanitize_utf8(input, false)`
  returns input unchanged; with `true` invalid bytes become U+FFFD. Byte-level
  BPE and unigram byte fallback preserve arbitrary raw bytes reversibly.
- Coarse classification: Unicode whitespace set, ASCII/Unicode punctuation
  ranges, letters (Latin/Greek/Cyrillic/Hebrew/Arabic/Indic/CJK/Kana/Hangul),
  digits, combining marks as word chars.
- Byte-to-unicode bijection: printable bytes (`33..126`, `161..172`,
  `174..255`) map to themselves; remaining 68 bytes map sequentially to
  U+0100..U+0143 (324 total codepoints). Reverse mapping is table-driven.
- Unigram byte fallback spelling `<0x00>`..`<0xFF>` (case-insensitive parse).

### Pre-tokenization & special protection (`text_utils.*`)

- `pretokenize` splits a non-special segment into deterministic runs of:
  whitespace, punctuation, and other codepoints. Invalid UTF-8 bytes form
  single-byte "other" runs and are never dropped. Optional `lowercase` folds
  ASCII `A-Z` only (byte-length preserving; no Unicode case tables).
- Special-token spans are found by scanning byte positions, matching configured
  special strings (non-empty, valid id), choosing longest match (tie smaller
  id). They are emitted as control tokens at encode and skipped/protected
  during training (`split_non_special`).

### Byte-level BPE (`bpe.*`)

- Init vocab: special tokens in fixed order unk, bos, eos, pad, mask (unk type
  `Unknown`, other specials `Control`, ids 0..4 by default), then 256 byte
  tokens using the byte-to-unicode alphabet (`Byte` type). A special string
  colliding with a single mapped byte char is rejected.
- Training: pre-tokenize non-special corpus segments, count word frequencies
  (map sorted lexicographically), initialize each word as byte token ids.
  Iteratively count adjacent pair frequencies; consider pairs with
  `count >= min_frequency`, result length <= `max_token_length` (0 = no cap),
  and concatenated token not already in vocab. Choose highest count with
  deterministic tie-break: left token string, right token string, then ids
  (lexicographic). Append merge rule `(left, right, result, rank)` with rank =
  current merge count, add result token `Normal`, apply merge left-to-right to
  all words. Stop at `vocab_size` or no eligible pair.
- Encoding: pre-tokenize (same as training), map each byte of a chunk to its
  byte token id (fallback unk if absent), then repeatedly find the adjacent
  pair with smallest merge rank (tie: leftmost occurrence), merge all
  non-overlapping occurrences left-to-right, and repeat until no merge applies.
  Token byte length is UTF-8 codepoint count of the mapped string (one mapped
  codepoint per original byte). Offsets accumulate from chunk base offset.
- Decoding: control/unknown skipped if requested (or emitted as their token
  string if not skipped); byte/normal/user-defined tokens are converted from
  mapped codepoints back to bytes, with raw token fallback if a token contains
  unmapped characters.

### Unigram LM (`unigram.*`)

- Init vocab: special tokens then 256 `<0xNN>` byte fallback tokens (`Byte`).
- Training: pre-tokenize corpus chunks (special spans protected), count chunk
  frequencies. Seed candidate substrings at UTF-8 codepoint boundaries up to
  `max_token_length` bytes with total frequency >= `unigram_seed_min_freq`,
  excluding existing tokens/specials; sort by count descending then token
  lexicographic; cap seeds at `min(max(4*capacity, 4096), 200000)` where
  `capacity = max(0, vocab_size - base_size)`. Initial log-prob from seed count
  distribution. Add seeds as `Normal`.
- EM/Viterbi: for `max(1, unigram_em_iters)` iterations, build a byte trie of
  `Normal`/`UserDefined` tokens, run Viterbi segmentation on each chunk with
  current log scores (unknown/normal transitions plus per-byte fallback
  transition at score `min_normal_score - 10` for uncovered/invalid bytes), then
  M-step sets each normal score to `log(weighted_count / total)`, unused tokens
  to `-1000`.
- Pruning/finalization: keep normal tokens with `exp(score) >=
  unigram_prune_threshold` and positive probability; if over capacity, sort by
  probability descending then token asc and truncate; restore original id
  order; rebuild a fresh deterministic vocab with specials, byte fallback
  tokens, and kept normal tokens with normalized log-prob `log(p / total_p)`.
  Byte token score = `min_kept_score - 10`, unk score = `min_kept_score - 20`
  (if no normal token is kept, `min_kept_score` defaults to `-1.0`, giving
  byte `-11` and unk `-21`). Pruned tokens are removed from the vocabulary.
  Final special ids are remapped.
- Encoding: non-special segments are segmented by Viterbi over a byte trie of
  normal/user-defined tokens; transitions consume matched token byte length, or
  1 byte via byte fallback/unk. Tie-break at equal DP score: smaller previous
  position (longer token), then smaller token id. Backtracking yields exact
  token byte offsets/lengths; no match still yields per-byte fallback.
- Decoding: control/unknown skipped when requested; `Byte` tokens parse
  `<0xNN>` to a raw byte; normal/user-defined tokens append their UTF-8 string.

### Determinism

All iteration over frequency tables uses `std::map` or explicitly sorted
vectors with full tie-breakers; no hash-table ordering affects ids, merges,
scores, or serialized bytes. No randomness/time is used. Same inputs/config
produce byte-identical serialized sections.

## Binary section layout (`tokenizer_io.*`)

Little-endian fixed-width fields, no padding, single self-contained blob.
Magic `"QWATOK1\0"` (8 bytes). Header is 128 bytes:

| off | size | field |
|---:|---:|---|
| 0 | 8 | magic `QWATOK1\0` |
| 8 | 2 | version major = 1 |
| 10 | 2 | version minor = 0 |
| 12 | 4 | header_size = 128 |
| 16 | 4 | tokenizer_type (0 BPE, 1 Unigram) |
| 20 | 4 | flags: bit0 byte_fallback, bit1 add_prefix_space, bit2 lowercase, bit3 use_special_tokens |
| 24 | 4 | vocab_size (count) |
| 28 | 4 | merge_count |
| 32 | 4 | special_count = 5 |
| 36 | 4 | reserved0 = 0 |
| 40 | 4 | vocab_offset = 128 |
| 44 | 4 | vocab_bytes |
| 48 | 4 | merges_offset |
| 52 | 4 | merges_bytes = merge_count * 16 |
| 56 | 4 | specials_offset |
| 60 | 4 | specials_bytes |
| 64 | 4 | config.vocab_size |
| 68 | 4 | config.min_frequency |
| 72 | 4 | config.max_token_length |
| 76 | 4 | config.unigram_em_iters |
| 80 | 8 | config.unigram_prune_threshold (IEEE f64 bits) |
| 88 | 4 | config.unigram_seed_min_freq |
| 92 | 4 | reserved1 = 0 |
| 96 | 8 | config.seed |
| 104 | 8 | reserved2 = 0 |
| 112 | 8 | reserved3 = 0 |
| 120 | 4 | header_crc32c (CRC32C over bytes 0..127 with bytes 120..123 zeroed) |
| 124 | 4 | payload_crc32c (CRC32C over bytes 128..end) |

Payload sections are contiguous in order: vocab at 128, merges after,
specials last; offsets/sizes must equal exact computed values and `size == end`.

- Vocab records (id implicit dense order): `u32 token_len`, `bytes token`,
  `u8 token_type`, `f64 score`.
- Merge records (16 bytes): `u32 left`, `u32 right`, `u32 result`, `u32 rank`.
- Special records (5 fixed in order unk,bos,eos,pad,mask): `i32 id` (two's
  complement LE), `u32 string_len`, `bytes string`.

CRC32C uses Castagnoli reflected poly `0x82F63B78`, init/final XOR
`0xFFFFFFFF` (matches qbin-v2 spec section 5.1; test vector `"123456789"` =
`0xE3069283`). CRC32 IEEE is also exposed (`0xEDB88320`; test vector
`0xCBF43926`). Decoder rejects bad magic/version/header size/reserved nonzero/
unknown flags/offsets/size mismatch/CRC mismatch/truncation/overflow, duplicate
or empty token strings, non-finite scores, invalid types/merges/specials, and
finally runs `VocabTable::validate`. `ByteSpan` overloads avoid pointer+size
ambiguity.

## Integration notes

- **A08 (compiler frontend):** consume dataset text and build a
  `TokenizerConfig` (type, vocab_size, min_frequency, special tokens), call
  `Tokenizer::train(corpus, config)` or `train_bpe`/`train_unigram`; use
  `encode` for training/IR sample tokenization, `encode_ids` for id streams,
  `decode` for roundtrip. Add `-Isrc` (or include via relative path) to access
  `tokenizer/tokenizer.hpp`; public forwarding header in `include/qbin/` is
  intentionally not created by A07 per path ownership.
- **A10 (compiler backend):** obtain `std::vector<uint8_t> blob =
  tokenizer.serialize()` and embed it in the `.qbin` tokenizer section group
  (kind 3, IDs 16–19). Since `qbin-v2.md` currently names those sections but
  does not define their record layouts, storing this self-contained blob as the
  payload of section 16 (TokenizerConfig) / an extension while keeping sections
  16–19 consistent with the final spec is recommended; alternatively split
  fields into future spec-defined 16/17/18/19 records. Blob is deterministic; no
  host pointers/endianness. Set qbin `feature_bits` bit 2 (Tokenizer) and the
  section CRC32C/CRC32 via A02/A03 over the blob bytes. The blob already has its
  own header CRC, payload CRC, magic, version, bounds and vocab validation.
- **A15 (training):** use `encode_batch` for deterministic token id streams and
  `EncodingResult.original_length` for lengths/padding masks; use
  `decode(ids, true)` to verify text roundtrip (by default bos/eos/control are
  skipped). For drift-free reloads, call `save`/`load` or
  `serialize`/`from_bytes`; training loop should treat special ids from
  `special_tokens()` (unk/bos/eos/pad/mask) as model boundary ids. Unigram
  supports byte fallback for arbitrary bytes; BPE supports all 256 bytes by
  construction. `min_frequency`/`vocab_size` should account for base specials +
  256 byte tokens (effective vocab may exceed a very small `vocab_size`).
- **A02/A14:** `tokenizer_io` intentionally does not include A02 headers and
  uses local LE helpers + CRC32C/CRC32 with test-vector parity to qbin-v2 spec
  section 5. When A01 defines exact `TokenizerConfig`/`TokenizerVocabRec`/
  `TokenizerMergeRec`/`TokenizerScoreRec` layouts for sections 16–19, A10 can
  map these in-memory structures (`TokenizerConfig`, `VocabTable::entries()`,
  `merges()`) directly instead of the blob.

## Verification status

Per swarm rules no compile, build, run, test, check, lint, or git command was
executed. Verification was limited to source inspection and consistency
review while writing.
