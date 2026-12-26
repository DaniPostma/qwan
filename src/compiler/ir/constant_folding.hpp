// Deterministic constant folding for small f32/i64 constant tensors.
#pragma once

#include <cstddef>
#include <vector>

#include "ir.hpp"

namespace qwan {
namespace ir {

struct FoldOptions {
  size_t max_elements = 4096;
  size_t max_bytes = 1u << 20;
};

struct FoldStats {
  size_t folded_nodes = 0;
  size_t created_constants = 0;
  size_t skipped_nodes = 0;
  std::vector<Diagnostic> diagnostics;
};

// Folds pure constant add/sub/mul/div/neg/reshape/transpose/permute/cast nodes
// with small static f32/i64 tensors. Nodes that cannot be folded safely are
// left untouched. The graph remains valid and deterministic.
FoldStats fold_constants(IRGraph& graph,
                         const FoldOptions& options = FoldOptions());

}  // namespace ir
}  // namespace qwan
