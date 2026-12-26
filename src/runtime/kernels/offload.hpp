// iGPU / accelerator offload abstraction with compute-shader descriptors,
// buffer management, pluggable backends and a CPU fallback backend.
//
// No vendor driver is required to build or link: external iGPU backends
// register a factory at runtime (or via QWAN_OFFLOAD_BACKEND=<name>). When no
// backend is available, CpuFallbackBackend executes registered CPU shader
// callbacks against the same shader descriptors and buffer handles, so the
// orchestration path (buffer lifecycle, bindings, dispatch geometry) is
// exercised identically on CPU-only hosts.
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "common.hpp"

namespace qwan {
namespace kernels {

enum class OffloadDeviceKind : uint8_t {
    CpuFallback = 0,
    IntegratedGpu = 1,
    DiscreteGpu = 2,
    Unknown = 3,
};

struct OffloadCapabilities {
    OffloadDeviceKind kind = OffloadDeviceKind::CpuFallback;
    std::string backend_name = "cpu-fallback";
    uint64_t max_buffer_bytes = 256ull * 1024ull * 1024ull;
    uint64_t max_shared_memory_bytes = 65536;
    uint64_t bandwidth_bytes_per_second = 0;  // 0 = unknown
    uint64_t flops_f32_per_second = 0;        // 0 = unknown
    bool supports_fp16 = false;
    bool supports_int8_dot = false;
    bool supports_compute_shaders = false;
    bool supports_async_copy = false;
    bool unified_memory = true;
};

enum class BufferUsage : uint32_t {
    None = 0,
    Storage = 1u << 0,
    Uniform = 1u << 1,
    Staging = 1u << 2,
    Readback = 1u << 3,
};

inline uint32_t operator|(BufferUsage a, BufferUsage b) {
    return static_cast<uint32_t>(a) | static_cast<uint32_t>(b);
}
inline bool has_usage(uint32_t flags, BufferUsage u) {
    return (flags & static_cast<uint32_t>(u)) != 0;
}

struct BufferDescriptor {
    uint64_t size_bytes = 0;
    uint32_t alignment = 64;
    uint32_t usage = static_cast<uint32_t>(BufferUsage::Storage);
    std::string debug_name;
};

using BufferHandle = uint64_t;
constexpr BufferHandle kInvalidBuffer = 0;

enum class BufferAccess : uint8_t {
    Read = 0,
    Write = 1,
    ReadWrite = 2,
};

struct ShaderBinding {
    BufferHandle buffer = kInvalidBuffer;
    uint32_t binding = 0;
    BufferAccess access = BufferAccess::Read;
    uint64_t offset = 0;
    uint64_t size = 0;  // 0 => whole remaining buffer
};

struct ShaderDescriptor {
    std::string name;
    std::string entry_point = "main";
    uint32_t workgroup_x = 1;
    uint32_t workgroup_y = 1;
    uint32_t workgroup_z = 1;
    uint32_t dispatch_x = 1;
    uint32_t dispatch_y = 1;
    uint32_t dispatch_z = 1;
    std::vector<ShaderBinding> bindings;
    std::vector<uint8_t> push_constants;  // backend limit: <= 128 bytes
    uint32_t flags = 0;
};

// Well-known shader entry names for fused kernels.
constexpr const char* kShaderFusedLinear = "qwan.fused_linear";
constexpr const char* kShaderFusedAttentionFwd = "qwan.fused_attention_fwd";
constexpr const char* kShaderFusedAttentionBwd = "qwan.fused_attention_bwd";
constexpr const char* kShaderQuantMatMul = "qwan.quant_matmul_fused";

// Push-constant payload for kShaderFusedLinear (64 bytes, little-endian).
struct FusedLinearPushConstants {
    int64_t m = 0;
    int64_t n = 0;
    int64_t k = 0;
    int64_t a_ld = 0;
    int64_t w_ld = 0;
    int64_t out_ld = 0;
    uint32_t activation = 0;
    uint32_t norm_kind = 0;
    float norm_eps = 1e-5f;
    uint32_t flags = 0;
};
static_assert(sizeof(FusedLinearPushConstants) == 64,
              "FusedLinearPushConstants must be 64 bytes");

// Resolved dispatch context passed to CPU fallback shader callbacks. Buffer
// pointers correspond to `shader.bindings` in order; each points at the start
// of the bound buffer (offset already applied). Pointers are valid only for
// the duration of dispatch.
struct DispatchContext {
    const uint8_t* const* buffers = nullptr;
    uint64_t* buffer_sizes = nullptr;  // remaining bytes from binding offset
    size_t buffer_count = 0;
    const uint8_t* push_constants = nullptr;
    size_t push_constant_size = 0;
    uint32_t dispatch_x = 1;
    uint32_t dispatch_y = 1;
    uint32_t dispatch_z = 1;
};

using CpuKernelFn = Status (*)(const DispatchContext& ctx, void* user);

// Abstract backend. Implementations own handles; OffloadContext validates
// descriptor fields before calling through.
class OffloadBackend {
public:
    virtual ~OffloadBackend() = default;
    virtual OffloadCapabilities capabilities() const = 0;
    virtual Status create_buffer(const BufferDescriptor& desc,
                                 BufferHandle* out) = 0;
    virtual Status destroy_buffer(BufferHandle handle) = 0;
    virtual Status write_buffer(BufferHandle handle, uint64_t offset,
                                const void* src, uint64_t bytes) = 0;
    virtual Status read_buffer(BufferHandle handle, uint64_t offset, void* dst,
                               uint64_t bytes) const = 0;
    virtual Status dispatch(const ShaderDescriptor& shader) = 0;
    virtual Status flush() { return Status::success(); }
};

// CPU fallback backend: allocates host buffers, resolves bindings, and calls
// registered CPU implementations for shader names. Unregistered shader names
// fail with StatusCode::Unsupported (never silently succeed).
class CpuFallbackBackend : public OffloadBackend {
public:
    CpuFallbackBackend();
    ~CpuFallbackBackend() override;

    OffloadCapabilities capabilities() const override;
    Status create_buffer(const BufferDescriptor& desc,
                         BufferHandle* out) override;
    Status destroy_buffer(BufferHandle handle) override;
    Status write_buffer(BufferHandle handle, uint64_t offset, const void* src,
                        uint64_t bytes) override;
    Status read_buffer(BufferHandle handle, uint64_t offset, void* dst,
                       uint64_t bytes) const override;
    Status dispatch(const ShaderDescriptor& shader) override;
    Status flush() override;

    void register_shader(const std::string& name, CpuKernelFn fn, void* user = nullptr);
    bool unregister_shader(const std::string& name);
    bool has_shader(const std::string& name) const;

    uint64_t buffer_count() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// Backend registry (process-wide, mutex protected). Factories return a newly
// allocated backend or null on failure (e.g. driver unavailable).
using OffloadBackendFactory = OffloadBackend* (*)();
Status register_offload_backend_factory(const std::string& name,
                                        OffloadBackendFactory factory);
Status unregister_offload_backend_factory(const std::string& name);
std::vector<std::string> list_offload_backends();
std::unique_ptr<OffloadBackend> create_offload_backend(const std::string& name);

// Creates the preferred backend: $QWAN_OFFLOAD_BACKEND if set and registered,
// otherwise the first registered backend that constructs successfully,
// otherwise CpuFallbackBackend. Never fails for CPU-only hosts.
std::unique_ptr<OffloadBackend> create_best_offload_backend();

// Validates descriptor fields that are backend-independent (workgroups,
// dispatch counts, binding uniqueness, push-constant limit, buffer handles).
Status validate_shader_descriptor(const ShaderDescriptor& shader);

// Owns a backend and provides validated buffer/dispatch operations.
class OffloadContext {
public:
    explicit OffloadContext(std::unique_ptr<OffloadBackend> backend);

    static std::unique_ptr<OffloadContext> create_default();

    OffloadBackend& backend() { return *backend_; }
    const OffloadBackend& backend() const { return *backend_; }
    OffloadCapabilities capabilities() const;

    Status create_buffer(const BufferDescriptor& desc, BufferHandle* out);
    Status destroy_buffer(BufferHandle handle);
    Status upload(BufferHandle handle, uint64_t offset, const void* src,
                  uint64_t bytes);
    Status download(BufferHandle handle, uint64_t offset, void* dst,
                    uint64_t bytes) const;
    Status dispatch(const ShaderDescriptor& shader);
    Status flush();

    // Convenience typed helpers.
    Status create_f32_buffer(uint64_t elements, BufferHandle* out,
                             const char* debug_name = nullptr);
    Status upload_f32(BufferHandle handle, const float* data, uint64_t elements);
    Status download_f32(BufferHandle handle, float* data, uint64_t elements);

private:
    std::unique_ptr<OffloadBackend> backend_;
};

// ---------------------------------------------------------------------------
// Bandwidth-aware offload decision
// ---------------------------------------------------------------------------

struct OffloadWorkload {
    uint64_t bytes_moved = 0;       // device-side bytes (weights + activations)
    uint64_t flops = 0;
    uint64_t transfer_bytes = 0;    // host<->device bytes (0 if resident)
    uint64_t working_set_bytes = 0;
    bool inputs_resident = false;   // weights already on device
};

struct HostProfile {
    uint64_t cpu_bandwidth_bytes_per_second = 20ull * 1000ull * 1000ull * 1000ull;
    uint64_t cpu_flops_f32_per_second = 40ull * 1000ull * 1000ull * 1000ull;
    uint64_t link_bandwidth_bytes_per_second =
        10ull * 1000ull * 1000ull * 1000ull;
};

struct OffloadDecision {
    bool use_device = false;
    double cpu_seconds = 0.0;
    double device_seconds = 0.0;
    double transfer_seconds = 0.0;
    double speedup = 1.0;
    std::string reason;
};

OffloadDecision decide_offload(const OffloadWorkload& workload,
                               const HostProfile& host,
                               const OffloadCapabilities& device);

// Shader descriptor builders for common fused kernels. Bindings are assigned
// binding indices 0.. in the order passed. Push constants are little-endian
// POD bytes of the corresponding structs.
ShaderDescriptor make_fused_linear_shader(
    const FusedLinearPushConstants& params, const std::vector<ShaderBinding>& bindings,
    uint32_t dispatch_x, uint32_t dispatch_y, uint32_t dispatch_z);

}  // namespace kernels
}  // namespace qwan
