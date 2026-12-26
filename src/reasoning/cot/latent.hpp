// Trace-to-latent distillation hooks (A17).
//
// The engine emits `DistillationSample`s containing per-step latent targets,
// ponder costs and trace-level summary features. A17 can register sinks or
// callbacks to fold these into training tensors / ponder losses, or install a
// custom latent encoder. The built-in encoder is deterministic feature hashing
// so the hook works without a runtime model or external service.
#pragma once

#include "compression.hpp"
#include "config.hpp"
#include "trace.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace qwan::reasoning::cot {

struct LatentTarget {
    uint32_t source_step_id = 0;
    uint32_t ordinal = 0;
    ThoughtKind kind = ThoughtKind::Note;
    std::vector<float> values;
    float weight = 1.0f;
    float confidence = 0.0f;
    float ponder_cost = 0.0f;
};

struct DistillationOptions {
    uint32_t latent_dim = 128;
    uint64_t seed = 0;
    bool include_answer = true;
    bool include_summary = true;
    bool include_step_targets = true;
    bool use_compressed_steps = true;
    bool normalize = true;
    bool skip_cache_hits = false;
    float min_confidence = 0.0f;
    float weight_scale = 1.0f;
    float ponder_loss_weight = 0.01f;
    uint32_t max_latent_steps = 16;
    std::string recurrent_state_dtype = "f32";

    static DistillationOptions from_config(const CotConfig& config, uint64_t seed);
};

struct DistillationSample {
    std::string trace_id;
    std::string request_id;
    std::string prompt_digest;
    Mode mode = Mode::Think;
    ReasoningStyle style = ReasoningStyle::Hybrid;
    std::string answer;
    std::string summary;
    std::string recurrent_state_dtype = "f32";
    uint64_t seed = 0;
    uint32_t latent_dim = 0;
    uint32_t steps = 0;
    float confidence = 0.0f;
    float weight = 1.0f;
    float ponder_loss_weight = 0.01f;
    bool from_cache = false;
    std::vector<LatentTarget> step_targets;
    std::vector<float> trace_latent;
    std::vector<std::string> step_texts;

    std::string to_json() const;
};

// A17 can implement this sink directly or use add_callback().
class LatentDistillationSink {
public:
    virtual ~LatentDistillationSink() = default;
    virtual bool on_sample(const DistillationSample& sample) = 0;
};

using DistillCallback = std::function<bool(const DistillationSample&)>;

// Optional custom encoder: step_texts (may be empty) + answer -> latent.
// Returning false falls back to the deterministic feature-hash encoder.
using LatentEncoderFn =
    std::function<bool(const std::vector<std::string>& step_texts,
                       const std::string& answer, uint32_t latent_dim,
                       uint64_t seed, std::vector<float>& out)>;

class TraceLatentDistiller {
public:
    TraceLatentDistiller();
    explicit TraceLatentDistiller(const DistillationOptions& options);

    void set_options(const DistillationOptions& options) { options_ = options; }
    const DistillationOptions& options() const { return options_; }

    void add_sink(std::shared_ptr<LatentDistillationSink> sink);
    void add_callback(DistillCallback callback);
    void set_encoder(LatentEncoderFn encoder);
    void clear_hooks();
    bool has_hooks() const { return !sinks_.empty() || !callbacks_.empty(); }
    std::size_t hook_count() const { return sinks_.size() + callbacks_.size(); }

    DistillationSample distill(const TraceRecord& trace,
                               const CompressedTrace* compressed = nullptr) const;
    // Returns true when at least one hook accepted the sample.
    bool emit(const TraceRecord& trace, const CompressedTrace* compressed = nullptr,
              std::string* error = nullptr) const;

    uint64_t emitted_count() const { return emitted_; }
    uint64_t failed_count() const { return failed_; }
    void reset_counters() { emitted_ = 0; failed_ = 0; }

    // Deterministic feature-hash embedding used when no custom encoder is set.
    static std::vector<float> hash_encode(const std::vector<std::string>& texts,
                                          uint32_t dim, uint64_t seed,
                                          bool normalize = true);
    static std::vector<float> normalize_vector(std::vector<float> values);
    static std::vector<float> combine_weighted(
        const std::vector<std::vector<float>>& vectors,
        const std::vector<float>& weights, bool normalize = true);

private:
    DistillationOptions options_;
    std::vector<std::shared_ptr<LatentDistillationSink>> sinks_;
    std::vector<DistillCallback> callbacks_;
    LatentEncoderFn encoder_;
    mutable uint64_t emitted_ = 0;
    mutable uint64_t failed_ = 0;
};

}  // namespace qwan::reasoning::cot
