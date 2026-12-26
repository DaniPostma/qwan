# QWAN Performance API — Shared C++ Contracts and Metadata Flow

Status: **normative interface specification** (Run 3). Companion to
`perf-budget.md`, `perf-stack.md`, `perf-measure.md`, and `perf-kernels.md`.

This document defines the shared C++17 interfaces and contracts for
quantization profiles, sparse/MoE execution, KV cache extensions, speculative
decoding, early exit, request scheduling, kernel dispatch, optional backends,
and performance metadata flow from compiler/qbin to runtime and benchmark/CLI
reporting. Signatures are normative in semantics and names; implementation
files and exact layout may be adjusted only with the compatibility rules in
§12.

**This spec does not modify Run 1 headers or Run 2 CLI code.** It defines the
boundary and adapter contracts those paths integrate against. The core v2.0
runtime and `.qbin` format remain governed by `qbin-v2.md` and `neural-ir.md`;
all extension interfaces are optional and MUST degrade to the v2.0 baseline.

Normative keywords: **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, **MAY**.

---

## 1. Placement, namespaces, and build constraints

Suggested landing locations (subject to the owning agents' path claims):

| Layer | Suggested path | Namespace |
|---|---|---|
| Public perf contracts | `include/qwan/perf/*.hpp` | `qwan::perf` |
| Native runtime implementation | `src/runtime/perf/*.{hpp,cpp}` | `qwan::perf` |
| Kernel implementations | `src/runtime/{dense,ops,attention}/` extended or `src/runtime/perf/kernels/` | `qwan::dense`, `qwan::runtime::attention`, `qwan::perf` adapters |
| Bench/native harness | `src/runtime/perf/harness.*` / `src/tools/` | `qwan::perf::bench` |
| CLI wrapper/adapters | `cli/src/qwan_cli/commands/bench/`, `core/` adapters | Python (consumes JSON only) |

Build rules:

- C++17 standard library + pthreads only for the required CPU path; no
  third-party runtime dependencies and no external inference/model SDKs.
- Optional iGPU backends are isolated behind interfaces and dynamically loaded;
  failure to detect/load/compile MUST leave the CPU path fully functional.
- Headers MUST be self-contained, include-what-you-use, and not pull in CLI or
  training dependencies.
- Existing Run 1 types stay authoritative where they overlap:
  `qwan::runtime::DType`, `qwan::runtime::QuantParams`,
  `qwan::runtime::Tensor`, `qwan::runtime::KernelRegistry`,
  `qwan::dense::QuantMatrix` / `QuantMatMulOptions`,
  `qwan::runtime::attention::KvCache` / `AttentionConfig`,
  `qbin::tensors::QuantScheme`, `qbin::TensorDesc` (format descriptor).
  New perf types either reuse them or explicitly define lossless conversion.

---

## 2. Common status and identifiers

```cpp
namespace qwan::perf {

enum class StatusCode : uint8_t {
    Ok = 0,
    Unsupported,        // capability/extension not available
    InvalidArgument,
    ShapeMismatch,
    DTypeMismatch,
    OutOfBounds,
    OutOfMemory,
    KernelFailed,
    BackendUnavailable,
    Timeout,
    Cancelled,
    ValidationFailed,   // qbin/graph/perf metadata/reference tolerance
    ExtensionUnavailable // reserved: only for optional extension paths
};

struct Status {
    StatusCode code = StatusCode::Ok;
    std::string message;
    bool ok() const noexcept { return code == StatusCode::Ok; }
    explicit operator bool() const noexcept { return ok(); }
};

// Stable string identifiers (never empty). Kernel ids are versioned by
// capability set, not by bank; reported verbatim in traces and benchmark JSON.
using KernelId = std::string;
using BackendId = std::string;   // "cpu", "igpu:<vendor>", ...
using NodeId = uint32_t;         // qbin graph node id
using TensorId = uint32_t;       // qbin tensor id
using Bytes = uint64_t;

struct PerfError {
    Status status;
    std::string component;   // e.g. "kvcache", "kernel_dispatch"
    std::string detail;
};

}  // namespace qwan::perf
```

Mapping rule: adapters MUST map existing namespace statuses
(`qwan::dense::Status`, `qwan::runtime::attention::Status`, `qbin::Status`)
into `qwan::perf::Status` without losing the error condition; existing
`KernelFn` bool + error-string callbacks propagate the message unchanged and
return false on any non-Ok status.

---

## 3. Quantization contracts

### 3.1 Types and descriptor

```cpp
namespace qwan::perf {

enum class QuantFormat : uint8_t {
    None = 0,     // f32/f16 unquantized
    Int8 = 8,     // signed int8, 1 byte
    Int4 = 4,     // signed int4 packed two per byte, low nibble = even index
    Int3 = 3,     // extension: 3-bit packed
    Int2 = 2,     // extension: 2-bit packed
    BlockFP = 16  // extension: block floating point; see BlockFpSpec
};

enum class QuantScheme : uint8_t {
    None = 0,
    PerTensor = 1,
    PerChannel = 2,
    PerGroup = 3
};

struct BlockFpSpec {
    uint8_t mantissa_bits = 0;   // e.g. 2,3,4
    uint8_t exponent_bits = 0;   // shared exponent bits per block
    uint8_t sign_bits = 1;
    uint16_t block_size = 0;     // power of two, 16..1024
    uint8_t reserved = 0;
    // Encoding/rounding/overflow rules MUST be fully specified by profile id;
    // profile must define exact decode for every bit pattern.
};

struct QuantProfile {
    QuantFormat format = QuantFormat::None;
    QuantScheme scheme = QuantScheme::None;
    uint8_t bits = 0;              // 0 for unquantized; 2/3/4/8 for quantized
    uint32_t axis = 0;             // valid for PerChannel/PerGroup (row-major dims)
    uint32_t group_size = 0;       // 16..1024 power of two for PerGroup
    bool symmetric = false;        // scale-only when true (zp still stored per qbin)
    bool has_zero_points = true;   // qbin v2.0 i8/i4 require true
    BlockFpSpec block_fp{};        // valid only when format == BlockFP
    std::string profile_id;        // stable id for extensions, e.g. "i4g64.v1"
    // Effective bits per stored parameter incl. metadata (computed by helper).
};

// Computes exact storage bytes and metadata bytes for a logical tensor shape
// following qbin-v2.md §13 for baseline formats and the declared extension
// profile. Returns Status::Unsupported for an unknown profile/format.
struct QuantByteLayout {
    Bytes data_bytes = 0;
    Bytes scale_bytes = 0;
    Bytes zero_point_bytes = 0;
    uint64_t scale_count = 0;
    uint64_t zero_point_count = 0;
    double effective_bits_per_param = 0.0;
};

Status compute_quant_layout(QuantProfile profile,
                            const uint64_t* dims, uint8_t rank,
                            QuantByteLayout& out);

// Conversion/adapter functions (no allocation; views only).
Status from_qbin_descriptor(const qbin::TensorDesc& desc,
                            QuantProfile& out);
Status to_qbin_descriptor(const QuantProfile& profile,
                          const uint64_t* dims, uint8_t rank,
                          qbin::TensorDesc& out);  // fails for extensions not encodable in v2.0

// Runtime view passed to quantized kernels. Pointers are non-owning views into
// the mapped bank or a validated extension buffer.
struct QuantWeightView {
    const void* data = nullptr;        // packed element payload
    Bytes data_bytes = 0;
    const float* scales = nullptr;     // scale_count f32
    const int32_t* zero_points = nullptr; // zero_point_count i32 (or null iff no zp)
    uint64_t scale_count = 0;
    uint64_t zero_point_count = 0;
    uint64_t rows = 0;                 // logical dims[dims.size()-2] for linear
    uint64_t cols = 0;                 // logical innermost dim
    uint8_t rank = 0;
    uint64_t dims[8] = {};
    QuantProfile profile{};
};

Status validate_quant_weight(const QuantWeightView& w, std::string* error = nullptr);

// Dequantize one element/block using the qbin mapping
//   x = (q - zero_point) * scale
// q in [-128,127] for i8, [-8,7] for i4, etc. Returns Status::Unsupported if
// the format requires a profile decoder not linked in this binary.
Status dequantize_element(const QuantWeightView& w,
                          uint64_t linear_index, float& out);

// Quantize an f32 value using the reference affine scheme
// q = clamp(round_half_even(x / scale) + zero_point, qmin, qmax).
Status quantize_affine(float x, float scale, int32_t zero_point,
                       QuantFormat format, int32_t& q_out);

}  // namespace qwan::perf
```

Normative invariants:

- Baseline `Int8`/`Int4` profiles MUST match `qbin-v2.md` §13 and
  `src/qbin/tensors/quant.hpp` exactly: mandatory zero points for `i8`/`i4`,
  scale/zero-point counts by scheme, packed int4 nibble order, group axis for
  per-group equal to `rank - 1`, group size 16–1024 power of two, scales
  positive normal f32, zero-point ranges.
- `Int3`/`Int2`/`BlockFP` are extensions. They MUST declare a unique
  `profile_id`, bit layout, packing order, group alignment/padding, rounding,
  and decode formula; they MUST NOT be emitted into a v2.0 `.qbin` as
  `i4`/`i8` descriptors with reinterpreted bytes. Any future on-disk encoding
  requires a format revision or an explicitly versioned extension section;
  until then they may exist only in memory/runtime-extension buffers or a
  profile-validated auxiliary store.
- Effective bits reporting MUST include scale/zero-point/metadata bytes
  (`effective_bits_per_param`) so the budget worksheet matches the report.
- `dequantize_element` is a reference helper (slow); hot kernels use dedicated
  fused paths but MUST produce equal values within tolerance/exactness rules.

---

## 4. Sparse and MoE contracts

```cpp
namespace qwan::perf {

enum class SparsityKind : uint8_t {
    Dense = 0,
    BlockSparse = 1,
    ExpertMixture = 2
};

struct SparseConfig {
    SparsityKind kind = SparsityKind::Dense;
    // Structured sparsity: block shape and index representation. Masks/indices
    // are metadata counted in bytes; unsupported patterns fail validation.
    uint16_t block_rows = 0;
    uint16_t block_cols = 0;
    bool has_values_only = false;
    std::string profile_id;
};

struct RouterConfig {
    uint32_t num_experts = 0;
    uint32_t top_k = 1;
    uint32_t capacity_factor_milli = 1000; // 1000 = 1.0x capacity
    bool normalize_selected = true;
    bool drop_overflow = false;
    // Deterministic tie-break: lower expert index first.
    // Score function/activation is part of the stored model graph/router spec;
    // router representation beyond v2.0 ops is an extension.
};

struct ExpertLayerSpec {
    uint32_t num_experts = 0;
    uint32_t hidden_dim = 0;
    uint32_t ffn_dim = 0;
    RouterConfig router{};
    QuantProfile weight_profile{};
    bool has_shared_expert = false;
    uint32_t shared_expert_count = 0;
    std::string profile_id;
};

// Per-step routing result. `expert_tokens` are ordered by expert id and then
// token index; `weights.size() == expert_tokens.size()`; `token_slot` gives
// destination accumulation order (slot 0..top_k-1) so combine is deterministic.
struct ExpertRoute {
    uint32_t token_count = 0;          // T
    uint32_t top_k = 0;
    std::vector<uint32_t> expert_ids;  // size T*top_k, sorted (expert, token, slot)
    std::vector<uint32_t> token_indices;
    std::vector<uint8_t>  slots;
    std::vector<float>    weights;
    std::vector<uint32_t> dropped_tokens;
};

class MoeExecutor {
public:
    virtual ~MoeExecutor() = default;
    // Pure routing: deterministic for fixed scores/config.
    virtual Status route(const float* router_logits, // [T, num_experts] f32
                         uint32_t token_count,
                         const RouterConfig& cfg,
                         ExpertRoute& out) const = 0;

    // Execute expert GEMMs using callbacks that map expert id -> weight view
    // and invocation of the dense/quant matmul kernels. Implementations MUST
    // preserve combine order and avoid non-deterministic atomics.
    virtual Status execute(const ExpertRoute& route,
                           const ExpertLayerSpec& spec,
                           const float* input,     // [T, hidden] f32
                           float* output,          // [T, hidden] f32
                           const KernelHints& hints,
                           ExecutionTrace* trace) = 0;

    // Active parameter count for this routing/spec (for perf accounting).
    virtual uint64_t active_parameters(const ExpertRoute& route,
                                       const ExpertLayerSpec& spec) const = 0;
};

}  // namespace qwan::perf
```

Contract rules:

- `route` MUST be deterministic and independent of thread count; inputs are
  the router logits after the model's router projection, not hidden states.
- Valid ranges: `top_k >= 1`, `top_k <= num_experts`, `num_experts <= 65535`
  (implementation limit may be lower; return Unsupported/InvalidArgument).
- Token drop/overflow behavior MUST be explicit; dropped tokens are not
  silently zeroed without being reported in `ExpertRoute::dropped_tokens` and
  counters. If `drop_overflow == false` and capacity is exceeded, execution MUST
  handle overflow (e.g. dynamic capacity) or fail; no silent truncation.
- Sparse dense `BlockSparse` has no required baseline kernel in v2.0; runtime
  MUST return `Unsupported` if the extension is not compiled/configured and
  MUST NOT reinterpret a dense tensor as sparse.
- v2.0 baseline graph has no MoE op: `ExpertLayerSpec`/`MoeExecutor` require a
  versioned graph/runtime extension; they do not change v2.0 validation.

---

## 5. KV cache extension contracts

The baseline remains `qwan::runtime::attention::KvCache` (contiguous f32,
per-layer/per-slot lengths, `KvCacheConfig`, `KvCacheStats`,
`kv_cache_attention_forward`). Extensions are additive and MUST offer a
baseline-compatible adapter.

```cpp
namespace qwan::perf {

enum class KvLayout : uint8_t {
    Contiguous = 0,   // [max_batch, capacity, Hkv, Dhead] f32 (baseline)
    Paged = 1         // page table + fixed-size pages
};

enum class KvCompression : uint8_t {
    None = 0,    // f32 baseline
    F16 = 1,
    Int8 = 2,    // per-token/head or per-channel scales (profile-declared)
    Int4 = 3     // extension; profile-declared scales, dequant in attention
};

struct KvPageConfig {
    uint32_t page_tokens = 16;        // 8..256 power of two preferred
    uint32_t max_pages = 0;           // 0 = derive from memory budget
    bool share_prefix = true;         // refcounted page reuse
    bool copy_on_write = true;        // required for spec rollback/branching
    uint32_t reserved = 0;
};

struct KvConfigExt {
    KvLayout layout = KvLayout::Contiguous;
    KvCompression compression = KvCompression::None;
    KvPageConfig paging{};
    uint32_t num_layers = 0;
    uint32_t num_kv_heads = 0;
    uint32_t head_dim = 0;
    uint64_t max_context_tokens_per_request = 0;
    uint64_t max_batch = 0;
    uint64_t memory_budget_bytes = 0; // 0 = caller-managed
    uint32_t scale_granularity = 0;   // 0 for none; 1 per token/head etc.
    std::string profile_id;
};

struct KvStatsExt {
    KvConfigExt config{};
    uint64_t capacity_tokens = 0;
    uint64_t used_tokens = 0;
    uint64_t allocated_bytes = 0;
    uint64_t used_bytes = 0;
    uint64_t pages_allocated = 0;
    uint64_t pages_shared = 0;
    uint64_t evictions = 0;
    uint64_t bytes_per_token = 0;     // all layers, one sequence
};

// Abstract extended cache; concrete baseline adapter wraps
// qwan::runtime::attention::KvCache without changing its behavior.
class KvCacheExt {
public:
    virtual ~KvCacheExt() = default;
    virtual Status initialize(const KvConfigExt& cfg) = 0;
    virtual const KvConfigExt& config() const = 0;

    virtual Status append_tokens(uint32_t layer, uint64_t slot,
                                 const float* keys, const float* values,
                                 uint32_t token_count) = 0;
    virtual Status truncate(uint32_t layer, uint64_t slot,
                            uint64_t new_token_count) = 0; // rollback for spec
    virtual Status fork_slot(uint64_t src_slot, uint64_t dst_slot) = 0;
    virtual uint64_t slot_length(uint32_t layer, uint64_t slot) const = 0;
    virtual void reset_slot(uint64_t slot) = 0;
    virtual KvStatsExt stats() const = 0;

    // Query current q (Tq tokens) against cached prefix for one layer/slot.
    // Masking/causal semantics must match baseline attention reference.
    virtual Status attention_forward(const AttentionConfig& cfg,
                                     uint32_t layer, uint64_t slot,
                                     const float* q, uint64_t tq,
                                     float* out,
                                     const uint8_t* key_padding,
                                     uint64_t key_padding_len) = 0;

    // Compression/quantization profile validation (scales format, accuracy
    // policy) is backend-specific; unsupported compression MUST return
    // Unsupported and callers fall back to baseline f32 cache.
};

// Prefix cache key: complete identity of the cached KV state.
struct PrefixKey {
    std::string bank_identity;      // file CRC32C + format/section identity
    std::string kv_profile_id;      // layout+compression+scale granularity
    uint64_t seed = 0;              // sampling/position seed if relevant
    uint32_t position_start = 0;
    std::vector<uint32_t> token_ids; // exact token prefix
    // Additional model/config hash (graph hash, tokenizer fingerprint) required.
    std::string model_config_hash;
};

struct PrefixCacheStats {
    uint64_t hits = 0;
    uint64_t misses = 0;
    uint64_t hit_tokens = 0;
    uint64_t total_tokens = 0;
    uint64_t evictions = 0;
    uint64_t bytes = 0;
};

class PrefixCache {
public:
    virtual ~PrefixCache() = default;
    virtual Status probe(const PrefixKey& key,
                         uint64_t& matched_tokens,
                         uint64_t& matched_pages) = 0;
    // Insert shares/retains pages; caller retains ownership semantics.
    virtual Status insert(const PrefixKey& key,
                          uint64_t token_count,
                          uint64_t* page_ids, uint32_t page_count) = 0;
    virtual void clear() = 0;
    virtual PrefixCacheStats stats() const = 0;
};

}  // namespace qwan::perf
```

Contract rules:

- The baseline `KvCache` MUST remain fully functional and default; `KvCacheExt`
  with `Contiguous` + `None` MUST reproduce baseline layout/values within
  tolerance and expose the same layer/slot semantics.
- `append_tokens`/`truncate` are per-layer; length consistency across layers is
  a caller/executor invariant checked before attention (all layers advance
  together per token).
- `truncate` only removes suffix tokens; rollback after speculative rejection
  MUST restore lengths and any compressed block state such that subsequent
  attention reads equal the baseline prefix. Partially filled compressed blocks
  at the new boundary MUST be deterministically re-encoded or preserved
  unreencoded with correct dequantization of valid tokens only.
- Paged attention MUST mask by logical position, not physical page order;
  invalid page ids or out-of-range positions fail validation.
- Prefix key MUST include every factor affecting KV values/positions, at
  minimum bank identity, model config/graph hash, KV profile (layout/
  compression/scale granularity), token IDs, and position start. Omitting any
  factor is a correctness bug. Cache hits do not count as neural decode tokens
  (`perf-measure.md` §2).
- Memory accounting via `stats()` feeds `perf-measure.md` memory fields; no
  over-allocation of capacity may be hidden.

---

## 6. Speculative decode contracts

```cpp
namespace qwan::perf {

struct SamplingConfig;  // engine sampling parameters (temperature/top-p/seed)
struct SpecContext;     // defined below
struct SpecMetrics;     // defined below

enum class DraftKind : uint8_t {
    None = 0,
    SmallModel = 1,   // separate draft bank/weights
    SelfHead = 2,     // extra draft head/layers on same model
    Ngram = 3,        // lookup/n-gram draft from context/cache
    External  = 4     // future extension; must be local and in-repo policy-compliant
};

struct SpecDecodeConfig {
    DraftKind kind = DraftKind::None;
    uint32_t max_draft_tokens = 0;     // 0 disables speculation
    uint32_t min_draft_tokens = 0;
    uint64_t draft_seed = 0;
    bool verify_greedy_exact = true;   // accepted tokens must match target greedy
    bool allow_fallback = true;
    // Acceptance threshold below which speculation may be disabled per request.
    uint32_t min_acceptance_milli = 0; // e.g. 0.2 acceptance => 200
};

struct SpecProposal {
    std::vector<uint32_t> token_ids;   // draft tokens, size <= max_draft
    std::vector<float> draft_logprobs; // optional for diagnostics
    uint64_t draft_ns = 0;             // draft cost (for metrics)
    bool valid = false;
    uint32_t kv_rollback_tokens = 0;   // tokens appended speculatively
};

struct SpecVerification {
    std::vector<uint32_t> accepted_tokens; // includes bonus/corrected token(s)
    uint32_t accepted_draft_count = 0;
    uint32_t rejected_count = 0;
    uint32_t verified_steps = 1;
    bool fallback_used = false;
    std::string reason;
};

class DraftProvider {
public:
    virtual ~DraftProvider() = default;
    virtual Status propose(const SpecContext& ctx,
                           const SpecDecodeConfig& cfg,
                           SpecProposal& out) = 0;
    // Draft KV state commit/rollback; draft provider may share target KV for
    // self-speculative kinds or own separate state.
    virtual Status commit(const SpecProposal& proposal,
                          const SpecVerification& verification) = 0;
    virtual Status rollback(const SpecProposal& proposal,
                            const SpecVerification& verification) = 0;
};

struct SpecContext {
    const uint32_t* prefix_tokens = nullptr;
    uint64_t prefix_length = 0;
    uint64_t slot = 0;
    uint64_t request_id = 0;
    const SamplingConfig* sampling = nullptr;
};

// Target-side verify API implemented by the engine using the target model's
// normal forward pass over the candidate tokens. Must advance target KV only
// for accepted tokens (plus the corrected/bonus token); rejected suffix KV is
// rolled back or never committed.
class SpeculativeDecoder {
public:
    virtual ~SpeculativeDecoder() = default;
    virtual Status step(const SpecContext& ctx,
                        const SpecDecodeConfig& cfg,
                        const SpecProposal& proposal,
                        SpecVerification& verification) = 0;
    virtual SpecMetrics metrics() const = 0;
};

struct SpecMetrics {
    uint64_t proposed = 0;
    uint64_t accepted = 0;
    uint64_t rejected = 0;
    uint64_t verification_steps = 0;
    uint64_t fallback_steps = 0;
    double acceptance_rate() const; // accepted/proposed, 0 if none
    double mean_tokens_per_verify() const;
};

}  // namespace qwan::perf
```

Contract rules:

- **Output equivalence:** for greedy decoding (`verify_greedy_exact == true`),
  the emitted token sequence MUST equal the sequence that the target model
  would produce without speculation for the same bank/config/prefix and the
  same arithmetic (within exact argmax; ties broken identically to baseline).
  For seeded stochastic sampling, the marginal distribution and seeded outcome
  MUST match the target sampler contract defined by the engine; if exact match
  is not provided, the report MUST label the difference and the acceptance
  policy MUST use the proper rejection-sampling rule, not greedy substitution.
- **KV safety:** target KV length after each step MUST equal the prefix length
  plus accepted tokens; rejected draft KV MUST be truncated/rolled back before
  the next step. Draft provider state (`commit`/`rollback`) follows the same
  accepted prefix. A rollback failure is a fatal request error, never silently
  continue.
- **Metrics:** every proposal/verification updates `SpecMetrics` counters;
  rejected tokens are counted as `draft_rejected`, not decode tokens. Fallback
  to non-speculative decode sets `fallback_used` and increments
  `fallback_steps`.
- **Disable path:** `DraftKind::None` or `max_draft_tokens == 0` bypasses the
  entire mechanism and uses baseline decode; `allow_fallback` permits per-
  request disable when acceptance is below `min_acceptance_milli` (implementations
  may use a sliding window; policy must be deterministic/configurable).
- **Draft source constraints:** no hosted/external network draft; draft models
  are local files in the same self-contained model/profile family or in-repo
  deterministic mechanisms (n-gram). `DraftKind::External` is reserved for
  future local extensions only.

---

## 7. Early-exit contracts

```cpp
namespace qwan::perf {

struct EarlyExitConfig {
    bool enabled = false;
    uint32_t min_layers = 1;          // never exit before this
    uint32_t max_layers = 0;          // 0 => full model depth
    // Per-layer exit heads/classifiers are model-specific extension data;
    // profile_id and serialized classifier locations must be declared.
    std::string profile_id;
    bool require_confidence_margin = true;
    float confidence_threshold = 0.0f; // calibrated; no default magic value
    uint32_t reserved = 0;
};

enum class ExitDecision : uint8_t {
    Continue = 0,
    Exit = 1,
    ForcedFullDepth = 2
};

struct ExitState {
    uint32_t layers_executed = 0;
    ExitDecision decision = ExitDecision::Continue;
    float confidence = 0.0f;
    uint32_t exit_layer = 0;          // 0 if not exited
    bool fallback_full_depth = false;
};

class EarlyExitController {
public:
    virtual ~EarlyExitController() = default;
    // Observe a layer boundary; returns decision for the next layer.
    virtual Status observe_layer(uint32_t layer_index,
                                 const float* hidden_state,
                                 uint64_t token_index,
                                 const EarlyExitConfig& cfg,
                                 ExitDecision& decision,
                                 float& confidence) = 0;
    virtual Status finalize(uint32_t token_index, ExitState& state) = 0;
    // Active parameter accounting for the executed depth.
    virtual uint64_t active_parameters(uint32_t layers_executed) const = 0;
};

}  // namespace qwan::perf
```

Contract rules:

- Early exit is an extension: v2.0 stored graphs and their validation remain
  unchanged. If a graph has no exit heads/profile or the runtime lacks the
  extension, `enabled` MUST be treated as unavailable; returning an error when
  explicitly required, otherwise running full depth with
  `fallback_full_depth = true` and reporting it.
- Exit policy MUST be deterministic for fixed hidden states/config; batching
  may execute a shared max depth while recording each token's independent
  decision/state. Skipped-layer outputs are final hidden states per the exit
  head's declared semantics (the extension profile owns the head math and
  tolerance).
- `layers_executed` MUST be reflected in active-parameter and bytes/token
  accounting; latent/exit overhead (classifier params and compute) MUST be
  counted, not hidden.
- Interaction with speculative decode: the target verification applies the
  target exit policy consistently to candidate tokens; a draft provider's
  earlier exit cannot force target verification to accept a token whose full
  target path would differ. If an exit head decides differently for a candidate
  token than the baseline path, verification MUST treat the candidate under
  the target's declared policy and report the fallback/decision difference.

---

## 8. Request scheduling contracts (continuous batching)

The existing `qwan::runtime` scheduler (`scheduler.hpp`) schedules graph nodes
within one execution; it is NOT the request-level scheduler. Define:

```cpp
namespace qwan::perf {

enum class RequestState : uint8_t {
    Queued, Prefill, Decode, Finished, Cancelled, Failed
};

enum class SchedulingPolicy : uint8_t {
    Fifo = 0,
    FairShare = 1,
    LatencyFirst = 2
};

struct RequestSpec {
    uint64_t request_id = 0;
    std::vector<uint32_t> prompt_tokens;
    uint32_t max_output_tokens = 0;
    uint64_t seed = 0;
    uint32_t priority = 0;
    uint64_t slot = 0;                 // KV slot id allocated by scheduler
    bool prefix_cache_allowed = true;
    bool allow_spec_decode = true;
    bool allow_early_exit = true;
    uint64_t arrival_ns = 0;           // filled by scheduler/clock
};

struct SchedulerConfig {
    uint32_t max_batch_tokens = 0;     // token budget per step
    uint32_t max_concurrent_requests = 1;
    uint32_t max_prefill_tokens_per_step = 0; // chunked prefill
    uint32_t max_decode_tokens_per_step = 0;
    uint32_t max_total_context_tokens = 0;
    uint64_t memory_budget_bytes = 0;
    SchedulingPolicy policy = SchedulingPolicy::FairShare;
    uint32_t preemption_enabled = 0;   // 0/1; profile semantics
    uint32_t prefix_cache_max_bytes = 0;
    uint32_t kv_block_tokens = 0;      // matches KvPageConfig when paged
    std::string profile_id;
};

struct ScheduledItem {
    uint64_t request_id = 0;
    uint32_t phase = 0;                // 0=prefill chunk, 1=decode step
    uint64_t token_offset = 0;         // for prefill chunk
    uint32_t token_count = 0;          // prompt tokens or 1 (decode)
    uint64_t slot = 0;
};

struct StepPlan {
    uint64_t step_id = 0;
    std::vector<ScheduledItem> items;
    uint64_t total_tokens = 0;
    bool has_prefill = false;
    bool has_decode = false;
    // Token classes are assigned by the scheduler/engine and reconciled with
    // perf counters; cached/retrieval tokens are not scheduled as decode.
};

struct SchedulerMetrics {
    uint64_t admitted_requests = 0;
    uint64_t completed_requests = 0;
    uint64_t cancelled_requests = 0;
    uint64_t failed_requests = 0;
    uint64_t prefill_tokens = 0;
    uint64_t decode_tokens = 0;
    uint64_t preemptions = 0;
    uint64_t steps = 0;
    uint64_t queue_wait_ns_sum = 0;
};

struct RequestProgress;  // defined below

class EngineScheduler {
public:
    virtual ~EngineScheduler() = default;
    virtual Status configure(const SchedulerConfig& cfg) = 0;
    // Admit/queue a request. Returns status (e.g. resource exhausted).
    virtual Status submit(const RequestSpec& req) = 0;
    // Build the next step plan according to policy/token/memory budgets.
    // Returns Cancelled/empty plan when no work is runnable.
    virtual Status next_step(StepPlan& out) = 0;
    // Report completion/progress for scheduled items; updates KV/lengths and
    // releases slots on finish/cancel/failure.
    virtual Status complete(const StepPlan& plan,
                            const std::vector<RequestProgress>& progress) = 0;
    virtual Status cancel(uint64_t request_id) = 0;
    virtual SchedulerMetrics metrics() const = 0;
};

struct RequestProgress {
    uint64_t request_id = 0;
    RequestState state = RequestState::Decode;
    uint32_t produced_tokens = 0;
    bool error = false;
    std::string error_message;
    // token timestamps / TTFT / ITL accounting are collected by the caller;
    // the scheduler only owns admission/ordering/state.
};

}  // namespace qwan::perf
```

Contract rules:

- `next_step` MUST be deterministic for a fixed request arrival order,
  configuration, and completion history; it must enforce configured token and
  memory budgets without oversubscribing KV capacity.
- Scheduling MUST NOT alter single-request numerical output; batched execution
  may change reduction order only within `neural-ir.md` §8 tolerance and must
  not mix per-request seeds/KV states.
- Chunked prefill items include `token_offset`; decode items have
  `token_count == 1` unless speculative verification is represented as a
  multi-token target step (declare the semantics in the plan's phase/profile
  and count accepted tokens correctly). Cached/retrieval-only responses are
  not inserted as neural decode items.
- Cancellation releases KV/slot resources; failed requests do not leave
  dangling refcounts. Fairness/preemption policy must avoid starvation and be
  observable in `metrics()`.
- The existing graph-node scheduler may be invoked inside each step to order
  graph nodes; it must not be confused with `EngineScheduler` in reports.

---

## 9. Kernel and backend contracts

```cpp
namespace qwan::perf {

struct KernelCall;     // defined below
struct ExecutionTrace; // defined in §10.4

struct CpuFeatures {
    bool sse2 = false, sse4_1 = false, sse4_2 = false;
    bool avx = false, avx2 = false, fma = false;
    bool avx512f = false, avx512bw = false, avx512dq = false, avx512vl = false;
    bool avx512_vnni = false;
    bool neon = false, arm_fp16 = false, arm_dotprod = false;
    bool os_ymm_state = false, os_zmm_state = false;
    std::string arch; // "x86_64", "aarch64", ...
};

CpuFeatures detect_cpu_features() noexcept;

enum class PrecisionMode : uint8_t {
    Tolerant = 0, // allowed by neural-ir.md §8 tolerance
    Strict   = 1  // 1e-6 relative / exact where required
};

struct KernelHints {
    KernelId preferred_kernel_id;      // empty = let selector choose
    BackendId preferred_backend;       // "cpu", "igpu", "auto"
    PrecisionMode precision = PrecisionMode::Tolerant;
    bool deterministic = false;
    bool allow_fusion = true;
    bool allow_fallback = true;
    uint32_t thread_count_hint = 0;    // 0 = runtime default
    uint64_t bandwidth_budget_hint = 0; // bytes/s, 0 = unknown
    std::string kernel_profile;        // profile/config id
};

struct KernelCapability {
    KernelId id;
    std::string op;                    // canonical op name or recipe id (R1..R7)
    BackendId backend = "cpu";
    std::vector<QuantFormat> quant_formats;
    std::vector<std::string> dtypes;   // "f32","f16","i8","i4",...
    bool supports_fusion = false;
    bool strict_deterministic = false;
    bool thread_safe = true;
    uint32_t max_threads = 0;          // 0 = unlimited
};

struct KernelRequirements {
    std::string op;
    QuantFormat weight_format = QuantFormat::None;
    QuantScheme weight_scheme = QuantScheme::None;
    uint32_t group_size = 0;
    std::vector<std::string> input_dtypes;
    std::vector<std::string> output_dtypes;
    uint64_t m = 0, n = 0, k = 0;
    uint64_t context_tokens = 0;
    bool needs_activation = false;
    bool needs_attention_mask = false;
    bool needs_backward = false;
    bool paged_kv = false;
    KvCompression kv_compression = KvCompression::None;
    PrecisionMode precision = PrecisionMode::Tolerant;
};

struct KernelCost {
    double estimated_bytes = 0.0;
    double estimated_flops = 0.0;
    double estimated_seconds = 0.0;
    bool bandwidth_bound = true;
    std::string rationale;
};

class KernelProvider {
public:
    virtual ~KernelProvider() = default;
    virtual std::vector<KernelCapability> capabilities() const = 0;
    // Returns cost estimate; Unsupported if requirements cannot be met.
    virtual Status estimate(const KernelRequirements& req,
                            const CpuFeatures& feats,
                            const KernelHints& hints,
                            KernelCost& out) const = 0;
    // Execute via the existing executor contract; must set outputs only on
    // success. `trace` may be null.
    virtual Status execute(const KernelCall& call,
                           ExecutionTrace* trace) = 0;
};

struct KernelCall {
    KernelId kernel_id;
    const void* const* inputs = nullptr;
    uint32_t input_count = 0;
    void* const* outputs = nullptr;
    uint32_t output_count = 0;
    const KernelRequirements* requirements = nullptr;
    uint32_t thread_count = 1;
    void* workspace = nullptr;
    uint64_t workspace_size = 0;
};

struct KernelSelection {
    KernelId kernel_id;
    BackendId backend = "cpu";
    KernelCost cost{};
    bool used_fallback = false;
    std::string reason;
};

// Selector implements perf-kernels.md precedence (explicit -> hints -> cost ->
// portable). Deterministic for fixed inputs/capabilities.
class KernelSelector {
public:
    explicit KernelSelector(const CpuFeatures& feats);
    Status register_provider(std::unique_ptr<KernelProvider> provider);
    Status select(const KernelRequirements& req,
                  const KernelHints& hints,
                  KernelSelection& out) const;
    std::vector<KernelCapability> all_capabilities() const;
};

// Optional heterogeneous backend (perf-kernels.md §6).
struct BackendInfo {
    BackendId id;
    std::string vendor;
    std::string device_name;
    std::string driver_version;
    std::string api_name;
    uint64_t shared_memory_bytes = 0;
    bool is_unified_memory = false;
    bool supports_fp16 = false;
    bool supports_int8 = false;
};

struct CapabilitySnapshot {
    CpuFeatures cpu{};
    std::vector<KernelCapability> kernels;
    std::vector<BackendInfo> backends;
    std::vector<std::string> extensions; // negotiated extension/profile ids
    std::string selected_profile;
};
using BackendCapabilities = CapabilitySnapshot;

struct ComputeKernelDesc {
    KernelId kernel_id;
    std::string entry_point;
    std::string binary_id;             // precompiled/in-repo blob id, no download
    uint32_t workgroup[3] = {0, 0, 0};
    std::vector<std::string> bindings; // logical buffer/arg names
    PrecisionMode precision = PrecisionMode::Tolerant;
    KernelId cpu_fallback_id;          // required
};

class ComputeBackend {
public:
    virtual ~ComputeBackend() = default;
    virtual Status info(BackendInfo& out) const = 0;
    virtual Status enumerate_devices(std::vector<BackendInfo>& out) const = 0;
    virtual Status create_buffer(uint64_t bytes, bool shared_memory,
                                 BufferHandle& out) = 0;
    virtual void destroy_buffer(BufferHandle handle) = 0;
    virtual Status map(const BufferHandle& buf, void** host_ptr, uint64_t* bytes) = 0;
    virtual Status upload(const BufferHandle& buf, const void* src, uint64_t bytes) = 0;
    virtual Status download(void* dst, const BufferHandle& buf, uint64_t bytes) = 0;
    virtual Status load_kernel(const ComputeKernelDesc& desc, KernelHandle& out) = 0;
    virtual Status submit(const KernelLaunch& launch) = 0;
    virtual Status synchronize(uint64_t timeout_ms) = 0;
    virtual void shutdown() = 0;
};

}  // namespace qwan::perf
```

Contract rules:

- `detect_cpu_features` never executes unsupported instructions and never
  throws; unknown architecture returns all false except portable flags.
- `KernelSelector` selection is deterministic and reproducible; if
  `hints.allow_fallback == false` and no kernel matches, return
  `Unsupported` (not a silent slow path). With fallback enabled, it returns the
  portable CPU kernel and marks `used_fallback`/reason. Provider registration
  order MUST NOT change selection for equal capabilities; tie-break by stable
  kernel id priority defined by capabilities/cost model.
- `KernelProvider::execute` must write outputs only on success; if a provider
  fails, `KernelSelector`/caller may retry on a fallback kernel only with a
  clean output buffer and identical inputs/requirements (per `perf-kernels.md`
  §8). Workspace allocation failures return `OutOfMemory`.
- Kernel ids and capabilities are reported in `ExecutionTrace` and benchmark
  JSON. CPU-only providers must always register for every canonical op.
- `ComputeBackend` instance/device selection is explicit; no backend may make
  network calls or fetch code/data. `binary_id` refers to in-repo/preinstalled
  kernel artifacts or runtime-compiled from bundled source; failure falls back.
- `shared_memory` buffers on UMA map the same DRAM; explicit upload/download
  bytes MUST be counted in measurement when copies occur. Backend methods are
  called only if a backend is available; `BackendUnavailable` is handled by
  disabling that backend for the run.

---

## 10. qbin perf descriptor and metadata flow

### 10.1 Compiler -> qbin -> runtime flow

```text
.qms model + tokenizer + tensors
        │
        ▼
compiler frontend/IR/backend (A08–A10)
  - computes shapes, quant profiles, layer/attention/head parameters
  - may compute declared active-param estimates, fusable patterns, hints
        │
        ▼
.qbin v2 writer
  - baseline tensors/graph/quant metadata unchanged (qbin-v2.md)
  - optional Meta key "perf.descriptor" (value_type=5 bytes) carrying a
    deterministic canonical TLV blob (below); unknown keys are ignored by
    v2.0 readers (qbin-v2.md §11), so banks without/with it load normally
        │
        ▼
runtime loader (A14) + perf metadata reader
  - parse optional TLV; validate against actual tensors/graph/shapes
  - if absent/malformed/version-mismatch: ignore with diagnostic, derive
    fallback metadata from TensorDesc/Graph tables
        │
        ▼
executor + kernel selector + KV/render/perf counters
  - use declared hints + derived shapes + capabilities to plan/select
  - record executed kernels, active params, bytes, token classes
        │
        ▼
perf report / qwan bench (perf-measure.md JSON)
```

### 10.2 TLV descriptor format (`perf.descriptor`, version 1)

`Meta` value bytes reside inside the String section data blob per
`qbin-v2.md` §11. The perf descriptor is a canonical binary record:

```text
Header (16 bytes):
  magic[8]        = "QPERF1\0\0"  (0x51 0x50 0x45 0x52 0x46 0x31 0x00 0x00)
  version u16 LE  = 1
  flags u16 LE    = 0 (reserved; unknown flags => ignore descriptor)
  record_count u32 LE
  header_crc32c u32 LE = CRC32C over header bytes 0..11
Records (repeated record_count times), sorted by key bytes (unsigned lex):
  key_len u16 LE
  value_type u8   (0=u64,1=i64,2=f64,3=bool,4=string,5=bytes)
  reserved u8     = 0
  value_len u32 LE
  key[ key_len ]  (UTF-8, ASCII identifiers)
  value[ value_len ] (u64/i64/f64 8B LE; bool 1B; string/bytes raw)
No padding between records; trailing bytes must be absent.
```

Well-known keys (all optional; unknown keys ignored; duplicate keys invalid):

| Key | Type | Meaning |
|---|---|---|
| `perf.profile` | string | Profile id (e.g. `p0`, `p1`, `p2`, custom) |
| `perf.quant.effective_bits` | f64 | Declared effective weight bits/param |
| `perf.active_param_count` | u64 | Compiler-declared active params per token (dense/no routing) |
| `perf.total_param_count` | u64 | Total stored params |
| `perf.layer_count` | u64 | Transformer layer count |
| `perf.hidden_size` | u64 | `d` |
| `perf.ffn_size` | u64 | `f` |
| `perf.heads` | u64 | Query heads |
| `perf.kv_heads` | u64 | KV heads |
| `perf.head_dim` | u64 | `D_head` |
| `perf.vocab_size` | u64 | Vocabulary rows |
| `perf.kv.bytes_per_token` | u64 | Expected KV bytes/token (f16/default profile) |
| `perf.kv.layout` | string | `contiguous` / `paged` hint |
| `perf.kv.compression` | string | `none`/`f16`/`int8`/`int4` hint |
| `perf.moe.experts` | u64 | Expert count (extension) |
| `perf.moe.top_k` | u64 | Top-k experts |
| `perf.exit.layers` | u64 | Expected/available exit depth hint |
| `perf.extension.<id>` | string/bytes | Extension profile metadata; runtime ignores unknown ids |
| `perf.tensor.<name>.hint` | string | Optional tensor kernel/quant hint |
| `perf.node.<id>.hint` | string | Optional per-node kernel/fusion hint |

Rules:

- The descriptor is **advisory**. Actual tensors/graph/quant metadata are
  authoritative; a descriptor whose counts/shapes contradict the tensors or
  graph is invalid and MUST be ignored with a diagnostic (never used to
  reinterpret data).
- The descriptor MUST be deterministic: keys sorted, no timestamps, no
  pointer values, stable string encoding. `build.created_unix` remains the only
  informational non-determinism in the bank.
- Extension sections: this spec does not define new mandatory `qbin` section
  IDs. Extension payloads beyond `Meta` MUST use a future versioned,
  non-required section assigned by `qbin-v2.md` revision or be carried in
  sidecar/runtime-extension storage; older v2.0 readers must remain able to
  skip unknown non-required sections when the format revision allows. Do not
  hijack reserved section IDs.
- `perf-api` parser MUST bound-check sizes against the Meta string-pool slice,
  reject overlapping/key-length/value-length/truncation errors, and never
  execute/load code from descriptor bytes.

### 10.3 Runtime-derived fallback metadata

If the descriptor is absent, runtime derives:

- `total_param_count` and quant summary from `TensorDesc`/section 33;
- layer/shape dimensions from graph attrs where available, else from tensor
  shapes/names using documented heuristics, marking basis `derived`/`estimated`;
- active params from executed graph trace when available, else estimated from
  shape counts and profile, marking basis accordingly;
- KV bytes from attention config / graph attrs and KV dtype/compression;
- kernel/fusion hints from deterministic selector heuristics.

The report MUST state the basis; estimated values MUST NOT be presented as
measured or declared.

### 10.4 Perf counters and report bridge

```cpp
struct ExecutionTrace {
    std::vector<KernelSelection> selections; // per executed op/kernel
    uint64_t fallback_count = 0;
    uint64_t fusion_applied = 0;
    uint64_t fusion_fallbacks = 0;
    uint64_t active_param_count = 0;
    std::string active_param_basis; // "declared"|"derived"|"estimated"
    uint64_t modeled_weight_bytes = 0;
    uint64_t modeled_kv_bytes = 0;
    uint64_t modeled_activation_bytes = 0;
    uint64_t kv_pages_allocated = 0;
    double elapsed_ns = 0.0;
    // JSON emission is owned by the native perf harness / adapter; field names
    // map to perf-measure.md §7 (accounting/throughput/latency/tokens/cache/
    // memory/thermal), never fabricated when unobserved.
};

struct PerfCounterSnapshot {
    uint64_t prefill_tokens = 0;
    uint64_t decode_tokens = 0;
    uint64_t draft_proposed = 0;
    uint64_t draft_accepted = 0;
    uint64_t draft_rejected = 0;
    uint64_t cached_tokens = 0;
    uint64_t retrieval_tokens = 0;
    uint64_t prefix_cache_hits = 0;
    uint64_t prefix_cache_misses = 0;
    uint64_t fallback_events = 0;
    uint64_t first_token_ns = 0;      // relative to request start
    std::vector<uint64_t> itl_ns;     // per-token intervals
    uint64_t request_start_ns = 0;
    uint64_t request_end_ns = 0;
    // memory/thermal fields are left null/absent if unobserved; the report
    // layer fills host-sampled values with source notes.
};

struct PerfReportBuilder {
    Status set_environment(const EnvironmentSnapshot& env);
    Status set_config(const PerfRunConfig& cfg);
    Status set_trace(const ExecutionTrace& trace);
    Status add_request(const PerfCounterSnapshot& counters);
    Status finalize(PerfReport& out); // validates required fields
    std::string to_json() const;      // qwan-bench-v1 + perf block
};

class NativePerfHarness {
public:
    virtual ~NativePerfHarness() = default;
    virtual Status open_bank(const std::string& path,
                             bool strict_validation,
                             BankIdentity& out) = 0;
    virtual Status capabilities(BackendCapabilities& out) = 0;
    virtual Status run_case(const PerfCaseSpec& spec,
                            PerfCaseResult& out) = 0; // warmup + iterations + counters
    virtual void cancel() = 0;
};

}  // namespace qwan::perf
```

`EnvironmentSnapshot`, `BankIdentity`, `PerfRunConfig`, `PerfCaseSpec`,
`PerfCaseResult`, `PerfReport` are aggregate structs whose fields mirror
`perf-measure.md` §7 (`model`, `environment`, `config`, `perf`, `results`).
Field names in JSON are normative in `perf-measure.md`; C++ member spelling may
mirror them with snake_case. `PerfReportBuilder::finalize` MUST reject reports
missing required environment/seed/sample fields when a claim (non-synthetic)
is requested and MUST label synthetic runs as `synthetic: true` with their
backend label.

---

## 11. Integration boundaries with Run 1 and Run 2

### 11.1 Run 1 engine components (frozen in Run 2)

| Existing component | Perf integration contract | Adoption rule |
|---|---|---|
| `include/qbin/format.hpp`, `src/qbin/io/reader.hpp` | Additive parsing of optional `Meta` `perf.descriptor`; no change to required header/directory/section validation. | Bank without descriptor loads identically. Descriptor parse errors are diagnostics, not load failures (unless strict debug mode). |
| `qbin::TensorDesc`, `src/qbin/tensors/quant.hpp` | `QuantProfile` adapter maps baseline `i8`/`i4` schemes exactly; extensions not encodable in v2.0 descriptors. | Never rewrite existing tensor bytes or reinterpret extension formats as `i4`. |
| `src/runtime/dense/{linear,quant_dense,matmul,batching}.hpp` | `KernelProvider` adapter wraps `linear_forward`, `quant_linear_forward`, `quant_matmul_f32`, `quant_matmul_int8_f32`, `quantize_activation_int8`; extended quant/int8 paths added as providers. | Existing APIs remain callable and unchanged; provider returns Unsupported when shape/dtype/quant not supported. |
| `src/runtime/ops/{norm,activations,elementwise,softmax,tensor_ops}.hpp` | Fusion recipes R2/R6 adapters; canonical ops remain fallback. | Fused path may only run when legality checks pass; otherwise call existing ops. |
| `src/runtime/attention/{attention,kv_cache,sequence}.hpp` | `KvCacheExt` baseline adapter wraps `KvCache`; fused forward R4 replaces canonical attention only if tolerance/legality pass; compressed/paged KV extension implements `KvCacheExt`; backward adapter available for training graphs. | Default remains existing `KvCache` f32 contiguous unless configured. `AttentionConfig`/mask/GQA semantics unchanged. |
| `src/runtime/loader/{loader,memory_planner,executor,scheduler}.hpp` | `ExecutionTrace`/`PerfCounterSnapshot` collected from executor; `KernelSelector` selects kernels per node; `EngineScheduler` is a new request-level layer above graph scheduling. | Existing `KernelRegistry`/`KernelFn`/`GraphExecutor` APIs stay usable; optional perf hooks must not break `ExecutorOptions` defaults. |
| `src/compiler/{ir,backend}/` | Optional pass computes `perf.descriptor` from IR/backend metadata; no change to canonical graph or requirement bits. | Compiler may omit descriptor; deterministic when present. |
| `src/train/` | Training uses same kernels/backward recipes (R4 backward); perf budget/quant inference profiles are not training claims. | Training must not require perf extension; optional instrumentation only. |

Adapter strategy: implement perf extension headers and an adapter layer under
`src/runtime/perf/` that wraps existing types/functions; avoid duplicating
existing semantics. When a Run 1 API cannot express an extension (for example
paged KV), implement the extension class and convert at the boundary (baseline
adapter for existing calls).

### 11.2 Run 2 CLI / product components

| Run 2 surface | Integration point | Contract |
|---|---|---|
| `cli/src/commands/bench/` (`runner.py`, `models.py`, `suites.py`, `harness.py`, `compare.py`, `export.py`, `cli.py`) | Consumes native perf report JSON (`qwan-bench-v1` + `perf` block) or runs its own synthetic workloads with `demo-local-synthetic` label. | MUST NOT fabricate `measured` fields; maps `perf-measure.md` fields; keeps existing `qwan bench` flags/JSON envelope compatible; baseline comparison uses same gate fields; synthetic label preserved. |
| `qwan bench` command (`cli-commands.md` §11.2) | Native adapter selection via backend contract; `--seed` default 0; `--iterations/--warmup` recorded; `--out`/`--format` render full report. | Missing native benchmark capability returns backend unsupported diagnostic (exit 7 per CLI spec), not demo numbers. Demo/synthetic suite selection must be explicit and labeled. |
| `qwan doctor` | Reports ISA/backend/extensions availability (`capabilities`). | Read-only probes; no build/GPU requirement; missing iGPU is informational, not failure. |
| `qwan chat` / `qwan serve` / config | Optional profile/extension toggles (KV compression, paging, spec decode, early exit, backend preference) with documented defaults off. | Unsupported option fails clearly or falls back only when configured; never silently changes semantics/quality defaults. Unknown config keys handled per config spec. |
| `qwan inspect` | Displays optional perf descriptor/quant/KV hints if present. | Missing descriptor is shown as absent; derived values labeled. |
| Packaging/install/CI | No new mandatory dependencies; optional backend libraries detected at runtime only. | Core build remains C++17 + pthreads; CI may later compile test adapters but swarm does not run builds/tests. |

### 11.3 Compatibility and versioning rules

1. **v2.0 bank compatibility is absolute:** any `.qbin` that validates before
   this spec MUST still load and run with the v2.0 baseline path; optional perf
   metadata never turns a previously valid bank into an invalid one (except
   explicit debug/strict checks that may report malformed optional metadata as a
   warning).
2. **Feature negotiation:** runtime queries `capabilities` and enables an
   extension only if the provider/backend/profile is present and validated.
   Unknown extension/profile ids are ignored/disabled, not crashed on.
3. **API major:** `perf.descriptor` magic/version and the `perf` report block
   are versioned. Additive fields are allowed within a major; incompatible
   semantic changes require a new version and adapter mapping.
4. **No external code/data:** descriptor bytes and `.qbin` never load host code
   or fetch data; kernels/backends are compiled into the runtime or shipped
   in-repo/preinstalled optional libraries. No external inference runtime or
   hosted service.
5. **Error propagation:** status mapping never loses failure; executor returns
   false/error; CLI maps native capability gaps to documented backend error
   codes per `cli-commands.md`; benchmark/report failures are explicit statuses
   (`failed`/`skipped`/`invalid`), not silently zeroed metrics.
6. **Thread safety:** registry/capability tables are immutable after
   initialization or shared-lock protected; concurrent requests use isolated
   KV slots/workspaces; returned trace/metrics are per-request or synchronized.

---

## 12. Conformance requirements

An implementation conforms to this spec when:

- all baseline adapters compile and function without any extension backend;
- the v2.0 loader/executor behavior, checksums, validation, and reference
  semantics are unchanged for banks without perf metadata;
- `perf.descriptor` parsing is deterministic, bounds-safe, and advisory;
- quantization baseline mapping matches `qbin-v2.md` exactly and extension
  profiles fail safely/`Unsupported` when unavailable;
- KV baseline adapter reproduces `KvCache` semantics; extension rollback/prefix
  invariants hold;
- kernel selection/fallback is deterministic and observable; every canonical op
  has a portable kernel path;
- perf counters and report fields map losslessly to `perf-measure.md` §7, with
  unknowns emitted as `null` and synthetic runs labeled;
- no external inference/AI dependency, network fetch, or GPU requirement is
  introduced.

Verification during swarm work is by inspection only; runtime conformance,
performance, and correctness measurements remain human/CI integration work
under `perf-measure.md`.
