# QWAN Tokenizer Specification

Status: normative, version 2.0 (tokenizer schema version 1).
Audience: A07 (tokenizer), A08 (compiler frontend), A10 (backend), A15
(train), A14 (runtime loader consumers).

The v2 tokenizer is self-contained: it has no runtime dependency on any
external vocabulary file or inference framework. It is a **byte-level**
tokenizer with a **BPE merge table** and a **unigram score table** over one
shared vocabulary. A file can encode in either deterministic mode; the
default is unigram Viterbi segmentation. Every byte sequence is encodable
because the 256 raw byte tokens are always present.

---

## 1. Vocabulary layout and fixed IDs

Token IDs are dense `0..vocab_size-1` and always laid out as:

| range | count | contents |
|---|---:|---|
| `0..11` | 12 | special tokens (fixed IDs below) |
| `12..267` | 256 | byte tokens; ID `12 + b` represents the single raw byte `b` (`0x00..0xFF`) |
| `268..vocab_size-1` | `V-268` | learned tokens from the BPE merge table |

Special token IDs and literal byte strings:

| id | name | literal UTF-8 bytes |
|---:|---|---|
| 0 | `pad` | `<pad>` |
| 1 | `unk` | `<unk>` |
| 2 | `bos` | `<bos>` |
| 3 | `eos` | `<eos>` |
| 4 | `sep` | `<sep>` |
| 5 | `mask` | `<mask>` |
| 6 | `user` | `<user>` |
| 7 | `assistant` | `<assistant>` |
| 8 | `system` | `<system>` |
| 9 | `tool` | `<tool>` |
| 10 | `think_open` | ` thinking` |
| 11 | `think_close` | `</think>` |

The literal names are part of the format for v2.0 (used for chat framing).
They are ordinary byte strings in the string pool with flags `special` and
`control`; they are matched literally by `parse_special` (not normalized and
not pretokenized).

Additional constraints:

- `vocab_size >= 268` and `vocab_size <= 1,048,576`.
- Byte tokens 12..267 MUST exist even if a particular byte never appears in
  training. Their token byte strings are one raw byte each; `aux = b`.
- Learned token IDs `268..` are assigned in merge-result order: merge rank
  `r` produces token ID `268 + r` only if every merge adds one token. If a
  custom writer supplies merges whose `result` IDs are not `268 + rank`, the
  table must still satisfy: `result >= 268`, `left < result`, `right <
  result`, each learned token string equals `bytes(left) + bytes(right)`,
  and IDs are dense through `vocab_size-1`. The trainer always uses `result
  = 268 + rank`.
- Learned token byte length is `1..max_token_len` (default 100, hard limit
  4096), non-empty, and all token byte strings across the vocabulary are
  distinct. A learned token MUST NOT duplicate a byte token, a special
  literal, or another learned token.
- Merge records are ordered by rank `0..merge_count-1`; no duplicate
  `(left, right)` pairs, and `left`/`right` must be existing IDs smaller than
  `result`. Merge count can be 0 if no merges were learned.
- `unk_id = 1`, `bos_id = 2`, `eos_id = 3`, `pad_id = 0`, `special_count =
  12`, `norm_version = 1`, `pretok_version = 1` are fixed in v2.0.
- `max_token_len` is stored in `TokenizerConfig` and used to reject
  oversized learned tokens at validation.

---

## 2. Unicode and normalization policy

Version 1 (`norm_version = 1`, `NORMALIZE_NFKC` flag) defines normalization
for text input. Normalization is applied to non-special input spans only;
special tokens are matched on raw bytes before normalization.

Policy `nfkc_v1`:

1. **Decode UTF-8.** Input must be valid UTF-8 for text encoding. Ill-formed
   byte sequences are replaced by U+FFFD using the Unicode maximal-subpart
   rule (each maximal ill-formed subsequence becomes one U+FFFD; do not
   collapse adjacent valid bytes). This is the only lossy step before
   tokenization. (Raw-byte encoding mode, section 4.3, bypasses
   normalization and UTF-8 decoding.)
2. **Newlines.** Map U+000D U+000A (`CRLF`) and lone U+000D (`CR`) to U+000A
   (`LF`) before normalization. This prevents platform-dependent token
   streams.
3. **Unicode normalization form NFKC** using Unicode 15.0 data (or a later
   version only if `norm_version` is bumped; the compiler records the table
   version in metadata). Compatibility decomposition followed by canonical
   composition; no case folding, no diacritic stripping, no whitespace
   collapsing beyond what NFKC itself performs.
4. Do not lower-case or upper-case in the tokenizer. Casing is data-driven
   and must be learned as part of tokens.
5. Output of normalization is a sequence of Unicode scalar values encoded as
   UTF-8. Unpaired surrogates cannot appear (they were replaced during
   decoding).

The trainer applies the exact same policy (`nfkc_v1`) to training text before
pretokenization and vocabulary learning. `tokenizer.md` is the authority for
the normalization pipeline; implementations should bundle their own Unicode
tables with a recorded version string/fingerprint in `Meta`
(`tokenizer.unicode_version`). Different table versions produce different
token IDs and MUST NOT share a `norm_version`.

**Pretokenizer version 1.** Over the normalized Unicode scalar sequence,
classify each scalar:

- **Word class `W`**: General Category `L*` (letter), `M*` (mark), `N*`
  (number), or `Pc` (connector punctuation, includes `_`).
- **Space class `S`**: General Category `Z*` (separator), plus U+0009,
  U+000A, U+000B, U+000C, U+000D.
- **Other class `O`**: everything else (punctuation, symbols, emoji, etc.).

Split the normalized sequence into maximal contiguous runs of `W` or `S`,
and each `O` scalar as its own piece. Pieces are emitted in order, losslessly
(concatenating their UTF-8 bytes recovers the normalized text). Tokenization
never crosses a piece boundary. This pretokenizer version is stored as
`pretok_version = 1`; changing the classification requires a new version.

Normalization is not invertible (NFKC and newline mapping lose information).
`decode` returns the byte strings of tokens; it does not reverse
normalization. Callers needing byte-exact round-trip must use raw-byte mode.

---

## 3. Tokenization algorithms

### 3.1 Special-token matching

When `parse_special` is enabled (default is stored in `TokenizerConfig` flag
`PARSE_SPECIAL_DEFAULT`; encode callers may override), input is scanned left
to right:

- Registered specials are the 12 special tokens plus any user-defined special
  tokens present in the vocabulary with the `special` flag. Sort them by
  descending byte length, then ascending token ID.
- At each current byte position, find the first sorted special whose literal
  bytes match at that position. Longest match wins; ties cannot occur because
  lengths/IDs are unique.
- A match emits the special token ID directly and skips its bytes. If
  `parse_special` is false, special literals are treated as ordinary text
  (then normalized/pretokenized) and never emitted as special IDs.
- Text between matches is collected into spans, each normalized and
  pretokenized separately. A special match is never split across spans.

User-defined specials (if any are written by tools) must be added to the
vocab table with the special flag and must not collide with fixed literals
or learned token strings.

### 3.2 Byte-level BPE encoding

For each pretokenized piece (UTF-8 bytes `b[0..m)`):

1. Initialize the token sequence to the byte tokens `[12 + b[0], ...,
   12 + b[m-1]]`.
2. Repeatedly find the adjacent pair `(t_i, t_{i+1})` that appears in the
   merge table with the smallest rank. If no pair is present, stop.
3. Merge all non-overlapping occurrences of that pair in one left-to-right
   scan, replacing it with the merge's result token ID. (Scanning left to
   right greedily avoids overlapping replacements; if three equal tokens in
   a row and the pair is `(a,a)`, positions 0-1 merge and position 2 remains.)
4. Append the result sequence to the output.

BPE encoding is deterministic and does not use scores. A merged token string
always equals the concatenation of its children, so decoding is lossless at
the byte level.

### 3.3 Unigram Viterbi encoding

Default mode. For each pretokenized piece with bytes `b[0..m)`:

- Candidate tokens are all non-special vocabulary tokens whose byte string
  matches the piece bytes at some position. Byte tokens are single-byte
  candidates; learned tokens are multi-byte candidates; `max_token_len`
  bounds match length. A byte token candidate always exists at each
  position, so a path always exists.
- **Score** of token `t` is `score_q16[t]`, a signed Q16.16 fixed-point
  value representing `log p(t)` quantized as
  `round_half_even(log(p) * 65536)` clamped to `i32`.
- Define a segmentation `T = (t_0, ..., t_{k-1})` of the piece as a sequence
  of tokens whose byte strings concatenate to the piece. Its objective is:
  1. maximize `sum_i score_q16[t_i]` (integer arithmetic, no overflow:
     use `i64`/`i128` or check);
  2. among equal sums, minimize token count `k`;
  3. among equal sum and count, choose the lexicographically smallest token
     ID sequence `(t_0, t_1, ...)` (compare token IDs element by element at
     the first differing index; a shorter sequence cannot tie on count).
- **Dynamic programming**: `best[0]` is the empty sequence. For positions
  `i = 1..m`, consider every candidate token `t` ending at `i` with start
  `j = i - len(t)` and a valid `best[j]`. A candidate path is
  `best[j] + [t]` with sum `score(best[j]) + score_q16[t]`,
  count `count(best[j]) + 1`, and sequence `seq(best[j]) + [t]`. Choose the
  best candidate under the ordering above; ties in sequence comparison are
  broken as defined. `best[m]` is the segmentation.
- Complexity `O(m * max_matches)`; the reference implementation uses a
  trie/automaton over vocabulary bytes to find matches ending at each
  position, but any implementation producing the identical chosen path is
  valid.

Because byte tokens have scores too, a learned token is used only when the
score/count/tie ordering favors it. `score_q16` ordering is exact integer
comparison; no floating-point comparison is used at encode time.

### 3.4 Decoding

Given token IDs `ids`, produce bytes in order:

- `0..11` (special): if `emit_special` (default true for low-level decode,
  callers may skip), append the special literal bytes; otherwise append
  nothing.
- `12..267` (byte): append the single byte `id - 12`.
- `>= 268` (learned): append the token's stored byte string from the string
  pool.

Then, if the caller requests text decode (`decode_utf8 = true`, default for
text APIs), interpret the concatenated bytes as UTF-8 and replace ill-formed
sequences with U+FFFD using maximal-subpart replacement. `decode_bytes`
returns the raw concatenated bytes without UTF-8 repair. Decoding never
reverses normalization and never merges tokens beyond their stored bytes.
Unknown token IDs are an error, not silently skipped. `unk_id` (1) decodes
to U+FFFD in UTF-8 text mode if it ever appears in input IDs; encoders in
v2.0 never emit `unk`.

---

## 4. Encode/decode API semantics

### 4.1 Options

`TokenizerConfig` provides defaults via `flags` bits 4–6
(`PARSE_SPECIAL_DEFAULT`, `ADD_BOS_DEFAULT`, `ADD_EOS_DEFAULT`). Each encode
call may override:

| option | default | meaning |
|---|---|---|
| `parse_special` | config flag 4 | recognize special literals before normalization |
| `add_bos` | config flag 5 | prepend `bos_id` (2) if not already first |
| `add_eos` | config flag 6 | append `eos_id` (3) if not already last |
| `mode` | unigram | `unigram` (Viterbi) or `bpe` (merge table); BPE requires `merge_count > 0` |
| `raw_bytes` | false | bypass normalization/pretokenization/UTF-8 validation; see 4.3 |
| `max_tokens` | unlimited (0) | if > 0, truncate output to at most this many tokens after BOS/EOS decisions (truncate tail) |

`add_bos`/`add_eos` never duplicate a boundary special that is already
present as the first/last emitted token. BOS/EOS are prepended/appended after
segmenting all text/special spans, not inserted into normalization.

### 4.2 Text encode sequence

1. If `raw_bytes` is false: scan specials if `parse_special` is true
   (section 3.1), splitting raw input into special matches and text spans.
2. For each text span: decode UTF-8 with U+FFFD replacement, apply
   normalization policy `nfkc_v1` (section 2), apply pretokenizer v1 to
   obtain pieces, and segment each piece with BPE or unigram per `mode`.
3. Concatenate token IDs in input order. Special matches contribute their
   IDs at their exact positions.
4. Apply `add_bos`/`add_eos` as in 4.1. `add_bos` inserts at the front even
   if the first token is text; it only avoids duplication when the first
   token is already `bos_id`.
5. Apply `max_tokens` truncation if requested. Truncation keeps the first
   `max_tokens` IDs (which may drop the EOS if the limit is reached before
   it; callers that need EOS should reserve space).
6. Empty input yields `[]` unless BOS/EOS options add tokens.

### 4.3 Raw-byte mode

When `raw_bytes = true`:

- No UTF-8 validation, no U+FFFD replacement, no newline mapping, no NFKC,
  and no pretokenizer splitting. Special matching is not performed (raw
  bytes are never interpreted as special literals). The entire byte string
  is one piece.
- Segmentation uses the same BPE or unigram algorithm over the bytes, so
  every byte sequence is representable and decoding recovers the exact
  input bytes.
- `add_bos`/`add_eos` still apply if requested.

This mode is for binary blobs and for callers that need exact round trips.

### 4.4 Determinism requirements

- Same config, tables, options, and input bytes MUST produce the same token
  ID sequence on every platform and build.
- Unigram DP comparisons use exact `i64` (or wider) integer sums, not float.
- BPE merge selection uses the merge rank, not hash-map iteration order.
- Normalization tables are versioned; changing the table changes
  `norm_version` and the tokenizer fingerprint.
- The `TokenizerConfig.vocab_crc32c` covers section 17; a runtime MUST reject
  a tokenizer config whose referenced table is missing or malformed.

---

## 5. Trainer algorithm

The trainer (A07/A15) builds a v2 tokenizer deterministically from a training
corpus and a target vocabulary size `V` (`268 <= V <= 1,048,576`), a merge
count `M` (`0 <= M`, and `268 + M <= V`; typically `M = V - 268`), and
`max_token_len` (default 100).

### 5.1 Corpus preparation

For each training document in input order (the caller defines deterministic
document order):

1. Apply the exact `nfkc_v1` normalization (section 2) to the text.
2. Apply pretokenizer v1 to get pieces.
3. Represent each piece as its UTF-8 bytes; pieces never span document
   boundaries. Empty pieces are skipped.

The corpus is therefore a sequence of byte pieces; the trainer never learns
tokens crossing pretokenizer boundaries. Raw-byte corpora (if the trainer is
invoked in raw mode) treat each document as a single piece without
normalization; that choice is recorded in the tokenizer metadata/training
report, not in the tokenizer tables themselves.

### 5.2 Stage A — byte-level BPE merges

Input: sequence of pieces as byte token ID arrays over fixed IDs `12..267`.

Initial vocabulary: specials `0..11`, bytes `12..267`, `vocab_size = 268`,
`merge_count = 0`.

Repeat while `merge_count < M` and `vocab_size < V`:

1. Count occurrences of every adjacent pair `(left_id, right_id)` over all
   pieces, treating each piece independently (a pair never crosses a piece
   boundary). Count all positions, including overlapping ones, exactly once
   per current adjacency.
2. If no pair has count `>= 2`, stop (no useful merge remains). Otherwise
   select the pair with the largest count.
3. **Deterministic tie-break**: if several pairs have the maximum count,
   choose the lexicographically smallest `(left_id, right_id)` as a pair of
   unsigned integers (smaller `left_id` first, then smaller `right_id`).
   Because token IDs are assigned in discovery order, this is deterministic
   across runs/implementations.
4. Let `new_id = vocab_size`. The new token's byte string is
   `bytes(left) + bytes(right)`. If its length exceeds `max_token_len`,
   skip this pair: remove it from consideration for this round by picking
   the next-best pair `(count, left_id, right_id)` that satisfies the
   length limit; if none qualifies, stop. (Skipped pairs are not merged and
   must not be reconsidered with the same result; simply exclude any pair
   whose concatenated length exceeds the limit for the rest of the round.)
5. Emit merge record `(left, right, result = new_id, rank = merge_count)`.
   Append the new token to the vocabulary, increment `vocab_size` and
   `merge_count`.
6. In every piece, scan left to right and replace every non-overlapping
   occurrence of `(left, right)` with `new_id` (the same deterministic rule
   as BPE encoding in 3.2). Continue to the next iteration with the updated
   pieces.

When the loop ends, `vocab_size = 268 + merge_count`; there are no learned
tokens without merges. Token IDs are exactly `268 + rank`.

### 5.3 Stage B — unigram score estimation

The vocabulary and token byte strings are fixed from stage A. We estimate a
unigram model `p(t)` over non-special tokens and quantize `log p(t)` to
Q16.16.

Initialization:

- Use the BPE encoding (section 3.2) of every training piece under the final
  merge table to obtain initial token counts `c_t`.
- With `Total = sum_t c_t` over non-special tokens and `Vn = vocab_size - 12`
  (all non-special tokens, including bytes), initialize
  `p_t = (c_t + 1.0) / (Total + Vn)` using float64. If `Total == 0`, all
  `p_t = 1.0 / Vn`.
- Initial scores `s_t = log(p_t)` (natural log) in float64.

EM iterations (maximum 16, or until quantized scores stabilize):

1. **E-step**: for every training piece independently, compute the
   posterior expected token counts under the unigram model. The reference
   algorithm is forward-backward over byte positions:
   - `alpha[0] = 1`; for each start position `i`, for each vocabulary token
     `t` matching the piece bytes at `i` (non-special tokens only), add
     `alpha[i] * p_t` to `alpha[i + len(t)]`.
   - `beta[m] = 1`; for `i` from `m-1` down to `0`, for each matching token
     `t` at `i`, add `p_t * beta[i + len(t)]` to `beta[i]`.
   - Normalizer `Z = alpha[m]` (or recompute as sum over paths). For each
     matching token occurrence `(i, t)`, add
     `alpha[i] * p_t * beta[i + len(t)] / Z` to `expected_count[t]`.
   - Iterate pieces in corpus order and tokens in ascending token ID when
     summing, so float64 summation order is fixed.
2. **M-step**: `p_t = (expected_count[t] + alpha) / (sum_u expected_count[u]
   + alpha * Vn)` with smoothing `alpha = 1.0`. Compute `s_t = log(p_t)`.
3. Quantize for convergence check:
   `q_t = clamp(round_half_even(s_t * 65536), -2147483648, 2147483647)`.
   If all `q_t` equal the previous iteration's `q_t`, stop. Otherwise
   continue.

Final stored scores are `score_q16[t] = q_t` for non-special tokens. Special
tokens store `0`. Byte tokens are scored like any other token and also have
the `byte_fallback` flag; their scores come from the same EM (with the
smoothing prior they stay finite and non-zero). The model never assigns
`-inf`, so every segmentation has a finite score. If stage A produced zero
learned tokens, stage B still scores the 256 byte tokens (using the same
algorithm over byte tokens).

The compiled tokenizer stores only the resulting tables (vocab, merges,
scores); training-time expected counts and corpus are not embedded.

### 5.4 Determinism and validation during training

- Corpus order, piece order, float64 operations, and all tie-breaks above
  are normative. Different hardware may differ in the last bits of `log`/
  `exp`/`sum`; to stabilize across platforms the trainer quantizes scores to
  Q16.16 with round-half-even and the reference tests accept stabilization
  when all `q_t` are unchanged, not bitwise-identical float64 intermediates.
  A trainer MAY use its own deterministic math library as long as the
  produced `score_q16` satisfies the semantic intent; if exact cross-build
  reproducibility is required, the compiler reports the tokenizer
  `vocab_crc32c` and training harness compares it.
- Viterbi encoding (3.3) uses only integer scores, so encoding is identical
  once the table is fixed.
- Sanity checks before writing: every token string unique; learned token
  strings match merge compositions; `merge_count == vocab_size - 268`;
  each merge's `left`, `right` < `result`; no empty learned token; all
  lengths <= `max_token_len`; every byte token present; fixed special IDs
  intact; `score_count == vocab_size`; every non-special score finite
  `i32`.
- If the requested `V` is smaller than the number of merges possible from
  the corpus, the loop stops naturally at the corpus limit; the caller sees
  the actual `vocab_size` in the config. It is not an error for
  `vocab_size < V`.

---

## 6. Serialization in `.qbin` v2

The exact byte layouts are in `qbin-v2.md` section 12. Summary:

- **Section 16 `TokenizerConfig`** (64 bytes): magic `"QTOK"`, version 1,
  flags, `vocab_size`, `merge_count`, `score_count == vocab_size`,
  `special_count == 12`, `norm_version == 1`, `pretok_version == 1`,
  fixed IDs, `max_token_len`, `vocab_crc32c` over section 17 bytes.
- **Section 17 `TokenizerVocab`**: `vocab_size` records of 16 bytes:
  `str_id` (string pool ID), `flags` (special/byte/control/user),
  `aux` (byte value for IDs 12..267), reserved zeros. Record index = token ID.
- **Section 18 `TokenizerMerges`**: `merge_count` records of 16 bytes:
  `left`, `right`, `result`, `rank`.
- **Section 19 `TokenizerScores`**: `vocab_size` records of 8 bytes:
  `score_q16` (i32), `flags` (bit0 scored, bit1 byte fallback).

Serialization rules:

1. String pool receives every token byte string (including single-byte
   strings that are not valid UTF-8); string IDs are assigned by sorted byte
   order as required by the string pool spec.
2. Section 17 records are emitted in token-ID order and their CRC is
   computed after the table is complete; `vocab_crc32c` in section 16 is
   the CRC32C of the section 17 payload bytes.
3. Section 16 flags set BYTE_LEVEL and BYTE_FALLBACK; HAS_SCORES always set;
   HAS_MERGES set iff `merge_count > 0`; NORMALIZE_NFKC set for
   `norm_version == 1`; default option flags come from the compile options.
4. `TokenizerConfig.tokenizer_crc` (the fingerprint used by `IndexConfig` and
   model metadata) is the CRC32C of the 64-byte section 16 payload. The
   compiler writes the same value into `IndexConfig.tokenizer_crc` and
   `Meta` key `tokenizer.fingerprint` (as hex string or u64).
5. If a model has an index (sections 64–70), its tokens are produced by this
   tokenizer in the configured default mode; `IndexConfig.tokenizer_crc`
   MUST match section 16. A loader MUST reject a mismatch when both exist.

---

## 7. Worked examples

### 7.1 Byte token IDs

| byte | token ID |
|---:|---:|
| `0x00` | 12 |
| `0x0A` (LF) | 22 |
| `0x20` (space) | 44 |
| `0x41` (`A`) | 77 |
| `0xFF` | 267 |

### 7.2 BPE example

Suppose the merges learned are rank 0: `(120, 123) -> 268` (`"lo"`: byte
`l = 0x6C = 108` has byte token `12 + 108 = 120`; byte `o = 0x6F = 111`
has byte token `12 + 111 = 123`), rank 1: `(116, 113) -> 269` (`"he"`: byte
`h = 104 -> 116`, byte `e = 101 -> 113`), and so on. Encoding the piece
`"hello"` in BPE mode starts with byte IDs `[116, 113, 120, 120, 123]`;
with merges `(116,113)->269` (rank 1) and `(120,123)->268` (rank 0), the BPE
loop first applies rank 0 to positions 2-3 yielding `[116,113,268]`, then
applies rank 1 to positions 0-1 yielding `[269,268]` (`he`, `lo`). If another
merge `(269,268)->270` existed at a higher rank, it would merge last. This
shows why rank order, not string length, governs BPE.

### 7.3 Unigram tie-break example

Piece bytes `"ab"`; vocabulary contains byte tokens `a`, `b` and a learned
token `"ab"` with score `-131072` (`-2.0 * 65536`). Byte scores are `a = -65536`
and `b = -65536`, so the two-byte segmentation sums to `-131072`, and the
one-token segmentation sums to `-131072` as well. Equal score => fewer tokens
wins, so `"ab"` (one token) is chosen regardless of token ID. If a third
candidate had the same score and count with a smaller token ID than `"ab"`,
the lexicographically smaller token-ID sequence would win at the first
difference.

### 7.4 Special token parse

Input `"<user> hi <assistant>"` with `parse_special=true`:

- At offset 0, `<user>` matches special id 6, emitted raw.
- Span `" hi "` is normalized/pretokenized/segmented (space and `h`, `i`,
  space produce whatever the tables dictate).
- `<assistant>` at the end matches special id 7 (longest match check;
  `<assistant>` is longer than no prefix conflict), emitted raw.
- Output = `[6, ...text token ids..., 7]`.

If `add_bos` is true, `2` is prepended; if the input begins with `<bos>` and
`add_bos` is true, no duplicate is added.

### 7.5 Normalization examples

- `"caf\u00E9"` decomposes/recomposes under NFKC and stays composed `é` if
  it is a composed compatibility-equivalent sequence; compatibility forms
  such as full-width `Ａ` (`U+FF21`) become ASCII `A`.
- `"a\r\nb"` becomes bytes for `a\nb` before pretokenization.
- `"a\u200Bb"` (zero-width space U+200B, category `Cf`, class `O`) is split
  as `a`, U+200B, `b` pieces; tokens never span across the zero-width space.

### 7.6 Failure rules

- `vocab_size < 268`, missing byte token, duplicate token bytes, wrong fixed
  special literal, rank not equal to index, merge result not composed of its
  children, score count mismatch, invalid special/byte layout, or a
  `vocab_crc32c`/index fingerprint mismatch are all load diagnostics
  (`bad_tokenizer`). Encoding unknown token IDs is `unknown_token_id`.
  Decoding with `decode_utf8=true` never fails on arbitrary bytes; invalid
  sequences become U+FFFD.

---

## 8. Compatibility notes

- v1 `.qbin` files stored an unrelated generative vocabulary in sections
  27–33 with a different special-ID table (`GEN_BOS=2`, etc.; IDs 0–9) and
  merge ranks in `GenVocabEntry`. Those tables are not the v2 tokenizer and
  are not loaded by v2. A v1-to-v2 migration rebuilds tokenizer sections
  16–19 from the source corpus using the algorithm above; it does not copy
  v1 generative merge records.
- The v2 tokenizer has no dependence on any external model runtime or
  vocabulary format. The only runtime data needed is sections 16–19 plus the
  string pool, all inside the `.qbin`.
- A v2 compile MUST record the tokenizer algorithm/table version in
  `Meta` (`tokenizer.algorithm = "byte_bpe_unigram"`,
  `tokenizer.version = "1"`, `tokenizer.norm = "nfkc_v1"`,
  `tokenizer.pretok = "1"`) so future format revisions can negotiate.

