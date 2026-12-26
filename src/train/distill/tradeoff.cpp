#include "tradeoff.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace qwan::train::distill {

namespace {

double clamp01(double v) { return v < 0.0 ? 0.0 : (v > 1.0 ? 1.0 : v); }
double clamp100(double v) { return v < 0.0 ? 0.0 : (v > 100.0 ? 100.0 : v); }

uint64_t sat_mul_u64(uint64_t a, uint64_t b) {
    if (a != 0 && b > UINT64_MAX / a) return UINT64_MAX;
    return a * b;
}
uint64_t sat_add_u64(uint64_t a, uint64_t b) {
    return a > UINT64_MAX - b ? UINT64_MAX : a + b;
}

}  // namespace

bool validate_tradeoff_input(const TradeoffInput& in, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (in.name.empty()) return fail("tradeoff: empty model name");
    if (in.total_params == 0) return fail("tradeoff: total_params must be > 0");
    uint64_t active = in.active_params == 0 ? in.total_params : in.active_params;
    if (active > in.total_params) return fail("tradeoff: active_params exceeds total_params");
    if (in.quant_bits < 4 || in.quant_bits > 32) {
        return fail("tradeoff: quant_bits must be in [4, 32]");
    }
    if (!std::isfinite(in.sparsity) || in.sparsity < 0.0 || in.sparsity > 1.0) {
        return fail("tradeoff: sparsity must be in [0, 1]");
    }
    if (in.num_experts == 0) return fail("tradeoff: num_experts must be > 0");
    if (in.active_experts == 0 || in.active_experts > in.num_experts) {
        return fail("tradeoff: active_experts must be in [1, num_experts]");
    }
    if (in.has_eval_loss && (!std::isfinite(in.eval_loss) || in.eval_loss <= 0.0)) {
        return fail("tradeoff: eval_loss must be finite and > 0 when provided");
    }
    if (in.has_measured_quality &&
        (!std::isfinite(in.measured_quality) || in.measured_quality < 0.0 ||
         in.measured_quality > 100.0)) {
        return fail("tradeoff: measured_quality must be in [0, 100]");
    }
    return true;
}

double estimate_model_quality(const TradeoffInput& in, std::string* rationale) {
    const uint64_t active = in.active_params == 0 ? in.total_params : in.active_params;
    const double bits = static_cast<double>(in.quant_bits);
    const double quant_penalty =
        bits >= 32.0 ? 0.0 : (bits >= 16.0 ? 1.0 : (bits > 8.0 ? 2.0 : (bits > 4.0 ? 6.0 : 12.0)));
    const double sparse_penalty = 35.0 * clamp01(in.sparsity);
    const double expert_overhead =
        in.num_experts > 1
            ? 3.0 * std::log2(static_cast<double>(in.num_experts)) *
                  (1.0 - static_cast<double>(in.active_experts) /
                             static_cast<double>(in.num_experts))
            : 0.0;
    double base = 0.0;
    std::string base_desc;
    if (in.has_measured_quality) {
        base = in.measured_quality;
        base_desc = "measured quality override";
        if (rationale) {
            std::ostringstream oss;
            oss << base_desc << "=" << base;
            *rationale = oss.str();
        }
        return clamp100(base);
    }
    if (in.has_eval_loss) {
        // Research hypothesis mapping: quality = 100 * exp(-eval_loss).
        // Language-model cross-entropy near 4 -> ~1.8, 2 -> ~13.5, 1 -> ~36.8.
        base = 100.0 * std::exp(-in.eval_loss);
        std::ostringstream oss;
        oss << "loss=" << in.eval_loss << "->base=" << base;
        base_desc = oss.str();
    } else {
        // Capacity saturation hypothesis: 100 * (1 - exp(-active/50M)).
        // Effective active params exclude pruned weights.
        const double eff_active =
            static_cast<double>(active) * (1.0 - clamp01(in.sparsity));
        base = 100.0 * (1.0 - std::exp(-eff_active / 5.0e7));
        std::ostringstream oss;
        oss << "capacity(eff_active=" << eff_active << ")->base=" << base;
        base_desc = oss.str();
    }
    const double total_penalty = quant_penalty + sparse_penalty + expert_overhead;
    double quality = clamp100(base - total_penalty);
    if (rationale) {
        std::ostringstream oss;
        oss << base_desc << "; quant_penalty=" << quant_penalty
            << "; sparse_penalty=" << sparse_penalty
            << "; expert_overhead=" << expert_overhead << "; quality=" << quality;
        *rationale = oss.str();
    }
    return quality;
}

std::string TradeoffReport::to_json(int precision) const {
    std::ostringstream oss;
    oss << "{\n  \"schema\": \"qwan.distill.tradeoff.v1\",\n";
    oss << "  \"methodology\": \"" << json_escape(methodology) << "\",\n";
    oss << "  \"best_efficiency\": \"" << json_escape(best_efficiency) << "\",\n";
    oss << "  \"best_quality\": \"" << json_escape(best_quality) << "\",\n";
    oss << "  \"recommendation\": \"" << json_escape(recommendation) << "\",\n";
    oss << "  \"pareto_frontier\": [";
    for (std::size_t i = 0; i < pareto_frontier.size(); ++i) {
        if (i) oss << ", ";
        oss << "\"" << json_escape(pareto_frontier[i]) << "\"";
    }
    oss << "],\n  \"entries\": [\n";
    for (std::size_t i = 0; i < entries.size(); ++i) {
        const auto& e = entries[i];
        oss << "    {\"name\": \"" << json_escape(e.name) << "\""
            << ", \"total_params\": " << e.total_params
            << ", \"effective_params\": " << e.effective_params
            << ", \"active_params\": " << e.active_params
            << ", \"active_effective_params\": " << e.active_effective_params
            << ", \"quant_bits\": " << e.quant_bits
            << ", \"sparsity\": " << format_double(e.sparsity, precision)
            << ", \"num_experts\": " << e.num_experts
            << ", \"active_experts\": " << e.active_experts
            << ", \"stored_bytes\": " << e.stored_bytes
            << ", \"active_bytes_per_token\": " << e.active_bytes_per_token
            << ", \"estimated_quality\": " << format_double(e.estimated_quality, precision)
            << ", \"quality_per_mb\": " << format_double(e.quality_per_mb, precision)
            << ", \"pareto_optimal\": " << (e.pareto_optimal ? "true" : "false")
            << ", \"measured_quality\": " << (e.measured_quality ? "true" : "false")
            << ", \"rationale\": \"" << json_escape(e.rationale) << "\"}"
            << (i + 1 < entries.size() ? "," : "") << "\n";
    }
    oss << "  ]\n}";
    return oss.str();
}

std::string TradeoffReport::to_text(int precision) const {
    std::ostringstream oss;
    oss << "Quality/size trade-off (heuristic unless measured)\n";
    oss << "name | params | active | bits | sparse | experts | stored_MB | active_MB/tok | quality | q/MB | pareto\n";
    for (const auto& e : entries) {
        oss << e.name << " | " << e.total_params << " | " << e.active_params << " | "
            << e.quant_bits << " | " << format_double(e.sparsity, 2) << " | "
            << e.active_experts << "/" << e.num_experts << " | "
            << format_double(static_cast<double>(e.stored_bytes) / (1024.0 * 1024.0), precision)
            << " | "
            << format_double(static_cast<double>(e.active_bytes_per_token) /
                                 (1024.0 * 1024.0),
                             precision)
            << " | " << format_double(e.estimated_quality, precision) << " | "
            << format_double(e.quality_per_mb, precision) << " | "
            << (e.pareto_optimal ? "yes" : "no") << "\n";
    }
    oss << "pareto: ";
    for (std::size_t i = 0; i < pareto_frontier.size(); ++i) {
        if (i) oss << " -> ";
        oss << pareto_frontier[i];
    }
    oss << "\nbest_efficiency: " << best_efficiency
        << "\nbest_quality: " << best_quality
        << "\nrecommendation: " << recommendation << "\n";
    return oss.str();
}

TradeoffReport analyze_quality_size_tradeoff(const std::vector<TradeoffInput>& inputs) {
    TradeoffReport report;
    report.methodology =
        "Heuristic quality = clamp(base - quant_penalty - sparse_penalty - "
        "expert_overhead, 0, 100). base uses measured_quality if provided, else "
        "100*exp(-eval_loss) if eval_loss provided, else capacity saturation "
        "100*(1-exp(-effective_active_params/50M)). Storage uses logical params "
        "scaled by (1-sparsity)*quant_bits/8. These constants are research "
        "hypotheses, not measured benchmark results.";
    for (const auto& in : inputs) {
        if (!validate_tradeoff_input(in)) continue;
        TradeoffEntry e;
        e.name = in.name;
        e.total_params = in.total_params;
        e.sparsity = in.sparsity;
        const double keep = 1.0 - clamp01(in.sparsity);
        e.effective_params = static_cast<uint64_t>(
            std::llround(static_cast<double>(in.total_params) * keep));
        e.active_params = in.active_params == 0 ? in.total_params : in.active_params;
        e.active_effective_params = static_cast<uint64_t>(
            std::llround(static_cast<double>(e.active_params) * keep));
        e.quant_bits = in.quant_bits;
        e.num_experts = in.num_experts;
        e.active_experts = in.active_experts;
        // Bytes = params * bits / 8 plus ~0.5% scale/metadata overhead and a
        // fixed 4 KiB header/config allowance. Round up.
        auto bytes_for = [&](uint64_t params) -> uint64_t {
            const uint64_t whole = in.quant_bits / 8;
            const uint64_t rem = in.quant_bits % 8;
            uint64_t raw = sat_mul_u64(params, whole);
            // rem*params/8 without overflow: rem <= 7, split by 8.
            uint64_t rem_bytes = sat_mul_u64(params / 8, rem);
            uint64_t extra = sat_mul_u64(params % 8, rem);
            rem_bytes = sat_add_u64(rem_bytes, (extra + 7) / 8);
            raw = sat_add_u64(raw, rem_bytes);
            raw = sat_add_u64(raw, raw / 200);  // quantization scales/zero points
            raw = sat_add_u64(raw, 4096);
            return raw;
        };
        e.stored_bytes = bytes_for(e.effective_params);
        e.active_bytes_per_token = bytes_for(e.active_effective_params);
        std::string rationale;
        e.measured_quality = in.has_measured_quality;
        e.estimated_quality = estimate_model_quality(in, &rationale);
        e.quality_per_mb =
            e.estimated_quality /
            std::max(1.0, static_cast<double>(e.stored_bytes) / (1024.0 * 1024.0));
        e.rationale = rationale;
        report.entries.push_back(std::move(e));
    }
    // Pareto frontier over (stored_bytes ascending, quality descending):
    // an entry is dominated if another has <= bytes and >= quality with at
    // least one strict inequality.
    for (std::size_t i = 0; i < report.entries.size(); ++i) {
        bool dominated = false;
        for (std::size_t j = 0; j < report.entries.size(); ++j) {
            if (i == j) continue;
            const auto& a = report.entries[i];
            const auto& b = report.entries[j];
            bool no_worse = b.stored_bytes <= a.stored_bytes &&
                            b.estimated_quality >= a.estimated_quality;
            bool strictly_better = b.stored_bytes < a.stored_bytes ||
                                   b.estimated_quality > a.estimated_quality;
            if (no_worse && strictly_better) {
                dominated = true;
                break;
            }
        }
        report.entries[i].pareto_optimal = !dominated;
    }
    std::vector<std::size_t> frontier;
    for (std::size_t i = 0; i < report.entries.size(); ++i) {
        if (report.entries[i].pareto_optimal) frontier.push_back(i);
    }
    std::sort(frontier.begin(), frontier.end(), [&](std::size_t a, std::size_t b) {
        if (report.entries[a].stored_bytes != report.entries[b].stored_bytes) {
            return report.entries[a].stored_bytes < report.entries[b].stored_bytes;
        }
        return report.entries[a].name < report.entries[b].name;
    });
    for (std::size_t idx : frontier) {
        report.pareto_frontier.push_back(report.entries[idx].name);
    }
    double best_eff = -1.0;
    double best_qual = -1.0;
    double max_quality = 0.0;
    for (const auto& e : report.entries) {
        if (e.estimated_quality > max_quality) max_quality = e.estimated_quality;
        if (e.quality_per_mb > best_eff) {
            best_eff = e.quality_per_mb;
            report.best_efficiency = e.name;
        }
        if (e.estimated_quality > best_qual) {
            best_qual = e.estimated_quality;
            report.best_quality = e.name;
        }
    }
    // Recommendation: among entries retaining at least 90% of best quality,
    // pick the smallest stored size (tie: higher quality, then name). This is
    // a deterministic, conservative default balancing quality and footprint.
    double threshold = max_quality * 0.90;
    std::size_t best_idx = report.entries.size();
    for (std::size_t i = 0; i < report.entries.size(); ++i) {
        const auto& e = report.entries[i];
        if (e.estimated_quality < threshold) continue;
        if (best_idx == report.entries.size()) {
            best_idx = i;
            continue;
        }
        const auto& b = report.entries[best_idx];
        if (e.stored_bytes < b.stored_bytes ||
            (e.stored_bytes == b.stored_bytes &&
             (e.estimated_quality > b.estimated_quality ||
              (e.estimated_quality == b.estimated_quality && e.name < b.name)))) {
            best_idx = i;
        }
    }
    if (best_idx < report.entries.size()) {
        report.recommendation = report.entries[best_idx].name;
    }
    return report;
}

}  // namespace qwan::train::distill
