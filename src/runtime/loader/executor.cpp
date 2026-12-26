#include "executor.hpp"
#include "executor_internal.hpp"

#include <algorithm>
#include <sstream>
#include <unordered_set>

namespace qwan {
namespace runtime {

namespace exec_impl {

const std::vector<std::string>& builtin_op_names() {
    static const std::vector<std::string> names = {
        "embedding",
        "linear", "dense", "fully_connected",
        "matmul", "bmm", "batch_matmul",
        "attention", "multi_head_attention", "scaled_dot_product_attention",
        "flash_attention",
        "layernorm", "layer_norm", "rmsnorm", "rms_norm",
        "softmax", "log_softmax",
        "relu", "gelu", "silu", "swish", "sigmoid", "tanh", "exp", "log",
        "sqrt", "abs", "leaky_relu", "elu", "softplus", "clip", "activation",
        "identity", "noop", "dropout",
        "add", "sub", "mul", "div",
        "add_scalar", "sub_scalar", "mul_scalar", "div_scalar",
        "neg", "square", "bias_add", "residual_add",
        "transpose", "reshape", "flatten", "concat", "concatenate",
        "slice", "gather", "cast",
        "quantize", "quantize_per_tensor", "dequantize",
        "cross_entropy", "cross_entropy_loss", "nll_loss",
        "mse_loss", "l1_loss", "mean", "sum",
        "rope", "rotary_embedding",
    };
    return names;
}

} // namespace exec_impl

namespace {

static bool builtin_callback(KernelContext& ctx, std::string& error) {
    return exec_impl::run_builtin_kernel(ctx, error);
}

static bool shape_numel(const std::vector<uint64_t>& shape, uint64_t& n) {
    n = 1;
    for (uint64_t d : shape) {
        if (!wire::checked_mul(n, d, n)) return false;
    }
    return true;
}

} // namespace

void BuiltinKernels::register_all(KernelRegistry& registry) {
    for (const std::string& name : exec_impl::builtin_op_names()) {
        registry.register_kernel(name, builtin_callback, true);
    }
}

std::vector<std::string> BuiltinKernels::op_names() {
    return exec_impl::builtin_op_names();
}

// ---- GraphExecutor lifecycle ----------------------------------------------

GraphExecutor::GraphExecutor() : GraphExecutor(ExecutorOptions{}) {}

GraphExecutor::GraphExecutor(ExecutorOptions options) : options_(std::move(options)) {
    planner_.set_options(options_.plan);
    if (options_.auto_register_builtins) {
        BuiltinKernels::register_all(kernels_);
    }
}

void GraphExecutor::set_options(const ExecutorOptions& options) {
    options_ = options;
    planner_.set_options(options_.plan);
    if (options_.auto_register_builtins) {
        BuiltinKernels::register_all(kernels_);
    }
}

bool GraphExecutor::init(std::shared_ptr<const RuntimeModel> model, std::string& error) {
    error.clear();
    if (!model) {
        error = "init: null model";
        return false;
    }
    model_ = std::move(model);
    if (options_.auto_register_builtins) {
        BuiltinKernels::register_all(kernels_);
    }
    input_bindings_.clear();
    output_bindings_.clear();
    owned_storage_.clear();
    run_tensors_.clear();
    return prepare_from_model(error);
}

bool GraphExecutor::prepare_from_model(std::string& error) {
    error.clear();
    prepared_ = false;
    if (!model_) {
        error = "model is not initialized";
        return false;
    }
    if (!model_->graph.present) {
        error = "model has no graph";
        return false;
    }
    if (options_.auto_register_builtins) {
        BuiltinKernels::register_all(kernels_);
    }

    Scheduler scheduler;
    ScheduleOptions so;
    so.split_waves = options_.split_waves;
    so.max_nodes_per_wave = options_.max_nodes_per_wave;
    so.load_balance = options_.load_balance;
    so.max_threads = options_.threads == 0 ? 1 : options_.threads;
    so.require_registered_kernels = false;
    if (!scheduler.build(model_->graph, kernels_, so, schedule_, error)) {
        error = "scheduler: " + error;
        return false;
    }

    name_to_id_.clear();
    alias_to_id_.clear();
    tensor_meta_.clear();
    for (const RuntimeTensor& rt : model_->tensors) {
        name_to_id_[rt.name] = rt.id;
        Tensor t;
        t.dtype = rt.dtype;
        t.shape = rt.shape;
        t.quant = rt.quant;
        t.data = const_cast<uint8_t*>(rt.data.data);
        t.bytes = rt.data.size;
        t.read_only = true;
        tensor_meta_[rt.id] = std::move(t);
    }
    for (const GraphNode& node : model_->graph.nodes) {
        if (!node.name.empty()) {
            for (size_t k = 0; k < node.outputs.size(); ++k) {
                alias_to_id_[node.name + ":" + std::to_string(k)] = node.outputs[k];
            }
            if (node.outputs.size() == 1) alias_to_id_[node.name] = node.outputs[0];
        }
    }
    for (uint32_t id : model_->graph.inputs) {
        if (tensor_meta_.find(id) == tensor_meta_.end()) tensor_meta_[id] = Tensor{};
    }
    for (uint32_t id : model_->graph.outputs) {
        if (tensor_meta_.find(id) == tensor_meta_.end()) tensor_meta_[id] = Tensor{};
    }

    // Infer metadata for all node outputs in deterministic topological order.
    for (size_t pos = 0; pos < schedule_.order.size(); ++pos) {
        const GraphNode& node = model_->graph.nodes[schedule_.order[pos]];
        std::vector<const Tensor*> inputs;
        inputs.reserve(node.inputs.size());
        for (uint32_t in_id : node.inputs) {
            auto it = tensor_meta_.find(in_id);
            if (it == tensor_meta_.end()) {
                it = tensor_meta_.emplace(in_id, Tensor{}).first;
            }
            inputs.push_back(&it->second);
        }
        std::vector<exec_impl::OutputSpec> specs;
        std::string ierr;
        if (!exec_impl::infer_node_outputs(node, inputs, specs, ierr)) {
            error = ierr.empty() ? ("node " + std::to_string(node.id) + " inference failed")
                                 : ierr;
            return false;
        }
        if (specs.size() < node.outputs.size()) {
            error = "node " + std::to_string(node.id) + " has fewer inferred outputs";
            return false;
        }
        for (size_t k = 0; k < node.outputs.size(); ++k) {
            uint32_t out_id = node.outputs[k];
            auto existing = tensor_meta_.find(out_id);
            if (existing != tensor_meta_.end() && existing->second.data != nullptr) {
                error = "node " + std::to_string(node.id) + " output tensor id " +
                        std::to_string(out_id) + " collides with an existing tensor";
                return false;
            }
            uint64_t numel = 0;
            uint64_t bytes = 0;
            if (!shape_numel(specs[k].shape, numel) ||
                !wire::dtype_storage_bytes(specs[k].dtype, numel, bytes)) {
                error = "node " + std::to_string(node.id) + " output size overflow";
                return false;
            }
            Tensor meta;
            meta.dtype = specs[k].dtype;
            meta.shape = specs[k].shape;
            meta.data = nullptr;
            meta.bytes = bytes;
            meta.read_only = false;
            tensor_meta_[out_id] = std::move(meta);
        }
    }

    // Liveness planning for produced tensors.
    const uint64_t N = schedule_.order.size();
    std::unordered_map<uint32_t, uint64_t> producer_pos;
    std::unordered_map<uint32_t, std::vector<uint64_t>> consumer_pos;
    for (size_t pos = 0; pos < schedule_.order.size(); ++pos) {
        const GraphNode& node = model_->graph.nodes[schedule_.order[pos]];
        for (uint32_t out_id : node.outputs) {
            producer_pos[out_id] = (uint64_t)pos;
        }
        for (uint32_t in_id : node.inputs) {
            consumer_pos[in_id].push_back((uint64_t)pos);
        }
    }
    std::unordered_set<uint32_t> graph_outs(model_->graph.outputs.begin(),
                                            model_->graph.outputs.end());
    std::vector<SlotRequest> requests;
    requests.reserve(producer_pos.size());
    for (const auto& kv : producer_pos) {
        uint32_t id = kv.first;
        uint64_t first = kv.second;
        auto mit = tensor_meta_.find(id);
        if (mit == tensor_meta_.end() || mit->second.dtype == DType::Unknown) {
            error = "cannot plan activation tensor " + std::to_string(id) +
                    ": missing metadata";
            return false;
        }
        if (mit->second.bytes == 0) continue;
        uint64_t last = first;
        auto cit = consumer_pos.find(id);
        if (cit != consumer_pos.end()) {
            for (uint64_t p : cit->second) last = std::max(last, p);
        }
        if (graph_outs.find(id) != graph_outs.end()) last = std::max(last, N);
        SlotRequest req;
        req.id = id;
        req.size = mit->second.bytes;
        req.alignment = 64;
        req.first_use = first;
        req.last_use = last;
        requests.push_back(req);
    }
    std::sort(requests.begin(), requests.end(), [](const SlotRequest& a, const SlotRequest& b) {
        if (a.first_use != b.first_use) return a.first_use < b.first_use;
        return a.id < b.id;
    });

    planner_.set_options(options_.plan);
    if (!planner_.plan(requests, plan_, error)) {
        error = "memory planner: " + error;
        return false;
    }
    uint64_t base_align = options_.plan.base_alignment == 0 ? 64 : options_.plan.base_alignment;
    std::string aerr;
    if (!arena_.init(plan_.arena_size, base_align, &aerr)) {
        error = "arena: " + aerr;
        return false;
    }
    prepared_ = true;
    return true;
}

bool GraphExecutor::load_model(const std::string& path, const LoadOptions& load_options,
                               std::string& error) {
    error.clear();
    Loader loader;
    std::shared_ptr<RuntimeModel> model;
    LoadError lerr;
    if (!loader.load(path, load_options, model, lerr)) {
        error = "loader: " + lerr.to_string();
        return false;
    }
    if (!init(std::shared_ptr<const RuntimeModel>(model), error)) return false;
    last_path_ = path;
    last_load_options_ = load_options;
    return true;
}

bool GraphExecutor::reload_model(const std::string& path, const LoadOptions& load_options,
                                 std::string& error) {
    return load_model(path, load_options, error);
}

bool GraphExecutor::reload_model(std::string& error) {
    if (last_path_.empty()) {
        error = "reload_model: no model path recorded";
        return false;
    }
    return reload_model(last_path_, last_load_options_, error);
}

// ---- Bindings --------------------------------------------------------------

bool GraphExecutor::resolve_tensor_id(const std::string& name_or_id, uint32_t& id,
                                      std::string& error) const {
    if (name_or_id.empty()) {
        error = "empty tensor name/id";
        return false;
    }
    auto nit = name_to_id_.find(name_or_id);
    if (nit != name_to_id_.end()) {
        id = nit->second;
        return true;
    }
    auto ait = alias_to_id_.find(name_or_id);
    if (ait != alias_to_id_.end()) {
        id = ait->second;
        return true;
    }
    bool numeric = true;
    for (char ch : name_or_id) {
        if (ch < '0' || ch > '9') {
            numeric = false;
            break;
        }
    }
    if (numeric) {
        uint64_t v = 0;
        for (char ch : name_or_id) {
            uint64_t digit = (uint64_t)(ch - '0');
            if (v > (UINT32_MAX - digit) / 10) {
                numeric = false;
                break;
            }
            v = v * 10 + digit;
        }
        if (numeric) {
            uint32_t cand = (uint32_t)v;
            if (tensor_meta_.find(cand) != tensor_meta_.end() ||
                (model_ && model_->find_tensor(cand) != nullptr)) {
                id = cand;
                return true;
            }
        }
    }
    error = "unknown tensor '" + name_or_id + "'";
    return false;
}

bool GraphExecutor::contains_id(const std::vector<uint32_t>& ids, uint32_t id) const {
    return std::find(ids.begin(), ids.end(), id) != ids.end();
}

bool GraphExecutor::normalize_bound_tensor(uint32_t id, Tensor& tensor, bool is_output,
                                           std::string& error) const {
    auto mit = tensor_meta_.find(id);
    if (mit == tensor_meta_.end()) {
        error = "unknown tensor id " + std::to_string(id);
        return false;
    }
    const Tensor& meta = mit->second;
    if (tensor.dtype == DType::Unknown) {
        if (meta.dtype == DType::Unknown) {
            error = "tensor " + std::to_string(id) + " binding requires dtype";
            return false;
        }
        tensor.dtype = meta.dtype;
    } else if (meta.dtype != DType::Unknown && tensor.dtype != meta.dtype) {
        error = "tensor " + std::to_string(id) + " dtype mismatch";
        return false;
    }
    if (tensor.shape.empty() && !meta.shape.empty()) {
        tensor.shape = meta.shape;
    } else if (!tensor.shape.empty() && !meta.shape.empty() &&
               tensor.shape != meta.shape) {
        error = "tensor " + std::to_string(id) + " shape mismatch";
        return false;
    }
    if (tensor.quant.empty() && !meta.quant.empty()) tensor.quant = meta.quant;
    uint64_t numel = 0;
    uint64_t expected = 0;
    if (!shape_numel(tensor.shape, numel) ||
        !wire::dtype_storage_bytes(tensor.dtype, numel, expected)) {
        error = "tensor " + std::to_string(id) + " size overflow";
        return false;
    }
    (void)is_output;
    if (expected == 0) {
        tensor.bytes = 0;
        return true;
    }
    if (tensor.data == nullptr) {
        error = "tensor " + std::to_string(id) + " binding has null data";
        return false;
    }
    if (tensor.bytes == 0) tensor.bytes = expected;
    if (tensor.bytes < expected) {
        error = "tensor " + std::to_string(id) + " buffer too small";
        return false;
    }
    return true;
}

bool GraphExecutor::bind_input(const std::string& name_or_id, Tensor tensor,
                               std::string& error) {
    error.clear();
    uint32_t id = 0;
    if (!resolve_tensor_id(name_or_id, id, error)) return false;
    return bind_input_tensor(id, tensor, error);
}

bool GraphExecutor::bind_input_tensor(uint32_t tensor_id, const Tensor& tensor,
                                      std::string& error) {
    error.clear();
    if (!prepared_) {
        error = "executor is not initialized";
        return false;
    }
    Tensor t = tensor;
    if (!normalize_bound_tensor(tensor_id, t, false, error)) return false;
    BoundTensor b;
    b.tensor = t;
    b.present = true;
    b.owned = false;
    input_bindings_[tensor_id] = b;
    return true;
}

bool GraphExecutor::bind_input_buffer(const std::string& name_or_id, DType dtype,
                                      std::vector<uint64_t> shape, const void* data,
                                      uint64_t bytes, std::string& error) {
    error.clear();
    uint32_t id = 0;
    if (!resolve_tensor_id(name_or_id, id, error)) return false;
    Tensor t;
    t.dtype = dtype;
    t.shape = std::move(shape);
    t.data = const_cast<uint8_t*>(static_cast<const uint8_t*>(data));
    t.bytes = bytes;
    return bind_input_tensor(id, t, error);
}

bool GraphExecutor::bind_input_owned(const std::string& name_or_id, DType dtype,
                                     std::vector<uint64_t> shape,
                                     std::vector<uint8_t> data, std::string& error) {
    error.clear();
    if (!prepared_) {
        error = "executor is not initialized";
        return false;
    }
    uint32_t id = 0;
    if (!resolve_tensor_id(name_or_id, id, error)) return false;
    auto storage = std::make_shared<std::vector<uint8_t>>(std::move(data));
    Tensor t;
    t.dtype = dtype;
    t.shape = std::move(shape);
    t.data = storage->empty() ? nullptr : storage->data();
    t.bytes = storage->size();
    if (!normalize_bound_tensor(id, t, false, error)) return false;
    owned_storage_[id] = storage;
    BoundTensor b;
    b.tensor = t;
    b.present = true;
    b.owned = true;
    input_bindings_[id] = b;
    return true;
}

bool GraphExecutor::bind_output(const std::string& name_or_id, Tensor tensor,
                                std::string& error) {
    error.clear();
    if (!prepared_) {
        error = "executor is not initialized";
        return false;
    }
    uint32_t id = 0;
    if (!resolve_tensor_id(name_or_id, id, error)) return false;
    if (!model_->graph.present || !contains_id(model_->graph.outputs, id)) {
        error = "tensor " + std::to_string(id) + " is not a graph output";
        return false;
    }
    if (!normalize_bound_tensor(id, tensor, true, error)) return false;
    BoundTensor b;
    b.tensor = tensor;
    b.present = true;
    b.owned = false;
    output_bindings_[id] = b;
    return true;
}

bool GraphExecutor::bind_output_buffer(const std::string& name_or_id, uint8_t* data,
                                       uint64_t bytes, std::string& error) {
    error.clear();
    if (!prepared_) {
        error = "executor is not initialized";
        return false;
    }
    uint32_t id = 0;
    if (!resolve_tensor_id(name_or_id, id, error)) return false;
    if (!contains_id(model_->graph.outputs, id)) {
        error = "tensor " + std::to_string(id) + " is not a graph output";
        return false;
    }
    auto mit = tensor_meta_.find(id);
    if (mit == tensor_meta_.end() || mit->second.dtype == DType::Unknown) {
        error = "graph output " + std::to_string(id) + " has unknown metadata";
        return false;
    }
    Tensor t;
    t.dtype = mit->second.dtype;
    t.shape = mit->second.shape;
    t.quant = mit->second.quant;
    t.data = data;
    t.bytes = bytes;
    if (!normalize_bound_tensor(id, t, true, error)) return false;
    BoundTensor b;
    b.tensor = t;
    b.present = true;
    b.owned = false;
    output_bindings_[id] = b;
    return true;
}

bool GraphExecutor::bind_output_owned(const std::string& name_or_id, DType dtype,
                                      std::vector<uint64_t> shape, std::string& error) {
    error.clear();
    if (!prepared_) {
        error = "executor is not initialized";
        return false;
    }
    uint32_t id = 0;
    if (!resolve_tensor_id(name_or_id, id, error)) return false;
    if (!contains_id(model_->graph.outputs, id)) {
        error = "tensor " + std::to_string(id) + " is not a graph output";
        return false;
    }
    auto mit = tensor_meta_.find(id);
    if (mit == tensor_meta_.end()) {
        error = "unknown tensor id " + std::to_string(id);
        return false;
    }
    Tensor t;
    t.dtype = dtype == DType::Unknown ? mit->second.dtype : dtype;
    t.shape = shape.empty() ? mit->second.shape : std::move(shape);
    if (t.quant.empty()) t.quant = mit->second.quant;
    if (!normalize_bound_tensor(id, t, true, error)) return false;
    uint64_t numel = 0;
    uint64_t expected = 0;
    if (!shape_numel(t.shape, numel) ||
        !wire::dtype_storage_bytes(t.dtype, numel, expected)) {
        error = "output size overflow";
        return false;
    }
    auto storage = std::make_shared<std::vector<uint8_t>>((size_t)expected, 0);
    t.data = storage->empty() ? nullptr : storage->data();
    t.bytes = expected;
    owned_storage_[id] = storage;
    BoundTensor b;
    b.tensor = t;
    b.present = true;
    b.owned = true;
    output_bindings_[id] = b;
    return true;
}

void GraphExecutor::clear_input_bindings() {
    for (auto& kv : input_bindings_) {
        if (output_bindings_.find(kv.first) == output_bindings_.end()) {
            owned_storage_.erase(kv.first);
        }
    }
    input_bindings_.clear();
}

void GraphExecutor::clear_output_bindings() {
    for (auto& kv : output_bindings_) {
        if (input_bindings_.find(kv.first) == input_bindings_.end()) {
            owned_storage_.erase(kv.first);
        }
    }
    output_bindings_.clear();
}

void GraphExecutor::clear_bindings() {
    input_bindings_.clear();
    output_bindings_.clear();
    owned_storage_.clear();
}

// ---- Execution -------------------------------------------------------------

bool GraphExecutor::run(std::string& error) {
    error.clear();
    last_report_ = ExecutionReport{};
    if (!prepared_ || !model_) {
        error = "executor is not initialized";
        return false;
    }
    run_tensors_ = tensor_meta_;
    arena_.reset();

    for (const PlannedSlot& slot : plan_.slots) {
        auto it = run_tensors_.find((uint32_t)slot.id);
        if (it == run_tensors_.end()) continue;
        uint8_t* p = arena_.ptr_at(slot.offset, slot.size);
        if (slot.size > 0 && !p) {
            error = "arena pointer out of range";
            return false;
        }
        it->second.data = p;
        it->second.bytes = slot.size;
        it->second.read_only = false;
    }

    for (const auto& kv : input_bindings_) {
        if (!kv.second.present) continue;
        auto it = run_tensors_.find(kv.first);
        if (it == run_tensors_.end()) {
            error = "input binding for unknown tensor " + std::to_string(kv.first);
            return false;
        }
        run_tensors_[kv.first] = kv.second.tensor;
    }

    for (uint32_t id : model_->graph.inputs) {
        if (input_bindings_.find(id) != input_bindings_.end()) continue;
        auto it = run_tensors_.find(id);
        bool ok_const = (it != run_tensors_.end() && it->second.dtype != DType::Unknown &&
                         it->second.data != nullptr && it->second.read_only);
        bool ok_empty = (it != run_tensors_.end() && it->second.dtype != DType::Unknown &&
                         it->second.bytes == 0 && it->second.numel() == 0);
        if (!ok_const && !ok_empty) {
            error = "missing input binding for graph input tensor " + std::to_string(id);
            return false;
        }
    }

    for (const auto& kv : output_bindings_) {
        if (!kv.second.present) continue;
        run_tensors_[kv.first] = kv.second.tensor;
    }

    const std::unordered_map<uint32_t, Tensor>* map = &run_tensors_;
    BindingResolver resolver = [map](const GraphNode& node, std::vector<const Tensor*>& ins,
                                     std::vector<Tensor*>& outs, std::string& rerr) -> bool {
        ins.clear();
        outs.clear();
        ins.reserve(node.inputs.size());
        outs.reserve(node.outputs.size());
        for (uint32_t in_id : node.inputs) {
            auto it = map->find(in_id);
            if (it == map->end()) {
                rerr = "node " + std::to_string(node.id) + " missing input tensor " +
                       std::to_string(in_id);
                return false;
            }
            ins.push_back(&it->second);
        }
        for (uint32_t out_id : node.outputs) {
            auto it = map->find(out_id);
            if (it == map->end()) {
                rerr = "node " + std::to_string(node.id) + " missing output tensor " +
                       std::to_string(out_id);
                return false;
            }
            outs.push_back(const_cast<Tensor*>(&it->second));
        }
        return true;
    };

    ExecutionOptions eo;
    eo.parallel = options_.parallel;
    eo.threads = options_.threads == 0 ? 1 : options_.threads;
    eo.stop_on_error = options_.stop_on_error;
    if (plan_.workspace_size > 0) {
        uint8_t* ws = arena_.ptr_at(plan_.workspace_offset, plan_.workspace_size);
        if (!ws) {
            error = "workspace pointer out of range";
            return false;
        }
        eo.workspace = ws;
        eo.workspace_size = plan_.workspace_size;
    }

    Scheduler scheduler;
    return scheduler.execute(model_->graph, schedule_, kernels_, resolver, eo,
                             &last_report_, error);
}

bool GraphExecutor::run_with_bindings(const std::unordered_map<uint32_t, Tensor>& inputs,
                                      std::string& error) {
    error.clear();
    if (!prepared_) {
        error = "executor is not initialized";
        return false;
    }
    clear_input_bindings();
    for (const auto& kv : inputs) {
        if (!bind_input_tensor(kv.first, kv.second, error)) return false;
    }
    return run(error);
}

const Tensor* GraphExecutor::output(const std::string& name_or_id) const {
    uint32_t id = 0;
    std::string err;
    if (!resolve_tensor_id(name_or_id, id, err)) return nullptr;
    return output_by_id(id);
}

const Tensor* GraphExecutor::output_by_id(uint32_t id) const {
    auto it = run_tensors_.find(id);
    if (it == run_tensors_.end()) return nullptr;
    return &it->second;
}

bool GraphExecutor::copy_output(const std::string& name_or_id, std::vector<uint8_t>& out,
                                std::string& error) const {
    error.clear();
    uint32_t id = 0;
    if (!resolve_tensor_id(name_or_id, id, error)) return false;
    const Tensor* t = output_by_id(id);
    if (!t) {
        error = "output tensor " + std::to_string(id) + " has not been produced";
        return false;
    }
    if (t->dtype == DType::Unknown) {
        error = "output tensor " + std::to_string(id) + " has unknown dtype";
        return false;
    }
    uint64_t numel = 0;
    uint64_t bytes = 0;
    if (!shape_numel(t->shape, numel) ||
        !wire::dtype_storage_bytes(t->dtype, numel, bytes)) {
        error = "output size overflow";
        return false;
    }
    if (bytes == 0) {
        out.clear();
        return true;
    }
    if (!t->data) {
        error = "output tensor has no data";
        return false;
    }
    if (t->bytes < bytes) {
        error = "output tensor buffer smaller than expected";
        return false;
    }
    out.assign(t->data, t->data + bytes);
    return true;
}

std::vector<uint32_t> GraphExecutor::graph_input_ids() const {
    if (!model_ || !model_->graph.present) return {};
    return model_->graph.inputs;
}

std::vector<uint32_t> GraphExecutor::graph_output_ids() const {
    if (!model_ || !model_->graph.present) return {};
    return model_->graph.outputs;
}

bool GraphExecutor::tensor_metadata(uint32_t id, Tensor& out) const {
    auto it = tensor_meta_.find(id);
    if (it == tensor_meta_.end()) return false;
    out = it->second;
    return true;
}

} // namespace runtime
} // namespace qwan
