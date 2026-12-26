// QWAN compiler backend — qbin v2 container emitter.
#ifndef QWAN_COMPILER_BACKEND_QBIN_EMITTER_HPP
#define QWAN_COMPILER_BACKEND_QBIN_EMITTER_HPP

#include <cstdint>
#include <string>
#include <vector>

#include "backend.hpp"

namespace qwan {
namespace compiler {
namespace backend {

// Result of assembling a complete qbin v2 image in memory.
struct EmitOutput {
    std::vector<std::uint8_t> bytes;
    BuildManifest manifest;
};

// Assemble all sections, resolve file offsets in two passes, compute all
// CRC32C/CRC32 checksums and produce the complete qbin v2 byte image.
bool emitQbin(const EmitterModel& model, const BuildOptions& options,
              Diagnostics& diagnostics, EmitOutput& out);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_QBIN_EMITTER_HPP
