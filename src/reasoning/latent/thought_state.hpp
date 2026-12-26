#ifndef QWAN_REASONING_LATENT_THOUGHT_STATE_HPP
#define QWAN_REASONING_LATENT_THOUGHT_STATE_HPP

// Deterministic binary serialization for ThoughtState.
//
// Layout (little-endian):
//   magic            4 bytes  "QWLT"
//   format_version   u32      1
//   flags            u32      0 (reserved)
//   query_hash       u64
//   config_hash      u64
//   dim              u32
//   slots            u32
//   steps            u32
//   halt_reason      u32
//   difficulty       f32
//   last_delta       f32
//   latent_count     u32
//   readout_count    u32
//   latent           f32[latent_count]
//   readout          f32[readout_count]
//   crc32            u32      CRC-32/IEEE over all preceding bytes

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "latent_types.hpp"

namespace qwan {
namespace reasoning {
namespace latent {

constexpr uint32_t kThoughtStateFormatVersion = 1;
constexpr uint32_t kThoughtStateHeaderBytes = 60;

// Serializes a thought state. Returns false and fills err when fields are
// inconsistent (e.g. latent count does not match slots * dim).
bool serialize_thought_state(const ThoughtState& state,
                             std::vector<uint8_t>& out,
                             std::string* err = nullptr);

// Deserializes and validates magic, version, shape, length and CRC.
// Never leaves partially valid data in out on failure.
Status deserialize_thought_state(const uint8_t* data, size_t size,
                                 ThoughtState& out,
                                 std::string* err = nullptr);

Status deserialize_thought_state(const std::vector<uint8_t>& bytes,
                                 ThoughtState& out,
                                 std::string* err = nullptr);

// File helpers using binary I/O (no text translation).
Status save_thought_state(const std::string& path, const ThoughtState& state,
                          std::string* err = nullptr);
Status load_thought_state(const std::string& path, ThoughtState& out,
                          std::string* err = nullptr);

// CRC-32/IEEE (reflected, polynomial 0xEDB88320).
uint32_t thought_state_crc32(const uint8_t* data, size_t size);

}  // namespace latent
}  // namespace reasoning
}  // namespace qwan

#endif  // QWAN_REASONING_LATENT_THOUGHT_STATE_HPP
