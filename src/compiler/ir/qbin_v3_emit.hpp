// qbin v3 emission hook interface.
//
// The compiler pass manager produces plans and bandwidth metadata; the backend
// (A25/A28 or the qbin v3 writer) implements QbinV3EmitHook and serializes the
// graph plus the structured emission bundle into v3 sections (5, 32/33,
// 48-54, 152-157). This interface is deliberately serialization-free so the
// compiler IR layer stays independent of the byte writer.
#pragma once

#include <functional>
#include <string>
#include <vector>

#include "passes.hpp"

namespace qwan {
namespace ir {
namespace v2 {

struct QbinV3EmitInfo {
  uint32_t format_major = 3;
  uint32_t format_minor = 0;
  std::string graph_name;
  bool include_optional_sections = true;
  bool include_bandwidth_hints = true;
  bool include_kernel_hints = true;
  bool include_layout_hints = true;
};

struct QbinV3Emission {
  QbinV3EmitInfo info;
  const GraphV2* graph = nullptr;
  BandwidthAnalysis bandwidth;
  std::vector<QuantPlanEntry> quant_plan;
  std::vector<LayoutEntry> layout_plan;
  std::vector<FusionRecord> fusion_plan;
  std::vector<EarlyExitPlanEntry> early_exit_plan;
  AttrMap metadata;
  std::vector<Diagnostic> diagnostics;
  bool ok() const { return !::qwan::ir::has_errors(diagnostics); }
};

// Builds the structured emission view from the graph and final pass bundle.
// Collects plans from graph value/node attrs so emission also works after
// deserialization of a passed graph without the PassBundle.
QbinV3Emission build_qbin_v3_emission(
    const GraphV2& graph, const PassBundle& bundle,
    const QbinV3EmitInfo& info = QbinV3EmitInfo());

class QbinV3EmitHook {
 public:
  virtual ~QbinV3EmitHook() = default;
  // Called with a verified, passed graph and its emission bundle. Returns
  // false and fills error on serialization failure.
  virtual bool emit(const GraphV2& graph, const QbinV3Emission& emission,
                    std::string* error) = 0;
};

using QbinV3EmitCallback = std::function<bool(
    const GraphV2&, const QbinV3Emission&, std::string&)>;

// Validates the bundle (must be error-free unless allow_failed_bundle is true
// in info metadata) then invokes the hook.
bool emit_qbin_v3(QbinV3EmitHook& hook, const GraphV2& graph,
                  const PassBundle& bundle, std::string* error = nullptr,
                  const QbinV3EmitInfo& info = QbinV3EmitInfo());

bool emit_qbin_v3_callback(const GraphV2& graph, const PassBundle& bundle,
                           const QbinV3EmitCallback& callback,
                           std::string* error = nullptr,
                           const QbinV3EmitInfo& info = QbinV3EmitInfo());

}  // namespace v2
}  // namespace ir
}  // namespace qwan
