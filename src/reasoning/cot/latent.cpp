#include "latent.hpp"
#include "formatter.hpp"
#include "seed.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <sstream>

namespace qwan::reasoning::cot {

DistillationOptions DistillationOptions::from_config(const CotConfig& cfg, uint64_t seed) {
    DistillationOptions o;
    o.latent_dim = cfg.latent.latent_dim;
    o.seed = seed;
    o.include_answer = true;
    o.include_summary = true;
    o.include_step_targets = true;
    o.use_compressed_steps = true;
    o.normalize = true;
    o.skip_cache_hits = false;
    o.min_confidence = 0.0f;
    o.ponder_loss_weight = static_cast<float>(cfg.latent.ponder_loss_weight);
    o.max_latent_steps = cfg.budget.max_latent_steps == 0 ? cfg.latent.num_recurrent_steps
                                                          : cfg.budget.max_latent_steps;
    o.recurrent_state_dtype = cfg.latent.recurrent_state_dtype;
    return o;
}

std::string DistillationSample::to_json() const {
    std::ostringstream os;
    os << "{";
    os << "\"trace_id\":\"" << MonologueFormatter::json_escape(trace_id) << "\",";
    os << "\"request_id\":\"" << MonologueFormatter::json_escape(request_id) << "\",";
    os << "\"prompt_digest\":\"" << MonologueFormatter::json_escape(prompt_digest) << "\",";
    os << "\"mode\":\"" << mode_name(mode) << "\",";
    os << "\"style\":\"" << reasoning_style_name(style) << "\",";
    os << "\"answer\":\"" << MonologueFormatter::json_escape(answer) << "\",";
    os << "\"summary\":\"" << MonologueFormatter::json_escape(summary) << "\",";
    os << "\"dtype\":\"" << MonologueFormatter::json_escape(recurrent_state_dtype) << "\",";
    os << "\"seed\":" << seed << ",";
    os << "\"latent_dim\":" << latent_dim << ",";
    os << "\"steps\":" << steps << ",";
    os << "\"confidence\":" << confidence << ",";
    os << "\"weight\":" << weight << ",";
    os << "\"ponder_loss_weight\":" << ponder_loss_weight << ",";
    os << "\"from_cache\":" << (from_cache ? "true" : "false") << ",";
    os << "\"trace_latent\":[";
    for (std::size_t i = 0; i < trace_latent.size(); ++i) {
        if (i) os << ",";
        os << trace_latent[i];
    }
    os << "],\"step_targets\":[";
    for (std::size_t i = 0; i < step_targets.size(); ++i) {
        if (i) os << ",";
        const LatentTarget& t = step_targets[i];
        os << "{\"source_step_id\":" << t.source_step_id
           << ",\"ordinal\":" << t.ordinal
           << ",\"kind\":\"" << thought_kind_name(t.kind) << "\""
           << ",\"weight\":" << t.weight
           << ",\"confidence\":" << t.confidence
           << ",\"ponder_cost\":" << t.ponder_cost
           << ",\"values\":[";
        for (std::size_t j = 0; j < t.values.size(); ++j) {
            if (j) os << ",";
            os << t.values[j];
        }
        os << "]}";
    }
    os << "]}";
    return os.str();
}

TraceLatentDistiller::TraceLatentDistiller() = default;

TraceLatentDistiller::TraceLatentDistiller(const DistillationOptions& options)
    : options_(options) {}

void TraceLatentDistiller::add_sink(std::shared_ptr<LatentDistillationSink> sink) {
    if (sink) {
        sinks_.push_back(std::move(sink));
    }
}

void TraceLatentDistiller::add_callback(DistillCallback callback) {
    if (callback) {
        callbacks_.push_back(std::move(callback));
    }
}

void TraceLatentDistiller::set_encoder(LatentEncoderFn encoder) {
    encoder_ = std::move(encoder);
}

void TraceLatentDistiller::clear_hooks() {
    sinks_.clear();
    callbacks_.clear();
    encoder_ = LatentEncoderFn();
}

std::vector<float> TraceLatentDistiller::normalize_vector(std::vector<float> values) {
    double sum_sq = 0.0;
    for (float v : values) {
        if (std::isfinite(v)) {
            sum_sq += static_cast<double>(v) * static_cast<double>(v);
        }
    }
    if (sum_sq > 1.0e-24) {
        double inv = 1.0 / std::sqrt(sum_sq);
        for (float& v : values) {
            if (!std::isfinite(v)) v = 0.0f;
            v = static_cast<float>(static_cast<double>(v) * inv);
        }
    }
    return values;
}

std::vector<float> TraceLatentDistiller::hash_encode(
    const std::vector<std::string>& texts, uint32_t dim, uint64_t seed, bool normalize) {
    std::vector<float> out(dim == 0 ? 1 : dim, 0.0f);
    if (out.empty()) {
        return out;
    }
    auto add_feature = [&](const std::string& feature, float weight) {
        uint64_t h = fnv1a64(feature, seed ^ 0x9E3779B97F4A7C15ULL);
        uint64_t h2 = derive_seed(h, 0xA5A5A5A5ULL);
        uint32_t bucket = static_cast<uint32_t>(h % out.size());
        float sign = (h2 & 1ULL) ? 1.0f : -1.0f;
        out[bucket] += sign * weight;
    };
    for (const std::string& text : texts) {
        std::string current;
        std::vector<std::string> words;
        auto flush = [&]() {
            if (!current.empty()) {
                words.push_back(current);
                add_feature("w:" + current, 1.0f);
                current.clear();
            }
        };
        for (unsigned char c : text) {
            if (std::isalnum(c) || c == '_') {
                current.push_back(static_cast<char>(std::tolower(c)));
            } else {
                flush();
            }
        }
        flush();
        // Character 3-gram features improve robustness for short traces.
        std::string compact;
        compact.reserve(text.size());
        for (unsigned char c : text) {
            if (std::isalnum(c)) {
                compact.push_back(static_cast<char>(std::tolower(c)));
            }
        }
        if (compact.size() >= 3) {
            for (std::size_t i = 0; i + 3 <= compact.size() && i < 4096; ++i) {
                add_feature("c:" + compact.substr(i, 3), 0.35f);
            }
        }
    }
    if (normalize) {
        out = normalize_vector(std::move(out));
    }
    return out;
}

std::vector<float> TraceLatentDistiller::combine_weighted(
    const std::vector<std::vector<float>>& vectors,
    const std::vector<float>& weights, bool normalize) {
    std::size_t dim = 0;
    for (const auto& v : vectors) {
        dim = std::max(dim, v.size());
    }
    std::vector<float> out(dim, 0.0f);
    double total_weight = 0.0;
    for (std::size_t i = 0; i < vectors.size(); ++i) {
        float w = i < weights.size() ? weights[i] : 1.0f;
        if (!std::isfinite(w) || w <= 0.0f) {
            continue;
        }
        total_weight += w;
        for (std::size_t j = 0; j < vectors[i].size() && j < dim; ++j) {
            if (std::isfinite(vectors[i][j])) {
                out[j] += vectors[i][j] * w;
            }
        }
    }
    if (total_weight > 0.0) {
        float inv = static_cast<float>(1.0 / total_weight);
        for (float& v : out) v *= inv;
    }
    if (normalize) {
        out = normalize_vector(std::move(out));
    }
    return out;
}

DistillationSample TraceLatentDistiller::distill(const TraceRecord& trace,
                                                 const CompressedTrace* compressed) const {
    DistillationSample sample;
    sample.trace_id = trace.trace_id;
    sample.request_id = trace.request_id;
    sample.prompt_digest = trace.prompt_digest;
    sample.mode = trace.mode;
    sample.style = trace.style;
    sample.answer = trace.answer;
    sample.summary = compressed ? compressed->summary
                                : (trace.summary.empty() ? trace.compressed.summary : trace.summary);
    sample.recurrent_state_dtype = options_.recurrent_state_dtype;
    sample.seed = options_.seed != 0 ? options_.seed : trace.seed;
    sample.latent_dim = options_.latent_dim == 0 ? 1 : options_.latent_dim;
    sample.confidence = static_cast<float>(trace.confidence);
    sample.weight = options_.weight_scale;
    if (sample.confidence > 0.0f) {
        sample.weight *= (0.5f + 0.5f * sample.confidence);
    }
    sample.ponder_loss_weight = options_.ponder_loss_weight;
    sample.from_cache = trace.cache_hit;

    std::vector<std::string> step_texts;
    std::vector<const CompressedStep*> compressed_steps;
    if (compressed) {
        compressed_steps = compressed->steps;
    } else if (!trace.compressed.steps.empty()) {
        compressed_steps = trace.compressed.steps;
    }
    if (options_.use_compressed_steps && !compressed_steps.empty()) {
        for (const CompressedStep* step : compressed_steps) {
            if (!step->excerpt.empty()) {
                step_texts.push_back(step->title.empty()
                                         ? step->excerpt
                                         : step->title + ": " + step->excerpt);
            }
        }
    } else {
        for (const ThoughtStep& step : trace.thought.steps) {
            if (!step.content.empty()) {
                step_texts.push_back(step.title.empty()
                                         ? step.content
                                         : step.title + ": " + step.content);
            }
        }
    }
    sample.step_texts = step_texts;
    sample.steps = static_cast<uint32_t>(step_texts.size());
    if (options_.max_latent_steps > 0 && sample.steps > options_.max_latent_steps) {
        sample.steps = options_.max_latent_steps;
        sample.step_texts.resize(sample.steps);
    }

    std::vector<std::vector<float>> vectors;
    std::vector<float> weights;
    auto encode = [&](const std::vector<std::string>& texts, uint64_t seed,
                      std::vector<float>& out) {
        if (encoder_) {
            out.clear();
            if (encoder_(texts, sample.answer, sample.latent_dim, seed, out) &&
                out.size() == sample.latent_dim) {
                if (options_.normalize) {
                    out = normalize_vector(std::move(out));
                }
                return;
            }
            out.clear();
        }
        out = hash_encode(texts, sample.latent_dim, seed, options_.normalize);
    };

    if (options_.include_step_targets) {
        sample.step_targets.reserve(sample.step_texts.size());
        for (std::size_t i = 0; i < sample.step_texts.size(); ++i) {
            LatentTarget target;
            if (i < compressed_steps.size()) {
                target.source_step_id = compressed_steps[i]->source_id;
                target.kind = compressed_steps[i]->kind;
                target.confidence = static_cast<float>(compressed_steps[i]->confidence);
                target.weight = options_.weight_scale *
                                (0.5f + 0.5f * target.confidence) *
                                (1.0f + static_cast<float>(thought_kind_importance(target.kind)) / 200.0f);
            } else {
                target.source_step_id = static_cast<uint32_t>(i + 1);
                target.kind = ThoughtKind::Note;
                target.confidence = 0.0f;
                target.weight = options_.weight_scale;
            }
            target.ordinal = static_cast<uint32_t>(i);
            target.ponder_cost = sample.step_texts.empty()
                                     ? 0.0f
                                     : static_cast<float>(i + 1) /
                                           static_cast<float>(sample.step_texts.size());
            std::vector<std::string> texts;
            texts.push_back(sample.step_texts[i]);
            if (options_.include_answer && !sample.answer.empty()) {
                texts.push_back("answer:" + sample.answer);
            }
            uint64_t step_seed = derive_seed(sample.seed, static_cast<uint64_t>(i + 1) * 131ULL);
            encode(texts, step_seed, target.values);
            vectors.push_back(target.values);
            weights.push_back(target.weight);
            sample.step_targets.push_back(std::move(target));
        }
    }

    std::vector<std::string> trace_texts;
    if (options_.include_summary && !sample.summary.empty()) {
        trace_texts.push_back(sample.summary);
    }
    if (options_.include_answer && !sample.answer.empty()) {
        trace_texts.push_back("answer:" + sample.answer);
    }
    if (trace_texts.empty()) {
        trace_texts = sample.step_texts;
    }
    std::vector<float> trace_latent;
    if (!vectors.empty()) {
        trace_latent = combine_weighted(vectors, weights, options_.normalize);
    }
    if (trace_latent.empty() || trace_latent.size() != sample.latent_dim) {
        encode(trace_texts, derive_seed(sample.seed, 0xC0FFEEULL), trace_latent);
    }
    sample.trace_latent = std::move(trace_latent);
    return sample;
}

bool TraceLatentDistiller::emit(const TraceRecord& trace,
                                const CompressedTrace* compressed,
                                std::string* error) const {
    if (!has_hooks()) {
        if (error) *error = "no distillation hooks registered";
        return false;
    }
    if (options_.skip_cache_hits && trace.cache_hit) {
        return false;
    }
    DistillationSample sample = distill(trace, compressed);
    if (options_.min_confidence > 0.0f && sample.confidence < options_.min_confidence) {
        if (error) *error = "sample confidence below min_confidence";
        return false;
    }
    bool any_ok = false;
    std::string last_error;
    for (const auto& sink : sinks_) {
        if (!sink) continue;
        if (sink->on_sample(sample)) {
            any_ok = true;
        } else {
            ++failed_;
            last_error = "sink rejected sample";
        }
    }
    for (const auto& callback : callbacks_) {
        if (!callback) continue;
        if (callback(sample)) {
            any_ok = true;
        } else {
            ++failed_;
            last_error = "callback rejected sample";
        }
    }
    if (any_ok) {
        ++emitted_;
    } else if (error) {
        *error = last_error.empty() ? "all hooks rejected sample" : last_error;
    }
    return any_ok;
}

}  // namespace qwan::reasoning::cot
