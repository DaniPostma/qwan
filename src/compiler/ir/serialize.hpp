// Deterministic textual dump, binary IR pack/unpack, and qbin emission hook.
#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

#include "ir.hpp"

namespace qwan {
namespace ir {

struct SerializeOptions {
  bool include_constant_data = false;
  size_t max_constant_hex_bytes = 256;
};

// Stable JSON-like text dump (deterministic key/value ordering).
std::string dump_text(const IRGraph& graph,
                      const SerializeOptions& options = SerializeOptions());

// Binary IR container ("QIR1"), little-endian, deterministic.
std::vector<uint8_t> pack_binary(const IRGraph& graph);
bool unpack_binary(const uint8_t* data, size_t size, IRGraph& out,
                   std::string* error = nullptr);
bool unpack_binary(const std::vector<uint8_t>& data, IRGraph& out,
                   std::string* error = nullptr);

// ---------------------------------------------------------------------------
// Qbin emission hook for A10 (compiler backend)
// ---------------------------------------------------------------------------
struct QbinEmitInfo {
  uint32_t ir_version = 1;
  std::string graph_name;
};

class QbinEmitHook {
 public:
  virtual ~QbinEmitHook() = default;
  // Called with a fully lowered/passed/verified graph. The backend may consume
  // graph values/nodes/constants/layout attrs to emit qbin v2 sections.
  virtual bool emit_ir(const IRGraph& graph, const QbinEmitInfo& info,
                       std::string* error) = 0;
};

using QbinEmitCallback =
    std::function<bool(const IRGraph&, const QbinEmitInfo&, std::string&)>;

bool emit_to_qbin_hook(QbinEmitHook& hook, const IRGraph& graph,
                       std::string* error = nullptr);
bool emit_to_qbin_callback(const IRGraph& graph,
                           const QbinEmitCallback& callback,
                           std::string* error = nullptr);

}  // namespace ir
}  // namespace qwan
