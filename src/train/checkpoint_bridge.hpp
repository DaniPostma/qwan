#pragma once

#include "lr_schedule.hpp"
#include "optimizer.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::train {

// Portable checkpoint payload. `step` is the optimizer/global step count,
// `epoch` is the next epoch index for the trainer, and `parameters` carry
// model values only (their grad vectors are ignored by serialization).
struct CheckpointState {
    uint64_t step = 0;
    uint64_t epoch = 0;
    OptimizerConfig optimizer;
    std::vector<OptimizerParamState> optimizer_states;
    LRScheduleConfig schedule;
    std::vector<Parameter> parameters;
    std::map<std::string, std::string> metadata;
};

// Deterministic checkpoint container following the qbin v2 file layout
// (docs/spec/qbin-v2.md): 128-byte header, 64-byte section directory entries,
// 64-byte aligned section payloads, 64-byte footer, CRC32C + CRC32 checksums.
// The checkpoint data lives in four required extension sections (IDs
// 256..259, kind 1 = Metadata):
//   256 Metadata   : step, epoch, metadata key/value string map (sorted)
//   257 Optimizer  : OptimizerConfig, step, optimizer parameter states
//   258 Schedule   : LRScheduleConfig
//   259 Parameters : named model parameter values
// Payload version is 1 for every section. No timestamps or host pointers are
// stored, so serialize() is byte-deterministic for equal state.
class CheckpointBridge {
public:
    static constexpr uint8_t kMagic[8] = {'Q', 'W', 'B', 'I', 'N', '2', 0, 0};
    static constexpr uint16_t kVersionMajor = 2;
    static constexpr uint16_t kVersionMinor = 0;
    static constexpr uint32_t kHeaderSize = 128;
    static constexpr uint32_t kFooterSize = 64;
    static constexpr uint32_t kSectionEntrySize = 64;
    static constexpr uint32_t kChecksumAlg = 1;  // CRC32C

    static constexpr uint32_t kSectionMetadata = 256;
    static constexpr uint32_t kSectionOptimizer = 257;
    static constexpr uint32_t kSectionSchedule = 258;
    static constexpr uint32_t kSectionParameters = 259;
    static constexpr uint32_t kPayloadVersion = 1;

    // Serializes to a complete qbin-v2-compatible stream. Returns false and
    // fills error on validation/size failures.
    static bool serialize(const CheckpointState& state, std::vector<uint8_t>& out,
                          std::string* error = nullptr);

    // Parses and fully validates a stream produced by serialize().
    static bool deserialize(const std::vector<uint8_t>& bytes, CheckpointState& out,
                            std::string* error = nullptr);

    static bool save_file(const std::string& path, const CheckpointState& state,
                          std::string* error = nullptr);
    static bool load_file(const std::string& path, CheckpointState& out,
                          std::string* error = nullptr);

    // Convenience: serialize just the inner checkpoint bundle (the four
    // sections back-to-back with a small magic/version header and CRC32C) for
    // embedding into an existing qbin extension section payload. This layout is
    // self-contained and independent of the outer qbin container.
    static bool serialize_section_payload(const CheckpointState& state,
                                          std::vector<uint8_t>& out,
                                          std::string* error = nullptr);
    static bool deserialize_section_payload(const std::vector<uint8_t>& bytes,
                                            CheckpointState& out,
                                            std::string* error = nullptr);
};

}  // namespace qwan::train
