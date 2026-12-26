#include "qbin_v3_emit.hpp"

#include <utility>

namespace qwan {
namespace ir {
namespace v2 {

QbinV3Emission build_qbin_v3_emission(const GraphV2& graph,
                                      const PassBundle& bundle,
                                      const QbinV3EmitInfo& info) {
  QbinV3Emission e;
  e.info = info;
  e.graph = &graph;
  e.bandwidth = bundle.bandwidth;
  e.quant_plan = collect_quant_plan(graph);
  e.layout_plan = collect_layout_plan(graph);
  e.fusion_plan = collect_fusion_plan(graph);
  e.early_exit_plan = collect_early_exit_plan(graph);

  for (const auto& kv : graph.root.metadata) {
    if (kv.first.rfind("quant.", 0) == 0 ||
        kv.first.rfind("layout.", 0) == 0 ||
        kv.first.rfind("fusion.", 0) == 0 ||
        kv.first.rfind("sparse.", 0) == 0 ||
        kv.first.rfind("moe.", 0) == 0 ||
        kv.first.rfind("early_exit.", 0) == 0 ||
        kv.first.rfind("bandwidth.", 0) == 0 ||
        kv.first.rfind("compiler.", 0) == 0) {
      e.metadata[kv.first] = attr_string(kv.second);
    }
  }
  for (const auto& kv : graph.attrs) {
    e.metadata["graph." + kv.first] = kv.second;
  }
  if (e.info.graph_name.empty()) {
    auto it = graph.root.metadata.find("graph.name");
    if (it != graph.root.metadata.end()) e.info.graph_name = it->second;
    else e.info.graph_name = "qwan_graph";
  }
  e.metadata["qbin.format_major"] = attr_int(e.info.format_major);
  e.metadata["qbin.format_minor"] = attr_int(e.info.format_minor);
  e.metadata["qbin.graph_name"] = attr_string(e.info.graph_name);
  for (const auto& d : bundle.diagnostics) {
    if (d.severity == Diagnostic::Severity::Error) e.diagnostics.push_back(d);
  }
  return e;
}

bool emit_qbin_v3(QbinV3EmitHook& hook, const GraphV2& graph,
                  const PassBundle& bundle, std::string* error,
                  const QbinV3EmitInfo& info) {
  if (!bundle.ok) {
    if (error) *error = "cannot emit qbin v3: pass bundle has errors";
    return false;
  }
  QbinV3Emission emission = build_qbin_v3_emission(graph, bundle, info);
  if (!emission.ok()) {
    if (error) *error = "cannot emit qbin v3: emission diagnostics contain errors";
    return false;
  }
  return hook.emit(graph, emission, error);
}

bool emit_qbin_v3_callback(const GraphV2& graph, const PassBundle& bundle,
                           const QbinV3EmitCallback& callback,
                           std::string* error,
                           const QbinV3EmitInfo& info) {
  if (!bundle.ok) {
    if (error) *error = "cannot emit qbin v3: pass bundle has errors";
    return false;
  }
  QbinV3Emission emission = build_qbin_v3_emission(graph, bundle, info);
  if (!emission.ok()) {
    if (error) *error = "cannot emit qbin v3: emission diagnostics contain errors";
    return false;
  }
  if (!callback) {
    if (error) *error = "qbin v3 emit callback is empty";
    return false;
  }
  std::string local_error;
  bool ok = callback(graph, emission, local_error);
  if (!ok && error) {
    *error = local_error.empty() ? "qbin v3 emit callback failed" : local_error;
  }
  return ok;
}

}  // namespace v2
}  // namespace ir
}  // namespace qwan
