# QWAN Instant Training C++ API and Progress Hooks

Status: normative, Run 3 schema `training.api.v1`.
Authority for the thesis, budgets and acceptance language is
[`training-thesis.md`](training-thesis.md); method algorithms are in
[`training-methods.md`](training-methods.md); persisted artifacts are in
[`training-adapters.md`](training-adapters.md); the one-pass workflow and CLI
contract are in [`training-onepass.md`](training-onepass.md).

This document specifies the shared public C++ surface used by instant-training
methods, the one-pass compiler, artifact/registry code, the evaluation
harness, the CLI/NDJSON layer, the TUI feed and the Run 1 bridges. It defines
contracts and value semantics, not a requirement to implement every operation
in one translation unit. No performance or quality statement here is measured
evidence for hypotheses H1-H8.

Normative keywords are MUST, MUST NOT, SHOULD, SHOULD NOT and MAY. All public
names below are normative unless marked "informative" or "implementation
detail". Values written as defaults or bounds are normative configuration
defaults; numeric planning constants are estimates from thesis section 3.

---

## 0. Layering, headers and language rules

### 0.1 Layers

```text
CLI parser/renderer (Python, cli/src/commands/train/)
  -> generated command request / C++ public API (this document)
      -> method + one-pass + evaluation implementation
          -> runtime graph hooks (forward/backward/teacher)
          -> qbin v3/v2 reader and derived writer
          -> artifact/registry files on local storage
  <- typed result/events <- NDJSON writer and TUI QueueFeed
```

- The Python CLI owns argument parsing, terminal rendering, file/config
  precedence and signal-to-`CancelToken` forwarding. It MUST NOT reimplement
  method selection, budget math, artifact validation, gate evaluation or JSON
  report derivation. The C++ library owns those semantics and MUST NOT depend
  on Python, Textual, Rich, a terminal, a process spawn API or a network
  client.
- `include/qwan/training/*.hpp` is the only public training API. Internal
  headers under `src/train/` are implementation details and may change without
  notice. Run 1 compatibility is exposed only through section 9.
- All code is C++17, standard library only, in namespace `qwan::training`.
  Third-party JSON, tensor, crypto or UI libraries MUST NOT appear in the
  public headers. Callers may supply signing/verification backends through the
  interfaces in section 4.5; a backend is optional and absence fails closed
  for required signatures.
- The API is thread-safe only as stated per type. No hidden global mutable
  state, locale-dependent formatting, address-derived seed, wall-clock seed or
  unordered-container iteration order may affect a result.

### 0.2 Public header map

| header | contents |
|---|---|
| `qwan/training/types.hpp` | primitive views, digests, enums, `Result<T>`, `Error`, canonical JSON/hex helpers |
| `qwan/training/base.hpp` | `BaseOpenOptions`, `BaseView`, `BaseFingerprint` |
| `qwan/training/budget.hpp` | `BudgetSpec`, `PlanRequest`, `Plan`, `BudgetMeter`, `StageLease`, `CancelToken`, `Clock`, `RunWorkspace` |
| `qwan/training/artifacts.hpp` | QTRAIN1 reader/writer, QADP/QFWP/QKND/QJOB codecs, signatures, registry |
| `qwan/training/onepass.hpp` | `CorpusCursor`, `SourceRegistry`, `OnePassCompiler`, holdout/dedup/curriculum types |
| `qwan/training/methods.hpp` | `GraphExecutor`, method configs, `Method`, `MethodSelector`, `MethodComposer` |
| `qwan/training/instant.hpp` | `InstantConfig`, `InstantRequest`, `InstantTrainer`, `InstantResult` |
| `qwan/training/session.hpp` | online/fast-weight `TrainingSession`, `SessionManager` |
| `qwan/training/evaluate.hpp` | `EvaluationHarness`, metrics, gates, report types |
| `qwan/training/events.hpp` | `TrainEvent`, `ProgressSink`, JSONL/TUI sinks, NDJSON mapping |
| `qwan/training/bridges.hpp` | Run 1 and qbin reader/writer bridges |
| `qwan/training/training.hpp` | umbrella include of all public headers above |

Headers MUST be self-contained and include only what they use. Stable schemas
and enum wire values are versioned; C++ class layout is not an ABI promise.
Handle classes are move-only unless stated; value types are copyable.

### 0.3 Errors, results and exit mapping

All fallible public operations return `Result<T>`; exceptions MUST NOT cross
the public boundary. A callback that throws is caught and converted to
`ErrorCode::kInternal` with the stage/message, unless its documentation says
otherwise. No operation writes a partial active artifact before returning
success.

```cpp
enum class ErrorCode : uint16_t {
    kOk = 0,
    kInvalidArgument, kUsage, kConfig, kValidation, kNotFound, kConflict,
    kPermission, kIoError, kUnsupportedFeature, kUnsupportedCapability,
    kUnsupportedProjection, kBaseMismatch, kTokenizerMismatch,
    kIndexFingerprintMismatch, kKnowledgeConflict, kDataLeakage,
    kOnepassViolation, kInsufficientData, kInsufficientEvidence,
    kQualityGateFailed, kGuardFailed, kBudgetInfeasible, kBudgetExceeded,
    kCancelled, kIntegrity, kBadAdapter, kBadFastWeight, kBadDelta,
    kBadJob, kStateLimit, kParamLimit, kMergeRankLimit,
    kNumericalDivergence, kSecondOrderStalled, kFastWeightUnstable,
    kInternal
};

enum class ExitCode : int32_t {
    kOk = 0, kFailure = 1, kUsage = 2, kConfig = 3, kValidation = 4,
    kConflict = 5, kIo = 6, kQualityGate = 7, kBudget = 8,
    kCancelled = 130, kTerminated = 143
};

struct Diagnostic {
    std::string severity;   // "error", "warning", "info"
    std::string code;       // stable per-error subcode, e.g. "E_SHAPE"
    std::string message;
    std::string field;      // optional dotted path
    std::string source_id;  // optional source/corpus identity
    uint64_t byte_offset = 0;
};

struct Error {
    ErrorCode code = ErrorCode::kInternal;
    std::string message;
    std::string stage;      // plan,bind,open,read,compile,curriculum,adapt,evaluate,commit,cleanup
    std::vector<Diagnostic> diagnostics;
    bool has_byte_offset = false;
    uint64_t byte_offset = 0;
    int32_t exit_code = static_cast<int32_t>(ExitCode::kFailure);
};
```

`Result<T>` exposes `ok()`, `bool`, `value()`/`operator*` (precondition: ok),
`error()` (precondition: !ok), and `error_code()`. `Result<void>` is a
specialization with the same `ok()`/`error()` accessors. `ExitCode` mapping
for instant mode is normative as follows; non-instant `qwan train` keeps the
Run 2 mapping in `cli-commands.md`.

| ErrorCode | instant `ExitCode` |
|---|---:|
| `kUsage` | 2 |
| `kConfig` | 3 |
| `kInvalidArgument`, `kValidation`, `kBaseMismatch`, `kTokenizerMismatch`, `kIndexFingerprintMismatch`, `kKnowledgeConflict`, `kDataLeakage`, `kOnepassViolation`, `kInsufficientData`, `kBadAdapter`, `kBadFastWeight`, `kBadDelta`, `kBadJob` | 4 |
| `kNotFound` | 4 for missing source/eval/base path; 5 only for existing-artifact lookup conflict defined by the CLI |
| `kConflict`, `kIntegrity` | 5 for registry/output conflict; 8 for corrupt input artifact is mapped by the owning reader to `kBad*`/`kIntegrity` as documented |
| `kPermission`, `kIoError` | 6 |
| `kQualityGateFailed`, `kGuardFailed`, `kInsufficientEvidence` | 7 |
| `kBudgetInfeasible`, `kBudgetExceeded`, `kStateLimit`, `kParamLimit`, `kMergeRankLimit` | 8 |
| `kCancelled` | 130 (SIGTERM signal path 143) |
| `kUnsupportedFeature`, `kUnsupportedCapability`, `kUnsupportedProjection`, `kNumericalDivergence`, `kSecondOrderStalled`, `kFastWeightUnstable`, `kInternal` | 1 |

A reader that rejects a corrupt artifact returns `kIntegrity` with the exact
subcode; the CLI's artifact-open path maps integrity failure to exit 8 only
for the global `qwan` CLI commands that use `cli-commands.md` section 4, and
to exit 4 for instant job input validation. This distinction is made in one
helper `to_exit_code(Error, CliMode)` and recorded in the JSON error object so
`ok` and the process code always agree.

### 0.4 Value helpers

```cpp
struct ByteView { const uint8_t* data = nullptr; uint64_t size = 0; };
struct MutableByteView { uint8_t* data = nullptr; uint64_t size = 0; };
struct FloatView { const float* data = nullptr; uint64_t size = 0; };

struct Digest32 { std::array<uint8_t, 32> bytes{}; };
struct Digest64 { std::array<uint8_t, 64> bytes{}; };

Result<Digest32> sha256(ByteView data);
Result<Digest32> sha256_stream(const std::function<Result<ByteView>()>& next);
uint32_t crc32c(ByteView data);
uint32_t crc32(ByteView data);
std::string to_hex(ByteView bytes);
Result<std::vector<uint8_t>> from_hex(const std::string& hex);
std::string canonical_json_v1(const JsonObject& value); // section 6.3 of training-adapters.md
```

`JsonObject` is an internal value tree with object/array/string/integer/
boolean/null/number-tagged-string leaves matching the canonical JSON v1
rules in `training-adapters.md` section 6.3. `canonical_json_v1` MUST sort
object keys by UTF-8 bytes and MUST NOT use locale or general shortest-float
printing. The public API never exposes a `double` as an unquoted JSON number.

---

## 1. Base binding and `BaseFingerprint`

```cpp
enum class BaseFormat : uint8_t { kQbinV2 = 2, kQbinV3 = 3 };
enum class SectionLookup : uint8_t { kAbsent, kPresent };

struct BaseOpenOptions {
    bool verify_checksums = true;
    bool verify_integrity = true;
    bool require_index = false;
    bool require_tokenizer = false;
    bool tolerate_newer_minor = false; // qbin-v3 section 22 rules
};

struct TensorInfo {
    uint32_t tensor_id = 0;
    uint16_t dtype = 0;
    uint32_t rank = 0;
    std::array<uint64_t, 8> dims{};
    uint64_t byte_size = 0;
};

class BaseView {
public:
    static Result<BaseView> open_read_only(const std::string& path,
                                           const BaseOpenOptions& options = {});
    BaseView(BaseView&&) noexcept;
    BaseView& operator=(BaseView&&) noexcept;
    BaseView(const BaseView&) = delete;
    BaseView& operator=(const BaseView&) = delete;
    ~BaseView();

    BaseFormat format() const noexcept;
    uint16_t version_major() const noexcept;
    uint16_t version_minor() const noexcept;
    const std::string& normalized_path() const noexcept;
    uint64_t file_size() const noexcept;
    const Digest32& file_sha256() const noexcept;

    // Computes/returns the cached semantic digest defined in adapters section 1.
    Result<Digest32> base_fingerprint() const;
    Result<Digest32> tokenizer_fingerprint() const;
    Result<Digest32> index_fingerprint() const; // only when an index section is present
    SectionLookup has_section(uint32_t section_id) const noexcept;
    Result<ByteView> section_payload(uint32_t section_id) const;

    Result<TensorInfo> tensor(uint32_t tensor_id) const;
    // Resolves a LINEAR graph node and verifies its frozen weight is [out,in].
    Result<LinearTarget> resolve_linear_target(const std::string& node_name,
                                               uint32_t expected_tensor_id) const;
    Result<std::vector<std::string>> select_default_targets(
        const TargetSelectionPolicy& policy) const;
    // Read-only path for compatible qbin v2.0 files; v3 files return kUnsupportedFeature.
    Result<qbin::ByteView> raw_mapped_bytes() const;
};
```

- `BaseView::open_read_only` MUST open the file read-only, validate the
  container (`qbin-v3.md` rules, including v2 compatibility) and never create
  or truncate anything. It MUST NOT compute the semantic fingerprint by a
  second file read after bytes were already consumed for training; the
  implementation may compute it while opening or from the same mapping.
- `BaseFingerprint::compute(BaseView&)` is a free function equivalent to
  `base_fingerprint()` and uses the normalization of
  `training-adapters.md` section 1.2. Fingerprint computation MUST reject an
  unparsable included section rather than hashing unknown bytes.
- `BaseView` data is immutable after open. Sharing a `BaseView` between
  threads for reads is allowed once its lazy fingerprint caches are
  synchronized. The writer side MUST verify the base file bytes and mtime
  were unchanged before commit; a change yields `kBaseMismatch` and no active
  pointer update.

---

## 2. Budget, planning, cancellation and workspace

### 2.1 Reference planning profile

```cpp
struct HardwareProfile {
    std::string name = "LAPTOP_100USD_R0";
    MeasurementSource source = MeasurementSource::kEstimated;
    uint32_t cores = 4;
    uint32_t clock_mhz = 1800;
    uint32_t avx2_lanes = 8;
    uint64_t ram_bytes = 8ull * 1024 * 1024 * 1024;
    double gflops_per_second = 12.0;     // estimate
    double read_mb_per_s = 200.0;        // estimate
    double write_mb_per_s = 100.0;       // estimate
    double tokenizer_mtok_per_s = 2.0;   // estimate
    double index_mb_per_s = 0.75;        // estimate
};
```

The default profile values are planning estimates, not measured facts. Every
`Estimate` carries `source` (`estimated` or `measured`); a `measured` field
MUST have caller-supplied timing/FLOP evidence recorded in the report and
MUST NOT be inferred from wall time of a run that had a different workload.

### 2.2 Plans and limits

```cpp
struct BudgetSpec {
    double seconds = 5.0;                    // instant range [0.5, 60.0]
    uint64_t max_source_bytes = 0;           // 0 = planner-derived; hard byte cap when >0
    uint64_t max_tokens = 0;                 // 0 = planner-derived
    uint64_t max_steps = 0;                  // 0 = planner-derived
    uint64_t max_trainable_params = 0;       // 0 = thesis default min(2% base, 1,000,000)
    uint64_t max_state_bytes = 8ull * 1024 * 1024; // fast-weight/persistent state cap
    uint64_t max_rss_bytes = 0;              // 0 = profile limit (8 GiB planning)
    uint64_t max_spill_bytes = 256ull * 1024 * 1024;
    uint64_t max_artifact_bytes = 0;         // 0 = bound from plan (default 256 MiB)
    uint64_t max_record_bytes = 1ull * 1024 * 1024;
    double holdout_fraction = 1.0 / 16.0;    // [1/64, 1/4]
    double checkpoint_every_seconds = 0.0;   // 0 = disabled below 10 s
    uint32_t threads = 0;                    // 0 = profile default/min(4)
    bool allow_large_adaptation = false;     // batch mode only; sets instant=false
    bool allow_degraded_retrieval = false;
};

struct PlanRequest {
    BudgetSpec budget;
    HardwareProfile hardware;
    uint64_t source_declared_bytes = 0; // metadata only; stdin uses max_source_bytes
    uint64_t source_estimated_records = 0;
    bool source_is_stdin = false;
    bool has_eval = false;
    bool has_qrels = false;
    bool has_labels = false;
    bool has_teacher = false;
    MethodId requested_method = MethodId::kAuto;
    uint64_t base_non_embedding_params = 0;
    uint64_t base_params = 0;
    bool base_has_index = false;
    bool base_has_tokenizer = false;
    std::vector<std::string> requested_targets;
};

struct StageEstimate {
    std::string stage;          // open,read,compile,adapt,evaluate,commit,cleanup
    double wall_seconds = 0.0;
    double lower_bound_seconds = 0.0;
    uint64_t bytes = 0;
    uint64_t tokens = 0;
    uint64_t steps = 0;
    uint64_t trainable_params = 0;
    uint64_t working_memory_bytes = 0;
    MeasurementSource source = MeasurementSource::kEstimated;
    bool required = true;
};

struct Plan {
    bool feasible = false;
    BudgetSpec effective;
    MethodId selected = MethodId::kAuto;
    std::vector<MethodId> rejected_methods;
    std::vector<StageEstimate> stages;
    double estimated_wall_seconds = 0.0;
    double reserve_seconds = 0.0;   // open+eval+write+slack
    uint64_t max_bytes = 0;
    uint64_t max_tokens = 0;
    uint64_t max_steps = 0;
    uint64_t max_trainable_params = 0;
    std::string infeasible_reason;  // stable subcode when !feasible
    std::vector<Diagnostic> diagnostics;
};
```

`Planner::plan(const PlanRequest&)` MUST compute the seconds decomposition of
`training-onepass.md` sections 2.1-2.2 with checked arithmetic, reserve
validation/evaluation/commit/slack before adaptation, share one budget across
all planned stages and return `feasible=false` with a reason when the minimum
viable plan cannot fit. It MUST NOT read source content; it may stat regular
files and use declared bytes. A `--dry-run` returns this plan only.

### 2.3 Meter, leases, cancellation

```cpp
class Clock {
public:
    virtual ~Clock() = default;
    virtual uint64_t monotonic_ns() = 0; // steady, elapsed time source
    virtual uint64_t wall_unix_ms() const = 0;
};
Clock& steady_clock();   // process monotonic clock adapter
Clock& manual_clock();   // deterministic caller-driven clock for tooling; not a production timing claim

class CancelToken {
public:
    void request_cancel() noexcept;      // thread-safe, idempotent
    bool cancelled() const noexcept;
    // Sleeps/waits up to max_wait and returns true once cancelled.
    bool wait_for_cancel(uint32_t max_wait_ms) const;
};

struct Charge {
    double wall_seconds = 0.0;
    uint64_t read_bytes = 0;
    uint64_t written_bytes = 0;
    uint64_t tokens = 0;
    uint64_t steps = 0;
    uint64_t working_bytes = 0; // peak memory request for this unit
};

class BudgetMeter {
public:
    BudgetMeter(const Plan& plan, Clock& clock, CancelToken* cancel = nullptr);
    Result<void> start(); // idempotent; MUST be called before first source read

    double elapsed_seconds() const noexcept;
    double remaining_seconds() const noexcept;
    uint64_t remaining_tokens() const noexcept;
    uint64_t remaining_steps() const noexcept;
    uint64_t remaining_bytes() const noexcept;
    bool deadline_exceeded() const noexcept;
    const Plan& plan() const noexcept;

    // Atomic check-and-reserve for a bounded unit. Fails kCancelled,
    // kBudgetExceeded or kBudgetInfeasible without starting the unit.
    Result<void> admit(const Charge& estimate, const std::string& stage);
    Result<void> charge(const Charge& actual, const std::string& stage);
    Result<void> check_cancel() const;
    Result<void> checkpoint_point() const; // cancellation check + progress deadline check
    Result<void> reserve_eval_and_commit(); // called by planner/orchestrator before adapt

    // A lease is a live reservation for one unit; release(actual) commits
    // actual usage and returns unused reservation. Leases are move-only and
    // must be released or allowed to expire by the end of the unit.
    class Lease {
    public:
        Lease(Lease&&) noexcept; Lease& operator=(Lease&&) noexcept;
        Lease(const Lease&) = delete; Lease& operator=(const Lease&) = delete;
        Result<void> release(const Charge& actual);
        ~Lease();
    };
    Result<Lease> acquire(const Charge& estimate, const std::string& stage);
};
```

- A method MUST obtain a lease/admit result before every source chunk read,
  compile flush, microbatch, optimizer step and validation batch. A lease
  that cannot be granted stops at the boundary without partial commit.
- `checkpoint_point()` MUST be called at least every 100 ms during long CPU
  work and before every chunk/batch/step. Cancellation MUST be observed within
  250 ms on any supported code path; a second SIGINT is handled by the CLI
  process stack and may terminate immediately.
- Elapsed time is charged against the same job budget across checkpoints and
  resume; `remaining_seconds()` never resets on resume. `manual_clock()` may
  be used by offline tooling and produces `source="manual"` timing labels, not
  measured product claims.

### 2.4 Job workspace

```cpp
class RunWorkspace {
public:
    static Result<RunWorkspace> create(const std::string& root,
                                       const std::string& job_id,
                                       uint64_t max_spill_bytes);
    RunWorkspace(RunWorkspace&&) noexcept;
    ~RunWorkspace(); // removes temp/spill files only; never registry/store artifacts

    const std::string& temp_dir() const noexcept;
    Result<std::string> create_temp_file(const std::string& prefix);
    Result<ByteView> read_back_staged(const std::string& path) const;
    Result<void> fsync_file(const std::string& path) const;
    Result<void> cleanup() noexcept; // idempotent, called on every exit path
};
```

The workspace MUST be created on the same filesystem as the registry store
when a commit is planned so the final rename is atomic. It MUST never open a
base artifact for write and MUST never delete a path outside its owned job
prefix. On failure/cancel/over-budget, cleanup removes every file it created.

---

## 3. Artifact codecs, registry, signatures and projection

### 3.1 QTRAIN1 container

```cpp
enum class PackageKind : uint16_t {
    kUnknown = 0,
    kAdapterSet = 1,     // QADP
    kFastWeight = 2,     // QFWP
    kKnowledgeDelta = 3, // QKND
    kJobState = 4,       // QJOB
    kProvenance = 5,
    kEvaluation = 6,
    kSignature = 7
};

enum class PayloadRef : uint16_t {
    kPrimary = 0, kAdapter = 1, kKnowledge = 3, kJob = 4,
    kProvenance = 5, kEvaluation = 6, kSignature = 7
};

struct PayloadId { PackageKind kind; uint32_t id = 0; };
struct PackageEntryInfo {
    PackageKind kind; uint16_t flags; uint32_t payload_version;
    uint32_t payload_id; uint64_t offset; uint64_t size;
    uint32_t crc32c; uint32_t crc32; Digest32 sha256;
    bool has_sha256 = false; bool required = false;
};

struct PackageVerifyOptions {
    bool verify_payload_crc = true;
    bool verify_sha256 = true;
    bool verify_signatures = false;       // required for execution if package SIGNED
    bool require_supported_payloads = true;
    SignaturePolicy signature_policy;     // section 3.5
};

class QtrainReader {
public:
    static Result<QtrainReader> open_path(const std::string& path,
                                          const PackageVerifyOptions& options = {});
    static Result<QtrainReader> open_bytes(ByteView bytes,
                                           const PackageVerifyOptions& options = {});
    PackageKind primary_kind() const noexcept;
    const std::vector<PackageEntryInfo>& entries() const noexcept;
    Result<ByteView> payload(PayloadId id) const;
    Result<ByteView> primary_payload() const;
    Result<Digest32> file_sha256() const noexcept;
    bool deterministic() const noexcept;
    bool signed_package() const noexcept;
};

class QtrainWriter {
public:
    explicit QtrainWriter(PackageKind primary_kind);
    void set_payload(PayloadId id, ByteView bytes, bool required = false);
    void clear_payload(PayloadId id);
    void set_deterministic(bool value); // true => created_unix=0 and DETERMINISTIC flag
    Result<void> sign(Signer& signer, const SignatureOptions& options = {});
    Result<void> attach_provenance(ByteView canonical_json);
    Result<void> attach_evaluation(ByteView canonical_json);
    Result<std::vector<uint8_t>> build() const;
};
```

- Writer checks the exact header/directory/alignment/CRC rules in
  `training-adapters.md` section 2 and sorts entries by `(kind, payload_id)`.
  A kind 1-4 primary package has exactly one primary payload id 0 with
  `required=true`. Kind 7 is the only signature payload; CRC32C/CRC32 are
  integrity checks only and MUST NOT be described as authenticity.
- Reader validation order is header CRC, directory/table CRC, entry CRC32C
  and CRC32, optional SHA-256, then payload structure. Signature verification
  runs before an `open_path` result is returned when `SIGNED` is set and
  `verify_signatures` is true; an execution loader MUST use true. A metadata
  inspection may open without verification only when it returns no semantic
  payload access and reports `signature=unverified`.

### 3.2 Adapter packages (QADP)

```cpp
enum class AdapterMethodId : uint32_t {
    kLora = 1, kRetrievalSparse = 2, kFewshot = 3, kDistilled = 4
};
enum class AdapterDtype : uint8_t { kF32 = 1, kF16 = 2 };
enum class TensorRole : uint8_t {
    kA = 0, kB = 1, kBias = 2, kNormWeight = 3, kNormBias = 4,
    kRetrievalTable = 5, kStudentDelta = 6
};
enum class AuxKind : uint16_t {
    kRetrievalSparse = 1, kFewshotSupport = 2, kDistillMeta = 3,
    kStackManifest = 4, kProvenanceDigest = 5, kOptimizationMeta = 6
};

struct LoraTargetSpec {
    std::string node_name;
    uint32_t target_tensor_id = 0;
    uint64_t in_features = 0;
    uint64_t out_features = 0;
    bool has_bias = false;
    bool has_norm_weight = false;
    bool has_norm_bias = false;
};

struct LoraInit {
    uint64_t seed = 0;
    uint32_t rank = 8;
    float alpha = 8.0f;
    float dropout = 0.0f;
    AdapterDtype dtype = AdapterDtype::kF32;
};

class AdapterBuilder {
public:
    AdapterBuilder();
    explicit AdapterBuilder(const BaseView& base);
    void set_base_fingerprint(const Digest32& fp);

    // Adds a full adapter entry. `A/B` must have exact [rank,in] / [out,rank]
    // shapes and are copied before input buffers go out of scope.
    Result<uint32_t> add_lora_entry(const std::string& name,
                                    AdapterMethodId method,
                                    const LoraInit& init,
                                    const std::vector<LoraTargetSpec>& targets,
                                    const std::vector<float>& a,
                                    const std::vector<float>& b);
    Result<uint32_t> add_retrieval_sparse(const std::string& name,
                                          const RetrievalBoostTable& table);
    Result<void> set_stack_manifest(const StackManifest& manifest);
    Result<void> set_fewshot_support(const std::vector<Digest32>& example_digests,
                                     uint32_t example_count);
    Result<void> set_distill_meta(const DistillMeta& meta);
    Result<void> set_optimization_meta(const OptimizationMeta& meta);
    Result<void> set_provenance_digest(const Digest32& digest);
    Result<std::vector<uint8_t>> build(const AdapterBuildOptions& options = {}) const;
};

struct AdapterEntry {
    uint32_t entry_id = 0; AdapterMethodId method; std::string name;
    uint32_t rank = 0; float alpha = 0; float dropout = 0;
    uint64_t seed = 0; uint32_t step_count = 0; uint64_t token_count = 0;
    Digest32 support_digest; bool active = true; bool frozen = false;
    uint32_t first_tensor = 0; uint32_t tensor_count = 0;
    std::vector<AuxKind> aux_kinds;
};

class Adapter {
public:
    static Result<Adapter> parse(ByteView qadp_payload, const BaseView* base = nullptr);
    static Result<Adapter> open_package(const QtrainReader& package, const BaseView* base = nullptr);
    const Digest32& base_fingerprint() const noexcept;
    std::vector<AdapterEntry> entries() const;
    Result<std::vector<float>> tensor(uint32_t entry_id, uint32_t desc_id) const;
    Result<StackManifest> stack_manifest() const;
    Result<std::vector<DictionaryEntry>> dictionary() const;
    Result<void> validate(const BaseView& base, const AdapterValidationOptions& options = {}) const;
    // Explicit non-mutating operations; both return a fresh payload/package.
    Result<Adapter> merged(const MergeOptions& options) const;
    Result<std::vector<uint8_t>> freeze_fast_weight(const FastWeightSnapshot& snapshot,
                                                    const FreezeOptions& options) const;
    Result<std::vector<uint8_t>> to_qadp_payload() const;
};
```

- `Adapter::parse` enforces `base_fingerprint` equality when a base is
  supplied and all QADP flags/descriptor/finiteness rules in
  `training-adapters.md` section 3. A mismatch returns `kBaseMismatch`;
  shape or blob/version errors return `kBadAdapter`.
- QADP v1 stores only f32/f16 tensors. A reader validates every finite value
  after casting to f32; no implicit quantization, rank truncation or silent
  padding is allowed. Stack/merge ordering and QAST validation follow section
  3.6 of `training-adapters.md`; an unrepresentable sum fails
  `kMergeRankLimit`.
- `StackManifest` has explicit order/weights and is stored in aux kind 4 when
  generated; `entries()` order and application order are both exposed so
  reports can record `stack_order`.

### 3.3 Fast-weight snapshots (QFWP)

```cpp
struct FastWeightConfig {
    uint32_t default_rank = 4;
    float lr_ttt = 0.01f;          // [1e-4, 0.1]
    float decay = 0.99f;           // [0.9, 0.999]
    float state_norm_cap = 4.0f;   // [0.1, 32.0]
    uint32_t segment_tokens = 32;  // [8, 128]
    bool partial_segment_update = false;
    bool deterministic = true;
    uint64_t session_seed = 0;
    uint64_t max_state_bytes = 8ull * 1024 * 1024;
};

struct FastWeightEntry {
    uint32_t target_tensor_id = 0; std::string node_name;
    uint32_t rank = 0; float alpha = 0.0f;
    std::vector<float> a; // [rank, in]
    std::vector<float> b; // [out, rank]
    uint64_t update_count = 0;
    bool active = true; bool frozen = false; bool clamped = false;
};

class FastWeightSnapshot {
public:
    static Result<FastWeightSnapshot> parse(ByteView qfwp_payload, const BaseView* base = nullptr);
    static Result<FastWeightSnapshot> open_package(const QtrainReader& package,
                                                   const BaseView* base = nullptr);
    const Digest32& base_fingerprint() const noexcept;
    const std::string& session_id() const noexcept;
    const FastWeightConfig& config() const noexcept;
    uint64_t update_total() const noexcept;
    std::vector<FastWeightEntry> entries() const;
    Result<std::vector<uint8_t>> to_qfwp_payload() const;
};

class FastWeightSession {
public:
    FastWeightSession(const BaseView& base, std::string session_id,
                      FastWeightConfig config, const std::vector<LoraTargetSpec>& targets);
    FastWeightSession(const FastWeightSession&) = delete;
    FastWeightSession& operator=(const FastWeightSession&) = delete;
    ~FastWeightSession();

    const std::string& session_id() const noexcept;
    Result<void> reset();
    // Applies the current low-rank delta to one frozen LINEAR target:
    // y = base_out + (alpha/rank) * x * A^T * B^T. Inputs are row-major
    // [rows, in]; output [rows, out] is added to base_out.
    Result<void> apply_delta(uint32_t tensor_id, uint32_t rows,
                             const float* x, const float* base_out,
                             float* out) const;
    // One TTT update from one complete segment; `grad_a`/`grad_b` are grads
    // of the self-supervised loss w.r.t. current A/B, already reduced in f32.
    Result<void> update_segment(uint32_t tensor_id, const SegmentGrad& grad);
    Result<void> clamp_state();
    Result<FastWeightSnapshot> snapshot(const SnapshotOptions& options = {}) const;
    Result<void> restore(const FastWeightSnapshot& snapshot);
    uint64_t updates() const noexcept;
    bool suspended() const noexcept;
    Result<FastWeightSnapshot> freeze_for_commit() const; // returns copy; does not activate
};
```

- `FastWeightSession::restore` requires equal base fingerprint, session ID
  and target schema; otherwise `kBaseMismatch` or `kBadFastWeight`. A session
  never mutates `BaseView` or any registry pointer. A QFWP payload is
  rejected by `Adapter::parse` (`kUnsupportedCapability`/`kBadAdapter`); the
  only path to activation is `Adapter::freeze_fast_weight` (a new validated
  QADP), evaluation, and explicit registry commit.
- On non-finite update/state or norm overflow, the session resets state and
  records the event; repeated resets beyond the policy return
  `kFastWeightUnstable`. A latency/budget suspension sets `suspended()` and
  continues base-only forward without claiming an update.

### 3.4 Knowledge deltas (QKND)

```cpp
class QkndDelta {
public:
    static Result<QkndDelta> parse(ByteView qknd_payload, const BaseView* base = nullptr);
    static Result<QkndDelta> open_package(const QtrainReader& package,
                                          const BaseView* base = nullptr);
    const Digest32& base_fingerprint() const noexcept;
    bool is_overlay() const noexcept;
    bool is_complete_index() const noexcept;
    std::vector<QkndSectionInfo> sections() const;
    Result<ByteView> section_payload(uint32_t qbin_section_id) const;
    Result<void> validate_against(const BaseView& base) const;
};

class KnowledgeOverlay {
public:
    // Read-only logical view: base sections + delta with global ID remapping,
    // dedup, conflict checks and recomputed offsets. Never mutates `base`.
    static Result<KnowledgeOverlay> open(const BaseView& base, const QkndDelta& delta);
    uint64_t document_count() const noexcept;
    uint64_t term_count() const noexcept;
    Result<ByteView> normalized_document(uint64_t global_doc_id) const;
    Result<RetrievalIndexView> index_view() const;
    Result<PatternView> pattern_view() const;
    Result<ReasoningView> reasoning_view() const;
    Result<OverlayDeltaReport> delta_report() const;
};

class QkndCompiler {
public:
    explicit QkndCompiler(const QkndCompileOptions& options);
    // Streaming/additive API used by OnePassCompiler; every mutation is
    // charged to the meter before it allocates or flushes.
    Result<void> begin(const BaseView& base, BudgetMeter* meter);
    Result<void> add_document(const CompiledDocument& doc);
    Result<void> finalize_index();
    Result<void> set_structured_tables(const StructuredTables& tables);
    Result<void> set_provenance_digest(const Digest32& digest);
    Result<std::vector<uint8_t>> build_payload();
};
```

- `QkndDelta::parse` accepts only the section IDs and required combinations
  listed in `training-adapters.md` section 5.2. Any other ID returns
  `kBadDelta`; base/index/tokenizer mismatch returns the precise mismatch
  code. Overlay merge validation detects conflicting external IDs, conflicting
  pattern keys and conflicting symbol/rule edges as `kKnowledgeConflict`.
- `KnowledgeOverlay` is a deterministic, read-only view. A runtime without
  the `knowledge_overlay` capability MUST report `kUnsupportedCapability` and
  MUST NOT claim answer improvement from a QKND it cannot apply.
- `QkndCompiler` emits payloads with the qbin-v2/v3 record layouts for
  sections 64-71, 80-84 and 96-103. It MUST NOT emit any section ID outside
  that set and MUST NOT reinterpret plain text as rules or facts.

### 3.5 Signatures

```cpp
enum class SignatureAlgorithm : uint16_t {
    kEd25519 = 1, kEcdsaP256Sha256 = 2, kRsaPssSha256 = 3, kCustom = 4
};

struct Signer {
    virtual ~Signer() = default;
    virtual SignatureAlgorithm algorithm() const = 0;
    virtual Result<ByteView> public_key() const = 0;
    virtual Result<ByteView> sign(ByteView digest32) = 0;
};

struct SignatureVerifier {
    virtual ~SignatureVerifier() = default;
    virtual bool supports(SignatureAlgorithm algorithm) const = 0;
    virtual Result<bool> verify(SignatureAlgorithm algorithm,
                                ByteView public_key, ByteView message,
                                ByteView signature) const = 0;
    virtual bool is_trusted(const KeyIdentity& key) const = 0;
};

struct SignatureOptions {
    bool require_trusted = false;
    bool mark_key_embedded = false;
    uint64_t created_unix = 0; // MUST be 0 for deterministic builds
};
```

`Signer::sign` MUST sign the exact 32-byte package digest from
`training-adapters.md` section 2.6 (not its preimage). Verification uses the
algorithms/encodings of qbin v3 section 21.2. If no verifier backend is
installed, opening a `SIGNED` package for execution MUST fail closed with
`kUnsupportedCapability`; metadata inspection may report `unverified` and
must not expose semantic payloads as trusted. `crc32c`/`crc32` are never
authenticity evidence.

### 3.6 Job checkpoints (QJOB)

```cpp
struct JobCursorState {
    std::string source_id;
    uint64_t source_ordinal = 0;
    uint64_t byte_offset = 0;
    Digest32 consumed_prefix_sha256; // over exact bytes consumed before offset
    uint64_t records_delivered = 0;
    uint64_t duplicates_skipped = 0;
    std::string stage;
    std::vector<uint8_t> continuation_blob; // canonical future cursor state, bounded
};

class QjobCheckpoint {
public:
    static Result<QjobCheckpoint> parse(ByteView qjob_payload, const BaseView* base = nullptr);
    static Result<QjobCheckpoint> open_package(const QtrainReader& package,
                                               const BaseView* base = nullptr);
    const Digest32& base_fingerprint() const noexcept;
    const Digest32& config_digest() const noexcept;
    const std::string& job_id() const noexcept;
    uint16_t stage() const noexcept;
    uint16_t stop_reason() const noexcept;
    uint64_t completed_steps() const noexcept;
    uint64_t tokens_seen() const noexcept;
    uint64_t budget_elapsed_ns() const noexcept;
    uint64_t source_bytes_read() const noexcept;
    bool timed_resume() const noexcept;
    bool resumable() const noexcept;
    Result<JobCursorState> cursor() const;
    Result<std::optional<Adapter>> partial_adapter() const;
    Result<std::optional<FastWeightSnapshot>> partial_fast_weight() const;
    Result<ByteView> embedded_section(uint32_t section_id) const; // 120..127 only
    Result<std::vector<uint8_t>> to_qjob_payload() const;
};

class JobCheckpointer {
public:
    explicit JobCheckpointer(const CheckpointOptions& options);
    Result<std::vector<uint8_t>> capture(const JobStateView& state) const;
    Result<void> restore(const QjobCheckpoint& checkpoint, JobStateView& state) const;
};
```

- QJOB parser validates the 224-byte header, flags/presence consistency,
  embedded sections 120-127 under qbin-v3 rules, optional partial adapter/
  fast-weight payload references and cursor digest. It is never an active
  model artifact and MUST NOT be passed to `Adapter::parse`.
- Resume requires equal base fingerprint, config digest, schema/toolchain
  version; mismatch returns `kBaseMismatch`/`kBadJob`. Restored elapsed time is
  charged to the same budget. A resume under a wall-clock horizon MUST set
  `timed_resume=true` and is reported as potentially differing in step count;
  fixed-horizon deterministic resume restores RNG/optimizer/cursor exactly.

### 3.7 Registry and transaction API

```cpp
enum class ScopeKind : uint8_t { kAdapter = 1, kKnowledge = 2, kSession = 3 };

struct RegistryScope {
    ScopeKind kind = ScopeKind::kAdapter;
    Digest32 base_fingerprint;
    std::string scope_id; // user/model/session identity; required for kSession
};

struct ArtifactRecord {
    Digest32 artifact_digest;
    PackageKind kind;
    uint64_t bytes = 0;
    Digest32 base_fingerprint;
    std::string stored_path;
    bool active = false;
    bool candidate = false;
    uint64_t generation = 0;
    std::vector<std::string> pin_reasons;
};

struct CommitRequest {
    RegistryScope scope;
    std::string staged_path;
    std::vector<std::pair<PayloadId, std::string>> extra_candidate_paths;
    bool activate = true;
    bool allow_degraded = false;
    std::string job_id;
};

class ArtifactRegistry {
public:
    static Result<ArtifactRegistry> open(const std::string& root);
    Result<std::vector<ArtifactRecord>> active(const RegistryScope& scope) const;
    Result<ArtifactRecord> resolve(const Digest32& digest) const;

    // Atomic transaction: validate staged package, compute digest, rename into
    // content-addressed store, then atomically update the scope generation.
    Result<ArtifactRecord> commit(const CommitRequest& request);
    // Stores candidate only, no pointer update. Requires validated package.
    Result<ArtifactRecord> store_candidate(const CommitRequest& request);
    Result<void> rollback(const RegistryScope& scope);
    Result<void> pin(const Digest32& digest, const std::string& reason);
    Result<void> unpin(const Digest32& digest, const std::string& reason);
    Result<GcReport> collect_garbage(const GcPolicy& policy);
    Result<RegistryHealth> verify_health() const;
};
```

Commit rules are those of `training-adapters.md` section 7 and
`training-methods.md` section 11: atomic temp+rename, fsync best effort, no
base writes, no partial active pointer, rollback only if the previous
generation validates and matches its base, GC only unreferenced artifacts.
A conflicting existing digest with different bytes returns `kIntegrity`
(exit 5 in instant mode); a busy lock returns `kConflict`.

### 3.8 Projection into qbin v3

```cpp
enum class ProjectionMode : uint8_t { kFull, kPartialExplicit };

struct ProjectionRequest {
    ProjectionMode mode = ProjectionMode::kFull;
    const BaseView* target_base = nullptr; // required for adapter projection
    std::string writer_target_path;         // empty => build bytes only
    bool materialize_fast_weights = true;
    bool preserve_sidecar = true;
    BudgetMeter* meter = nullptr;
};

struct ProjectionReport {
    Digest32 derived_file_sha256;   // zero when bytes only
    std::string derived_path;
    std::vector<uint32_t> written_sections;
    std::vector<std::string> omitted_fields;
    Digest32 derived_base_fingerprint;
    bool complete = false;
};

Result<std::vector<uint8_t>> project_adapter_to_qbin_v3(
    const Adapter& adapter, const BaseView& target_base,
    const ProjectionRequest& options, ProjectionReport* report = nullptr);
Result<ProjectionReport> project_adapter_to_qbin_v3_file(
    const Adapter& adapter, const BaseView& target_base,
    const ProjectionRequest& options);
Result<ProjectionReport> project_fast_weight_to_qbin_v3_file(
    const FastWeightSnapshot& snapshot, const BaseView& target_base,
    const ProjectionRequest& options);
Result<ProjectionReport> export_derived_bank_qbin_v3(
    const BaseView& base, const QkndDelta& delta, const std::string& output_path,
    const ProjectionRequest& options);
Result<ProjectionReport> write_job_sections_to_qbin_v3(
    const QjobCheckpoint& job, const BaseView& base, const std::string& output_path,
    const ProjectionRequest& options);
```

Projection MUST follow `training-adapters.md` section 8 exactly: it writes
only existing qbin v3 section IDs (136-138, 144-146, 64-71/80-84/96-103,
120-127), never allocates new IDs, never mutates the base, and fails
`kUnsupportedProjection` rather than silently dropping sparse retrieval
boosts, norm vectors, non-unit stack weights or opaque provenance. A partial
projection is allowed only with `kPartialExplicit`, with every omitted field
listed in `ProjectionReport.omitted_fields` and the original QTRAIN1 package
remaining authoritative.

---

## 4. One-pass corpus API

### 4.1 Read-once source cursor

```cpp
enum class SourceFormat : uint8_t { kAuto, kText, kJsonl };
enum class SourceKind : uint8_t { kFile, kDirectory, kStdin };

struct SourceSpec {
    std::string path;             // "-" for stdin
    SourceKind kind = SourceKind::kFile;
    SourceFormat format = SourceFormat::kAuto;
    bool follow_symlinks = false;
    std::vector<std::string> exclude_patterns;
    uint64_t max_doc_bytes = 2ull * 1024 * 1024;
    uint64_t max_record_bytes = 1ull * 1024 * 1024;
    uint64_t max_chunk_bytes = 64ull * 1024; // [1 KiB, 1 MiB]
};

struct CorpusRecord {
    std::string source_id;
    uint64_t source_ordinal = 0;
    uint64_t byte_offset = 0;
    uint64_t byte_size = 0;
    uint32_t content_crc32c = 0;
    Digest32 content_sha256;
    std::vector<uint8_t> raw_bytes;
    SourceFormat format = SourceFormat::kText;
    std::string external_id;      // JSONL id or generated id
    std::vector<uint8_t> text;    // normalized-ready payload; raw bytes retained above
    std::string split_hint;       // "", "train", "holdout"
    StructuredRecord structured;  // optional JSONL fields
};

enum class CursorState : uint8_t { kRecord, kEnd, kError };

class CorpusCursor {
public:
    virtual ~CorpusCursor() = default;
    // Reads at most max_bytes of not-yet-delivered bytes; no seek/rewind/length.
    virtual Result<CorpusRecord> next(uint64_t max_bytes, BudgetMeter& meter) = 0;
    virtual CursorPosition position() const = 0;
    virtual bool exhausted() const noexcept = 0;
};

struct SourceOpenOptions { SourceSpec spec; bool record_reopen = true; };

class SourceRegistry {
public:
    // Registers at most once per canonical source in a job; a second open of
    // the same path/ordinal generation fails kOnepassViolation.
    Result<std::unique_ptr<CorpusCursor>> open(const SourceSpec& spec);
    bool already_opened(const std::string& canonical_id) const noexcept;
    uint64_t opened_count() const noexcept;
};
```

`CorpusCursor` intentionally has no `seek`, `rewind`, `peek`, `length` or
reopen operation. `position()` returns the delivered offset only. A record
may be returned in pieces internally, but every byte is read through the
meter-checked path once; a dropped partial record's bytes are reported as
`discarded_partial_bytes`. Stdin (`path == "-"`) is allowed only for a
single cursor; attempting a second source with stdin fails
`kOnepassViolation`. Directory ordering, JSONL boundary rules, binary sniff
and truncation behavior are those of `training-onepass.md` sections 1-2.

### 4.2 Compiler, dedup, holdout and curriculum

```cpp
struct OnePassConfig {
    MethodId requested_method = MethodId::kAuto;
    std::string objective = "causal"; // "causal" or "mlm"
    uint32_t max_doc_tokens = 512;    // [64, 2048]
    uint32_t window_tokens = 256;
    uint32_t stride_tokens = 128;
    uint32_t curriculum_window_records = 64;
    uint64_t curriculum_window_bytes = 1ull * 1024 * 1024;
    std::string curriculum = "stream_order"; // or "bounded"
    double holdout_fraction = 1.0 / 16.0;
    bool holdout_from_index = false;
    bool allow_pseudo_qrels = false;
    std::string split_salt;           // canonicalized from job id/seed
    uint64_t seed = 0;
    bool include_adapter = false;
    MethodId adapter_method = MethodId::kAdapterLora;
    uint64_t max_examples = 0;
    uint64_t max_pseudo_examples = 0;
};

struct CurriculumDecision {
    std::string strategy; // stream_order|bounded
    uint32_t lookahead_limit = 0;
    bool hypothesis_h7_tested = false; // MUST be false unless external experiment cited
    std::vector<Digest32> window_order_digest;
};

struct PseudoExample {
    std::vector<int32_t> input_tokens;
    std::vector<int32_t> target_tokens;
    std::vector<uint8_t> valid_positions;
    std::string document_id;
    std::string source_id;
    uint64_t byte_offset = 0;
    bool holdout = false;
    bool synthetic = false;
};

struct OnePassCompileResult {
    std::vector<uint8_t> qknd_payload;
    QkndCompileSummary knowledge;
    std::vector<PseudoExample> train_examples; // bounded by budget
    std::vector<PseudoExample> holdout_examples; // never trained on
    std::vector<Digest32> duplicate_digests;
    uint64_t source_bytes_read = 0;
    uint64_t duplicate_bytes_skipped = 0;
    uint64_t documents = 0;
    uint64_t chunks = 0;
    uint64_t tokens = 0;
    uint64_t pseudo_examples = 0;
    bool truncated = false;
    uint64_t last_consumed_source_offset = 0;
    CurriculumDecision curriculum;
    std::vector<Diagnostic> diagnostics;
};

class OnePassCompiler {
public:
    explicit OnePassCompiler(OnePassConfig config);
    // Runs PLAN/BIND/OPEN/INGEST/COMPILE/CURRICULUM within the shared budget.
    // If the optional adapter is requested, examples are handed to the
    // orchestrator through the callback; no adapter is committed here.
    Result<OnePassCompileResult> compile(
        const BaseView& base, SourceRegistry& sources,
        const std::vector<SourceSpec>& source_specs,
        BudgetMeter& meter, ProgressSink* progress, CancelToken* cancel,
        const PseudoExampleSink* example_sink = nullptr);
};
```

- `compile` MUST NOT open a source twice, read any source byte during a
  dry run, or request bytes without a successful `BudgetMeter::admit`. It
  computes content dedup on raw SHA-256 before normalization, first-seen wins,
  and records duplicate provenance. Holdout membership is a pure function of
  content hash + split salt (never random or order-dependent). Holdout
  examples are never passed to `PseudoExampleSink` or any adapter trainer.
- The default curriculum is `stream_order`. `bounded` uses only the configured
  lookahead window and records `hypothesis_h7_tested=false`; no report may
  claim a curriculum benefit without an attached experiment.
- If no readable non-empty record exists, `compile` returns
  `kInsufficientData`. If an index/table limit would be exceeded, it returns
  `kValidation`/`kBudgetExceeded` and never emits a partial QKND artifact.

---

## 5. Training methods and graph hooks

### 5.1 Graph execution boundary

The runtime owns the base graph. Methods only request forward/backward and
teacher evaluations through this interface; they never write base tensors.

```cpp
struct GraphBatch {
    std::vector<int32_t> token_ids;      // flat row-major
    std::vector<uint32_t> lengths;
    std::vector<uint8_t> loss_mask;      // per token; 1 = valid target
    std::vector<int32_t> labels;         // may be empty for self-supervised
    uint32_t batch_size = 0;
    uint32_t max_len = 0;
};

struct LogitsView {
    const float* data = nullptr;         // [rows, vocab] row-major
    uint64_t rows = 0;
    uint64_t vocab = 0;
};

struct TeacherTopK {
    std::vector<uint32_t> indices;       // [rows, k]
    std::vector<float> logits;           // [rows, k]
    std::vector<float> log_sum_exp;      // [rows]
    uint32_t k = 0;
};

struct AdapterOverlay {
    const Adapter* adapter = nullptr;
    const FastWeightSession* fast_weight = nullptr;
    std::vector<StackItem> stack{};      // explicit order/weights
    bool base_only = false;
};

class GraphExecutor {
public:
    virtual ~GraphExecutor() = default;
    // Forward with `overlay`; fills logits or top-k teacher output. Must be
    // deterministic for fixed batch/overlay. Must never mutate base tensors.
    virtual Result<LogitsView> forward(const GraphBatch& batch,
                                       const AdapterOverlay& overlay,
                                       bool training) = 0;
    // Backpropagates logits gradient only into adapter/fast-weight params;
    // base parameter grads are never materialized.
    virtual Result<AdapterGradients> backward(const GraphBatch& batch,
                                              const AdapterOverlay& overlay,
                                              FloatView grad_logits) = 0;
    // Optional teacher path (base or supplied local teacher). No network.
    virtual Result<TeacherView> teacher_forward(const GraphBatch& batch,
                                                const AdapterOverlay& overlay,
                                                const TeacherOptions& options) = 0;
    virtual Result<AdapterGradients> adapter_gradients_from_logits(
        const AdapterOverlay& overlay, const GraphBatch& batch,
        FloatView grad_logits) = 0;
    virtual Result<std::vector<float>> parameter_values(
        const AdapterRef& ref) const = 0;
    virtual Result<void> set_parameter_values(
        const AdapterRef& ref, FloatView values) = 0;
};
```

`GraphExecutor` implementation may wrap an internal runtime/model; it MUST
support at least the methods a selected plan uses, returning
`kUnsupportedCapability` otherwise. A method MUST NOT infer gradients for a
frozen base tensor. `AdapterGradients` names each tensor by
`(entry_id, desc_id, role)` and stores f32 values with exact shape metadata;
non-finite values fail the step.

### 5.2 Common method contract

```cpp
enum class MethodId : uint8_t {
    kAuto = 0, kAdapterLora, kFastWeightTtt, kOnePassCompile,
    kRetrievalLearn, kDistillTiny, kFewshotGrad, kSecondOrderHf
};

const char* method_id_name(MethodId id) noexcept; // exact stable uppercase string
Result<MethodId> parse_method_id(const std::string& text);

struct MethodContext {
    const BaseView* base = nullptr;
    GraphExecutor* graph = nullptr;
    BudgetMeter* meter = nullptr;
    ProgressSink* progress = nullptr;
    CancelToken* cancel = nullptr;
    RunWorkspace* workspace = nullptr;
    const OnePassCompileResult* compiled = nullptr; // present for ONEPASS consumers
    uint64_t seed = 0;
    std::string job_id;
    EvalSplit* eval_split = nullptr;
    const EvalConfig* eval_config = nullptr;
    bool allow_large_adaptation = false;
};

struct MethodPlan {
    MethodId id = MethodId::kAuto;
    bool feasible = false;
    std::string reason;
    double wall_seconds = 0.0;
    uint64_t trainable_params = 0;
    uint64_t state_bytes = 0;
    uint64_t min_steps = 0;
    uint64_t min_tokens = 0;
    double flops = 0.0;
    MeasurementSource source = MeasurementSource::kEstimated;
    std::vector<MethodId> modifiers;
};

struct MethodOutcome {
    MethodId id = MethodId::kAuto;
    bool completed = false;
    bool skipped = false;
    std::string stop_reason; // complete,budget_exceeded,validation_early_stop,diverged,...
    std::vector<uint8_t> adapter_payload;  // QADP payload when applicable
    std::vector<uint8_t> qknd_payload;     // QKND payload when applicable
    std::vector<uint8_t> qfwp_payload;     // QFWP snapshot when session-only
    MethodMetrics metrics;
    std::optional<double> val_loss;        // nullopt when no validation reserve
    Digest32 artifact_sha256;              // zero when none
    bool ready_for_evaluation = false;
};

class Method {
public:
    virtual ~Method() = default;
    virtual MethodId id() const noexcept = 0;
    virtual Result<MethodPlan> plan(const PlanRequest& request,
                                    const MethodContext& context) const = 0;
    virtual Result<MethodOutcome> run(const MethodRunConfig& config,
                                      MethodContext& context) = 0;
    virtual Result<std::vector<uint8_t>> checkpoint(const MethodContext& context) const = 0;
    virtual Result<void> restore(ByteView checkpoint, MethodContext& context) = 0;
};
```

Every `Method`:

1. uses the caller's `BudgetMeter` and never creates a private clock-based
   loophole; checks `checkpoint_point()` before each read/microbatch/step;
2. uses `SplitMix64` with seeds derived from `JobSeed` and stable string keys
   (never `std::random_device`, address, time or hash-map order);
3. writes no artifact/registry pointer; returns payload bytes plus honest
   counters and `val_loss` only if a validation split was actually evaluated;
4. records rejected alternatives, stop reason, step/token counts, estimated
   vs measured timing, and all failure diagnostics in its outcome;
5. fails with the explicit codes in `training-methods.md` rather than
   silently switching method or substituting zero loss.

### 5.3 Method-specific configs and entry points

```cpp
struct AdapterConfig {
    uint32_t rank = 8;                // 1..32
    float alpha = 0.0f;               // 0 => rank
    float dropout = 0.0f;
    std::vector<std::string> targets;
    uint32_t max_steps = 0;           // 0 = planner-derived
    float lr = 5e-4f;
    float weight_decay = 0.0f;
    float max_grad_norm = 1.0f;
    uint64_t seed = 0;
    std::string schedule = "auto";    // constant|cosine|warmup_cosine|auto
    uint32_t eval_every_steps = 0;    // 0 = default contract
    uint32_t early_stop_patience = 2;
    double early_stop_min_delta = 0.002;
    bool allow_tiny_data = false;
    std::string init = "kaiming_zero_b";
};

struct FastWeightRunConfig {
    FastWeightConfig state;
    uint32_t max_segments = 0;
    bool allow_adam_mode = false;
    double p95_update_budget_ms = 50.0;
};

struct RetrievalLearnConfig {
    uint32_t max_terms = 4096;
    uint32_t max_steps = 40;
    uint32_t max_candidates = 64;
    uint32_t max_query_terms = 32;
    float lr = 0.05f;
    float lambda_l2 = 1e-3f;
    float max_boost = 2.0f;
    float default_k1 = 1.2f;
    float default_b = 0.75f;
    bool calibrate_k1_b = true;
    bool allow_pseudo_qrels = false;
    bool retrieval_rerank_capability = false;
};

struct DistillConfig {
    float tau = 2.0f;
    float lambda_ce = 0.2f;
    float lambda_kd = 1.0f;
    bool topk_mode = false;
    uint32_t topk_k = 32;             // [8, 512]
    uint64_t logit_cache_bytes = 64ull * 1024 * 1024;
    std::string student = "adapter";  // adapter|qbin_template
    std::string teacher_path;         // empty => base
    bool teacher_with_retrieval = false;
    bool allow_scratch_student = false;
    bool store_provenance = false;
    AdapterConfig adapter;
};

struct FewshotConfig {
    std::vector<LabeledExample> support;
    AdapterConfig adapter;
    uint64_t max_inner_steps = 0; // 0 => contract-derived
    bool shuffle = false;
    bool store_provenance = false;
};

struct SecondOrderConfig {
    uint32_t cg_iters = 4;         // 1..12
    float damping = 1e-2f;         // [1e-6, 1e2]
    float relative_tolerance = 0.1f;
    float max_step_norm = 0.0f;    // 0 => 0.1*sqrt(N)
    std::string hvp_mode = "pearlmutter"; // or "central_fd"
    std::string fallback_optimizer = "adamw"; // or "none"
    AdapterConfig wrapped;
    uint64_t max_params = 100000;
    bool allow_large_hf = false;
};

// Direct factories. Each returns a method object that may also be driven
// through the common Method interface.
Result<std::unique_ptr<Method>> make_adapter_lora(const AdapterConfig& config);
Result<std::unique_ptr<Method>> make_fast_weight_ttt(const FastWeightRunConfig& config);
Result<std::unique_ptr<Method>> make_retrieval_learn(const RetrievalLearnConfig& config);
Result<std::unique_ptr<Method>> make_distill_tiny(const DistillConfig& config);
Result<std::unique_ptr<Method>> make_fewshot_grad(const FewshotConfig& config);
Result<std::unique_ptr<Method>> make_second_order_hf(const SecondOrderConfig& config,
                                                     MethodId wrapped_method);

// Explicit frozen-snapshot conversion entry point; never activates.
Result<std::vector<uint8_t>> freeze_fast_weight(
    const FastWeightSnapshot& snapshot, const BaseView& base,
    const FreezeOptions& options = {});
```

Per-method semantics are exactly `training-methods.md` sections 1-7:

- **`LowRankAdapterMethod` (`ADAPTER_LORA`)**: validates targets/fingerprint,
  initializes per-target A/B with `B=0`, trains only adapter parameters with
  f32 grads and AdamW defaults, early-stops only on an actual validation
  reserve, and emits QADP method id 1. It fails `kParamLimit`, `kBaseMismatch`,
  `kBadAdapter`/`kShapeMismatch` (diagnostic), `kNumericalDivergence` or
  `kBudgetExceeded` as specified; it never returns a partial adapter as
  ready.
- **`FastWeightMethod` (`FAST_WEIGHT_TTT`)**: updates only segment-by-segment
  future-visible state, clips and resets on instability/latency, emits a QFWP
  snapshot only (never active); activation requires explicit separate
  `freeze_fast_weight` + evaluation + commit.
- **`OnePassMethod` (`ONEPASS_COMPILE`)**: wraps `OnePassCompiler` and may
  attach an optional adapter to the same package; uses the shared budget,
  rejects deficient/duplicate-only input, and returns QKND plus optional QADP.
- **`RetrievalLearnMethod` (`RETRIEVAL_LEARN`)**: requires a readable index or
  previously compiled QKND and qrels; otherwise uses explicit deterministic
  pseudo-queries only when `allow_pseudo_qrels` is set and labels provenance
  `pseudo`. Emits `RETRIEVAL_SPARSE` QADP/QRSP only if the runtime declares
  `retrieval_boost`; otherwise returns `kUnsupportedCapability`.
- **`DistillMethod` (`DISTILL_TINY`)**: local teacher only; validates
  tokenizer/fingerprint; charges teacher forward/cache to the budget; uses
  full KL or exact top-k + residual mass; emits QADP method id 4 (or explicit
  student delta). No external model/network fallback is possible.
- **`FewshotMethod` (`FEWSHOT_GRAD`)**: requires `k>=1` labeled support
  examples; trains fresh adapter within `max_inner_steps`, records support
  digests and `n_support`; emits QADP method id 3. It never evaluates support
  fit as held-out generalization and never tunes on held-out data.
- **`SecondOrderMethod` (`SECOND_ORDER_HF`)**: wraps one of the above, uses the
  Gauss-Newton HVP/CG/line-search contract in methods section 7.2 with
  checked finite arithmetic, fallback accounting and equal-FLOP reporting;
  rejects `N > 100000` unless explicit `allow_large_hf` and records
  `hvp_count`, `cg_iters`, `line_evals`, `fallback_steps`. It cannot wrap
  `ONEPASS_COMPILE`/`RETRIEVAL_LEARN` as a parameter target.

### 5.4 Selection and composition

```cpp
struct SelectionDecision {
    MethodId selected = MethodId::kAuto;
    std::vector<MethodId> rejected;
    std::vector<std::string> reasons;
    std::vector<MethodId> optional_stages;
};

class MethodSelector {
public:
    // Implements training-methods.md section 8 order and records why every
    // earlier alternative was rejected. Pure on the supplied request/plan.
    static Result<SelectionDecision> select(const PlanRequest& request,
                                            const BaseView& base);
};

struct CompositionRequest {
    std::vector<MethodId> methods; // in intended execution order
    std::vector<MethodId> modifiers;
    PlanRequest plan;
    bool explicit_freeze_stage = false;
};

class MethodComposer {
public:
    // Validates matrix cells and ordering rules in methods sections 9.1-9.3,
    // rejects duplicate tensor training or illegal implicit conversion, and
    // returns a stage graph sharing one BudgetMeter. No stage may reset budget.
    static Result<StageGraph> compose(const CompositionRequest& request,
                                      const BaseView& base,
                                      BudgetMeter& meter);
};
```

`StageGraph` contains ordered stages with `required` flags, per-stage leases,
optional skip policy and the exact evaluation variant names. A required stage
that cannot fit fails the plan with `kBudgetInfeasible`; an optional stage that
cannot fit is recorded `optional_stage_skipped` and the result can be
`degraded_ok` only under the retrieval-only rule. `SECOND_ORDER_HF` is an
optimizer modifier, not a separate training pass; `FAST_WEIGHT_TTT` conversion
is always a separate explicit stage.

---

## 6. Instant trainer orchestration

```cpp
struct InstantConfig {
    BudgetSpec budget;
    HardwareProfile hardware;
    PackageKind output_kind = PackageKind::kAdapterSet; // actual payload combination is derived
    std::string output_path;        // empty => .qwan/artifacts/<job_id>.qtrain
    std::string registry_dir;       // empty => .qwan/registry
    bool activate = true;
    bool dry_run = false;
    bool no_overwrite = false;
    bool allow_degraded_retrieval = false;
    bool allow_large_adaptation = false;
    bool save_candidate_on_gate_failure = false;
    bool checkpoint_enabled = false;
    double checkpoint_every_seconds = 0.0;
    std::string resume_path;
    bool json_output = false;
    bool ndjson_output = false;
    bool tui_requested = false;
    SourceFormat source_format = SourceFormat::kAuto;
    OnePassConfig one_pass;
    MethodId method = MethodId::kAuto;
    MethodRunConfig method_config;
    std::string eval_path, qrels_path, labels_path;
    std::string session_id; // required for FAST_WEIGHT_TTT
    uint64_t seed = 0;
    std::string job_id;     // generated if empty; canonicalized
};

struct InstantRequest {
    InstantConfig config;
    std::vector<SourceSpec> sources;
    std::string base_path;
    std::vector<std::string> warnings;
};

struct InstantPlan {
    Plan plan;
    SelectionDecision selection;
    StageGraph stages;
    bool validation_ok = false;
    std::vector<Diagnostic> diagnostics;
};

struct InstantResult {
    std::string status;             // ok|degraded_ok|quality_gate_failed|...
    ExitCode exit_code = ExitCode::kOk;
    std::string job_id;
    Digest32 base_fingerprint;
    MethodId selected_method = MethodId::kAuto;
    std::string artifact_path;
    Digest32 artifact_digest;
    bool activated = false;
    PackageKind primary_kind = PackageKind::kUnknown;
    std::string evaluation_json;    // canonical qwan.train.evaluation.v1
    std::string provenance_json;    // canonical qwan.train.provenance.v1
    std::vector<Diagnostic> diagnostics;
    MethodMetrics metrics;
    bool timed_resume = false;
    bool deterministic = false;
    std::vector<HypothesisStatus> hypotheses; // H1..H8 all unverified unless cited
};

class InstantTrainer {
public:
    explicit InstantTrainer(InstantConfig config);
    // Reads no source bytes; validates base/config/plan and returns selection.
    Result<InstantPlan> plan(const InstantRequest& request) const;
    // Full PLAN..CLEANUP state machine from training-onepass.md sections 3-7.
    // The caller must have validated CLI syntax; this function enforces
    // capability/semantic constraints itself. It never activates without
    // passing evaluation and never changes base bytes.
    Result<InstantResult> run(const InstantRequest& request,
                              ProgressSink* progress = nullptr,
                              CancelToken* cancel = nullptr);
};
```

- `InstantTrainer::run` uses one `BudgetMeter` from before the first source
  read through commit, owns the `RunWorkspace`, and on every exit path calls
  cleanup. `dry_run` returns `InstantPlan` only and MUST NOT open any source
  cursor or call `run`.
- `plan` and `run` reject `allow_large_adaptation` requests that would make
  the job `instant=false` unless the caller labels them batch adaptation;
  the resulting report and result must record `instant=false`.
- `run` derives the output status/exit from gates and artifacts exactly as
  `training-onepass.md` sections 7.3 and 8.5. `degraded_ok` is legal only for
  a validated retrieval-only artifact when the adapter stage was not run or
  was skipped/failed and guards pass. `quality_gate_failed`/`0` gate failure
  never activates an adapter. `--save-candidate` may store an inactive
  candidate only after structural validation.
- On success, the package is serialized as a QTRAIN1 file with primary kind
  matching the produced payload (QADP kind 1, QFWP kind 2 session-only, or
  QKND kind 3 for retrieval-only), optional provenance kind 5/evaluation
  kind 6/signature kind 7 attached, validated by re-reading, then committed
  through `ArtifactRegistry`. A QTRAIN1 package with both QKND and QADP uses
  primary kind 3 with kind 1 payload as specified in adapters section 2.3.
- `InstantResult.status` and `exit_code` MUST match the final NDJSON terminal
  object; `evaluation_json`/`provenance_json` are canonical docs with measured
  versus estimated fields explicitly tagged.

---

## 7. Online sessions and fast-weight lifecycle

```cpp
struct SessionKey {
    std::string session_id;
    Digest32 base_fingerprint;
    std::string scope_id;
};
struct SessionConfig {
    FastWeightConfig fast_weights;
    AdapterConfig continual_adapter;
    uint64_t max_memory_bytes = 8ull * 1024 * 1024;
    bool isolate_by_user = true;
};

class TrainingSession {
public:
    TrainingSession(SessionKey key, const BaseView& base,
                    const std::vector<LoraTargetSpec>& targets, SessionConfig config);
    TrainingSession(const TrainingSession&) = delete;
    TrainingSession& operator=(const TrainingSession&) = delete;
    ~TrainingSession();

    const SessionKey& key() const noexcept;
    Result<void> observe(const OnlineExample& example); // validates and bounds state
    Result<SessionStepReport> step(BudgetMeter& meter);  // optional online adapter / TTT update
    Result<FastWeightSnapshot> snapshot(const SnapshotOptions& options = {}) const;
    Result<void> restore(const FastWeightSnapshot& snapshot); // same key/base only
    Result<void> reset();
    Result<void> end(); // clears ephemeral state; no pointer update
    bool ended() const noexcept;
    const SessionStateView& state() const noexcept;
};

class SessionManager {
public:
    // Creates isolated state per (session_id, base_fingerprint, scope_id).
    // Reusing a key after user switch/reset or with changed base fails
    // kConflict/kBaseMismatch; no mutable buffers are shared across sessions.
    Result<TrainingSession*> begin(const SessionKey& key, const BaseView& base,
                                   const std::vector<LoraTargetSpec>& targets,
                                   const SessionConfig& config);
    Result<void> end(const SessionKey& key);
    Result<TrainingSession*> find(const SessionKey& key);
    Result<void> reset_all_ephemeral(); // called at process/session boundary
};
```

`TrainingSession` state is always session-local; `snapshot` returns bytes that
are only a QFWP snapshot candidate. Nothing in this section writes to
`ArtifactRegistry` or changes an active pointer. A user/session switch or base
change MUST call `reset`/`end`; restore on a mismatched key is rejected
without mutating the current state. Latency/suspension and instability rules
are those of `training-methods.md` sections 2.4-2.6.

---

## 8. Evaluation harness API

```cpp
struct EvalManifest {
    std::string eval_id;
    std::string base_path;
    std::vector<ArtifactRef> artifacts;
    std::vector<EvalSplit> splits; // target, guard, ablation
    std::vector<std::string> tasks;
    EvalMetricsConfig metrics;     // bootstrap_resamples=1000, seed=0, confidence=0.95
    HardwareProfile hardware;
    bool synthetic = false;
};

struct EvalMetricsConfig {
    uint32_t bootstrap_resamples = 1000;
    uint64_t seed = 0;
    double confidence = 0.95;
    std::vector<uint32_t> recall_k = {1, 5, 10};
    uint32_t mrr_k = 5;
    uint32_t ndcg_k = 5;
    uint32_t ece_bins = 10;
    bool equal_width_bins = true;
    GatePolicy gates;
};

struct EvalReport {
    std::string schema = "qwan.eval.report.v1";
    std::string eval_id, job_id;
    Digest32 base_fingerprint;
    std::map<std::string, Digest32> artifact_digests;
    std::map<std::string, VariantMetrics> variants; // base, adapted, ablation_*
    std::map<std::string, ClaimResult> claims;      // language,retrieval,personalization,reasoning
    GateResult gates;
    ResourceReport resources;
    std::map<std::string, std::string> ablation_status;
    bool synthetic = false;
    std::vector<HypothesisStatus> hypotheses; // H1..H8
    Result<void> validate() const;
    // Canonical JSON excludes non-deterministic timing fields or marks them.
    Result<std::string> canonical_json(bool include_timing) const;
};

class EvaluationHarness {
public:
    explicit EvaluationHarness(EvalMetricsConfig config);
    // Validates manifest/splits for leakage/tokenizer/base, executes variants
    // and gates within one meter; returns report even when quality gates fail.
    // Invalid manifest/data returns kValidation/kDataLeakage/kIntegrity.
    Result<EvalReport> run(const EvalManifest& manifest, MethodContext& context,
                           ProgressSink* progress = nullptr,
                           CancelToken* cancel = nullptr);
};

struct MetricFunctions {
    static double nll_nats_per_token(double nll_sum, uint64_t valid_tokens);
    static double perplexity(double nll_nats_per_token);
    static double recall_at_k(const std::vector<uint64_t>& ranked,
                              const std::vector<uint64_t>& relevant, uint32_t k);
    static double mrr_at_k(const std::vector<uint64_t>& ranked,
                           const std::vector<uint64_t>& relevant, uint32_t k);
    static double ndcg_at_k(const std::vector<uint64_t>& ranked,
                            const std::vector<uint64_t>& relevant, uint32_t k);
    static double ece(const std::vector<CalibrationBin>& bins, uint64_t n);
    static Result<ConfidenceInterval> paired_bootstrap(
        const std::vector<double>& deltas, const EvalMetricsConfig& config);
};
```

- `EvaluationHarness::run` MUST check no train/eval overlap by content hash
  and external ID before scoring, fail `kDataLeakage`, and compute metrics
  using the formulas and sample thresholds (`n >= 30`) of
  `training-methods.md` section 10.2. A report missing a required split,
  variant, sample count or gate reason is invalid (`kValidation`).
- Gate defaults are those of methods section 10.3: adapter/few-shot/distill
  gain NLL >= 0.01 nats/token or task metric >= 0.02 absolute; retrieval
  recall@5/MRR@5 >= 0.02; knowledge grounded-answer >= 0.02 with citation
  precision >= 0.95; NLL guard regression <= 0.02; abstention/guard accuracy
  regression <= 1.0 point; `n < 30` -> `insufficient_evidence` (not `ok`).
  All variants and raw metrics, not just deltas, appear in the report.
- A quality-gate failure is a valid report result with `gates.quality_pass =
  false` and drives `InstantTrainer` exit 7; invalid manifest/harness failure
  is `kValidation` (exit 4). Peer ablation `retrieval_only` and
  `adapter_only` run within budget when both artifacts exist; otherwise the
  report names them `not_run` with reason. A synthetic report has
  `synthetic=true` and cannot pass as evidence for H1-H8.

---

## 9. Run 1 and qbin bridges

### 9.1 Existing training primitives

The Run 1 headers remain source-compatible in namespace `qwan::train`:
`optimizer.hpp` (`Optimizer`, `OptimizerConfig`, `Parameter`, `SparseGradient`),
`lr_schedule.hpp` (`LRScheduler`, `LRScheduleConfig`),
`grad_accum.hpp` (`GradAccumulator`, `GradAccumConfig`), `types.hpp`
(`SplitMix64`) and `checkpoint_bridge.hpp` (`CheckpointState`,
`CheckpointBridge` sections 256-259). They are not replaced by this API.

```cpp
namespace qwan::training::bridges {

using Rng = ::qwan::train::SplitMix64;
using LegacyParameter = ::qwan::train::Parameter;

struct OptimizerBridge {
    // Converts adapter tensors to/from legacy Parameter vectors for use with
    // the existing Optimizer, LRScheduler and GradAccumulator. Gradients are
    // f32 and apply only to trainable adapter tensors.
    static Result<std::vector<LegacyParameter>> adapter_parameters(const Adapter& adapter);
    static Result<void> install_adapter_parameters(Adapter& adapter,
                                                    const std::vector<LegacyParameter>& params);
    static Result<void> validate_config(const ::qwan::train::OptimizerConfig& config);
    // Applies one clipped optimizer step to adapter params through the Run 1
    // Optimizer; returns the pre-clip global grad norm and step count.
    static Result<double> step(std::vector<LegacyParameter>& params,
                               ::qwan::train::Optimizer& optimizer);
    static Result<float> learning_rate(const ::qwan::train::LRScheduler& scheduler,
                                       uint64_t step);
};

struct AccumulatorBridge {
    static Result<void> bind(::qwan::train::GradAccumulator& accumulator,
                             std::vector<LegacyParameter>& params);
    static Result<void> accumulate_microbatch(::qwan::train::GradAccumulator& accumulator,
                                               const std::vector<LegacyParameter>& grads,
                                               float scale = 1.0f);
    static Result<bool> finalize(::qwan::train::GradAccumulator& accumulator,
                                 std::vector<LegacyParameter>& params);
    static Result<void> capture_rng(const ::qwan::train::GradAccumulator& accumulator,
                                    uint64_t& rng_state, uint64_t& noise_draws);
    static Result<void> restore_rng(::qwan::train::GradAccumulator& accumulator,
                                    uint64_t rng_state, uint64_t noise_draws);
};

struct CheckpointBridgeV2 {
    // Explicit offline import only. Never activates automatically and never
    // treats sections 256-259 as instant adapter/QJOB state.
    static Result<::qwan::train::CheckpointState> read_v2(ByteView bytes);
    static Result<std::vector<uint8_t>> import_as_qjob_payload(
        const ::qwan::train::CheckpointState& state, const ImportOptions& options);
    static Result<void> write_v2(const ::qwan::train::CheckpointState& state,
                                 std::vector<uint8_t>& out);
};

} // namespace qwan::training::bridges
```

- The bridge MUST preserve the legacy numeric semantics and RNG state; it
  must not silently map Run 1 optimizer state into incompatible QADP/QJOB
  fields. Only explicitly supported mappings (base fingerprint, step count,
  optimizer moments for a matching adapter shape) are allowed; otherwise
  return `kUnsupportedFeature`.
- `accumulate` and `step` use the shared `BudgetMeter` at the method layer;
  these bridge helpers do not own a clock or budget.
- Legacy v2 sections 256-259 are read only under qbin-v2 validation and are
  never loaded by `QtrainReader`/`Adapter::parse` as active instant artifacts.

### 9.2 qbin reader/writer bridge

```cpp
namespace qwan::training::bridges {

// QbinDocument is an opaque wrapper supplied by the qbin v3 reader/writer
// implementation; this API uses only existing qbin section IDs and payloads.
struct QbinDocument;

struct QbinBridgeOptions {
    bool verify_checksums = true;
    bool tolerate_newer_minor = false;
    bool atomic_replace = true;
};

Result<Digest32> base_fingerprint(const BaseView& base);
Result<std::unique_ptr<QbinDocument>> open_qbin_v3(const std::string& path,
                                                   const QbinBridgeOptions& options);
Result<std::vector<uint8_t>> serialize_qbin_sections(
    const std::map<uint32_t, std::vector<uint8_t>>& sections,
    const BaseView* base_context, const QbinBridgeOptions& options);
Result<ProjectionReport> merge_sections_into_derived_qbin(
    const BaseView& base, const std::vector<QkndDelta>& deltas,
    const std::string& output_path, const ProjectionRequest& options);
}
```

`qbin::Status` errors map to `training::Error` preserving the error code and
message; a checksum/integrity mismatch is `kIntegrity`, an unsupported
version/section is `kUnsupportedFeature`, and a malformed known section is
`kBadDelta`/`kBadAdapter`/`kValidation` according to the reader used. The
bridge MUST validate a complete output file (header, directory, footer, all
section CRCs and required cross-references) before an atomic rename. It MUST
NOT add section IDs: existing qbin v3 sections are authoritative, and any
unknown/unlisted ID is rejected or preserved only as an unsupported section
under qbin v3 rules.

---

## 10. Progress hooks, events, TUI feed and NDJSON

### 10.1 C++ event model

```cpp
enum class EventKind : uint8_t {
    kStart = 0, kProgress, kMetric, kLayer, kLog, kStatus, kCheckpoint,
    kThroughput, kConfig, kError, kResult
};

enum class RunStatus : uint8_t {
    kIdle, kRunning, kPaused, kStopping, kStopped, kCompleted, kFailed
};

enum class LogLevel : uint8_t { kDebug, kInfo, kWarning, kError };

struct TrainEvent {
    EventKind kind = EventKind::kLog;
    std::string schema;          // exact schema from onepass section 8.4
    std::string run_id;
    std::string job_id;
    uint64_t seq = 0;            // strictly increasing per run when emitted
    uint64_t timestamp_ms = 0;   // wall clock; omitted/zero in deterministic mode
    uint64_t elapsed_ms = 0;
    // Progress/status fields (optional values use has_* flags).
    std::string phase, stage, status, message, level, path, checkpoint_id;
    std::string source_id, method;
    uint64_t step = 0, epoch = 0, tokens = 0, bytes_read = 0;
    uint64_t remaining_ms = 0, budget_ms = 0, source_ordinal = 0;
    uint64_t byte_offset = 0;
    bool has_loss = false; double loss = 0.0;
    bool has_lr = false; double lr = 0.0;
    bool has_grad_norm = false; double grad_norm = 0.0;
    bool has_throughput = false; double tokens_per_sec = 0.0;
    bool has_percent = false; double percent_estimate = 0.0;
    bool time_source_measured = true;
    std::string metric;          // for kMetric
    double value = 0.0;
    std::string split;
    std::map<std::string, double> numbers;
    std::map<std::string, std::string> strings;

    // Serializes using canonical JSON v1. `as_ndjson_line` appends '\n'.
    Result<std::string> to_json_line(const EventJsonOptions& options = {}) const;
};

class ProgressSink {
public:
    virtual ~ProgressSink() = default;
    // MUST be non-blocking (target < 1 ms), thread-safe with respect to the
    // producer, and MUST NOT throw. A sink may drop coalescible events and
    // report the count; it MUST NOT drop a result/error envelope.
    virtual void on_event(const TrainEvent& event) noexcept = 0;
    virtual uint64_t dropped_events() const noexcept { return 0; }
};

class JsonlProgressSink : public ProgressSink {
public:
    static Result<std::unique_ptr<JsonlProgressSink>> create(
        int fd, std::size_t queue_capacity = 1024, bool include_timing = true);
    void on_event(const TrainEvent& event) noexcept override;
    Result<void> flush_and_close(); // waits for writer thread; returns write error
    uint64_t dropped_events() const noexcept override;
};
```

`TrainEvent` fields map to the wire objects in `training-onepass.md` section
8.4:

| C++ kind | wire `type` / schema | required fields / notes |
|---|---|---|
| `kStart` | `type:"start"`, `schema:"qwan.train.instant.start.v1"` | job_id, run_id, base fingerprint/format, selected method/modifiers, budget seconds, sources, elapsed |
| `kProgress` | `type:"progress"`, `schema:"qwan.train.progress.v1"` | phase, stage_index, seq, elapsed_ms, remaining_ms, budget_seconds, percent_estimate, bytes_read, max_bytes, tokens, steps, source_id, byte_offset, optional loss/lr/grad_norm/throughput, `time_source:"measured|estimated"` |
| `kMetric` | `type:"metric"` (existing TrainEvent payload) | metric key, value, step, epoch, split; also mirrors `key`/`value` aliases |
| `kLayer` | `type:"layer"` (existing TrainEvent payload) | layer metrics object |
| `kLog` | `type:"log"`, `level`, `message`, `source`, optional step |
| `kStatus` | `type:"status"`, `status` (`idle|running|paused|stopping|stopped|completed|failed`) | state transitions; no invented percentages |
| `kCheckpoint` | `type:"checkpoint"`, id/path/step/epoch, kind | only after checkpoint bytes are durable/validated |
| `kThroughput` | `type:"throughput"` | measured/estimated tokens/s fields; `source` label |
| `kConfig` | `type:"config"` | resolved config (redact secrets; no private keys) |
| `kError` | `type:"error"`, message, fatal flag | diagnostics only; terminal envelope still emitted by CLI |
| `kResult` | `type:"result"` / `schema:"qwan.train.instant.result.v1"` | final status/ok/exit_code/artifact/evaluation/diagnostics/hypotheses; emitted exactly once by the CLI |

- The trainer assigns a strictly increasing `seq` in publishing order;
  coalescing may skip numbers (gaps indicate dropped progress events and the
  sink/dropped counter reports the count). `start` and terminal `result` are
  emitted directly by the CLI wrapper from the request/result, never dropped.
- `JsonlProgressSink` owns a dedicated writer thread with a bounded queue;
  `on_event` only enqueues (non-blocking) and increments a drop counter for
  coalescible events when full. Result/error/status/checkpoint are critical
  and reserved capacity or handled by the CLI; the producer never waits on a
  slow terminal or TUI. `flush_and_close` runs after training and before the
  CLI writes the terminal envelope; a write error is `kIoError`/exit 6 and is
  reported as an error envelope, not silently ignored.
- In human/plain mode progress goes to stderr and output to stdout; under
  `--json`/`--ndjson` stdout carries only JSON lines (start, progress/events,
  exactly one terminal result/error) with no spinners, logs or ANSI. Under
  `--quiet`, progress/log may be suppressed but the terminal envelope remains.
  `--json` and `--tui` conflict (exit 2), matching the CLI contract.

### 10.2 Python TUI `QueueFeed` / `TrainEvent` mapping

The Python TUI data models are `TrainEvent(kind, payload, timestamp)` and
`QueueFeed` in `cli/src/commands/train/tui/`. The bridge is intentionally
thin and non-blocking:

```python
# Informative integration shape. The Python bridge wraps the C++ sink callback
# and never performs training logic.
feed = QueueFeed(controller=native_trainer, initial_state=initial_state)

def on_native_event(event: dict) -> None:
    kind = event["kind"]           # metric|layer|log|status|checkpoint|throughput|progress|config|error
    payload = {k: v for k, v in event.items() if k not in ("kind", "timestamp")}
    # start/result are terminal/header envelopes, not TUI data events
    if kind in ("start", "result", "error"):
        if kind == "error":
            feed.push(TrainEvent.error(event.get("message", "training error"),
                                       fatal=bool(event.get("fatal", True))))
        return
    feed.push(TrainEvent(kind=kind, payload=payload,
                         timestamp=event.get("timestamp_ms", 0) / 1000.0))
```

Mapping rules:

- `progress` maps to `TrainEvent(kind="progress")` with numeric fields
  `step`, `epoch`/`progress`, `elapsed`, `eta`, `percent_estimate`, `bytes_read`,
  `tokens`, `loss`/`val_loss`, `lr`, `grad_norm`, `tokens_per_sec`; missing
  optional fields are omitted, never filled with fabricated numbers.
- `metric` maps key/value; `log` maps message/level/source/step; `status` maps
  `RunStatus` string; `checkpoint` maps `CheckpointInfo` fields; `throughput`
  maps `ThroughputStats`; `config` maps resolved config; `error` maps fatal
  error. `start` and `result` are consumed by CLI/Studio header logic, not
  emitted as a TUI `kind`.
- `QueueFeed.push` is non-blocking and may drop on a full queue, reporting
  `feed.dropped`; the Python bridge MUST NOT block the producer thread and
  MUST NOT let a TUI exception propagate into training. The producer's own
  drop counter plus the feed's dropped counter are reported in diagnostics
  when nonzero. `QueueFeed.poll()` is only called on the UI thread; pausing,
  stopping and checkpoint loading use the existing controller methods and
  map to `CancelToken`/checkpoint requests without resetting budget.
- NDJSON under `--json` is the primary machine contract; TUI rendering is
  optional and MUST be unavailable/failing cleanly per `cli-stack.md` when
  Textual/Rich/TTY is absent. No TUI/Studio widget exports are part of the
  C++ API.

---

## 11. Conformance and ownership notes

- Every public operation documented as read-only MUST leave base bytes, mtime
  and registry active pointers unchanged on every success/failure/cancel path;
  tests/verification for that are external to this specification and were not
  run while authoring these documents.
- Error codes, status strings, exit codes, event schemas and artifact magic/
  field sizes in this document must match the tables in the sibling training
  specifications. Any later extension must add a versioned schema or optional
  payload kind, never repurpose reserved fields or qbin section IDs.
- The CLI integration layer owns only the translation from parsed arguments to
  `InstantConfig`/`InstantRequest` and from `InstantResult`/`TrainEvent` to
  terminal text, NDJSON and TUI feed objects. If a field cannot be represented
  without guessing, the CLI MUST omit it or return a validation error rather
  than print a fabricated value.
- Run 1 `src/train` headers (`optimizer.hpp`, `lr_schedule.hpp`,
  `grad_accum.hpp`, `types.hpp`, `checkpoint_bridge.hpp`) remain the bridge
  targets for section 9.1; newer internal modules under `src/train/onepass`,
  `adapters`, `fastweights`, `fewshot`, `distill`, `online`, `pipeline` and
  `optim` are implementation resources and must be adapted to these public
  contracts where they differ.
