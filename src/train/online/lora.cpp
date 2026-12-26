#include "lora.hpp"

#include <algorithm>
#include <cmath>
#include <set>

namespace qwan::train::online {

namespace {

constexpr uint32_t kLoRASerializeVersion = 1;

bool fail(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
    return false;
}

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

std::size_t find_param(const std::vector<Parameter>& params, const std::string& name) {
    for (std::size_t i = 0; i < params.size(); ++i) {
        if (params[i].name == name) {
            return i;
        }
    }
    return params.size();
}

}  // namespace

LoRAManager::LoRAManager(LoRAConfig config, uint64_t seed)
    : cfg_(std::move(config)), rng_(seed) {}

void LoRAManager::reset(uint64_t seed) {
    adapters_.clear();
    active_task_ = kNoTask;
    rng_.reseed(seed);
}

double LoRAManager::scale_of(const LoRAConfig& cfg, uint64_t rank) {
    if (rank == 0) {
        return 2.0;
    }
    return static_cast<double>(cfg.alpha) / static_cast<double>(rank);
}

bool LoRAManager::create_adapter(uint32_t task_id,
                                 const std::vector<Parameter>& params,
                                 std::string* error) {
    if (has_adapter(task_id)) {
        return fail(error, "lora: adapter already exists for task");
    }
    LoRAAdapter adapter;
    if (!build_adapter(task_id, params, adapter, error)) {
        return false;
    }
    adapters_.push_back(std::move(adapter));
    return true;
}

bool LoRAManager::ensure_adapter(uint32_t task_id,
                                 const std::vector<Parameter>& params,
                                 std::string* error) {
    if (has_adapter(task_id)) {
        return true;
    }
    return create_adapter(task_id, params, error);
}

bool LoRAManager::build_adapter(uint32_t task_id, const std::vector<Parameter>& params,
                                LoRAAdapter& out, std::string* error) {
    if (!validate_lora_config(cfg_, error)) {
        return false;
    }
    if (params.empty()) {
        return fail(error, "lora: cannot create adapter without parameters");
    }
    out = LoRAAdapter{};
    out.task_id = task_id;
    out.cfg = cfg_;

    std::vector<std::string> selected;
    if (!cfg_.target_params.empty()) {
        for (const auto& name : cfg_.target_params) {
            const std::size_t idx = find_param(params, name);
            if (idx == params.size()) {
                return fail(error, "lora: target parameter not found: " + name);
            }
            if (std::find(selected.begin(), selected.end(), name) == selected.end()) {
                selected.push_back(name);
            }
        }
    } else {
        for (const auto& p : params) {
            selected.push_back(p.name);
        }
    }

    for (const auto& name : selected) {
        const std::size_t idx = find_param(params, name);
        const Parameter& p = params[idx];
        if (p.values.empty()) {
            continue;
        }
        uint64_t rows = static_cast<uint64_t>(p.values.size());
        uint64_t cols = 1;
        const auto sit = cfg_.shapes.find(name);
        if (sit != cfg_.shapes.end()) {
            rows = sit->second.first;
            cols = sit->second.second;
        }
        if (rows == 0 || cols == 0 || rows > (1ULL << 30) || cols > (1ULL << 30) ||
            rows * cols != static_cast<uint64_t>(p.values.size())) {
            return fail(error, "lora: shape mismatch for parameter: " + name);
        }
        const uint64_t eff_rank = std::min<uint64_t>(
            static_cast<uint64_t>(cfg_.rank), std::min(rows, cols));
        if (eff_rank == 0) {
            return fail(error, "lora: effective rank is zero for parameter: " + name);
        }
        if (eff_rank > (1ULL << 20)) {
            return fail(error, "lora: rank too large");
        }
        LoRATarget t;
        t.name = name;
        t.rows = rows;
        t.cols = cols;
        t.rank = eff_rank;
        t.A.resize(static_cast<std::size_t>(eff_rank * cols));
        t.B.assign(static_cast<std::size_t>(rows * eff_rank), 0.0f);
        const float init_std = 0.01f;
        for (auto& v : t.A) {
            const float g = rng_.next_gaussian();
            v = finite_f(g) ? g * init_std : 0.0f;
        }
        t.grad_A.assign(t.A.size(), 0.0f);
        t.grad_B.assign(t.B.size(), 0.0f);
        out.targets.push_back(std::move(t));
    }
    if (out.targets.empty()) {
        return fail(error, "lora: no eligible target parameters");
    }
    return true;
}

bool LoRAManager::has_adapter(uint32_t task_id) const {
    for (const auto& a : adapters_) {
        if (a.task_id == task_id) {
            return true;
        }
    }
    return false;
}

const LoRAAdapter* LoRAManager::adapter(uint32_t task_id) const {
    for (const auto& a : adapters_) {
        if (a.task_id == task_id) {
            return &a;
        }
    }
    return nullptr;
}

LoRAAdapter* LoRAManager::mutable_adapter(uint32_t task_id) {
    for (auto& a : adapters_) {
        if (a.task_id == task_id) {
            return &a;
        }
    }
    return nullptr;
}

void LoRAManager::compute_delta(const LoRATarget& target, double scale,
                                std::vector<float>& out) {
    const std::size_t rows = static_cast<std::size_t>(target.rows);
    const std::size_t cols = static_cast<std::size_t>(target.cols);
    const std::size_t rank = static_cast<std::size_t>(target.rank);
    out.assign(rows * cols, 0.0f);
    if (rank == 0 || cols == 0 || rows == 0 ||
        target.A.size() != rank * cols || target.B.size() != rows * rank) {
        return;
    }
    for (std::size_t r = 0; r < rows; ++r) {
        const float* brow = target.B.data() + r * rank;
        for (std::size_t c = 0; c < cols; ++c) {
            double acc = 0.0;
            for (std::size_t k = 0; k < rank; ++k) {
                acc += static_cast<double>(brow[k]) *
                       static_cast<double>(target.A[k * cols + c]);
            }
            const double v = scale * acc;
            out[r * cols + c] = std::isfinite(v) ? static_cast<float>(v) : 0.0f;
        }
    }
}

bool LoRAManager::apply_delta(const LoRAAdapter& adapter,
                              std::vector<Parameter>& params, double sign,
                              std::string* error) const {
    // Validate all targets before mutating any values.
    for (const auto& t : adapter.targets) {
        const std::size_t idx = find_param(params, t.name);
        if (idx == params.size()) {
            return fail(error, "lora: parameter missing while applying adapter: " + t.name);
        }
        if (params[idx].values.size() !=
            static_cast<std::size_t>(t.rows * t.cols)) {
            return fail(error, "lora: parameter size mismatch while applying adapter: " + t.name);
        }
    }
    std::vector<float> delta;
    for (const auto& t : adapter.targets) {
        const std::size_t idx = find_param(params, t.name);
        Parameter& p = params[idx];
        compute_delta(t, scale_of(adapter.cfg, adapter.cfg.rank), delta);
        for (std::size_t i = 0; i < p.values.size(); ++i) {
            const double v = static_cast<double>(p.values[i]) +
                             sign * static_cast<double>(delta[i]);
            p.values[i] = std::isfinite(v) ? static_cast<float>(v) : p.values[i];
        }
    }
    return true;
}

bool LoRAManager::activate(uint32_t task_id, std::vector<Parameter>& params,
                           std::string* error) {
    const LoRAAdapter* target = adapter(task_id);
    if (!target) {
        return fail(error, "lora: no adapter for task");
    }
    if (active_task_ == task_id) {
        return true;
    }
    // Validate new adapter applies cleanly before removing the old one.
    for (const auto& t : target->targets) {
        const std::size_t idx = find_param(params, t.name);
        if (idx == params.size() ||
            params[idx].values.size() != static_cast<std::size_t>(t.rows * t.cols)) {
            return fail(error, "lora: parameter mismatch while activating task");
        }
    }
    if (active_task_ != kNoTask) {
        const LoRAAdapter* old = adapter(active_task_);
        if (old && !apply_delta(*old, params, -1.0, error)) {
            return false;
        }
    }
    if (!apply_delta(*target, params, 1.0, error)) {
        // Re-apply old adapter to preserve the previous state on failure.
        if (active_task_ != kNoTask) {
            const LoRAAdapter* old = adapter(active_task_);
            if (old) {
                apply_delta(*old, params, 1.0, nullptr);
            }
        }
        return false;
    }
    active_task_ = task_id;
    return true;
}

bool LoRAManager::deactivate(std::vector<Parameter>& params, std::string* error) {
    if (active_task_ == kNoTask) {
        return true;
    }
    const LoRAAdapter* old = adapter(active_task_);
    if (old && !apply_delta(*old, params, -1.0, error)) {
        return false;
    }
    active_task_ = kNoTask;
    return true;
}

bool LoRAManager::merge_adapter(uint32_t task_id, std::vector<Parameter>& params,
                                std::string* error) {
    const std::size_t pos = [&]() -> std::size_t {
        for (std::size_t i = 0; i < adapters_.size(); ++i) {
            if (adapters_[i].task_id == task_id) {
                return i;
            }
        }
        return adapters_.size();
    }();
    if (pos >= adapters_.size()) {
        return fail(error, "lora: no adapter for task to merge");
    }
    LoRAAdapter& a = adapters_[pos];
    if (active_task_ != task_id) {
        if (!apply_delta(a, params, 1.0, error)) {
            return false;
        }
    }
    a.merged = true;
    adapters_.erase(adapters_.begin() + static_cast<std::ptrdiff_t>(pos));
    if (active_task_ == task_id) {
        active_task_ = kNoTask;
    }
    return true;
}

bool LoRAManager::remove_adapter(uint32_t task_id, std::vector<Parameter>& params,
                                 std::string* error) {
    const std::size_t pos = [&]() -> std::size_t {
        for (std::size_t i = 0; i < adapters_.size(); ++i) {
            if (adapters_[i].task_id == task_id) {
                return i;
            }
        }
        return adapters_.size();
    }();
    if (pos >= adapters_.size()) {
        return fail(error, "lora: no adapter for task to remove");
    }
    if (active_task_ == task_id) {
        if (!apply_delta(adapters_[pos], params, -1.0, error)) {
            return false;
        }
        active_task_ = kNoTask;
    }
    adapters_.erase(adapters_.begin() + static_cast<std::ptrdiff_t>(pos));
    return true;
}

bool LoRAManager::accumulate_gradients(uint32_t task_id,
                                       std::vector<Parameter>& params, float lr,
                                       std::string* error) {
    if (!finite_f(lr) || lr < 0.0f) {
        return fail(error, "lora: learning rate must be finite and >= 0");
    }
    LoRAAdapter* a = mutable_adapter(task_id);
    if (!a) {
        return fail(error, "lora: no adapter for task");
    }
    if (active_task_ != task_id) {
        return fail(error, "lora: adapter must be active to accumulate gradients");
    }
    const double lr_eff = static_cast<double>(lr) *
                          static_cast<double>(a->cfg.lr_scale);
    const double l2 = static_cast<double>(a->cfg.l2);

    for (auto& t : a->targets) {
        const std::size_t pidx = find_param(params, t.name);
        if (pidx == params.size()) {
            return fail(error, "lora: parameter missing during accumulation: " + t.name);
        }
        Parameter& p = params[pidx];
        if (p.values.size() != static_cast<std::size_t>(t.rows * t.cols)) {
            return fail(error, "lora: parameter size mismatch during accumulation: " + t.name);
        }
        if (!p.ensure_grad_sized()) {
            return fail(error, "lora: gradient size mismatch for: " + t.name);
        }
        const std::size_t rows = static_cast<std::size_t>(t.rows);
        const std::size_t cols = static_cast<std::size_t>(t.cols);
        const std::size_t rank = static_cast<std::size_t>(t.rank);
        if (t.A.size() != rank * cols || t.B.size() != rows * rank) {
            return fail(error, "lora: corrupt adapter factor sizes for: " + t.name);
        }
        const double tscale = scale_of(a->cfg, a->cfg.rank);

        std::vector<float> old_delta;
        compute_delta(t, tscale, old_delta);
        t.grad_A.assign(rank * cols, 0.0f);
        t.grad_B.assign(rows * rank, 0.0f);

        // gB = scale * grad * A^T, gA = scale * B^T * grad.
        for (std::size_t r = 0; r < rows; ++r) {
            for (std::size_t k = 0; k < rank; ++k) {
                double acc = 0.0;
                for (std::size_t c = 0; c < cols; ++c) {
                    const double g = static_cast<double>(p.grad[r * cols + c]);
                    acc += g * static_cast<double>(t.A[k * cols + c]);
                }
                t.grad_B[r * rank + k] = static_cast<float>(tscale * acc);
            }
        }
        for (std::size_t k = 0; k < rank; ++k) {
            for (std::size_t c = 0; c < cols; ++c) {
                double acc = 0.0;
                for (std::size_t r = 0; r < rows; ++r) {
                    const double g = static_cast<double>(p.grad[r * cols + c]);
                    acc += static_cast<double>(t.B[r * rank + k]) * g;
                }
                t.grad_A[k * cols + c] = static_cast<float>(tscale * acc);
            }
        }
        for (std::size_t i = 0; i < t.A.size(); ++i) {
            double v = static_cast<double>(t.A[i]) -
                       lr_eff * (static_cast<double>(t.grad_A[i]) +
                                 l2 * static_cast<double>(t.A[i]));
            t.A[i] = std::isfinite(v) ? static_cast<float>(v) : t.A[i];
        }
        for (std::size_t i = 0; i < t.B.size(); ++i) {
            double v = static_cast<double>(t.B[i]) -
                       lr_eff * (static_cast<double>(t.grad_B[i]) +
                                 l2 * static_cast<double>(t.B[i]));
            t.B[i] = std::isfinite(v) ? static_cast<float>(v) : t.B[i];
        }
        std::vector<float> new_delta;
        compute_delta(t, tscale, new_delta);
        for (std::size_t i = 0; i < p.values.size(); ++i) {
            const double v = static_cast<double>(p.values[i]) +
                             (static_cast<double>(new_delta[i]) -
                              static_cast<double>(old_delta[i]));
            p.values[i] = std::isfinite(v) ? static_cast<float>(v) : p.values[i];
        }
    }
    a->steps += 1;
    a->updates += 1;
    return true;
}

void LoRAManager::freeze_base_grads(std::vector<Parameter>& params) {
    for (auto& p : params) {
        std::fill(p.grad.begin(), p.grad.end(), 0.0f);
    }
}

void LoRAManager::write_cfg(ByteWriter& out, const LoRAConfig& cfg) const {
    out.u32(cfg.rank);
    out.f32(cfg.alpha);
    out.f32(cfg.l2);
    out.f32(cfg.lr_scale);
    out.u8(cfg.isolate_base ? 1 : 0);
    out.u64(static_cast<uint64_t>(cfg.target_params.size()));
    for (const auto& s : cfg.target_params) {
        out.str(s);
    }
    out.u64(static_cast<uint64_t>(cfg.shapes.size()));
    for (const auto& kv : cfg.shapes) {
        out.str(kv.first);
        out.u64(kv.second.first);
        out.u64(kv.second.second);
    }
}

bool LoRAManager::read_cfg(ByteReader& in, LoRAConfig& cfg) const {
    cfg = LoRAConfig{};
    cfg.rank = in.u32();
    cfg.alpha = in.f32();
    cfg.l2 = in.f32();
    cfg.lr_scale = in.f32();
    cfg.isolate_base = in.u8() != 0;
    const uint64_t n_targets = in.u64();
    if (!in.ok() || n_targets > in.remaining() / 8 + 1 || n_targets > (1ULL << 16)) {
        return false;
    }
    for (uint64_t i = 0; i < n_targets; ++i) {
        std::string s;
        if (!in.str(s)) {
            return false;
        }
        cfg.target_params.push_back(std::move(s));
    }
    const uint64_t n_shapes = in.u64();
    if (!in.ok() || n_shapes > in.remaining() / 16 + 1 || n_shapes > (1ULL << 16)) {
        return false;
    }
    for (uint64_t i = 0; i < n_shapes; ++i) {
        std::string name;
        if (!in.str(name)) {
            return false;
        }
        const uint64_t rows = in.u64();
        const uint64_t cols = in.u64();
        cfg.shapes[std::move(name)] = {rows, cols};
    }
    return in.ok() && validate_lora_config(cfg, nullptr);
}

void LoRAManager::write(ByteWriter& out) const {
    out.u32(kLoRASerializeVersion);
    write_cfg(out, cfg_);
    out.u32(active_task_);
    out.u64(rng_.state());
    out.u64(static_cast<uint64_t>(adapters_.size()));
    for (const auto& a : adapters_) {
        out.u32(a.task_id);
        write_cfg(out, a.cfg);
        out.u64(a.steps);
        out.u64(a.updates);
        out.u8(a.merged ? 1 : 0);
        out.u64(static_cast<uint64_t>(a.targets.size()));
        for (const auto& t : a.targets) {
            out.str(t.name);
            out.u64(t.rows);
            out.u64(t.cols);
            out.u64(t.rank);
            out.vec_f32(t.A);
            out.vec_f32(t.B);
        }
    }
}

bool LoRAManager::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kLoRASerializeVersion) {
        return false;
    }
    LoRAConfig default_cfg;
    if (!read_cfg(in, default_cfg)) {
        return false;
    }
    const uint32_t active = in.u32();
    const uint64_t rng_state = in.u64();
    const uint64_t n_adapters = in.u64();
    if (!in.ok() || n_adapters > in.remaining() / 16 + 1 || n_adapters > (1ULL << 16)) {
        return false;
    }
    std::vector<LoRAAdapter> adapters;
    adapters.reserve(static_cast<std::size_t>(n_adapters));
    bool found_active = (active == kNoTask);
    std::set<uint32_t> seen_tasks;
    for (uint64_t i = 0; i < n_adapters; ++i) {
        LoRAAdapter a;
        a.task_id = in.u32();
        if (!in.ok() || !seen_tasks.insert(a.task_id).second) {
            return false;
        }
        if (!read_cfg(in, a.cfg)) {
            return false;
        }
        a.steps = in.u64();
        a.updates = in.u64();
        a.merged = in.u8() != 0;
        const uint64_t n_targets = in.u64();
        if (!in.ok() || n_targets > in.remaining() / 16 + 1 || n_targets > (1ULL << 24)) {
            return false;
        }
        for (uint64_t t = 0; t < n_targets; ++t) {
            LoRATarget target;
            if (!in.str(target.name)) {
                return false;
            }
            target.rows = in.u64();
            target.cols = in.u64();
            target.rank = in.u64();
            if (!in.ok()) {
                return false;
            }
            if (target.rows == 0 || target.cols == 0 || target.rank == 0 ||
                target.rows > (1ULL << 30) || target.cols > (1ULL << 30) ||
                target.rank > std::min(target.rows, target.cols) ||
                target.rank > (1ULL << 20)) {
                return false;
            }
            if (!in.vec_f32(target.A) || !in.vec_f32(target.B)) {
                return false;
            }
            if (target.A.size() !=
                    static_cast<std::size_t>(target.rank * target.cols) ||
                target.B.size() !=
                    static_cast<std::size_t>(target.rows * target.rank)) {
                return false;
            }
            target.grad_A.assign(target.A.size(), 0.0f);
            target.grad_B.assign(target.B.size(), 0.0f);
            for (float v : target.A) {
                if (!std::isfinite(static_cast<double>(v))) {
                    return false;
                }
            }
            for (float v : target.B) {
                if (!std::isfinite(static_cast<double>(v))) {
                    return false;
                }
            }
            a.targets.push_back(std::move(target));
        }
        if (a.task_id == active) {
            found_active = true;
        }
        adapters.push_back(std::move(a));
    }
    if (!in.ok() || !found_active) {
        return false;
    }
    cfg_ = std::move(default_cfg);
    adapters_ = std::move(adapters);
    active_task_ = active;
    rng_.set_state(rng_state);
    return true;
}

std::vector<uint8_t> LoRAManager::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool LoRAManager::deserialize(const std::vector<uint8_t>& bytes, std::string* error) {
    ByteReader r(bytes);
    LoRAManager tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        return fail(error, "lora: failed to decode serialized adapters");
    }
    *this = std::move(tmp);
    return true;
}

}  // namespace qwan::train::online
