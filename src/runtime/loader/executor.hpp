// QWAN GraphExecutor: ties loader + memory planner + scheduler + kernels.
#pragma once

#include "loader.hpp"
#include "memory_planner.hpp"
#include "scheduler.hpp"

#include <cstdint>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

namespace qwan {
namespace runtime {

struct ExecutorOptions {
    bool auto_register_builtins = true;
    bool parallel = false;
    uint32_t threads = 1;
    bool load_balance = false;
    bool split_waves = false;
    uint32_t max_nodes_per_wave = 0;
    bool stop_on_error = true;
    PlanOptions plan;
};

// Self-contained built-in inference/forward kernels registered in KernelRegistry.
class BuiltinKernels {
public:
    static void register_all(KernelRegistry& registry);
    static std::vector<std::string> op_names();
};

class GraphExecutor {
public:
    GraphExecutor();
    explicit GraphExecutor(ExecutorOptions options);
    ~GraphExecutor() = default;

    GraphExecutor(const GraphExecutor&) = delete;
    GraphExecutor& operator=(const GraphExecutor&) = delete;

    // Initialize from an already-loaded model. Builds schedule, tensor metadata,
    // memory plan, and allocates the arena once.
    bool init(std::shared_ptr<const RuntimeModel> model, std::string& error);

    bool load_model(const std::string& path, const LoadOptions& load_options,
                    std::string& error);
    bool reload_model(const std::string& path, const LoadOptions& load_options,
                      std::string& error);
    bool reload_model(std::string& error);

    KernelRegistry& kernels() { return kernels_; }
    const KernelRegistry& kernels() const { return kernels_; }
    const RuntimeModel* model() const { return model_.get(); }
    const MemoryPlan& plan() const { return plan_; }
    const Schedule& schedule() const { return schedule_; }
    MemoryPlanner& planner() { return planner_; }
    const MemoryPlanner& planner() const { return planner_; }
    Arena& arena() { return arena_; }
    const Arena& arena() const { return arena_; }
    const ExecutorOptions& options() const { return options_; }
    void set_options(const ExecutorOptions& options);
    const ExecutionReport& last_report() const { return last_report_; }

    // ---- Bindings ---------------------------------------------------------
    // Name lookup order: model tensor name -> aliases (node name / node:out) ->
    // pure decimal tensor id.
    bool bind_input(const std::string& name_or_id, Tensor tensor, std::string& error);
    bool bind_input_tensor(uint32_t tensor_id, const Tensor& tensor, std::string& error);
    bool bind_input_buffer(const std::string& name_or_id, DType dtype,
                           std::vector<uint64_t> shape, const void* data, uint64_t bytes,
                           std::string& error);
    bool bind_input_owned(const std::string& name_or_id, DType dtype,
                          std::vector<uint64_t> shape, std::vector<uint8_t> data,
                          std::string& error);

    bool bind_output(const std::string& name_or_id, Tensor tensor, std::string& error);
    bool bind_output_buffer(const std::string& name_or_id, uint8_t* data, uint64_t bytes,
                            std::string& error);
    // Allocates and owns the output buffer internally.
    bool bind_output_owned(const std::string& name_or_id, DType dtype,
                           std::vector<uint64_t> shape, std::string& error);

    void clear_input_bindings();
    void clear_output_bindings();
    void clear_bindings();

    // ---- Execution --------------------------------------------------------
    bool run(std::string& error);
    bool run_with_bindings(const std::unordered_map<uint32_t, Tensor>& inputs,
                           std::string& error);

    const Tensor* output(const std::string& name_or_id) const;
    const Tensor* output_by_id(uint32_t id) const;
    bool copy_output(const std::string& name_or_id, std::vector<uint8_t>& out,
                     std::string& error) const;
    std::vector<uint32_t> graph_input_ids() const;
    std::vector<uint32_t> graph_output_ids() const;
    bool tensor_metadata(uint32_t id, Tensor& out) const;

private:
    struct BoundTensor {
        Tensor tensor;
        bool present = false;
        bool owned = false;
    };

    bool resolve_tensor_id(const std::string& name_or_id, uint32_t& id,
                           std::string& error) const;
    bool prepare_from_model(std::string& error);
    bool normalize_bound_tensor(uint32_t id, Tensor& tensor, bool is_output,
                                std::string& error) const;
    bool contains_id(const std::vector<uint32_t>& ids, uint32_t id) const;

    ExecutorOptions options_;
    std::shared_ptr<const RuntimeModel> model_;
    KernelRegistry kernels_;
    MemoryPlanner planner_;
    MemoryPlan plan_;
    Arena arena_;
    Schedule schedule_;
    std::unordered_map<uint32_t, Tensor> tensor_meta_;
    std::unordered_map<uint32_t, Tensor> run_tensors_;
    std::unordered_map<uint32_t, BoundTensor> input_bindings_;
    std::unordered_map<uint32_t, BoundTensor> output_bindings_;
    std::unordered_map<uint32_t, std::shared_ptr<std::vector<uint8_t>>> owned_storage_;
    std::unordered_map<std::string, uint32_t> name_to_id_;
    std::unordered_map<std::string, uint32_t> alias_to_id_;
    bool prepared_ = false;
    ExecutionReport last_report_;
    std::string last_path_;
    LoadOptions last_load_options_;
};

} // namespace runtime
} // namespace qwan
