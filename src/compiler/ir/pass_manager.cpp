#include "pass_manager.hpp"

#include <algorithm>
#include <exception>
#include <sstream>

namespace qwan {
namespace ir {
namespace v2 {

namespace {

std::string metric_to_string(const AttrValue& v) {
  return attr_to_string(v);
}

size_t count_errors(const std::vector<Diagnostic>& d) {
  size_t n = 0;
  for (const auto& x : d) {
    if (x.severity == Diagnostic::Severity::Error) ++n;
  }
  return n;
}

size_t count_warnings(const std::vector<Diagnostic>& d) {
  size_t n = 0;
  for (const auto& x : d) {
    if (x.severity == Diagnostic::Severity::Warning) ++n;
  }
  return n;
}

}  // namespace

size_t PassBundle::total_errors() const {
  return count_errors(diagnostics);
}

size_t PassBundle::total_warnings() const {
  return count_warnings(diagnostics);
}

const PassRecord* PassBundle::find_record(const std::string& name) const {
  for (const auto& r : records) {
    if (r.name == name) return &r;
  }
  return nullptr;
}

void PassManager::add_pass(std::shared_ptr<Pass> pass) {
  if (pass) passes_.push_back(std::move(pass));
}

void PassManager::add_passes(const std::vector<std::shared_ptr<Pass>>& passes) {
  for (const auto& p : passes) add_pass(p);
}

std::vector<std::string> PassManager::ordered_pass_names() const {
  std::vector<std::pair<size_t, std::shared_ptr<Pass>>> indexed;
  indexed.reserve(passes_.size());
  for (size_t i = 0; i < passes_.size(); ++i) {
    indexed.emplace_back(i, passes_[i]);
  }
  std::stable_sort(indexed.begin(), indexed.end(),
                   [](const auto& a, const auto& b) {
                     if (a.second->stage() != b.second->stage())
                       return a.second->stage() < b.second->stage();
                     if (a.second->priority() != b.second->priority())
                       return a.second->priority() < b.second->priority();
                     if (a.second->name() != b.second->name())
                       return a.second->name() < b.second->name();
                     return a.first < b.first;
                   });
  std::vector<std::string> names;
  names.reserve(indexed.size());
  for (const auto& kv : indexed) names.push_back(kv.second->name());
  return names;
}

PassBundle PassManager::run(GraphV2& graph) {
  PassBundle bundle;
  std::vector<std::pair<size_t, std::shared_ptr<Pass>>> ordered;
  ordered.reserve(passes_.size());
  for (size_t i = 0; i < passes_.size(); ++i) {
    ordered.emplace_back(i, passes_[i]);
  }
  std::stable_sort(ordered.begin(), ordered.end(),
                   [](const auto& a, const auto& b) {
                     if (a.second->stage() != b.second->stage())
                       return a.second->stage() < b.second->stage();
                     if (a.second->priority() != b.second->priority())
                       return a.second->priority() < b.second->priority();
                     if (a.second->name() != b.second->name())
                       return a.second->name() < b.second->name();
                     return a.first < b.first;
                   });

  if (context_.validate_before) {
    ValidationResult pre = validate_graph_v2(graph);
    for (auto& d : pre.diagnostics) bundle.diagnostics.push_back(d);
    if (!pre.ok()) {
      bundle.ok = false;
      bundle.stopped_early = context_.stop_on_error;
      bundle.stopped_reason = "pre-pass validation failed";
      if (bundle.stopped_early) return bundle;
    }
  }

  std::ostringstream pass_log;
  for (size_t i = 0; i < ordered.size(); ++i) {
    const std::shared_ptr<Pass>& pass = ordered[i].second;
    PassRecord rec;
    rec.name = pass->name();
    rec.stage = pass->stage();
    rec.priority = pass->priority();
    rec.ran = true;

    PassResult result;
    try {
      result = pass->run(graph, context_);
    } catch (const std::exception& e) {
      result.ok = false;
      Diagnostic d;
      d.severity = Diagnostic::Severity::Error;
      d.code = "E_PASS_EXCEPTION";
      d.message = "pass '" + rec.name + "' threw: " + e.what();
      result.diagnostics.push_back(d);
    } catch (...) {
      result.ok = false;
      Diagnostic d;
      d.severity = Diagnostic::Severity::Error;
      d.code = "E_PASS_EXCEPTION";
      d.message = "pass '" + rec.name + "' threw unknown exception";
      result.diagnostics.push_back(d);
    }

    rec.ok = result.ok;
    rec.changed = result.changed;
    rec.summary = result.summary;
    rec.metrics = result.metrics;
    for (auto& d : result.diagnostics) rec.diagnostics.push_back(d);

    if (context_.validate_after_each) {
      std::vector<Diagnostic> inv;
      if (!check_graph_v2_invariants(graph, inv)) {
        rec.ok = false;
      }
      for (auto& d : inv) rec.diagnostics.push_back(d);
    }
    rec.errors = count_errors(rec.diagnostics);
    rec.warnings = count_warnings(rec.diagnostics);
    if (rec.errors > 0) rec.ok = false;

    for (const auto& d : rec.diagnostics) bundle.diagnostics.push_back(d);
    if (i) pass_log << ",";
    pass_log << rec.name << ":" << (rec.ok ? "ok" : "fail")
             << (rec.changed ? ":changed" : ":unchanged");
    if (!rec.summary.empty()) {
      graph.root.metadata["pass." + rec.name + ".summary"] = rec.summary;
    }
    graph.root.metadata["pass." + rec.name + ".ok"] =
        rec.ok ? "true" : "false";
    graph.root.metadata["pass." + rec.name + ".changed"] =
        rec.changed ? "true" : "false";
    for (const auto& kv : rec.metrics) {
      graph.root.metadata["pass." + rec.name + ".metric." + kv.first] =
          metric_to_string(kv.second);
    }

    bundle.records.push_back(std::move(rec));
    if (!bundle.records.back().ok) {
      bundle.ok = false;
      if (context_.stop_on_error) {
        bundle.stopped_early = true;
        bundle.stopped_reason = "pass '" + bundle.records.back().name +
                                "' failed";
        break;
      }
    }
  }

  graph.root.metadata["compiler.passes"] = pass_log.str();
  graph.root.metadata["compiler.passes.ok"] = bundle.ok ? "true" : "false";

  if (context_.run_bandwidth_analysis) {
    bundle.bandwidth = analyze_bandwidth(graph, context_.bandwidth);
    for (const auto& d : bundle.bandwidth.diagnostics) {
      bundle.diagnostics.push_back(d);
    }
    if (context_.apply_bandwidth_metadata) {
      apply_bandwidth_metadata(graph, bundle.bandwidth);
    }
  }

  // Summary carried to backend emitters.
  bundle.backend_metadata["format"] = attr_string("qbin-v3");
  bundle.backend_metadata["passes.ok"] = attr_bool(bundle.ok);
  bundle.backend_metadata["passes.count"] =
      attr_int(static_cast<int64_t>(bundle.records.size()));
  bundle.backend_metadata["bandwidth.summary"] =
      attr_string(bandwidth_summary(bundle.bandwidth));
  bundle.backend_metadata["bandwidth.weight_bytes"] =
      attr_float(bundle.bandwidth.weight_bytes);
  bundle.backend_metadata["bandwidth.active_params"] =
      attr_float(bundle.bandwidth.active_params);
  bundle.backend_metadata["bandwidth.kv_bytes"] =
      attr_float(bundle.bandwidth.kv_bytes);
  bundle.backend_metadata["bandwidth.bytes_per_token"] =
      attr_float(bundle.bandwidth.bytes_per_token);
  bundle.backend_metadata["bandwidth.tokens_per_second"] =
      attr_float(bundle.bandwidth.tokens_per_second);
  bundle.backend_metadata["bandwidth.required_gflops"] =
      attr_float(bundle.bandwidth.required_gflops);
  if (auto it = graph.root.metadata.find("quant.plan");
      it != graph.root.metadata.end()) {
    bundle.backend_metadata["quant.plan"] = attr_string(it->second);
  }
  if (auto it = graph.root.metadata.find("layout.plan");
      it != graph.root.metadata.end()) {
    bundle.backend_metadata["layout.plan"] = attr_string(it->second);
  }
  if (auto it = graph.root.metadata.find("fusion.plan");
      it != graph.root.metadata.end()) {
    bundle.backend_metadata["fusion.plan"] = attr_string(it->second);
  }
  if (auto it = graph.root.metadata.find("early_exit.plan");
      it != graph.root.metadata.end()) {
    bundle.backend_metadata["early_exit.plan"] = attr_string(it->second);
  }
  if (auto it = graph.root.metadata.find("sparse.plan");
      it != graph.root.metadata.end()) {
    bundle.backend_metadata["sparse.plan"] = attr_string(it->second);
  }
  if (auto it = graph.root.metadata.find("moe.plan");
      it != graph.root.metadata.end()) {
    bundle.backend_metadata["moe.plan"] = attr_string(it->second);
  }
  return bundle;
}

}  // namespace v2
}  // namespace ir
}  // namespace qwan
