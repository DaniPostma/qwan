// QWAN compiler backend — qbin v3 container emitter.
#ifndef QWAN_COMPILER_BACKEND_QBIN_V3_EMITTER_HPP
#define QWAN_COMPILER_BACKEND_QBIN_V3_EMITTER_HPP

#include <cstdint>
#include <string>
#include <vector>

#include "qbin_v3_model.hpp"

namespace qwan {
namespace compiler {
namespace backend {

std::string manifestV3ToJson(const V3BuildManifest& manifest,
                             bool include_build_id = true);
std::string computeBuildIdV3(const V3BuildManifest& manifest);
void finalizeManifestV3(V3BuildManifest& manifest);

bool emitQbinV3(const V3EmitterModel& model, const V3BuildOptions& options,
                Diagnostics& diagnostics, V3EmitOutput& out);

V3BuildResult compileV3(const V3EmitterModel& model,
                        const V3BuildOptions& options);
V3BuildResult compileV3(const V3EmitterModel& model,
                        const V3BuildOptions& options,
                        std::vector<std::uint8_t>& out_bytes);
V3BuildResult compileV3(const V3EmitterModel& model);

inline V3BuildResult buildV3(const V3EmitterModel& model,
                             const V3BuildOptions& options) {
    return compileV3(model, options);
}

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_QBIN_V3_EMITTER_HPP
