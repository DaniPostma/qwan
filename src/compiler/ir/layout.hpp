// Deterministic layout assignment, placement annotations, and liveness-based
// activation slot reuse planning.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "ir.hpp"

namespace qwan {
namespace ir {

struct LayoutOptions {
  std::string device = "cpu";
  uint32_t alignment = 64;
  uint32_t weight_alignment = 64;
  bool pack_weights = true;
  uint64_t pack_min_elements = 256;
};

struct ValueLayout {
  ValueId value = kInvalidValue;
  std::string name;
  std::string layout;  // "row_major" | "packed_row_major" | user override
  std::string device;
  std::string region;  // "weights" | "activation" | "none"
  uint32_t alignment = 64;
  uint64_t offset = 0;
  uint64_t size_bytes = 0;
  int slot = -1;  // reused activation slot index, -1 when not slotted
  bool packed = false;
  bool constant = false;
  bool dynamic_size = false;
};

struct LayoutResult {
  std::vector<ValueLayout> values;  // indexed by ValueId
  uint64_t weights_bytes = 0;
  uint64_t activation_base = 0;
  uint64_t activation_bytes = 0;
  uint64_t peak_bytes = 0;
  size_t slot_count = 0;
};

// Assigns layouts and produces a deterministic memory plan. Annotates each
// value with attrs: layout, device, region, alignment, offset, size_bytes,
// slot, packed; and records "layout.plan.*" metadata on the graph.
LayoutResult assign_layout(IRGraph& graph,
                           const LayoutOptions& options = LayoutOptions());

}  // namespace ir
}  // namespace qwan
