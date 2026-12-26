// QWAN compiler backend — qbin v3 adapters (sections 136-138).
//
// Adapter preparation (name ordering, hook invocation and normalization) is
// separated from layout/emission because adapter regions are placed in
// section 138 after all other sections have been measured.
#ifndef QWAN_COMPILER_BACKEND_ADAPTER_EMITTER_HPP
#define QWAN_COMPILER_BACKEND_ADAPTER_EMITTER_HPP

#include <cstdint>
#include <vector>

#include "qbin_v3_model.hpp"
#include "qbin_v3_tensors.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct AdapterEmissionOutput {
    bool emitted = false;
    std::uint32_t adapter_count = 0;
    std::uint16_t config_flags = 0;
    std::uint16_t default_rank = 0;
    float default_alpha = 1.0f;
    float default_dropout = 0.0f;
    std::vector<std::uint8_t> config_payload; // section 136
    std::vector<std::uint8_t> dir_payload;    // section 137
    std::vector<std::uint8_t> data_payload;   // section 138
};

// Deterministically order adapters by ascending UTF-8/byte name, invoke the
// optional `prepare` hook on each adapter, and normalize/validate adapter and
// target metadata.  No string interning or section layout is performed here.
bool prepareV3Adapters(std::vector<V3Adapter>& adapters,
                       const V3AdapterEmissionHooks& hooks,
                       Diagnostics& diagnostics);

// Lay out prepared adapters into sections 136-138.  `interner` must be
// finalized; `placed_tensors` supplies target tensor shapes/dtypes and a
// null pointer disables tensor-reference validation.  The optional `placed`
// hook is invoked after each adapter region offset/size is fixed.
bool emitV3Adapters(std::vector<V3Adapter>& adapters,
                    const StringInterner& interner,
                    const std::vector<PlacedV3Tensor>* placed_tensors,
                    std::uint32_t model_config_crc32c,
                    std::uint32_t model_fingerprint,
                    std::uint64_t created_unix,
                    const V3AdapterEmissionHooks& hooks,
                    Diagnostics& diagnostics,
                    AdapterEmissionOutput& out);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_ADAPTER_EMITTER_HPP
