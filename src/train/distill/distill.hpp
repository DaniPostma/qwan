#pragma once

#include "hints.hpp"
#include "kd.hpp"
#include "pipeline.hpp"
#include "sparse_moe.hpp"
#include "teacher_cache.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::distill {

// Orchestrated teacher -> student distillation over cached teacher traces.
//
// Responsibilities:
//  * deterministic per-record step ordering and budget accounting,
//  * temperature softmax KD + optional hard-label CE,
//  * layer-mapped attention and feature hints with warmup/decay scheduling,
//  * sparse KD when cfg.sparse_top_k or cfg.sparse_prob_threshold is set,
//  * gradient assembly and single backward() call per record,
//  * summary statistics and DistillArtifact construction for qbin export.
//
// Integration notes:
//  * Attention hints compare student pre-softmax attention logits against
//    teacher attention probabilities stored in TraceRecord; layer ids are
//    matched via LayerMapping (numeric layer index extracted from names).
//  * Feature hints use MSE by default or 1 - cosine when
//    cfg.use_cosine_feature is true; mismatched feature widths use a
//    deterministic FeatureProjector (teacher projected into student width).
//  * MoE student routing/distillation is exposed separately by sparse_moe.hpp;
//    dense Distiller output is the standard KD/CE/hint student surface.
class Distiller {
public:
    Distiller(const DistillationConfig& config, const LayerMapping& mapping,
              StudentHooks hooks, BudgetConfig budget = BudgetConfig(),
              uint64_t active_params = 0);

    const DistillationConfig& config() const { return config_; }
    const LayerMapping& mapping() const { return mapping_; }
    const BudgetTracker& budget() const { return budget_; }
    BudgetTracker& budget() { return budget_; }
    uint64_t calls() const { return step_index_; }
    const StudentHooks& hooks() const { return hooks_; }

    // True when the tracker can accept this record given estimated FLOPs.
    bool can_distill_record(const TraceRecord& record,
                            std::string* error = nullptr) const;

    // Runs one trace record: forward, loss+gradient assembly, backward, then
    // commits budget and statistics. Returns false on validation/model error
    // or insufficient budget (with descriptive error). No partial budget is
    // consumed on failure.
    bool distill_record(const TraceRecord& record,
                        DistillStepStats* stats = nullptr,
                        std::string* error = nullptr);

    // Distills records in the given order, stopping cleanly when the budget
    // or hooks signal exhaustion (hook error is returned as false/error;
    // budget exhaustion stops and returns true with fewer processed records).
    bool distill_records(const std::vector<TraceRecord>& records,
                         std::size_t* processed = nullptr,
                         std::string* error = nullptr);

    // Same as distill_records but iterates explicit sample indices. Indices
    // must be in range; duplicates are allowed (useful for deterministic
    // oversampling).
    bool distill_indices(const std::vector<TraceRecord>& records,
                         const std::vector<uint32_t>& indices,
                         std::size_t* processed = nullptr,
                         std::string* error = nullptr);

    DistillSummary summary() const;
    const std::vector<DistillStepStats>& history() const { return history_; }

    // Produces a validated artifact bound to this distiller's config, budget
    // snapshot and accumulated summary. Parameters are deep-copied.
    bool build_artifact(const std::vector<Parameter>& parameters,
                        uint32_t quant_bits,
                        const std::map<std::string, std::string>& metadata,
                        DistillArtifact& out,
                        std::string* error = nullptr) const;

private:
    DistillationConfig config_;
    LayerMapping mapping_;
    StudentHooks hooks_;
    BudgetTracker budget_;
    uint64_t active_params_ = 0;
    uint64_t step_index_ = 0;
    uint64_t total_samples_ = 0;
    uint64_t total_tokens_ = 0;
    uint64_t total_flops_ = 0;
    uint64_t total_trace_bytes_ = 0;
    uint64_t total_routed_slots_ = 0;
    double sum_kd_ = 0.0;
    double sum_hard_ = 0.0;
    double sum_feature_ = 0.0;
    double sum_attention_ = 0.0;
    double sum_moe_ = 0.0;
    double sum_total_ = 0.0;
    std::map<uint64_t, FeatureProjector> projectors_;
    std::vector<DistillStepStats> history_;

    struct IdMapping {
        uint32_t teacher_layer = 0;
        uint32_t student_layer = 0;
        float attention_scale = 1.0f;
        float feature_scale = 1.0f;
        bool use_attention = true;
        bool use_features = true;
        bool identity = false;
    };
    std::vector<IdMapping> resolve_id_mapping(std::string* error) const;
};

// Convenience: builds a teacher fingerprint string from a cache header
// (stable sorted metadata + record count + vocab/hidden). Used as metadata
// key "teacher_fingerprint" in artifacts when the caller has no own id.
std::string trace_cache_fingerprint(const TraceCacheHeader& header);

}  // namespace qwan::train::distill
