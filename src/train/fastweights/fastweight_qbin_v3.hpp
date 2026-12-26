#pragma once

// A10 (Run 3) — qbin v3 fast-weight section codec.
//
// Encodes/decodes the three v3 fast-weight sections defined in
// docs/spec/qbin-v3.md:
//   id 144, kind 14, pv 1 : FastWeightConfigRec   (64 bytes, count 1)
//   id 145, kind 14, pv 1 : FastWeightRec[count]  (160 bytes each)
//   id 146, kind 14, pv 1 : FastWeightData blob   (count 0, 64-byte aligned)
//
// The codec emits complete section payloads plus their directory metadata so
// the qbin writer (A23/A24) can place them directly into a v3 container. It
// does not write the outer container header/directory/footer itself.

#include "fastweight_store.hpp"
#include "fastweight_types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::fastweights {

constexpr uint32_t kFastWeightConfigSectionId = 144;
constexpr uint32_t kFastWeightDirectorySectionId = 145;
constexpr uint32_t kFastWeightDataSectionId = 146;
constexpr uint16_t kFastWeightSectionKind = 14;
constexpr uint32_t kFastWeightSectionPayloadVersion = 1;
constexpr uint32_t kFastWeightSectionAlignment = 64;
constexpr uint32_t kFastWeightConfigRecordSize = 64;
constexpr uint32_t kFastWeightDirectoryRecordSize = 160;
constexpr uint16_t kQbinSectionFlagBlob = 1u << 1;

struct FastWeightSectionPayload {
    uint32_t id = 0;
    uint16_t kind = 0;
    uint16_t flags = 0;
    uint32_t alignment = 64;
    uint32_t payload_version = 1;
    uint64_t count = 0;
    std::vector<uint8_t> payload;
    uint32_t crc32c = 0;
    uint32_t crc32 = 0;
};

struct FastWeightSectionSet {
    FastWeightSectionPayload config;
    FastWeightSectionPayload directory;
    FastWeightSectionPayload data;

    bool complete() const {
        return config.id == kFastWeightConfigSectionId &&
               directory.id == kFastWeightDirectorySectionId &&
               data.id == kFastWeightDataSectionId;
    }
};

struct FastWeightSerializationOptions {
    bool include_ephemeral = false;  // also honored via config.serialize_ephemeral
    bool include_names = true;
};

struct FastWeightDecodeOptions {
    // Base runtime limits/defaults for fields not stored in the 64-byte config
    // record (max dims, compute/memory limits, default_layer_index, ...).
    FastWeightConfig base_config;
};

// Encode a store snapshot into sections 144/145/146.
bool encode_fastweight_sections(const FastWeightStore& store,
                                FastWeightSectionSet& out,
                                const FastWeightSerializationOptions& options = {},
                                FastWeightError* error = nullptr);

bool encode_fastweight_sections(const FastWeightBundle& bundle,
                                FastWeightSectionSet& out,
                                const FastWeightSerializationOptions& options = {},
                                FastWeightError* error = nullptr);

// Decode and fully validate sections 144/145/146 into a portable bundle.
bool decode_fastweight_sections(const FastWeightSectionSet& in,
                                FastWeightBundle& out,
                                const FastWeightDecodeOptions& options = {},
                                FastWeightError* error = nullptr);

// Convenience wrappers that move data directly to/from a store. restore_store
// replaces the store's entries and configuration with the decoded bundle.
bool encode_store(const FastWeightStore& store, FastWeightSectionSet& out,
                  const FastWeightSerializationOptions& options = {},
                  FastWeightError* error = nullptr);
bool decode_into_store(const FastWeightSectionSet& in, FastWeightStore& store,
                       const FastWeightDecodeOptions& options = {},
                       FastWeightError* error = nullptr);

// Validation helper for a single section payload (id/kind/pv/alignment/CRC).
bool validate_fastweight_section(const FastWeightSectionPayload& section,
                                 FastWeightError* error = nullptr);

}  // namespace qwan::train::fastweights
