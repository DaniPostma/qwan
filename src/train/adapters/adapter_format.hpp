// QWAN training adapters (A11): qbin v3 adapter section (136/137/138)
// payload codec and standalone .qadapter artifact persistence.
#pragma once

#include "adapter.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace train {
namespace adapters {

struct AdapterSectionSet {
    std::vector<uint8_t> config;     // section 136 payload (64 B)
    std::vector<uint8_t> directory;  // section 137 payload (N * 128 B)
    std::vector<uint8_t> data;       // section 138 payload (blob)
    uint32_t adapter_count = 0;
    uint32_t payload_version = kAdapterPayloadVersion;
};

// Encodes adapters into the three v3 adapter section payloads. Adapter IDs are
// taken from Adapter::adapter_id(); zero IDs are assigned the first free
// small positive integer. Deterministic for identical inputs.
bool encode_adapter_sections(const std::vector<Adapter>& adapters,
                             AdapterSectionSet& out,
                             std::string* error = nullptr);

// Decodes and fully validates section payloads (CRC32C, offsets, strings,
// tensor shapes/CRCs, finite values). Does not require string pool section 2:
// adapter metadata strings live inside the 138 blob.
bool decode_adapter_sections(const AdapterSectionSet& sections,
                             std::vector<Adapter>& out_adapters,
                             std::string* error = nullptr);

// Standalone single-file bundle wrapping the same three section payloads.
// Layout: 64-byte header ("QWADAPT3", version 1, sizes, CRC32C per payload)
// followed by config || directory || data.
bool serialize_adapter_bundle(const std::vector<Adapter>& adapters,
                              std::vector<uint8_t>& out,
                              std::string* error = nullptr);
bool deserialize_adapter_bundle(const std::vector<uint8_t>& bytes,
                                std::vector<Adapter>& out_adapters,
                                std::string* error = nullptr);

bool save_adapter_file(const std::string& path,
                       const std::vector<Adapter>& adapters,
                       std::string* error = nullptr);
bool load_adapter_file(const std::string& path,
                       std::vector<Adapter>& out_adapters,
                       std::string* error = nullptr);

}  // namespace adapters
}  // namespace train
}  // namespace qwan
