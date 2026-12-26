// QWAN compiler backend — build manifest serialization and reproducible id.
#ifndef QWAN_COMPILER_BACKEND_MANIFEST_HPP
#define QWAN_COMPILER_BACKEND_MANIFEST_HPP

#include <string>

#include "backend.hpp"

namespace qwan {
namespace compiler {
namespace backend {

// Stable JSON writer (fixed key order, 2-space indent, LF newlines, trailing
// newline). When include_build_id is false the "build_id" key is omitted so
// the deterministic id can be computed over the remaining content.
std::string manifestToJson(const BuildManifest& manifest,
                           bool include_build_id = true);

// Deterministic 16-hex-character build identifier (FNV-1a 64 over the
// canonical manifest JSON without build_id, mixed with file_crc32c).
std::string computeBuildId(const BuildManifest& manifest);

// Set manifest.build_id = computeBuildId(manifest).
void finalizeManifest(BuildManifest& manifest);

std::string hexU64(std::uint64_t value);
std::string hexU32(std::uint32_t value);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_MANIFEST_HPP
