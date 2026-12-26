# A03 Report — Run 3 Sparsity / MoE Routing

Status: implemented under `src/runtime/sparse/` (C++17 standard library only,
plus the existing in-repo dense runtime headers `../dense/types.hpp` and
`../dense/matmul.hpp`). No external AI/model/inference dependency or hosted
API was added.

Verification note: per swarm task constraints **no compile, build, run, test,
check, lint, or git commands were executed**. Verification was static only:
file reading, API/type checks against existing dense/ops headers and the
`perf-budget.md` / `perf-stack.md` / `qbin-v3.md` specs.

## Files shipped

| File | Public API / role |
|---|---|
| `types.hpp` | Reuses `dense::Status`, `TensorView`, `ConstTensorView`, `Shape`, `DType`, `StatusCode`; f32 validation helpers; deterministic `SplitMix64`, `splitmix64_hash`, and Box–Muller normal helper for noisy gating. |
| `router.hpp` / `router.cpp` | `RoutingScore` (Softmax/Sigmoid), `OverflowPolicy` (Drop/Residual), `RouterConfig`, `RouterOutput`, `generate_router_noise`, `router_forward`, `router_backward`, `router_logits_forward`, `router_parameter_grads`. Deterministic top-k with lower-expert-index tie-breaking, optional gate normalization, temperature, deterministic noisy gating, capacity-factor clipping with min capacity, token-major/rank-major capacity assignment, accepted counts and dropped flags. Backward covers normalization, softmax/sigmoid Jacobian, temperature, capacity mask, noisy-gating gradient; parameter grads for router weight/bias/input. |
| `loss.hpp` / `loss.cpp` | `AuxLossOptions`, `AuxLossBreakdown`, `auxiliary_loss_forward`, `load_balancing_loss_forward`. Switch-style load-balancing loss `coeff * E * sum_e f_e P_e` over accepted assignments plus router z-loss `coeff * mean(logsumexp(logits/T)^2)`; gradients wrt router probabilities and logits; diagnostics (`mean_max_prob`, `mean_entropy`). |
| `sparse_matmul.hpp` / `sparse_matmul.cpp` | `CsrMatrix` (validation/build from dense/SpMV/SpMM) and `Sparse24Matrix` (2:4 structured compression/validation/SpMV/SpMM). Deterministic ascending column/group order and stable lower-index tie selection. |
| `grouped_gemm.hpp` / `grouped_gemm.cpp` | `GemmBackend` (Dense/Csr/Structured24), `GroupedGemmTask`, `GroupedGemmOptions`, `GroupedGemmStats`, `grouped_gemm_dispatch`. Dispatches per-task dense `dense::gemm`, CSR `spmm_csr`, or 2:4 `spmm_24`, accumulating in fixed task/group/column order. |
| `moe.hpp` / `moe.cpp` | `MlpActivation` (SiLU/GELU/ReLU/None), `LinearParams`, `ExpertParams`, `MoeConfig`, `MoeWeights`, `MoeCache`, `MoeTrainingHooks`, `moe_forward`, `moe_router_backward`, `moe_aux_loss`, `expert_parameter_count`. Full MoE layer: dense router projection + routing, grouped per-expert gated/plain FFNs via dense GEMM, shared experts, optional input residual, Drop vs Residual overflow behavior, unweighted expert-output cache for gate gradient, router weight/bias/input gradient hook. |
| `accounting.hpp` / `accounting.cpp` | `ActiveParamReport`, `account_moe_params`, `moe_weight_bytes_per_token`, `moe_weight_bandwidth_gbs`, `total_weight_bandwidth_gbs`. Reports total router/shared/expert params, expected and routing-measured active params/token, active fraction, per-token active expert params, assignment counts/utilization, and bandwidth at a given effective bits/param. |
| `qbin_v3_metadata.hpp` / `qbin_v3_metadata.cpp` | qbin v3 section constants and fixed-size little-endian records: `MoEConfigRec` (64 B, section 40), `MoELayerRec` (64 B, section 41), `MoEExpertRec` (96 B, section 42), `MoETensorMapRec` (32 B, section 43), `SparseDirHeader` (32 B, section 34), `SparseDesc` (160 B, section 34). Serializers, single/array parsers, reserved-field/enum/shape/range validation, and cross-section `validate_moe_metadata_sections`. |
| `all.hpp` | Umbrella include for the module. |

## Routing and MoE semantics

- **Deterministic top-k:** ties are broken toward the lower expert index (strict
  `>` scan). Token order and rank order are fixed, so outputs are reproducible.
- **Scoring:** stabilized softmax or stabilized sigmoid, divided by configured
  temperature. `noisy_gating` adds normal noise (caller-supplied or derived
  deterministically from `noise_seed`, token, expert). If a caller passes the
  same noise array, forward is replayable and backward can produce `grad_noise`.
- **Gates:** selected gates are optionally renormalized over top-k. Dropped
  assignments under `Drop` have zero weight; under `Residual` they retain the
  normalized gate and act as an identity contribution `gate * input_row`, while
  `grad_output · input_row` is cached as the corresponding gate gradient.
- **Capacity:** `capacity = ceil(T * top_k / E * capacity_factor)` clamped by
  `min_capacity` and `[1, T*top_k]` when enabled; capacity `0` means unlimited.
- **MoE FFN:** experts are gathered by expert in token-major order and executed
  through dense grouped GEMMs (`gate`, optional `up`, `down`), with optional
  shared experts on all tokens and optional input residual. Gated MLP uses
  `act(gate) * up`; plain MLP uses `act(gate)`. No global mutable state.
- **Backward hooks:** `MoeTrainingHooks::on_routing` receives logits/routing
  after forward; `on_router_grad` receives `dL/dlogits` at the end of
  `moe_router_backward`. `moe_aux_loss` computes load-balance/z-loss from a
  cached pass and emits `dL/dlogits`/`dL/dscores`.

## Active-parameter / bandwidth contribution

Per-layer accounting follows `perf-budget.md`:

```text
P_router = E * hidden + (router_bias ? E : 0)
P_expert = gate + (gated ? up : 0) + down + optional biases
           = (gated ? 3 : 2) * hidden * intermediate + bias terms
P_shared = num_shared * P_expert
P_total(moe) = P_router + P_shared + E * P_expert
P_active_token(moe) = P_router + P_shared + accepted_experts_token * P_expert
```

`account_moe_params` reports both analytic expected active params
(`top_k * P_expert + P_router + P_shared`) and measured average active params
when a `RouterOutput` is supplied (only accepted slots count; residual-overflow
slots read no expert weights). It also reports `P_total` so residency and
active-fraction checks reflect inactive experts.

Bandwidth helpers implement:

```text
bytes_per_token = P_active_token * b_eff_bits / 8
GB/s            = bytes_per_token * tokens_per_second / 1e9
```

Worked example (no biases, `hidden=768`, `intermediate=2048`, `E=8`,
`top_k=2`, `num_shared=1`, gated):
- `P_expert = 3 * 768 * 2048 = 4,718,592`
- `P_router = 8 * 768 = 6,144`; `P_shared = 4,718,592`
- `P_total = 42,473,472`; expected `P_active = 6,144 + 4,718,592 + 2*4,718,592 = 14,161,920` (~33.3% active)
- at `b_eff=5 bits/param`: `8,851,200 B/token` (~8.85 MB/token) for the MoE block alone.

In a full model, add `P_active_token` to the dense attention/norm/head terms in
the `perf-budget.md` worksheet. For batched decode, routing is per token; weight
reads are only amortized when tokens in the batch route to the same expert, so
the workbook should use the measured active/expert-group counts rather than
assuming ideal weight reuse.

## qbin v3 expert metadata

Section IDs, kinds, and record sizes match `qbin-v3.md`:

- `SparseDirectory` id 34 kind 10: 32-byte header + 160-byte `SparseDesc` records
  (magic `QSPD`, version 1, LE fields, reserved zero).
- `MoEConfig` id 40 kind 11: 64-byte record.
- `MoELayerTable` id 41 kind 11: 64-byte records.
- `MoEExpertTable` id 42 kind 11: 96-byte records (gate/up/down param counts,
  total params, weight bytes, tensor/bias ids, activation, sparse desc, name id).
- `MoEExpertTensorMap` id 43 kind 11: 32-byte records (byte offset, expert,
  layer, role, tensor id/descriptor index).

Important open item: `qbin-v3.md` revision 3.0 specifies IDs/sizes but not the
field-by-field layouts for these five sparse/MoE records. The layouts in
`qbin_v3_metadata.hpp` are the runtime's explicit little-endian contract and
must be reconciled with the A23/A24 writer/loader implementation before files
cross that boundary. Parsers reject nonzero reserved fields and structural
inconsistencies.

## Integration notes

- The current root `Makefile` / `CMakeLists.txt` do not glob
  `src/runtime/sparse/*.cpp`. Integration must add them to `LIB_SRCS` /
  `QWAN_LIB_SOURCES` (not edited here because A03 only owns
  `src/runtime/sparse/` and this report). The module links against the existing
  dense runtime sources for `dense::gemm`.
- Recommended runtime flow: compute router logits with `router_logits_forward`
  (or let `moe_forward` do it), run `moe_forward` with optional `MoeCache`,
  then during training call `moe_router_backward` and `moe_aux_loss`; pass
  `grad_router_weight`/`grad_router_bias` to the optimizer and `grad_input` to
  the previous layer. Hook callbacks can accumulate routing statistics or
  auxiliary gradients without modifying the module.
- Sparse storage is exposed as CSR/2:4 matrices and `grouped_gemm_dispatch`
  tasks; loader/compiler integration can map qbin v3 `SparseDesc` records into
  `CsrMatrix`/`Sparse24Matrix` and choose backends per task.
- For residency checks use `P_total` (all experts stored) while bandwidth/FLOPs
  use measured active params. Routing determinism requires the same seed/noise
  and stable token order.
