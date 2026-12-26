// QWAN training adapters (A11): adapter registry (load/list/select), weighted
// multi-adapter selection, and memory/budget accounting.
#pragma once

#include "adapter_format.hpp"

#include <map>
#include <memory>
#include <string>
#include <vector>

namespace qwan {
namespace train {
namespace adapters {

struct AdapterRegistryEntryInfo {
    uint32_t id = 0;
    std::string name;
    uint32_t rank = 0;
    float alpha = 0.0f;
    float dropout = 0.0f;
    bool enabled = true;
    uint32_t target_count = 0;
    uint64_t parameter_count = 0;
    AdapterMemoryUsage memory;
    AdapterMetadata metadata;
};

struct AdapterSelectionEntry {
    std::string name;
    float weight = 1.0f;
};

struct AdapterSelection {
    std::vector<AdapterSelectionEntry> entries;
    AdapterComposition composition = AdapterComposition::Additive;
};

bool check_adapter_budget(const Adapter& adapter, const AdapterBudget& budget,
                          std::string* error = nullptr);

class AdapterRegistry {
public:
    AdapterRegistry() = default;
    AdapterRegistry(const AdapterRegistry&) = delete;
    AdapterRegistry& operator=(const AdapterRegistry&) = delete;
    AdapterRegistry(AdapterRegistry&&) = default;
    AdapterRegistry& operator=(AdapterRegistry&&) = default;

    // Adds a validated adapter. A zero adapter_id is assigned the smallest
    // unused positive id; adapter names and ids must be unique.
    bool add_adapter(Adapter adapter, uint32_t* out_id = nullptr,
                     std::string* error = nullptr);

    // Loads adapters from a .qadapter artifact file or in-memory section set.
    // The load is atomic: on failure the registry is unchanged.
    bool load_file(const std::string& path,
                   std::vector<uint32_t>* loaded_ids = nullptr,
                   std::string* error = nullptr);
    bool load_bytes(const std::vector<uint8_t>& bytes,
                    std::vector<uint32_t>* loaded_ids = nullptr,
                    std::string* error = nullptr);
    bool load_sections(const AdapterSectionSet& sections,
                       std::vector<uint32_t>* loaded_ids = nullptr,
                       std::string* error = nullptr);

    // Saves selected ids (empty = all, ascending id) as a .qadapter artifact.
    bool save_file(const std::string& path,
                   const std::vector<uint32_t>& ids = {},
                   std::string* error = nullptr) const;
    bool serialize_sections(AdapterSectionSet& out,
                            const std::vector<uint32_t>& ids = {},
                            std::string* error = nullptr) const;

    bool remove(uint32_t id, std::string* error = nullptr);
    bool set_enabled(uint32_t id, bool enabled, std::string* error = nullptr);
    void clear();

    const Adapter* find(uint32_t id) const;
    Adapter* find_mutable(uint32_t id);
    const Adapter* find_by_name(const std::string& name) const;
    Adapter* find_by_name_mutable(const std::string& name);

    std::vector<AdapterRegistryEntryInfo> list() const;
    std::vector<uint32_t> ids() const;
    std::vector<std::string> names() const;
    std::size_t size() const { return entries_.size(); }
    bool empty() const { return entries_.empty(); }

    // Selection produces an AdapterStack of non-owning pointers into registry
    // entries. Disabled adapters are skipped. Unknown names are errors.
    bool select(const AdapterSelection& selection, AdapterStack& out,
                std::string* error = nullptr) const;
    bool select_names(const std::vector<std::string>& names,
                      const std::vector<float>& weights,
                      AdapterComposition composition, AdapterStack& out,
                      std::string* error = nullptr) const;
    bool select_all(AdapterStack& out,
                    AdapterComposition composition = AdapterComposition::Additive,
                    std::string* error = nullptr) const;

    AdapterMemoryUsage memory_usage(uint64_t extra_scratch = 0) const;
    uint64_t max_rank() const;
    uint64_t total_targets() const;
    bool within_budget(const AdapterBudget& budget,
                       std::string* error = nullptr) const;

private:
    std::map<uint32_t, std::unique_ptr<Adapter>> entries_;

    uint32_t next_free_id() const;
    bool name_exists(const std::string& name) const;
    bool check_add_conflicts(uint32_t id, const std::string& name,
                             std::string* error) const;
    std::vector<Adapter> collect(const std::vector<uint32_t>& ids,
                                 std::string* error) const;
    bool add_batch(std::vector<Adapter>& incoming,
                   std::vector<uint32_t>* loaded_ids,
                   std::string* error);
};

}  // namespace adapters
}  // namespace train
}  // namespace qwan
