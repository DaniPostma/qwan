// Deterministic pass manager for QWAN IR v2.
//
// Passes are ordered by (stage, priority, name, insertion order). Every pass
// result is recorded with diagnostics, change flag, metrics, and post-pass
// invariant checks. The final bundle carries bandwidth metadata to the backend
// and the qbin v3 emission hook.
#pragma once

#include <cstddef>
#include <memory>
#include <string>
#include <vector>

#include "bandwidth.hpp"
#include "ir_v2.hpp"

namespace qwan {
namespace ir {
namespace v2 {

struct PassContext {
  AttrMap options;
  BandwidthConfig bandwidth;
  bool validate_before = true;
  bool validate_after_each = true;
  bool stop_on_error = true;
  bool run_bandwidth_analysis = true;
  bool apply_bandwidth_metadata = true;
};

struct PassResult {
  bool ok = true;
  bool changed = false;
  std::string summary;
  std::vector<Diagnostic> diagnostics;
  AttrMap metrics;
};

class Pass {
 public:
  virtual ~Pass() = default;
  // Unique stable pass name (also used for deterministic ordering and
  // metadata keys).
  virtual std::string name() const = 0;
  // Pipeline stage (lower runs first).
  virtual int stage() const { return 100; }
  // Tie-break within a stage (lower runs first).
  virtual int priority() const { return 0; }
  virtual PassResult run(GraphV2& graph, PassContext& context) = 0;
};

struct PassRecord {
  std::string name;
  int stage = 0;
  int priority = 0;
  bool ran = false;
  bool ok = true;
  bool changed = false;
  std::string summary;
  size_t errors = 0;
  size_t warnings = 0;
  std::vector<Diagnostic> diagnostics;
  AttrMap metrics;
};

struct PassBundle {
  bool ok = true;
  bool stopped_early = false;
  std::string stopped_reason;
  std::vector<PassRecord> records;
  std::vector<Diagnostic> diagnostics;
  BandwidthAnalysis bandwidth;
  AttrMap backend_metadata;
  size_t total_errors() const;
  size_t total_warnings() const;
  const PassRecord* find_record(const std::string& name) const;
};

class PassManager {
 public:
  PassManager() = default;

  void add_pass(std::shared_ptr<Pass> pass);
  // Adds in insertion order; ordering is still canonicalized by (stage,
  // priority, name, insertion).
  void add_passes(const std::vector<std::shared_ptr<Pass>>& passes);
  void set_context(const PassContext& context) { context_ = context; }
  PassContext& context() { return context_; }
  const PassContext& context() const { return context_; }

  const std::vector<std::shared_ptr<Pass>>& passes() const { return passes_; }
  std::vector<std::string> ordered_pass_names() const;

  PassBundle run(GraphV2& graph);

 private:
  std::vector<std::shared_ptr<Pass>> passes_;
  PassContext context_;
};

}  // namespace v2
}  // namespace ir
}  // namespace qwan
