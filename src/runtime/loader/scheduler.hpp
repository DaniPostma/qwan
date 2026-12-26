// QWAN runtime graph scheduler, kernel dispatch registry, and graph execution.
#pragma once

#include "loader.hpp"
#include "types.hpp"

#include <atomic>
#include <cstdint>
#include <functional>
#include <mutex>
#include <shared_mutex>
#include <string>
#include <unordered_map>
#include <vector>

namespace qwan {
namespace runtime {

// Lightweight runtime tensor descriptor. Data may point into the read-only
// model mapping (weights), an arena planned activation slot, or user memory.
struct Tensor {
    DType dtype = DType::Unknown;
    std::vector<uint64_t> shape;
    QuantParams quant;
    uint8_t* data = nullptr;
    uint64_t bytes = 0;
    bool read_only = false;

    uint64_t numel() const {
        uint64_t n = 1;
        for (uint64_t d : shape) n *= d;
        return n;
    }
    bool valid() const {
        if (dtype == DType::Unknown) return false;
        if (bytes == 0) return true;
        return data != nullptr;
    }
    const uint8_t* const_data() const { return data; }
};

struct KernelContext {
    const GraphNode* node = nullptr;
    const std::vector<const Tensor*>* inputs = nullptr;
    std::vector<Tensor*>* outputs = nullptr;
    void* workspace = nullptr;
    uint64_t workspace_size = 0;
    uint32_t thread_index = 0;
};

// Kernel callback: returns true on success; on failure fills error.
using KernelFn = std::function<bool(KernelContext&, std::string&)>;

// Kernel dispatch table keyed by op name. Registration is expected before
// execution; lookups are shared-lock protected so concurrent execution is safe.
class KernelRegistry {
public:
    bool register_kernel(const std::string& op, KernelFn fn, bool replace = true);
    bool unregister_kernel(const std::string& op);
    bool add_alias(const std::string& alias, const std::string& target, bool replace = true);
    bool has(const std::string& op) const;
    // Returns a copy of the functor (thread-safe against later registration).
    bool lookup(const std::string& op, KernelFn& out) const;
    std::vector<std::string> names() const;
    size_t size() const;
    void clear();

private:
    mutable std::shared_mutex mutex_;
    std::unordered_map<std::string, KernelFn> kernels_;
};

struct ScheduleOptions {
    bool split_waves = false;
    uint32_t max_nodes_per_wave = 0;  // 0 = unlimited
    bool load_balance = false;
    uint32_t max_threads = 1;
    uint64_t default_node_work = 1;
    bool require_registered_kernels = false;
};

struct ScheduledWave {
    uint32_t level = 0;
    std::vector<size_t> nodes;              // node indices
    std::vector<uint64_t> estimated_work;   // aligned with nodes
    std::vector<uint32_t> thread_assignment;
    uint64_t total_work = 0;
};

struct Schedule {
    bool valid = false;
    bool deterministic = true;
    std::vector<size_t> order;              // deterministic topological node indices
    std::vector<size_t> node_to_order;      // node index -> position in order
    std::vector<int64_t> levels;
    std::vector<ScheduledWave> waves;
    std::vector<std::vector<size_t>> dependencies;
    std::vector<std::vector<size_t>> dependents;
    uint64_t estimated_total_work = 0;
};

struct ExecutionOptions {
    bool parallel = false;
    uint32_t threads = 1;
    bool stop_on_error = true;
    void* workspace = nullptr;
    uint64_t workspace_size = 0;
};

struct ExecutionReport {
    bool ok = false;
    uint64_t nodes_executed = 0;
    uint64_t nodes_failed = 0;
    uint64_t nodes_skipped = 0;
    uint64_t waves_executed = 0;
    std::vector<uint64_t> executed_nodes;  // node ids in deterministic order
    int failed_node_index = -1;
    uint32_t failed_node_id = 0;
    std::string error;

    std::string to_string() const;
};

// Resolves inputs/outputs pointers for a node before invoking its kernel.
using BindingResolver =
    std::function<bool(const GraphNode&, std::vector<const Tensor*>&,
                       std::vector<Tensor*>&, std::string&)>;

class Scheduler {
public:
    // Validates node ids, edges, tensor producers, and acyclicity.
    bool validate_topological(const Graph& graph, std::string& error) const;

    bool build(const Graph& graph, const ScheduleOptions& options, Schedule& out,
               std::string& error) const;
    bool build(const Graph& graph, const KernelRegistry& registry,
               const ScheduleOptions& options, Schedule& out, std::string& error) const;

    // Executes a pre-built schedule deterministically.
    bool execute(const Graph& graph, const Schedule& schedule, const KernelRegistry& registry,
                 const BindingResolver& resolver, const ExecutionOptions& options,
                 ExecutionReport* report, std::string& error) const;
};

} // namespace runtime
} // namespace qwan
