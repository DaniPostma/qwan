// Deterministic IR pattern fusion passes.
#pragma once

#include <cstddef>
#include <vector>

#include "ir.hpp"

namespace qwan {
namespace ir {

struct FusionStats {
  size_t fused_matmul_add = 0;        // matmul + add(bias) -> linear
  size_t fused_linear_activation = 0; // linear + relu/gelu/silu -> fused op
  size_t folded_norm_scale_bias = 0;  // norm + const scale/bias folding
  size_t attention_candidates = 0;    // detection only (no rewrite)
  size_t total() const {
    return fused_matmul_add + fused_linear_activation +
           folded_norm_scale_bias;
  }
};

struct FusionOptions {
  bool enable_matmul_add = true;
  bool enable_linear_activation = true;
  bool enable_norm_scale_bias = true;
  bool detect_attention_patterns = true;
};

// Runs fusion passes in a deterministic fixed-point order and records summary
// metadata under "fusion.*" keys. Unsupported patterns are left untouched and
// the graph remains valid and topologically ordered.
FusionStats fuse_graph(IRGraph& graph,
                       const FusionOptions& options = FusionOptions());

}  // namespace ir
}  // namespace qwan
