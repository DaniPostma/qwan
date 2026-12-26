#include "adapter_registry.hpp"

#include <algorithm>
#include <cmath>
#include <set>
#include <utility>

namespace qwan {
namespace train {
namespace adapters {

namespace {

bool set_err(std::string* error, const std::string& msg) {
    if (error) *error = msg;
    return false;
}

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

}  // namespace

bool check_adapter_budget(const Adapter& adapter, const AdapterBudget& budget,
                          std::string* error) {
    const AdapterMemoryUsage mem = adapter.memory_usage();
    if (budget.max_total_bytes != 0 && mem.total_bytes() > budget.max_total_bytes) {
        return set_err(error, "adapter budget: total bytes limit exceeded");
    }
    if (budget.max_parameter_bytes != 0 &&
        mem.parameter_bytes > budget.max_parameter_bytes) {
        return set_err(error, "adapter budget: parameter bytes limit exceeded");
    }
    if (budget.max_adapters != 0 && budget.max_adapters < 1) {
        return set_err(error, "adapter budget: adapter count limit exceeded");
    }
    if (budget.max_targets != 0 &&
        static_cast<uint64_t>(adapter.num_targets()) > budget.max_targets) {
        return set_err(error, "adapter budget: target count limit exceeded");
    }
    if (budget.max_rank != 0 && adapter.rank() > budget.max_rank) {
        return set_err(error, "adapter budget: rank limit exceeded");
    }
    if (error) error->clear();
    return true;
}

uint32_t AdapterRegistry::next_free_id() const {
    uint32_t id = 1;
    for (const auto& kv : entries_) {
        if (kv.first == id) {
            if (id == UINT32_MAX) return 0;
            ++id;
        } else if (kv.first > id) {
            break;
        }
    }
    return id;
}

bool AdapterRegistry::name_exists(const std::string& name) const {
    for (const auto& kv : entries_) {
        if (kv.second->metadata().name == name) return true;
    }
    return false;
}

bool AdapterRegistry::check_add_conflicts(uint32_t id, const std::string& name,
                                          std::string* error) const {
    if (id != 0 && entries_.count(id) != 0) {
        return set_err(error, "adapter registry: duplicate adapter id");
    }
    if (name_exists(name)) {
        return set_err(error, "adapter registry: duplicate adapter name '" + name + "'");
    }
    return true;
}

bool AdapterRegistry::add_adapter(Adapter adapter, uint32_t* out_id,
                                  std::string* error) {
    if (!adapter.validate(error)) return false;
    uint32_t id = adapter.adapter_id();
    if (!check_add_conflicts(id, adapter.metadata().name, error)) return false;
    if (id == 0) {
        id = next_free_id();
        if (id == 0) {
            return set_err(error, "adapter registry: adapter id space exhausted");
        }
        adapter.set_adapter_id(id);
    }
    const uint32_t assigned = id;
    entries_.emplace(assigned, std::make_unique<Adapter>(std::move(adapter)));
    if (out_id) *out_id = assigned;
    if (error) error->clear();
    return true;
}

bool AdapterRegistry::add_batch(std::vector<Adapter>& incoming,
                                std::vector<uint32_t>* loaded_ids,
                                std::string* error) {
    std::set<uint32_t> reserved_ids;
    std::set<std::string> reserved_names;
    for (const auto& kv : entries_) reserved_ids.insert(kv.first);
    for (const auto& kv : entries_) reserved_names.insert(kv.second->metadata().name);

    std::vector<uint32_t> assigned(incoming.size(), 0);
    for (std::size_t i = 0; i < incoming.size(); ++i) {
        Adapter& ad = incoming[i];
        if (!ad.validate(error)) return false;
        const std::string& name = ad.metadata().name;
        if (!reserved_names.insert(name).second) {
            return set_err(error, "adapter registry: duplicate adapter name '" +
                                      name + "'");
        }
        uint32_t id = ad.adapter_id();
        if (id != 0) {
            if (!reserved_ids.insert(id).second) {
                return set_err(error, "adapter registry: duplicate adapter id");
            }
        } else {
            uint32_t candidate = 1;
            while (reserved_ids.count(candidate) != 0) {
                if (candidate == UINT32_MAX) {
                    return set_err(error, "adapter registry: adapter id space exhausted");
                }
                ++candidate;
            }
            id = candidate;
            reserved_ids.insert(id);
            ad.set_adapter_id(id);
        }
        assigned[i] = id;
    }
    for (std::size_t i = 0; i < incoming.size(); ++i) {
        entries_.emplace(assigned[i],
                         std::make_unique<Adapter>(std::move(incoming[i])));
    }
    if (loaded_ids) *loaded_ids = assigned;
    if (error) error->clear();
    return true;
}

bool AdapterRegistry::load_sections(const AdapterSectionSet& sections,
                                    std::vector<uint32_t>* loaded_ids,
                                    std::string* error) {
    std::vector<Adapter> decoded;
    if (!decode_adapter_sections(sections, decoded, error)) return false;
    return add_batch(decoded, loaded_ids, error);
}

bool AdapterRegistry::load_bytes(const std::vector<uint8_t>& bytes,
                                 std::vector<uint32_t>* loaded_ids,
                                 std::string* error) {
    std::vector<Adapter> decoded;
    if (!deserialize_adapter_bundle(bytes, decoded, error)) return false;
    return add_batch(decoded, loaded_ids, error);
}

bool AdapterRegistry::load_file(const std::string& path,
                                std::vector<uint32_t>* loaded_ids,
                                std::string* error) {
    std::vector<Adapter> decoded;
    if (!load_adapter_file(path, decoded, error)) return false;
    return add_batch(decoded, loaded_ids, error);
}

std::vector<Adapter> AdapterRegistry::collect(const std::vector<uint32_t>& ids,
                                              std::string* error) const {
    std::vector<Adapter> out;
    if (ids.empty()) {
        out.reserve(entries_.size());
        for (const auto& kv : entries_) out.push_back(*kv.second);
        if (error) error->clear();
        return out;
    }
    std::set<uint32_t> seen;
    out.reserve(ids.size());
    for (uint32_t id : ids) {
        if (!seen.insert(id).second) {
            set_err(error, "adapter registry: duplicate id in selection");
            out.clear();
            return out;
        }
        auto it = entries_.find(id);
        if (it == entries_.end()) {
            set_err(error, "adapter registry: unknown adapter id");
            out.clear();
            return out;
        }
        out.push_back(*it->second);
    }
    if (error) error->clear();
    return out;
}

bool AdapterRegistry::serialize_sections(AdapterSectionSet& out,
                                         const std::vector<uint32_t>& ids,
                                         std::string* error) const {
    std::string local_err;
    std::vector<Adapter> selected = collect(ids, &local_err);
    if (!local_err.empty()) return set_err(error, local_err);
    return encode_adapter_sections(selected, out, error);
}

bool AdapterRegistry::save_file(const std::string& path,
                                const std::vector<uint32_t>& ids,
                                std::string* error) const {
    std::string local_err;
    std::vector<Adapter> selected = collect(ids, &local_err);
    if (!local_err.empty()) {
        return set_err(error, local_err);
    }
    return save_adapter_file(path, selected, error);
}

bool AdapterRegistry::remove(uint32_t id, std::string* error) {
    auto it = entries_.find(id);
    if (it == entries_.end()) {
        return set_err(error, "adapter registry: unknown adapter id");
    }
    entries_.erase(it);
    if (error) error->clear();
    return true;
}

bool AdapterRegistry::set_enabled(uint32_t id, bool enabled, std::string* error) {
    auto it = entries_.find(id);
    if (it == entries_.end()) {
        return set_err(error, "adapter registry: unknown adapter id");
    }
    it->second->set_enabled(enabled);
    if (error) error->clear();
    return true;
}

void AdapterRegistry::clear() { entries_.clear(); }

const Adapter* AdapterRegistry::find(uint32_t id) const {
    auto it = entries_.find(id);
    return it == entries_.end() ? nullptr : it->second.get();
}

Adapter* AdapterRegistry::find_mutable(uint32_t id) {
    auto it = entries_.find(id);
    return it == entries_.end() ? nullptr : it->second.get();
}

const Adapter* AdapterRegistry::find_by_name(const std::string& name) const {
    for (const auto& kv : entries_) {
        if (kv.second->metadata().name == name) return kv.second.get();
    }
    return nullptr;
}

Adapter* AdapterRegistry::find_by_name_mutable(const std::string& name) {
    for (auto& kv : entries_) {
        if (kv.second->metadata().name == name) return kv.second.get();
    }
    return nullptr;
}

std::vector<AdapterRegistryEntryInfo> AdapterRegistry::list() const {
    std::vector<AdapterRegistryEntryInfo> out;
    out.reserve(entries_.size());
    for (const auto& kv : entries_) {
        const Adapter& ad = *kv.second;
        AdapterRegistryEntryInfo info;
        info.id = kv.first;
        info.name = ad.metadata().name;
        info.rank = ad.rank();
        info.alpha = ad.alpha();
        info.dropout = ad.dropout();
        info.enabled = ad.enabled();
        info.target_count = static_cast<uint32_t>(ad.num_targets());
        info.parameter_count = ad.parameter_count();
        info.memory = ad.memory_usage();
        info.metadata = ad.metadata();
        out.push_back(std::move(info));
    }
    return out;
}

std::vector<uint32_t> AdapterRegistry::ids() const {
    std::vector<uint32_t> out;
    out.reserve(entries_.size());
    for (const auto& kv : entries_) out.push_back(kv.first);
    return out;
}

std::vector<std::string> AdapterRegistry::names() const {
    std::vector<std::string> out;
    out.reserve(entries_.size());
    for (const auto& kv : entries_) out.push_back(kv.second->metadata().name);
    return out;
}

bool AdapterRegistry::select(const AdapterSelection& selection,
                             AdapterStack& out, std::string* error) const {
    if (selection.composition != AdapterComposition::Additive &&
        selection.composition != AdapterComposition::Stacked &&
        selection.composition != AdapterComposition::Sequential) {
        return set_err(error, "adapter registry: unknown composition mode");
    }
    AdapterStack stack;
    stack.composition = selection.composition;
    for (const AdapterSelectionEntry& e : selection.entries) {
        if (!finite_f(e.weight)) {
            return set_err(error, "adapter registry: selection weight must be finite");
        }
        const Adapter* ad = find_by_name(e.name);
        if (ad == nullptr) {
            return set_err(error, "adapter registry: unknown adapter '" + e.name + "'");
        }
        if (!ad->enabled()) continue;
        stack.add(const_cast<Adapter*>(ad), e.weight);
    }
    out = std::move(stack);
    if (error) error->clear();
    return true;
}

bool AdapterRegistry::select_names(const std::vector<std::string>& names,
                                   const std::vector<float>& weights,
                                   AdapterComposition composition,
                                   AdapterStack& out, std::string* error) const {
    if (!weights.empty() && weights.size() != names.size()) {
        return set_err(error, "adapter registry: weights size must match names or be empty");
    }
    AdapterSelection sel;
    sel.composition = composition;
    for (std::size_t i = 0; i < names.size(); ++i) {
        sel.entries.push_back(
            AdapterSelectionEntry{names[i], weights.empty() ? 1.0f : weights[i]});
    }
    return select(sel, out, error);
}

bool AdapterRegistry::select_all(AdapterStack& out, AdapterComposition composition,
                                 std::string* error) const {
    if (composition != AdapterComposition::Additive &&
        composition != AdapterComposition::Stacked &&
        composition != AdapterComposition::Sequential) {
        return set_err(error, "adapter registry: unknown composition mode");
    }
    AdapterStack stack;
    stack.composition = composition;
    for (auto& kv : entries_) {
        if (kv.second->enabled()) {
            stack.add(kv.second.get(), 1.0f);
        }
    }
    out = std::move(stack);
    if (error) error->clear();
    return true;
}

AdapterMemoryUsage AdapterRegistry::memory_usage(uint64_t extra_scratch) const {
    AdapterMemoryUsage total;
    for (const auto& kv : entries_) total += kv.second->memory_usage();
    total.scratch_bytes = extra_scratch;
    return total;
}

uint64_t AdapterRegistry::max_rank() const {
    uint64_t r = 0;
    for (const auto& kv : entries_) {
        if (kv.second->rank() > r) r = kv.second->rank();
    }
    return r;
}

uint64_t AdapterRegistry::total_targets() const {
    uint64_t n = 0;
    for (const auto& kv : entries_) n += kv.second->num_targets();
    return n;
}

bool AdapterRegistry::within_budget(const AdapterBudget& budget,
                                    std::string* error) const {
    const AdapterMemoryUsage mem = memory_usage();
    if (budget.max_adapters != 0 &&
        static_cast<uint64_t>(entries_.size()) > budget.max_adapters) {
        return set_err(error, "adapter budget: adapter count limit exceeded");
    }
    if (budget.max_targets != 0 && total_targets() > budget.max_targets) {
        return set_err(error, "adapter budget: target count limit exceeded");
    }
    if (budget.max_rank != 0 && max_rank() > budget.max_rank) {
        return set_err(error, "adapter budget: rank limit exceeded");
    }
    if (budget.max_parameter_bytes != 0 &&
        mem.parameter_bytes > budget.max_parameter_bytes) {
        return set_err(error, "adapter budget: parameter bytes limit exceeded");
    }
    if (budget.max_total_bytes != 0 && mem.total_bytes() > budget.max_total_bytes) {
        return set_err(error, "adapter budget: total bytes limit exceeded");
    }
    if (error) error->clear();
    return true;
}

}  // namespace adapters
}  // namespace train
}  // namespace qwan
