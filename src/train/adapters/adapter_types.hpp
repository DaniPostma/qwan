// QWAN training adapters (A11): shared types, metadata, binary schema
// constants. C++17 standard library only.
#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan {
namespace train {
namespace adapters {

// qbin v3 adapter section IDs (docs/spec/qbin-v3.md, section 6.3).
constexpr uint32_t kSectionAdapterConfig = 136;
constexpr uint32_t kSectionAdapterDirectory = 137;
constexpr uint32_t kSectionAdapterData = 138;
constexpr uint16_t kAdapterSectionKind = 13;  // Adapters
constexpr uint32_t kAdapterPayloadVersion = 1;

// Fixed record sizes required by the v3 section allocation table.
constexpr uint32_t kAdapterConfigBytes = 64;
constexpr uint32_t kAdapterDescBytes = 128;
constexpr uint32_t kTargetDescBytes = 64;
constexpr uint32_t kAdapterDataHeaderBytes = 64;

constexpr uint32_t kAdapterConfigMagic = 0x31444151u;  // "QAD1" little-endian
constexpr char kAdapterArtifactMagic[8] = {'Q', 'W', 'A', 'D',
                                           'A', 'P', 'T', '3'};
constexpr uint32_t kAdapterArtifactHeaderBytes = 64;

enum class AdapterKind : uint32_t {
    LoRA = 0,  // y += (alpha / rank) * x * A^T * B^T
};

enum class AdapterInitScheme : uint32_t {
    KaimingNormal = 0,    // A ~ N(0, (gain/sqrt(fan_in))^2)
    KaimingUniform = 1,   // A ~ U(-bound, bound), bound = gain*sqrt(3/fan_in)
};

struct AdapterInitConfig {
    AdapterInitScheme scheme = AdapterInitScheme::KaimingNormal;
    float gain = 1.41421356237f;  // He gain for ReLU
    bool zero_b = true;           // standard LoRA: B starts at zero
    uint64_t seed = 0;
};

struct AdapterMetadata {
    std::string name;
    std::string description;
    std::vector<std::string> tags;
    std::string base_model;
    std::string dataset;
    uint64_t created_unix = 0;
    uint64_t trained_steps = 0;

    bool operator==(const AdapterMetadata& o) const {
        return name == o.name && description == o.description &&
               tags == o.tags && base_model == o.base_model &&
               dataset == o.dataset && created_unix == o.created_unix &&
               trained_steps == o.trained_steps;
    }
};

// Shape and module binding for one adapted linear projection.
struct AdapterTargetSpec {
    std::string module;  // e.g. "blocks.0.attn.q_proj"
    uint64_t in_features = 0;
    uint64_t out_features = 0;
};

inline bool operator==(const AdapterTargetSpec& a, const AdapterTargetSpec& b) {
    return a.module == b.module && a.in_features == b.in_features &&
           a.out_features == b.out_features;
}

struct AdapterMemoryUsage {
    uint64_t parameter_bytes = 0;   // A + B f32 values
    uint64_t gradient_bytes = 0;    // grad_A + grad_B f32 values
    uint64_t metadata_bytes = 0;    // names/tags/target strings and descriptors
    uint64_t descriptor_bytes = 0;  // serialized descriptor estimate
    uint64_t scratch_bytes = 0;     // transient forward/backward buffers (0 here)

    uint64_t total_bytes() const {
        return parameter_bytes + gradient_bytes + metadata_bytes +
               descriptor_bytes + scratch_bytes;
    }

    AdapterMemoryUsage& operator+=(const AdapterMemoryUsage& o) {
        parameter_bytes += o.parameter_bytes;
        gradient_bytes += o.gradient_bytes;
        metadata_bytes += o.metadata_bytes;
        descriptor_bytes += o.descriptor_bytes;
        scratch_bytes += o.scratch_bytes;
        return *this;
    }
};

// Memory/parameter budget. A zero limit means "unlimited".
struct AdapterBudget {
    uint64_t max_total_bytes = 0;
    uint64_t max_parameter_bytes = 0;
    uint64_t max_adapters = 0;
    uint64_t max_targets = 0;
    uint64_t max_rank = 0;
};

struct AdapterTrainExample {
    std::vector<float> input;
    std::vector<float> target;
};

std::string join_tags(const std::vector<std::string>& tags);
bool split_tags(const std::string& joined, std::vector<std::string>& out,
                std::string* error = nullptr);
bool validate_metadata(const AdapterMetadata& meta, std::string* error = nullptr);

}  // namespace adapters
}  // namespace train
}  // namespace qwan
