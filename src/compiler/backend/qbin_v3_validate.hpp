// QWAN compiler backend — qbin v3 validator and round-trip checker.
//
// Validation follows the ordered checks of docs/spec/qbin-v3.md section 5.3.
// The round-trip check re-validates container/nested invariants and verifies
// dimensional/count/checksum consistency without executing the model.
#ifndef QWAN_COMPILER_BACKEND_QBIN_V3_VALIDATE_HPP
#define QWAN_COMPILER_BACKEND_QBIN_V3_VALIDATE_HPP

#include <cstdint>
#include <string>
#include <vector>

#include "backend.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct V3ValidationSummary {
    bool valid = false;
    std::uint32_t section_count = 0;
    std::uint32_t tensor_count = 0;
    std::uint32_t graph_node_count = 0;
    std::uint32_t adapter_count = 0;
    std::uint64_t file_size = 0;
    std::string first_error_code;
    std::string first_error_message;
};

struct V3RoundTripReport {
    bool ok = false;
    std::string error;
    V3ValidationSummary summary;
};

bool validateQbinV3(const std::vector<std::uint8_t>& bytes,
                    Diagnostics& diagnostics);
bool validateQbinV3(const std::vector<std::uint8_t>& bytes,
                    Diagnostics& diagnostics,
                    V3ValidationSummary& summary);

V3RoundTripReport roundTripCheckV3(const std::vector<std::uint8_t>& bytes);
V3RoundTripReport roundTripCheckV3(const std::vector<std::uint8_t>& bytes,
                                   Diagnostics& diagnostics);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_QBIN_V3_VALIDATE_HPP
