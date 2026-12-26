// Offload abstraction and CPU fallback backend.
#include "offload.hpp"

#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <mutex>
#include <unordered_map>
#include <utility>

namespace qwan {
namespace kernels {

namespace {

bool valid_alignment(uint32_t a) {
    return a != 0 && is_power_of_two(a) && a <= (1u << 20);
}

}  // namespace

Status validate_shader_descriptor(const ShaderDescriptor& shader) {
    auto fail = [&](const char* msg) {
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (shader.name.empty()) return fail("shader name is empty");
    if (shader.entry_point.empty()) return fail("shader entry_point is empty");
    if (shader.workgroup_x == 0 || shader.workgroup_y == 0 ||
        shader.workgroup_z == 0) {
        return fail("workgroup dimensions must be non-zero");
    }
    if (shader.workgroup_x > 65535 || shader.workgroup_y > 65535 ||
        shader.workgroup_z > 65535) {
        return fail("workgroup dimensions exceed backend limit");
    }
    if (shader.dispatch_x == 0 || shader.dispatch_y == 0 ||
        shader.dispatch_z == 0) {
        return fail("dispatch dimensions must be non-zero");
    }
    if (shader.push_constants.size() > 128) {
        return fail("push constants exceed 128-byte limit");
    }
    if (shader.bindings.size() > 64) return fail("too many shader bindings");
    std::vector<uint32_t> seen;
    seen.reserve(shader.bindings.size());
    for (const ShaderBinding& b : shader.bindings) {
        if (b.buffer == kInvalidBuffer) return fail("binding references invalid buffer");
        if (b.access != BufferAccess::Read && b.access != BufferAccess::Write &&
            b.access != BufferAccess::ReadWrite) {
            return fail("invalid binding access");
        }
        if (b.size > 0 && b.offset > std::numeric_limits<uint64_t>::max() - b.size) {
            return fail("binding offset+size overflows");
        }
        for (uint32_t s : seen) {
            if (s == b.binding) return fail("duplicate shader binding index");
        }
        seen.push_back(b.binding);
    }
    return Status::success();
}

// ---------------------------------------------------------------------------
// CpuFallbackBackend
// ---------------------------------------------------------------------------

struct CpuFallbackBackend::Impl {
    struct BufferEntry {
        BufferDescriptor desc;
        AlignedBuffer storage;
    };
    struct ShaderEntry {
        CpuKernelFn fn = nullptr;
        void* user = nullptr;
    };

    mutable std::mutex mutex;
    std::unordered_map<BufferHandle, std::unique_ptr<BufferEntry>> buffers;
    std::unordered_map<std::string, ShaderEntry> shaders;
    BufferHandle next_handle = 1;
};

CpuFallbackBackend::CpuFallbackBackend() : impl_(new Impl()) {}

CpuFallbackBackend::~CpuFallbackBackend() = default;

OffloadCapabilities CpuFallbackBackend::capabilities() const {
    OffloadCapabilities caps;
    caps.kind = OffloadDeviceKind::CpuFallback;
    caps.backend_name = "cpu-fallback";
    caps.max_buffer_bytes = 256ull * 1024ull * 1024ull;
    caps.max_shared_memory_bytes = 65536;
    caps.bandwidth_bytes_per_second = 0;
    caps.flops_f32_per_second = 0;
    caps.supports_fp16 = false;
    caps.supports_int8_dot = false;
    caps.supports_compute_shaders = false;
    caps.supports_async_copy = false;
    caps.unified_memory = true;
    return caps;
}

Status CpuFallbackBackend::create_buffer(const BufferDescriptor& desc,
                                         BufferHandle* out) {
    if (!out) return Status::error(StatusCode::InvalidArgument, "null handle out");
    *out = kInvalidBuffer;
    if (desc.size_bytes == 0) {
        return Status::error(StatusCode::InvalidArgument, "zero-sized buffer");
    }
    if (!valid_alignment(desc.alignment)) {
        return Status::error(StatusCode::InvalidArgument, "invalid buffer alignment");
    }
    const OffloadCapabilities caps = capabilities();
    if (desc.size_bytes > caps.max_buffer_bytes) {
        return Status::error(StatusCode::OutOfBounds, "buffer exceeds max_buffer_bytes");
    }
    if (desc.size_bytes > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        return Status::error(StatusCode::OutOfBounds, "buffer exceeds address space");
    }
    std::lock_guard<std::mutex> lock(impl_->mutex);
    if (impl_->next_handle == kInvalidBuffer ||
        impl_->next_handle == std::numeric_limits<BufferHandle>::max()) {
        return Status::error(StatusCode::RuntimeError, "buffer handle space exhausted");
    }
    std::unique_ptr<Impl::BufferEntry> entry(new Impl::BufferEntry());
    entry->desc = desc;
    const size_t alloc_align = desc.alignment < alignof(void*)
        ? 64
        : static_cast<size_t>(desc.alignment);
    Status st = entry->storage.allocate(static_cast<size_t>(desc.size_bytes),
                                        alloc_align);
    if (!st.ok()) return Status::error(StatusCode::RuntimeError, "buffer allocation failed");
    std::memset(entry->storage.data(), 0, entry->storage.size());
    const BufferHandle handle = impl_->next_handle++;
    impl_->buffers.emplace(handle, std::move(entry));
    *out = handle;
    return Status::success();
}

Status CpuFallbackBackend::destroy_buffer(BufferHandle handle) {
    if (handle == kInvalidBuffer) {
        return Status::error(StatusCode::InvalidArgument, "invalid buffer handle");
    }
    std::lock_guard<std::mutex> lock(impl_->mutex);
    auto it = impl_->buffers.find(handle);
    if (it == impl_->buffers.end()) {
        return Status::error(StatusCode::InvalidArgument, "unknown buffer handle");
    }
    impl_->buffers.erase(it);
    return Status::success();
}

Status CpuFallbackBackend::write_buffer(BufferHandle handle, uint64_t offset,
                                        const void* src, uint64_t bytes) {
    if (handle == kInvalidBuffer) {
        return Status::error(StatusCode::InvalidArgument, "invalid buffer handle");
    }
    if (bytes > 0 && !src) {
        return Status::error(StatusCode::InvalidArgument, "null source pointer");
    }
    std::lock_guard<std::mutex> lock(impl_->mutex);
    auto it = impl_->buffers.find(handle);
    if (it == impl_->buffers.end()) {
        return Status::error(StatusCode::InvalidArgument, "unknown buffer handle");
    }
    const uint64_t size = it->second->desc.size_bytes;
    if (offset > size || bytes > size - offset) {
        return Status::error(StatusCode::OutOfBounds, "buffer write out of range");
    }
    if (bytes > 0) {
        std::memcpy(it->second->storage.data() + offset, src,
                    static_cast<size_t>(bytes));
    }
    return Status::success();
}

Status CpuFallbackBackend::read_buffer(BufferHandle handle, uint64_t offset,
                                       void* dst, uint64_t bytes) const {
    if (handle == kInvalidBuffer) {
        return Status::error(StatusCode::InvalidArgument, "invalid buffer handle");
    }
    if (bytes > 0 && !dst) {
        return Status::error(StatusCode::InvalidArgument, "null destination pointer");
    }
    std::lock_guard<std::mutex> lock(impl_->mutex);
    auto it = impl_->buffers.find(handle);
    if (it == impl_->buffers.end()) {
        return Status::error(StatusCode::InvalidArgument, "unknown buffer handle");
    }
    const uint64_t size = it->second->desc.size_bytes;
    if (offset > size || bytes > size - offset) {
        return Status::error(StatusCode::OutOfBounds, "buffer read out of range");
    }
    if (bytes > 0) {
        std::memcpy(dst, it->second->storage.data() + offset,
                    static_cast<size_t>(bytes));
    }
    return Status::success();
}

Status CpuFallbackBackend::dispatch(const ShaderDescriptor& shader) {
    Status st = validate_shader_descriptor(shader);
    if (!st.ok()) return st;

    std::vector<const uint8_t*> pointers;
    std::vector<uint64_t> sizes;
    CpuKernelFn fn = nullptr;
    void* user = nullptr;
    {
        std::lock_guard<std::mutex> lock(impl_->mutex);
        auto sit = impl_->shaders.find(shader.name);
        if (sit == impl_->shaders.end() || sit->second.fn == nullptr) {
            return Status::error(StatusCode::Unsupported,
                                 "no CPU fallback implementation for shader: " +
                                     shader.name);
        }
        fn = sit->second.fn;
        user = sit->second.user;
        pointers.reserve(shader.bindings.size());
        sizes.reserve(shader.bindings.size());
        for (const ShaderBinding& b : shader.bindings) {
            auto bit = impl_->buffers.find(b.buffer);
            if (bit == impl_->buffers.end()) {
                return Status::error(StatusCode::InvalidArgument,
                                     "binding references unknown buffer");
            }
            const uint64_t buf_size = bit->second->desc.size_bytes;
            if (b.offset > buf_size) {
                return Status::error(StatusCode::OutOfBounds,
                                     "binding offset beyond buffer");
            }
            const uint64_t remaining = buf_size - b.offset;
            const uint64_t bound = b.size == 0 ? remaining : b.size;
            if (bound > remaining) {
                return Status::error(StatusCode::OutOfBounds,
                                     "binding size beyond buffer");
            }
            pointers.push_back(bit->second->storage.data() + b.offset);
            sizes.push_back(bound);
        }
    }
    // Buffers are not safe to mutate concurrently with dispatch; OffloadContext
    // documents single-owner/serialized use.
    DispatchContext ctx;
    ctx.buffers = pointers.empty() ? nullptr : pointers.data();
    ctx.buffer_sizes = sizes.empty() ? nullptr : sizes.data();
    ctx.buffer_count = pointers.size();
    ctx.push_constants = shader.push_constants.empty()
        ? nullptr
        : shader.push_constants.data();
    ctx.push_constant_size = shader.push_constants.size();
    ctx.dispatch_x = shader.dispatch_x;
    ctx.dispatch_y = shader.dispatch_y;
    ctx.dispatch_z = shader.dispatch_z;
    return fn(ctx, user);
}

Status CpuFallbackBackend::flush() { return Status::success(); }

void CpuFallbackBackend::register_shader(const std::string& name, CpuKernelFn fn,
                                         void* user) {
    if (name.empty() || fn == nullptr) return;
    std::lock_guard<std::mutex> lock(impl_->mutex);
    Impl::ShaderEntry e;
    e.fn = fn;
    e.user = user;
    impl_->shaders[name] = e;
}

bool CpuFallbackBackend::unregister_shader(const std::string& name) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return impl_->shaders.erase(name) > 0;
}

bool CpuFallbackBackend::has_shader(const std::string& name) const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return impl_->shaders.find(name) != impl_->shaders.end();
}

uint64_t CpuFallbackBackend::buffer_count() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return impl_->buffers.size();
}

// ---------------------------------------------------------------------------
// Backend registry
// ---------------------------------------------------------------------------

namespace {

struct Registry {
    std::mutex mutex;
    std::unordered_map<std::string, OffloadBackendFactory> factories;
};

Registry& registry() {
    static Registry r;
    return r;
}

}  // namespace

Status register_offload_backend_factory(const std::string& name,
                                        OffloadBackendFactory factory) {
    if (name.empty() || factory == nullptr) {
        return Status::error(StatusCode::InvalidArgument,
                             "backend name and factory must be non-null");
    }
    Registry& r = registry();
    std::lock_guard<std::mutex> lock(r.mutex);
    if (r.factories.find(name) != r.factories.end()) {
        return Status::error(StatusCode::InvalidArgument,
                             "offload backend already registered: " + name);
    }
    r.factories.emplace(name, factory);
    return Status::success();
}

Status unregister_offload_backend_factory(const std::string& name) {
    Registry& r = registry();
    std::lock_guard<std::mutex> lock(r.mutex);
    if (r.factories.erase(name) == 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "offload backend not registered: " + name);
    }
    return Status::success();
}

std::vector<std::string> list_offload_backends() {
    Registry& r = registry();
    std::lock_guard<std::mutex> lock(r.mutex);
    std::vector<std::string> names;
    names.reserve(r.factories.size());
    for (const auto& kv : r.factories) names.push_back(kv.first);
    std::sort(names.begin(), names.end());
    return names;
}

std::unique_ptr<OffloadBackend> create_offload_backend(const std::string& name) {
    OffloadBackendFactory factory = nullptr;
    {
        Registry& r = registry();
        std::lock_guard<std::mutex> lock(r.mutex);
        auto it = r.factories.find(name);
        if (it == r.factories.end()) return nullptr;
        factory = it->second;
    }
    if (!factory) return nullptr;
    return std::unique_ptr<OffloadBackend>(factory());
}

std::unique_ptr<OffloadBackend> create_best_offload_backend() {
    const char* env = std::getenv("QWAN_OFFLOAD_BACKEND");
    if (env && env[0] != '\0') {
        if (auto b = create_offload_backend(env)) return b;
    }
    for (const std::string& name : list_offload_backends()) {
        if (auto b = create_offload_backend(name)) return b;
    }
    return std::unique_ptr<OffloadBackend>(new CpuFallbackBackend());
}

// ---------------------------------------------------------------------------
// OffloadContext
// ---------------------------------------------------------------------------

OffloadContext::OffloadContext(std::unique_ptr<OffloadBackend> backend)
    : backend_(std::move(backend)) {}

std::unique_ptr<OffloadContext> OffloadContext::create_default() {
    std::unique_ptr<OffloadBackend> backend = create_best_offload_backend();
    if (!backend) return nullptr;
    return std::unique_ptr<OffloadContext>(new OffloadContext(std::move(backend)));
}

OffloadCapabilities OffloadContext::capabilities() const {
    if (!backend_) {
        OffloadCapabilities caps;
        caps.backend_name = "none";
        return caps;
    }
    return backend_->capabilities();
}

Status OffloadContext::create_buffer(const BufferDescriptor& desc,
                                     BufferHandle* out) {
    if (!backend_) return Status::error(StatusCode::RuntimeError, "no backend");
    if (!out) return Status::error(StatusCode::InvalidArgument, "null handle out");
    *out = kInvalidBuffer;
    if (desc.size_bytes == 0) {
        return Status::error(StatusCode::InvalidArgument, "zero-sized buffer");
    }
    if (!valid_alignment(desc.alignment)) {
        return Status::error(StatusCode::InvalidArgument, "invalid buffer alignment");
    }
    Status st = backend_->create_buffer(desc, out);
    if (st.ok() && *out == kInvalidBuffer) {
        return Status::error(StatusCode::RuntimeError, "backend returned invalid handle");
    }
    return st;
}

Status OffloadContext::destroy_buffer(BufferHandle handle) {
    if (!backend_) return Status::error(StatusCode::RuntimeError, "no backend");
    if (handle == kInvalidBuffer) {
        return Status::error(StatusCode::InvalidArgument, "invalid buffer handle");
    }
    return backend_->destroy_buffer(handle);
}

Status OffloadContext::upload(BufferHandle handle, uint64_t offset,
                              const void* src, uint64_t bytes) {
    if (!backend_) return Status::error(StatusCode::RuntimeError, "no backend");
    if (handle == kInvalidBuffer) {
        return Status::error(StatusCode::InvalidArgument, "invalid buffer handle");
    }
    return backend_->write_buffer(handle, offset, src, bytes);
}

Status OffloadContext::download(BufferHandle handle, uint64_t offset, void* dst,
                                uint64_t bytes) const {
    if (!backend_) return Status::error(StatusCode::RuntimeError, "no backend");
    if (handle == kInvalidBuffer) {
        return Status::error(StatusCode::InvalidArgument, "invalid buffer handle");
    }
    return backend_->read_buffer(handle, offset, dst, bytes);
}

Status OffloadContext::dispatch(const ShaderDescriptor& shader) {
    if (!backend_) return Status::error(StatusCode::RuntimeError, "no backend");
    Status st = validate_shader_descriptor(shader);
    if (!st.ok()) return st;
    return backend_->dispatch(shader);
}

Status OffloadContext::flush() {
    if (!backend_) return Status::error(StatusCode::RuntimeError, "no backend");
    return backend_->flush();
}

Status OffloadContext::create_f32_buffer(uint64_t elements, BufferHandle* out,
                                         const char* debug_name) {
    if (elements > std::numeric_limits<uint64_t>::max() / sizeof(float)) {
        return Status::error(StatusCode::OutOfBounds, "float buffer size overflow");
    }
    BufferDescriptor desc;
    desc.size_bytes = elements * sizeof(float);
    desc.alignment = 64;
    desc.usage = static_cast<uint32_t>(BufferUsage::Storage);
    if (debug_name) desc.debug_name = debug_name;
    return create_buffer(desc, out);
}

Status OffloadContext::upload_f32(BufferHandle handle, const float* data,
                                  uint64_t elements) {
    if (elements > std::numeric_limits<uint64_t>::max() / sizeof(float)) {
        return Status::error(StatusCode::OutOfBounds, "float upload size overflow");
    }
    return upload(handle, 0, data, elements * sizeof(float));
}

Status OffloadContext::download_f32(BufferHandle handle, float* data,
                                    uint64_t elements) const {
    if (elements > std::numeric_limits<uint64_t>::max() / sizeof(float)) {
        return Status::error(StatusCode::OutOfBounds, "float download size overflow");
    }
    return download(handle, 0, data, elements * sizeof(float));
}

// ---------------------------------------------------------------------------
// Offload decision and shader builders
// ---------------------------------------------------------------------------

OffloadDecision decide_offload(const OffloadWorkload& w, const HostProfile& host,
                               const OffloadCapabilities& dev) {
    OffloadDecision d;
    if (dev.kind == OffloadDeviceKind::CpuFallback ||
        !dev.supports_compute_shaders || dev.flops_f32_per_second == 0 ||
        dev.bandwidth_bytes_per_second == 0) {
        d.reason = "device lacks usable compute-shader path";
        d.use_device = false;
        return d;
    }
    if (w.working_set_bytes > dev.max_buffer_bytes) {
        d.reason = "working set exceeds device buffer capacity";
        d.use_device = false;
        return d;
    }
    const double cpu_bw = static_cast<double>(std::max<uint64_t>(
        1, host.cpu_bandwidth_bytes_per_second));
    const double cpu_fl = static_cast<double>(std::max<uint64_t>(
        1, host.cpu_flops_f32_per_second));
    const double dev_bw = static_cast<double>(dev.bandwidth_bytes_per_second);
    const double dev_fl = static_cast<double>(dev.flops_f32_per_second);
    const double link_bw = static_cast<double>(std::max<uint64_t>(
        1, host.link_bandwidth_bytes_per_second));
    const double bytes = static_cast<double>(w.bytes_moved);
    const double flops = static_cast<double>(w.flops);

    d.cpu_seconds = std::max(bytes / cpu_bw, flops / cpu_fl);
    const double gpu_mem = bytes / dev_bw;
    const double gpu_flop = flops / dev_fl;
    d.transfer_seconds = static_cast<double>(w.transfer_bytes) / link_bw;
    d.device_seconds = std::max(gpu_mem, gpu_flop) + d.transfer_seconds;
    if (d.device_seconds > 0.0) {
        d.speedup = d.cpu_seconds / d.device_seconds;
    }
    // Require a 10% margin to avoid offload for marginal gains.
    d.use_device = d.device_seconds < d.cpu_seconds * 0.9;
    if (d.use_device) {
        d.reason = "estimated device path beats CPU by >10%";
    } else if (d.transfer_seconds > std::max(gpu_mem, gpu_flop)) {
        d.reason = "transfer-bound: link bandwidth dominates";
    } else {
        d.reason = "CPU path within 10% margin of device estimate";
    }
    return d;
}

ShaderDescriptor make_fused_linear_shader(
    const FusedLinearPushConstants& params,
    const std::vector<ShaderBinding>& bindings, uint32_t dispatch_x,
    uint32_t dispatch_y, uint32_t dispatch_z) {
    ShaderDescriptor shader;
    shader.name = kShaderFusedLinear;
    shader.entry_point = "main";
    shader.workgroup_x = 64;
    shader.workgroup_y = 1;
    shader.workgroup_z = 1;
    shader.dispatch_x = dispatch_x == 0 ? 1 : dispatch_x;
    shader.dispatch_y = dispatch_y == 0 ? 1 : dispatch_y;
    shader.dispatch_z = dispatch_z == 0 ? 1 : dispatch_z;
    shader.bindings.reserve(bindings.size());
    for (size_t i = 0; i < bindings.size(); ++i) {
        ShaderBinding b = bindings[i];
        b.binding = static_cast<uint32_t>(i);
        shader.bindings.push_back(b);
    }
    shader.push_constants.resize(sizeof(FusedLinearPushConstants));
    std::memcpy(shader.push_constants.data(), &params,
                sizeof(FusedLinearPushConstants));
    return shader;
}

}  // namespace kernels
}  // namespace qwan
