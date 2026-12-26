# A04 Report — Run 3 KV Cache Engine

## Scope and verification

Owned path: `src/runtime/kvcache/` (plus this report). C++17 standard library
only. No compile, build, run, test, check, lint, or git command was executed
per swarm rules; correctness and byte counts below were verified by code
inspection and analytical formulas.

| File | Contents |
|---|---|
| `types.hpp` / `types.cpp` | `Status`, `StorageFormat` (F32/F16/Int8/Int4), `QuantGranularity` (PerHead/PerGroup), `EvictionPolicy` (LRU/LFU/AttentionAware), `CompressionConfig`, `KvCacheConfig`, `PrefixKey`, `Sequence`, `KvCacheStats`, and `validate_config`. |
| `hash.hpp` / `hash.cpp` | Deterministic FNV-1a + avalanche prefix hashing: `hash_prefix_block(parent, depth, tokens, count, seed)` and `hash_prompt_chain`. |
| `compression.hpp` / `compression.cpp` | `BlockLayout`, `BlockCodec`: f32/f16 (IEEE binary16 conversion), signed symmetric int8/int4 with per-head or per-group f32 scales, int4 nibble packing, and per-(layer, KV, head) truncated-SVD low-rank compression (Gram matrix + deterministic Jacobi eigen solver; basis rows and coefficients both use the configured format/scales). |
| `eviction.hpp` / `eviction.cpp` | `EvictionCandidate`, `select_eviction_victim` for LRU/LFU/AttentionAware with deterministic tie-breaks, `update_attention_ema`. |
| `paged_cache.hpp` / `paged_cache.cpp` | `PagedKvCache`: physical page pool + free list, allocator with eviction, per-sequence block tables, copy-on-write fork/truncate, prefix matching/registration, token append/read, attention hooks, reset, and stats/accounting. |
| `serialization.hpp` / `serialization.cpp` | `KvQbinSection` / `KvQbinSections`, `serialize_qbin_v3`, `deserialize_qbin_v3` for qbin v3 sections 110–113 (record encoding, CRC32C validation, prefix-table restore). |
| `kvcache.hpp` | Umbrella include for all components. |

Namespace: `qwan::runtime::kvcache`. The Run 1 attention `KvCache` in
`src/runtime/attention/` is untouched; this engine is the paged replacement
for scheduler/multi-request use.

---

## Public contracts

### Paged cache (`PagedKvCache`)

- `initialize(cfg)`: validates config, builds `BlockCodec`, allocates a fixed
  metadata pool of `cfg.max_blocks` physical pages (page storage is allocated
  on demand), and initializes the free list. Returns `Status` (never throws
  for allocation failure).
- Sequence lifecycle (cache owns sequence records):
  - `create_sequence(id, out)` (rejects duplicate id),
  - `fork_sequence(parent, child, out)` (copies tokens/block table/hashes,
    increments every shared page refcount; future writes copy-on-write),
  - `release_sequence(id)` (decrements refs; unreferenced prefix-registered
    pages remain cached and evictable; others return to the free list),
  - `find_sequence`, `sequence_ids`.
- `match_prefix(seq_id, prompt_tokens, matched_tokens)`: requires an empty
  sequence; walks full prompt blocks chaining the 64-bit hash with block depth
  and exact token ids; attaches matching cached pages by incrementing refs and
  copying block hashes/tokens. Returns `matched_tokens` as a multiple of
  `block_size`; records hit/miss counters and hit-token accounting.
- `append_token(seq_id, token_id, keys, values)`: `keys`/`values` are
  `[num_layers][num_kv_heads][head_dim]` float32 for one token. Allocates a new
  page at block boundaries, copies shared/cached/partially-overwritten pages
  copy-on-write, encodes directly for fixed quant/f16/f32 modes, or stages
  raw tokens until a low-rank page is full and then compresses. A completed
  block is hashed and registered in the prefix cache (bounded by
  `prefix_cache_capacity` when nonzero).
- `truncate_sequence(seq_id, new_length)`: rollback/speculative rejection;
  decrefs dropped pages, trims tokens/hashes. Truncation inside a page leaves
  the page logically shortened; the next append copies it rather than
  mutating shared/cached data.
- `read_token(seq_id, position, keys_out, values_out)`: decodes one token to
  `[num_layers][num_kv_heads][head_dim]` float32 (from low-rank staging while
  partial, otherwise from the encoded page).
- Page introspection: `block_for_token`, `block_filled`, `block_ref_count`,
  `block_is_cached`.
- Attention hooks: `record_attention(block, score)` and
  `record_attention(blocks, scores, count)` update the per-page EMA
  (`attention_decay`, default 0.90) and invoke the optional
  `set_attention_hook(function<void(BlockId,float)>)` callback. AttentionAware
  eviction picks the lowest finite EMA score with LRU tie-break; non-finite
  scores are treated as cold.
- `stats()` returns pool/active/cached/shared/free block counts, logical used
  tokens, sequence count, prefix entries/hits/misses/hit-tokens,
  allocations/evictions, compressed/raw block sizes, pool and in-use bytes,
  `memory_savings_ratio()`, `bandwidth_savings_ratio()`, and
  `prefix_hit_rate()`.
- `reset()` releases all sequences/prefix entries and restores the full free
  list while preserving allocation.

### Eviction and allocator

- Allocation order: free list first; otherwise evict one unreferenced cached
  page (`ref_count == 0 && cached`) under the configured policy, erase its
  prefix entry, and reuse the page id. Pages referenced by any sequence are
  never evicted. If no victim exists, allocation returns `OutOfMemory`.
- Prefix-cache capacity overflow evicts one unreferenced cached page; if none
  is evictable the new block is simply not cached (the live sequence still
  owns it).
- LRU uses monotonic access clock; LFU uses access frequency with LRU tie-break;
  AttentionAware uses EMA score with LRU tie-break. All candidate comparisons
  break final ties by ascending block id, so behavior is deterministic.
- Refcount lifecycle: every sequence block link holds one reference; prefix
  cache membership is a separate `cached` flag on the page (no extra active
  ref count). Dropping to ref 0 frees the page unless it is cached, in which
  case it stays reusable and evictable. A cached page evicted/freed erases its
  `PrefixKey` mapping.

### Compression codec

`BlockCodec` layout per physical page:
- Non-low-rank: `[layer][kv=K/V][token][head]` entry = encoded vector
  (`head_dim` values) followed by scale f32s. Per-head has one scale per
  token/head vector; per-group has `ceil(head_dim / group_size)` scales.
  Int8 is signed symmetric `[-127,127]`; Int4 is signed symmetric `[-7,7]`
  packed two's-complement nibbles (low nibble at even element); scale is
  `max_abs / qmax` (0 for all-zero vectors).
- Low-rank (`low_rank = r > 0`, `1 <= r <= min(block_size, head_dim)`):
  per `(layer, kv, head)` page stores `r` basis rows of `head_dim` elements
  (encoded in the configured format/scale granularity) followed by
  `block_size` coefficient rows of length `r` (encoded in the configured
  format/scale granularity). Factorization gathers the page's
  `[block_size, head_dim]` matrix per head, forms the `head_dim x head_dim`
  Gram matrix, runs deterministic symmetric Jacobi eigendecomposition, keeps
  the top `r` eigenvectors as basis rows, and projects coefficients.
  Reconstruction is `key[token, d] = sum_j coeff[token, j] * basis[j, d]`.
- Low-rank staging buffer exists only for partial pages (`staging` cleared on
  full-page compression); reads from a partial page use staging directly.
  Full/compressed pages have no staging storage.

#### Analytical memory / KV bandwidth savings

Shape used for the table: Model B KV geometry (`L=8`, `H_kv=2`, `D=64`,
`B=16` tokens/page). Raw f32 page size = `L*2*B*H*D*4 = 131,072 B`
(8,192 B/token across all layers). Savings are byte ratios vs f32; effective
bits/element is compressed bytes per head-vector / (`B*D`) * 8. These are
analytical sizes only (no benchmark claimed).

| Mode | Page bytes | Bytes/token | Eff. bits/elem | Memory/BW saving vs f32 |
|---|---:|---:|---:|---:|
| F32 | 131,072 | 8,192 | 32.0 | 0% |
| F16 | 65,536 | 4,096 | 16.0 | 50.0% |
| Int8 per-head | 34,816 | 2,176 | 8.5 | 73.4% |
| Int8 per-group g=32 | 36,864 | 2,304 | 9.0 | 71.9% |
| Int4 per-head | 18,432 | 1,152 | 4.5 | 85.9% |
| Int4 per-group g=32 | 20,480 | 1,280 | 5.0 | 84.4% |
| Int4 per-group g=16 | 24,576 | 1,536 | 6.0 | 81.3% |
| Low-rank r=4, Int8 per-head | 12,800 | 800 | 3.125 | 90.2% |
| Low-rank r=4, Int4 per-head | 7,680 | 480 | 1.875 | 94.1% |
| Low-rank r=4, Int4 per-group g=32 | 8,192 | 512 | 2.0 | 93.75% |
| Low-rank r=8, Int8 per-head | 23,552 | 1,472 | 5.75 | 82.0% |

For larger pages (`B=64`, same model), low-rank r=4 Int4 per-head is 16,896 B
per page (264 B/token across all layers, 1.03 bits/elem, 96.8% saving) while
non-low-rank Int4 per-head is 73,728 B/page (85.9% saving) — the basis
overhead amortizes with block size. With int8 KV instead of f16, bandwidth
falls by another ~47% at the same context; at int4 by ~72%. Prefix sharing of
a cached `k`-block prefix lets each additional concurrent request reuse those
pages instead of allocating `k` pages, and forked sequences share all blocks
until copy-on-write, reducing both capacity and KV read traffic for shared
prefixes. Setup/scale metadata is included in all counts above.

---

## qbin v3 section serialization (IDs 110–113)

All sections use kind `15` (runtime caches), `payload_version = 1`,
alignment `64`. Records are fixed-size little-endian, reserved fields zero,
and all CRCs are CRC32C (`0x82F63B78`, init `0xFFFFFFFF`, final XOR).
`KvQbinSections` exposes ready-to-write section descriptors: config id 110
count 1, directory id 111 count `num_layers`, index id 112 count `page_count`,
data id 113 blob flag (`flags=2`) count 0.

### 110 `KVCacheConfig` — `KVCacheConfigRec` (64 B, count 1)

| off | size | field |
|---:|---:|---|
| 0 | 4 | `magic` = `0x3143564B` (`KVC1`) |
| 4 | 2 | `record_version` = 1 |
| 6 | 2 | `flags`: bit0 low-rank enabled, bit1 quantized format (Int8/Int4) |
| 8 | 4 | `format` (`0=f32,1=f16,2=int8,3=int4`) |
| 12 | 4 | `granularity` (`0=per_head,1=per_group`) |
| 16 | 4 | `group_size` |
| 20 | 4 | `low_rank` rank (`0` disabled) |
| 24 | 4 | `num_layers` |
| 28 | 4 | `num_kv_heads` |
| 32 | 4 | `head_dim` |
| 36 | 4 | `block_size` |
| 40 | 4 | `page_count` (stored pages) |
| 44 | 4 | `layer_count` (= `num_layers`) |
| 48 | 8 | `block_bytes` |
| 56 | 8 | `data_bytes` (section 113 payload size) |

### 111 `KVCacheDirectory` — `KVLayerRec[L]` (96 B each)

| off | size | field |
|---:|---:|---|
| 0 | 4 | `layer_id` |
| 4 | 4 | `flags` = 0 |
| 8 | 8 | `layer_offset` (offset of this layer inside each page block) |
| 16 | 8 | `layer_bytes` (per page) |
| 24 | 4 | `num_kv_heads` |
| 28 | 4 | `head_dim` |
| 32 | 4 | `block_size` |
| 36 | 4 | `format` |
| 40 | 4 | `crc32c` over concatenated layer slices of pages in index order |
| 44 | 4 | reserved0 = 0 |
| 48 | 48 | reserved1..6 = 0 |

### 112 `KVCacheIndex` — `KVPageRec[page_count]` (24 B each)

| off | size | field |
|---:|---:|---|
| 0 | 4 | `page_id` (sequential 0..page_count-1) |
| 4 | 4 | `filled_tokens` |
| 8 | 8 | `data_offset` (relative to section 113 payload, 64-byte aligned) |
| 16 | 4 | `crc32c` over the stored block bytes |
| 20 | 4 | low 32 bits of the page's prefix hash (0 if uncached) |

### 113 `KVCacheData` — blob

Starts with a 64-byte `KVCacheDataHeader`:

| off | size | field |
|---:|---:|---|
| 0 | 4 | `magic` = `0x3144564B` (`KVD1`) |
| 4 | 2 | `version` = 1 |
| 6 | 2 | `flags` = 0 |
| 8 | 8 | `total_bytes` |
| 16 | 8 | `prefix_table_offset` (64-byte aligned) |
| 24 | 8 | `prefix_table_bytes` (= `prefix_count * 16`) |
| 32 | 4 | `original_max_blocks` (restored pool capacity) |
| 36 | 4 | `prefix_count` (= page_count) |
| 40 | 8 | `hash_seed` |
| 48 | 4 | `eviction_policy` (`0=LRU,1=LFU,2=AttentionAware`) |
| 52 | 4 | reserved0 = 0 |
| 56 | 8 | `aux`: low32 `prefix_cache_capacity`, high32 f32 bits of `attention_decay` |

After the header: page blocks in sequential page order, each starting at a
64-byte-aligned offset and separated by zero padding to 64 bytes; then the
prefix table at `prefix_table_offset` with `prefix_count` 16-byte entries
sorted by `(depth, hash, page_id)`:

| off | size | field |
|---:|---:|---|
| 0 | 8 | `hash` |
| 8 | 4 | `page_id` |
| 12 | 4 | `depth` (logical block index) |

Payload ends at `align64(prefix_table_offset + prefix_table_bytes)`; all gaps
and trailing padding are zero.

`serialize_qbin_v3` persists reusable prefix-registered physical pages and
their prefix keys (live `Sequence` block tables are not persisted). Pages with
low-rank staging are compressed into temporary page bytes for the snapshot.
`deserialize_qbin_v3` validates section IDs/kinds/payload versions and exact
payload sizes, config flags/format, header bounds/alignment, page offsets and
CRCs, layer CRC chains, and sorted unique prefix entries; it rebuilds the
cache with all pages restored as unreferenced cached prefix entries, restores
`hash_seed`/eviction/prefix capacity/attention decay, and leaves remaining
pool capacity on the free list. Errors return `CorruptData` / `Unsupported`
without partially mutating the output cache.

---

## Integration notes

- **Runtime loader / scheduler (A14/A23 scheduler paths):** create one
  `Sequence` per request; run `match_prefix` on the prompt before prefill and
  skip KV computation for matched full blocks; call `append_token` per
  generated/prefill token with projected K/V slices; call `fork_sequence` for
  beam/speculative branches; call `truncate_sequence` to roll back rejected
  tokens; call `release_sequence` when a request finishes. `match_prefix`
  and `append_token` rely on the caller passing exact token ids that produced
  the KV values.
- **Attention kernels (A13 / future paged attention):** use `block_for_token`
  and per-page metadata to gather physical pages; `read_token` provides a
  correctness/debug path and quantized dequantization reference. During decode,
  after softmax, feed per-page attention mass/score to `record_attention` (optional
  hook callback via `set_attention_hook`) to drive AttentionAware eviction.
- **Quantization config:** choose `CompressionConfig{format, granularity,
  group_size, low_rank}` before `initialize`; `Int4` per-head gives 4.5
  bits/element incl. scales at `head_dim=64`, per-group g=32 gives 5.0 bits,
  and low-rank r=4 Int4 gives 1.875 bits/element at `B=16` / 1.03 bits at
  `B=64` (analytical, accuracy/quality gate still required by
  `docs/spec/perf-budget.md` §5/G0). Low-rank costs a one-time per-page
  Jacobi factorization when a page fills and `O(r * head_dim)` reconstruction
  per read; non-low-rank encode/decode is per-token linear.
- **Serialization:** feed the four `KvQbinSections` payloads into the qbin v3
  writer with the carried `id/kind/flags/alignment/payload_version/count`
  fields; verify section CRCs through the v3 container layer. Snapshot after
  releasing or alongside active requests; only prefix-registered pages are
  persisted, and restored pages are immediately shareable via `match_prefix`.
- **Performance worksheet:** `stats()` supplies compressed/raw bytes and
  savings ratios for `perf-budget.md` §3/§4 KV terms; prefix hit rate and
  shared block counts document prefix-cache/COW benefits. No synthetic
  throughput numbers are asserted in this report.
- **Build discovery:** files live under `src/runtime/kvcache/*.cpp`; existing
  root build globs that discover `src/runtime/**` will pick them up. No build
  files were modified.

## Open items / assumptions

- `docs/spec/qbin-v3.md` fixes section IDs/kinds/record sizes (110:64,
  111:96, 112:24, 113 blob) but does not prescribe field layouts; the offsets
  above are the A04 contract recorded here for downstream v3 container
  writers/readers.
- Live sequence tables and partial non-prefix pages are intentionally not
  part of the qbin snapshot; persistent reuse targets the prefix cache.
- Low-rank compression is the deterministic truncated SVD approximation;
  reconstruction error depends on rank and quantization and must pass the
  neural IR tolerance/quality gates before production claims.
- No test harness or build was executed per swarm rules; integration CI is
  the first compile/run pass.
