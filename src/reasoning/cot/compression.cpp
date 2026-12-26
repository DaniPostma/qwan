#include "compression.hpp"
#include "config.hpp"
#include "formatter.hpp"

#include <algorithm>
#include <cmath>
#include <map>
#include <set>
#include <sstream>

namespace qwan::reasoning::cot {

CompressorOptions CompressorOptions::from_config(const CotConfig& cfg) {
    CompressorOptions o;
    switch (cfg.traces.trace_level) {
        case TraceLevel::Summary:
            o.max_steps = 4;
            o.max_chars = 1024;
            o.excerpt_chars = 160;
            break;
        case TraceLevel::Steps:
            o.max_steps = 12;
            o.max_chars = 4096;
            o.excerpt_chars = 240;
            break;
        case TraceLevel::Full:
            o.max_steps = 64;
            o.max_chars = cfg.traces.max_trace_bytes > 65536 ? 65536 : cfg.traces.max_trace_bytes;
            o.excerpt_chars = 1024;
            break;
    }
    o.min_confidence = 0.0;
    return o;
}

TraceCompressor::TraceCompressor(const CompressorOptions& options) : options_(options) {}

std::string TraceCompressor::excerpt(std::string_view content, std::size_t max_chars) {
    if (max_chars == 0) {
        return clip_text(normalize_whitespace(content), 240);
    }
    std::string normalized = normalize_whitespace(content);
    if (normalized.size() <= max_chars) {
        return normalized;
    }
    // Prefer a sentence boundary in the first max_chars window.
    std::string window = normalized.substr(0, max_chars);
    std::size_t cut = window.find_last_of(".!?;:");
    if (cut != std::string::npos && cut + 1 >= max_chars / 2) {
        return normalize_whitespace(window.substr(0, cut + 1));
    }
    return clip_text(normalized, max_chars);
}

CompressedTrace TraceCompressor::compress(const StructuredThought& thought) const {
    CompressedTrace out;
    out.mode = thought.metadata_value("mode");
    out.original_steps = static_cast<uint32_t>(thought.steps.size());
    out.original_chars = static_cast<uint32_t>(thought.total_chars());
    out.final_answer = clip_text(normalize_whitespace(thought.final_answer), 1024);
    out.average_confidence = thought.average_confidence();
    for (const ThoughtStep& step : thought.steps) {
        if (std::isfinite(step.confidence) && step.confidence > out.best_confidence) {
            out.best_confidence = step.confidence;
        }
    }

    struct Candidate {
        const ThoughtStep* step = nullptr;
        uint32_t ordinal = 0;
        double score = 0.0;
        bool protected_step = false;
        bool keep = false;
    };
    std::vector<Candidate> candidates;
    candidates.reserve(thought.steps.size());
    std::set<uint64_t> seen_hashes;
    uint32_t seen_index = 0;
    for (const ThoughtStep& step : thought.steps) {
        std::string normalized = normalize_whitespace(step.content);
        uint64_t hash = fnv1a64(normalized);
        if (options_.dedup && !normalized.empty() && !seen_hashes.insert(hash).second) {
            // Identical normalized content is common in reflection loops; keep
            // the first occurrence and count the merge deterministically.
            ++seen_index;
            ++out.duplicates_merged;
            continue;
        }
        if (std::isfinite(step.confidence) && step.confidence < options_.min_confidence &&
            step.kind != ThoughtKind::Final && step.kind != ThoughtKind::Synthesize) {
            ++seen_index;
            continue;
        }
        Candidate c;
        c.step = &step;
        c.ordinal = seen_index++;
        double importance = static_cast<double>(thought_kind_importance(step.kind));
        double conf = std::isfinite(step.confidence) ? step.confidence : 0.0;
        c.score = importance + (options_.prefer_high_confidence ? conf * 20.0 : 0.0) +
                  std::min<double>(12.0, static_cast<double>(normalized.size()) / 80.0);
        if (step.kind == ThoughtKind::Final || step.kind == ThoughtKind::Synthesize) {
            c.protected_step = true;
            c.score += 1000.0;
        } else if (options_.include_root_plan && step.depth == 0 &&
                   step.kind == ThoughtKind::Plan) {
            c.protected_step = true;
            c.score += 500.0;
        }
        candidates.push_back(c);
    }

    // Select highest-score steps until step budget, then restore ordinal order.
    std::vector<Candidate*> order;
    order.reserve(candidates.size());
    for (Candidate& c : candidates) {
        if (c.protected_step) {
            c.keep = true;
        }
        order.push_back(&c);
    }
    std::stable_sort(order.begin(), order.end(), [](const Candidate* a, const Candidate* b) {
        if (a->score != b->score) return a->score > b->score;
        return a->ordinal < b->ordinal;
    });
    uint32_t kept = 0;
    for (Candidate* c : order) {
        if (c->keep) ++kept;
    }
    if (options_.max_steps == 0) {
        for (Candidate* c : order) {
            if (!c->keep) {
                c->keep = true;
                ++kept;
            }
        }
    } else {
        for (Candidate* c : order) {
            if (kept >= options_.max_steps) break;
            if (!c->keep) {
                c->keep = true;
                ++kept;
            }
        }
    }

    std::vector<Candidate> kept_candidates;
    for (const Candidate& c : candidates) {
        if (c.keep) {
            kept_candidates.push_back(c);
        }
    }
    std::sort(kept_candidates.begin(), kept_candidates.end(),
              [](const Candidate& a, const Candidate& b) {
                  return a.ordinal < b.ordinal;
              });

    // Enforce max_chars while keeping protected steps first.
    uint32_t running_chars = static_cast<uint32_t>(normalize_whitespace(thought.final_answer).size());
    std::vector<CompressedStep> selected;
    selected.reserve(kept_candidates.size());
    for (const Candidate& c : kept_candidates) {
        std::string excerpt_text = excerpt(c.step->content, options_.excerpt_chars);
        uint32_t cost = static_cast<uint32_t>(excerpt_text.size() + c.step->title.size() + 16);
        if (options_.max_chars > 0 && running_chars + cost > options_.max_chars &&
            !c.protected_step && !selected.empty()) {
            continue;
        }
        if (options_.max_chars > 0 && running_chars + cost > options_.max_chars &&
            c.protected_step) {
            uint32_t allow = options_.max_chars > running_chars + 16
                                 ? options_.max_chars - running_chars - 16
                                 : 16;
            excerpt_text = clip_text(excerpt_text, allow);
            cost = static_cast<uint32_t>(excerpt_text.size() + c.step->title.size() + 16);
            if (running_chars + cost > options_.max_chars && !selected.empty()) {
                continue;
            }
        }
        CompressedStep cs;
        cs.source_id = c.step->id;
        cs.original_ordinal = c.ordinal;
        cs.branch = c.step->branch;
        cs.kind = c.step->kind;
        cs.title = c.step->title;
        cs.excerpt = excerpt_text;
        cs.confidence = c.step->confidence;
        cs.protected_step = c.protected_step;
        selected.push_back(std::move(cs));
        running_chars += cost;
    }

    // Drop earlier duplicates if dedup disabled? Already handled. Remove
    // non-protected steps that overflow even after selection (only possible
    // when max_chars is extremely small).
    out.steps = std::move(selected);
    out.kept_steps = static_cast<uint32_t>(out.steps.size());

    std::ostringstream rendered;
    for (const CompressedStep& step : out.steps) {
        rendered << step.kind << ':' << step.excerpt << '\n';
    }
    rendered << out.final_answer;
    out.compressed_chars = static_cast<uint32_t>(rendered.str().size());
    out.compression_ratio = out.original_chars == 0
                                ? 0.0
                                : static_cast<double>(out.compressed_chars) /
                                      static_cast<double>(out.original_chars);
    TokenCounter counter = options_.token_counter;
    if (counter) {
        out.compressed_tokens = counter(rendered.str());
    } else {
        out.compressed_tokens = default_token_counter(rendered.str());
    }
    out.digest = trace_digest(out);
    out.summary = summarize(thought, out, options_.summary_chars);
    return out;
}

std::string TraceCompressor::summarize(const StructuredThought& thought,
                                       const CompressedTrace& compressed,
                                       std::size_t max_chars) {
    std::ostringstream os;
    if (!compressed.mode.empty()) {
        os << "[" << compressed.mode << "] ";
    }
    os << compressed.kept_steps << "/" << compressed.original_steps << " steps";
    if (compressed.duplicates_merged > 0) {
        os << " (" << compressed.duplicates_merged << " merged)";
    }
    os << ", conf " << static_cast<int>(std::llround(compressed.average_confidence * 100.0))
       << "%";
    std::string answer = compressed.final_answer.empty()
                             ? normalize_whitespace(thought.final_answer)
                             : compressed.final_answer;
    if (!answer.empty()) {
        os << " -> " << answer;
    } else {
        // Fall back to the most important kept step excerpt.
        for (auto it = compressed.steps.rbegin(); it != compressed.steps.rend(); ++it) {
            if (!it->excerpt.empty()) {
                os << " -> " << it->excerpt;
                break;
            }
        }
    }
    std::string text = normalize_whitespace(os.str());
    if (max_chars > 0 && text.size() > max_chars) {
        text = clip_text(text, max_chars);
    }
    return text;
}

std::string TraceCompressor::trace_digest(const CompressedTrace& compressed) {
    std::ostringstream os;
    os << compressed.mode << '|' << compressed.final_answer << '|';
    for (const CompressedStep& step : compressed.steps) {
        os << step.kind << '|' << step.branch << '|' << step.excerpt << '|';
    }
    auto d = digest128(os.str());
    return hex_u64_pair(d.first, d.second);
}

std::string CompressedTrace::to_text() const {
    std::ostringstream os;
    os << "summary: " << summary << "\n";
    os << "digest: " << digest << "\n";
    for (const CompressedStep& step : steps) {
        os << "- [" << thought_kind_name(step.kind) << "] " << step.excerpt << "\n";
    }
    return os.str();
}

std::string CompressedTrace::to_json() const {
    std::ostringstream os;
    os << "{";
    os << "\"digest\":\"" << MonologueFormatter::json_escape(digest) << "\",";
    os << "\"summary\":\"" << MonologueFormatter::json_escape(summary) << "\",";
    os << "\"final_answer\":\"" << MonologueFormatter::json_escape(final_answer) << "\",";
    os << "\"mode\":\"" << MonologueFormatter::json_escape(mode) << "\",";
    os << "\"original_steps\":" << original_steps << ",";
    os << "\"kept_steps\":" << kept_steps << ",";
    os << "\"duplicates_merged\":" << duplicates_merged << ",";
    os << "\"original_chars\":" << original_chars << ",";
    os << "\"compressed_chars\":" << compressed_chars << ",";
    os << "\"compressed_tokens\":" << compressed_tokens << ",";
    os << "\"compression_ratio\":" << compression_ratio << ",";
    os << "\"average_confidence\":" << average_confidence << ",";
    os << "\"best_confidence\":" << best_confidence << ",";
    os << "\"steps\":[";
    for (std::size_t i = 0; i < steps.size(); ++i) {
        if (i) os << ",";
        const CompressedStep& s = steps[i];
        os << "{\"source_id\":" << s.source_id
           << ",\"ordinal\":" << s.original_ordinal
           << ",\"branch\":" << s.branch
           << ",\"kind\":\"" << thought_kind_name(s.kind) << "\""
           << ",\"title\":\"" << MonologueFormatter::json_escape(s.title) << "\""
           << ",\"excerpt\":\"" << MonologueFormatter::json_escape(s.excerpt) << "\""
           << ",\"confidence\":" << s.confidence
           << ",\"protected\":" << (s.protected_step ? "true" : "false") << "}";
    }
    os << "]}";
    return os.str();
}

}  // namespace qwan::reasoning::cot
