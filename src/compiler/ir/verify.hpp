// IR verification with structured diagnostics.
#pragma once

#include <cstddef>
#include <string>
#include <vector>

#include "ir.hpp"

namespace qwan {
namespace ir {

struct VerifyOptions {
  bool check_types = true;
  bool check_attributes = true;
  bool allow_orphan_values = true;
  size_t max_diagnostics = 0;  // 0 means unlimited
};

struct VerifyResult {
  std::vector<Diagnostic> diagnostics;
  bool ok() const { return !has_errors(diagnostics); }
  size_t error_count() const;
  std::string report() const;
};

// Verifies ids, op registry membership, arity, attributes, inferred output
// types/shapes, constants, topological order / acyclicity, and the graph
// input/output contract.
VerifyResult verify_graph(const IRGraph& graph,
                          const VerifyOptions& options = VerifyOptions());

}  // namespace ir
}  // namespace qwan
