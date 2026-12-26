# A13 — Runtime Attention / Sequence Report

Scope: `src/runtime/attention/` only. C++17 standard library only, no external
AI/inference dependencies, no TODO stubs. No compile/build/test/git commands
were run (swarm rule). All implementations are self-contained; because
`src/runtime/dense/` and `src/runtime/ops/` headers were not present in this
checkout, attention uses local float32 tensor views and local matmul/softmax
fallbacks rather than including them.

Files:
- `attention_types.hpp` — `Status`, `TensorView`, `MutableTensorView`,
  `AttentionConfig`, `LinearLayer`, `AttentionProjectionParams`,
  `LinearGrad`/`AttentionProjectionGrads`, `AttentionMask`, `AttentionCache`,
  `KvCacheConfig`/`KvCacheStats`, `SequenceBatchDescriptor`,
  deterministic uniform hash helper.
- `attention.hpp` / `attention.cpp` — projected attention forward/backward;
  fused multi-head self-attention and cross-attention forward/backward with
  optional Q/K/V/O projections, GQA/MQA, deterministic dropout, weight grads.
- `kv_cache.hpp` / `kv_cache.cpp` — per-layer/per-slot KV cache, growth,
  append, reset, memory accounting, prefix+current cached attention.
- `positional.hpp` / `positional.cpp` — sinusoidal encoding, learned position
  embedding add + backward accumulation, RoPE (rotate-half / interleaved)
  forward + backward, ALiBi slopes and bias mask.
- `sequence.hpp` / `sequence.cpp` — sequence pack/unpack, padding, masks,
  segment ids, truncation, sliding-window chunking, token batch helpers.

## Layouts & API summary

All tensors are contiguous row-major `float32`.

- Feature input/output: `[B, T, D]`.
- Projected per-head tensors: Q `[B, Tq, H, Dhead]`, K/V `[B, Tk, Hkv, Dhead]`.
- Fused output: `[B, T, H*D]` where `d_model = H*Dhead`.
- Linear convention: `y = x * W^T + b`, weight `[out, in]`.
  A null weight means identity (requires `in == out`); a null bias means none.
  Gradients in `AttentionProjectionGrads` are accumulated (`+=`).

### Attention

- `validate_attention_config(cfg)` — validates heads, KV heads (divisible),
  head dim, dropout in `[0,1)`, finite scale.
- `projected_attention_forward(cfg, q, k, v, mask, out)` — scaled dot-product
  attention, stable softmax, causal, key padding, additive mask, GQA/MQA,
  deterministic inverted dropout.
- `projected_attention_backward(cfg, q, k, v, mask, grad_out, grad_q, grad_k,
  grad_v)` — overwrites grad buffers; computes dQ/dK/dV including GQA sum over
  grouped query heads and matching dropout.
- `multi_head_self_attention_forward(cfg, x, proj, mask, out, cache)` —
  `proj != nullptr`: x `[B,T,d_model]`, projections applied, optional output
  projection to `[B,T,d_model]`. `proj == nullptr`: x is pre-projected
  `q = k = v` `[B,T,H*D]` (requires `Hkv == H`), out `[B,T,H*D]`.
- `multi_head_self_attention_backward(cfg, x, proj, mask, cache, grad_out,
  grad_x, grad_proj)` — `grad_x` overwritten; optional weight/bias grads
  accumulated; recomputes projections if `cache` is null/invalid.
- `multi_head_cross_attention_forward(cfg, q_input, kv_input, proj, mask, out,
  cache)` — projections map q from `q_input`, k/v from `kv_input`; optional O
  projection. With `proj == nullptr`, `q_input` is `[B,Tq,H*D]` and `kv_input`
  is pre-projected K=V `[B,Tk,Hkv*D]`.
- `multi_head_cross_attention_backward(cfg, q_input, kv_input, proj, mask,
  cache, grad_out, grad_q_input, grad_kv_input, grad_proj)`.

GQA/MQA mapping: query head `h` uses KV head `h / (H / Hkv)`. K/V gradients
sum over all query heads sharing the KV head.

### KV cache

- `KvCache::initialize(cfg)`, `reserve(capacity_tokens)`, `append(layer, slot,
  keys, values)`, `append_token(layer, slot, key, value)`, `layer_length`,
  `slot_used_tokens`, `keys_for`, `values_for`, `reset`, `reset_slot`,
  `reset_layer`, `stats`.
- Storage per layer: `[max_batch, capacity, Hkv, Dhead]`. Lengths are tracked
  per `(layer, slot)`; positions are implicit `0..length-1`. Growth preserves
  live slots and never shrinks; `max_capacity == 0` means unrestricted.
- `stats()` reports allocated/used bytes (KV storage + length metadata) and
  token accounting for scheduler budgeting.
- `kv_cache_attention_forward(cfg, cache, layer, slot, q_current, out,
  key_padding, key_padding_len, attn_weights_out)` — q `[Tq,H,D]`, out
  `[Tq,H,D]`; cache length `Tk >= Tq`; query `i` absolute position
  `(Tk - Tq) + i`; causal blocks key `j > position`; optional per-key padding;
  optional `[H,Tq,Tk]` post-dropout weights output.

### Positional

- `sinusoidal_positional_encoding(length, dim, offset, base)` and
  `fill_sinusoidal_positions(positions, dim, out, base)`.
- `add_learned_position_embeddings(x, table, offset, out)` and
  `add_learned_position_embeddings_backward(grad_out, max_pos, offset,
  grad_table)` (accumulates into table).
- `rope_forward` / `rope_backward(x, positions, RopeConfig, out)` for
  `[B,T,H,D]` or `[T,H,D]`; positions size `B*T`; supports
  `RopeStyle::RotateHalf` and `RopeStyle::Interleaved`; in-place safe;
  backward is the inverse (negated sine) rotation.
- `alibi_slopes(num_heads)` (`2^(-8*(h+1)/num_heads)`) and
  `build_alibi_bias(slopes, q_len, k_len, past_len, causal, out)` producing
  `[H,Tq,Tk]` with `-slope*(qpos-j)` and `-inf` for causal future keys.

### Sequence

- `pack_sequences` / `pack_token_ids` / `unpack_sequences`; packed buffer has
  flat tokens, `segment_ids`, per-segment `positions`, `cu_seqlens`, `lengths`.
- `make_segment_ids(cu_seqlens)`.
- `pad_sequences(sequences, pad_token_id, side)` returns `PaddedBatch` with
  dense tokens, lengths, `attention_mask`, `key_padding_mask`, `position_ids`;
  `unpad_sequences`; `pad_or_truncate_tokens`; `packed_from_padded`.
- `truncate_tokens(tokens, max_len, KeepSide)`;
  `chunk_sliding_window(tokens, window_size, stride, include_partial_tail)`.
- `make_key_padding_mask(key_lengths, max_key_len, left_padding)`,
  `make_causal_mask(q_len, k_len, past_len)`,
  `make_packed_attention_mask(segment_ids, causal)`,
  `mask_to_additive(blocked_mask, block_value)`.
- `make_sequence_batch_descriptor(query_lens, past_lens, causal, slot_ids)`.

## Mask conventions

- uint8 masks: **1 = blocked/masked, 0 = allowed**.
- `AttentionMask::key_padding`: `[B, Tk]` uint8, nonzero blocks that key.
- `AttentionMask::additive`: `[B, Tq, Tk]` float added to scaled logits;
  `-inf` blocks (treated identically to a masked key).
- Causal: key `j` is visible to query `i` iff `j <= past_len + i`.
- A fully masked query row yields zero attention output and zero gradients
  (no NaNs).
- `PaddedBatch::attention_mask` uses 1 = valid (tokenizer-style);
  `PaddedBatch::key_padding_mask` is its complement (1 = padding/blocked) and
  can be passed directly to `AttentionMask::key_padding`.
- Packed sequences use `make_packed_attention_mask` (different segments and
  optional causal future both blocked) and `mask_to_additive` if an additive
  mask is desired.
- Dropout is deterministic inverted dropout keyed by
  `(seed, batch/slot, head, query, key)`; forward and backward agree without
  storing a dropout mask. `dropout == 0` is exact deterministic attention.

## Integration notes

- **A11 (dense):** `TensorView`/`MutableTensorView` are intentionally local and
  non-owning. A11/A14 can wrap dense tensor storage pointers directly. If dense
  provides optimized matmul/softmax callbacks later, the projection wrappers
  (`linear_forward_raw` / `linear_backward_input` / `linear_backward_weight`)
  and `compute_row_probs` are the only spots to swap; public API is unaffected.
- **A14 (loader/executor):** attention headers live at
  `src/runtime/attention/`; sources are picked up by the existing
  `src/runtime/attention/**` build glob. Fused self/cross functions map model
  weights via `AttentionProjectionParams`; optional O projection is identity
  when its weight is null. For incremental decoding, append projected K/V to
  `KvCache` then call `kv_cache_attention_forward` with current Q; `past_len`
  in `AttentionMask` should equal the cache length minus current query length.
  Use `AttentionConfig::causal` plus `AttentionMask::past_len` to match
  generation offsets. `KvCacheStats` supports scheduler memory accounting.
- **A15 (training):** forward returns optional `AttentionCache` to avoid
  re-projection in backward (backward recomputes if absent). `grad_x` /
  `grad_q_input` / `grad_kv_input` are overwritten; `AttentionProjectionGrads`
  buffers are accumulated and must be zeroed by the caller before each step.
  Core `projected_attention_backward` can be used when the training layer owns
  its own projections. RoPE backward is a direct call with the same positions;
  learned embedding backward accumulates into the table.
- Determinism: all loops use fixed traversal order and no threads/RNG state;
  deterministic dropout uses a pure hash.
