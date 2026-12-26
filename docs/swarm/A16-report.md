# A16 Report — Run 3: DISTILLATION TO TINY ACTIVE MODEL

## Scope

Owned paths only:

- `src/train/distill/` (12 files: 6 headers + 6 translation units)
- `docs/swarm/A16-report.md`

The Run 2 `qwan compile` report previously at this path is superseded by this
Run 3 deliverable. No build, compile, run, test, check, lint, or git command
was executed; verification was manual source review only. No third-party AI,
network, or external model dependencies were added; all math uses C++17
standard library plus the existing `src/train/checksum.hpp` and
`src/train/types.hpp` primitives.

## Shipped files

| File | Responsibility |
| --- | --- |
| `types.hpp` / `types.cpp` | Distillation config, layer mapping entries, feature/attention maps, student hooks/gradients, `TraceRecord`, step stats/summary, deterministic `BudgetTracker` with saturating accounting, FLOP estimator, config validation, JSON number/string helpers. |
| `kd.hpp` / `kd.cpp` | Numerically stable temperature softmax; temperature-scaled KD `T^2 * KL(p_t || p_s)` with gradient `T * (p_s - p_t)`; hard-label CE; combined weighted KD + CE objective; valid-row masking and overwrite/accumulate gradient modes. |
| `hints.hpp` / `hints.cpp` | Layer-name normalization and numeric index extraction, exact/suffix layer-map lookup, hint warmup/decay schedule, deterministic `FeatureProjector` for mismatched feature widths, feature MSE/cosine hints, attention probability-MSE and attention KL hints with softmax backprop. |
| `sampling.hpp` / `sampling.cpp` | Seeded `SplitMix64` deterministic permutation, sparse partial Fisher-Yates selection, stable top-k, hash Bernoulli gate for trace thinning, trace record byte estimator. |
| `sparse_moe.hpp` / `sparse_moe.cpp` | Sparse teacher support builder (top-k / probability threshold), restricted renormalized sparse KD with sparse-gradient writes, magnitude pruning masks, sparse parameter KD, token-choice top-k MoE routing with capacity and deterministic overflow, Switch-style load-balance loss + optional router z-loss with gradients, expert-routed KD against a dense teacher. |
| `teacher_cache.hpp` / `teacher_cache.cpp` | Portable `QWTD` v1 trace/teacher cache format (deterministic metadata ordering, CRC32C, streaming reader/writer, file IO), A21 `TraceCacheAdapter` interface + `PortableTraceCacheV1`, qbin v3 trace section 104/105/106 pack/unpack mapping. |
| `tradeoff.hpp` / `tradeoff.cpp` | Model profiles, heuristic quality estimate, storage/active-byte sizing with quantization/sparsity, Pareto frontier, best-efficiency/best-quality/recommendation selection, JSON and text reports. |
| `pipeline.hpp` / `pipeline.cpp` | `DistillArtifact` validation and deterministic `QDIS` v1 payload serialization; default qbin v2 emitter (header/directory/footer CRCs, optional section 256 payload) and reader; `QbinDistillHook`, callback hook, and `DistillToQbinPipeline` with file emission. |
| `distill.hpp` / `distill.cpp` | `Distiller` orchestrator: trace validation, budget pre-check/commit, forward, KD/sparse-KD/hard CE assembly, layer-mapped attention/feature hints with scheduling and projection, one backward call per record, histories/summary, explicit-index deterministic iteration, artifact builder, cache fingerprint. |

## Public contracts

- Validate config: `validate_distillation_config`, `validate_budget_config`, `validate_trace_record`, `validate_moe_config`, `validate_tradeoff_input`.
- Core loss APIs: `softmax_row`, `kd_row_grad`, `kd_loss_grad`, `hard_ce_loss_grad`, `objective_loss_grad`.
- Hint APIs: `normalize_layer_name`, `parse_layer_index`, `find_layer_map`, `hint_weight_at_step`, `FeatureProjector::create/project`, `feature_mse_loss_grad`, `feature_cosine_loss_grad`, `attention_mse_loss_grad`, `attention_kl_loss_grad`.
- Sparse/MoE APIs: `build_sparse_support`, `sparse_kd_loss_grad`, `build_magnitude_mask`, `apply_sparsity_mask`, `sparse_parameter_kd_grad`, `route_tokens`, `moe_load_balance_loss_grad`, `moe_distill_loss_grad`.
- Trace cache: `serialize_trace_cache`, `deserialize_trace_cache`, `save/load_trace_cache_file`, `TraceCacheWriter`, `TraceCacheReader`, `TraceCacheAdapter`, `PortableTraceCacheV1`, `pack_qbin_trace_sections`, `unpack_qbin_trace_sections`.
- Pipeline: `DistillArtifact`, `serialize_distill_artifact`, `deserialize_distill_artifact`, `emit_distill_qbin_v2`, `read_distill_qbin_v2`, `QbinDistillHook`, `CallbackQbinDistillHook`, `DistillToQbinPipeline`.
- Training: `Distiller::can_distill_record/distill_record/distill_records/distill_indices/summary/build_artifact`, `trace_cache_fingerprint`.
- Analysis: `estimate_model_quality`, `analyze_quality_size_tradeoff`, `TradeoffReport::to_json/to_text`.

## Infrastructure vs research hypotheses

**Infrastructure (exact, deterministic contracts):**

- Byte formats and checksums: `QWTD` trace cache header/record layout, CRC32C coverage, deterministic sorted metadata, trailing-byte validation, bounds/overflow checks; `QDIS` artifact serialization sorted by parameter name and metadata key; qbin v2 container header/directory/footer CRCs and optional section 256 embedding; qbin v3 trace config/event record layout with per-event CRC.
- Math: stable softmax, KL/CE objectives and gradients, MSE/cosine feature gradients, attention MSE/KL gradients through row softmax, sparse support restriction and renormalization, top-k routing/capacity determinism, load-balance and z-loss gradients, saturating budget accounting, SplitMix64 sampling.
- Determinism: all sampling, projection matrices, tie-breaks, metadata/parameter ordering, and serialization are seed- and input-order deterministic; no wall-clock timestamps in emitted payloads.

**Research hypotheses (heuristic, documented as such in code/report):**

- `estimate_model_quality` is a transparent heuristic, not a measured result: measured-quality override first, else `100 * exp(-eval_loss)` when eval loss is supplied, else capacity saturation `100 * (1 - exp(-effective_active_params / 50M))`; then subtract quantization, sparsity (`35 * sparsity`), and MoE routing-overhead penalties. Constants are tunable hypotheses intended to be replaced by measured curves.
- Analytical FLOP estimate (`6 * active_params * tokens + 4 * vocab * tokens + hint allowances`) is a planning estimate, not a profiler measurement.
- Feature projection uses deterministic Gaussian matrices (not learned/per-layer orthogonal projection) as a baseline hint adapter for mismatched widths.
- Attention hints use probability MSE by default in the distiller; attention KL is available as an explicit API.
- MoE expert-KD uses detached gate weights; router learning comes from the load-balance/z-loss auxiliary path.

## Integration notes

- CMake already globs `src/train/*.cpp` recursively, so new `.cpp` files are picked up without root build edits.
- No `docs/spec/training-*.md` was present in this checkout, and no Run 3 A21 trace-format implementation existed in the workspace. `TraceCacheAdapter` / `PortableTraceCacheV1` and the qbin v3 section packer are the stable seam: A21 can supply its production container through the adapter, and the distiller consumes `TraceRecord` uniformly.
- Trace records carry numeric layer IDs; `Distiller` maps them through `LayerMapping` by extracting the last numeric index from mapped names (mapping may also be left empty for identity layer IDs). If the upstream cache uses non-numeric layer identities, adapt IDs before `TraceRecord` or extend the mapping layer.
- `DistillToQbinPipeline` defaults to a valid qbin v2 container holding a QDIS artifact in optional extension section 256 (kind Metadata, BLOB). For full model emission, install a `QbinDistillHook` or callback that maps `DistillArtifact::parameters` into the compiler backend/emitter; the artifact payload and metadata remain available for embedding as an extension section.
- MoE students should call `moe_distill_loss_grad` from their own backward path; dense `Distiller` covers standard KD/CE/hint students. Do not feed router-loss gradients through both paths for the same router tensor.
- `sparse_top_k` / `sparse_prob_threshold` switch the distiller to restricted sparse KD (zeroed outside support, sparse writes); `sparse_keep_ratio` helpers are available for parameter-side pruning/backward masking but are not automatically applied to arbitrary hooks.
- Budget exhaustion stops `distill_records` / `distill_indices` cleanly (returns true with partial `processed` count); model/validation failures return false with error text. `fresh DistillArtifact` requires non-empty finite parameters; gradients are not serialized.
- `Threshold`/tie behavior: top-k and pruning ties resolve to lower index; routing capacity overflow drops by lower router probability then higher token index; platform float behavior follows host IEEE-754.
