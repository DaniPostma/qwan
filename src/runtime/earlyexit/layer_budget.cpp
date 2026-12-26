#include "layer_budget.hpp"

#include <algorithm>
#include <cerrno>
#include <climits>
#include <cmath>
#include <cstdlib>
#include <limits>
#include <sstream>

namespace qwan {
namespace runtime {
namespace earlyexit {

namespace {

uint64_t saturating_add(uint64_t a, uint64_t b) {
    if (b > std::numeric_limits<uint64_t>::max() - a)
        return std::numeric_limits<uint64_t>::max();
    return a + b;
}

std::string trim(const std::string& s) {
    std::size_t b = 0;
    while (b < s.size() &&
           (s[b] == ' ' || s[b] == '\t' || s[b] == '\r' || s[b] == '\n'))
        ++b;
    std::size_t e = s.size();
    while (e > b &&
           (s[e - 1] == ' ' || s[e - 1] == '\t' || s[e - 1] == '\r' ||
            s[e - 1] == '\n'))
        --e;
    return s.substr(b, e - b);
}

bool parse_u64(const std::string& text, uint64_t& out) {
    std::string t = trim(text);
    if (t.empty() || t[0] == '-') return false;
    errno = 0;
    char* end = nullptr;
    unsigned long long v = std::strtoull(t.c_str(), &end, 10);
    if (errno != 0 || end == t.c_str() || *end != '\0') return false;
    out = static_cast<uint64_t>(v);
    return true;
}

bool parse_int(const std::string& text, int& out) {
    std::string t = trim(text);
    if (t.empty()) return false;
    errno = 0;
    char* end = nullptr;
    long long v = std::strtoll(t.c_str(), &end, 10);
    if (errno != 0 || end == t.c_str() || *end != '\0') return false;
    if (v < static_cast<long long>(INT_MIN) ||
        v > static_cast<long long>(INT_MAX))
        return false;
    out = static_cast<int>(v);
    return true;
}

}  // namespace

Status LayerBudgetConfig::validate() const {
    if (total_layers <= 0) return Status::InvalidArgument;
    if (min_exit_layer < 0 || min_exit_layer >= total_layers)
        return Status::InvalidArgument;
    if (max_exit_layer != -1 &&
        (max_exit_layer < min_exit_layer || max_exit_layer >= total_layers))
        return Status::InvalidArgument;
    if (!layer_bytes_override.empty() &&
        layer_bytes_override.size() != static_cast<std::size_t>(total_layers))
        return Status::InvalidArgument;
    return Status::Ok;
}

Status parse_layer_budget_config(const std::string& text,
                                 LayerBudgetConfig& out, std::string& error) {
    error.clear();
    LayerBudgetConfig cfg;
    std::istringstream iss(text);
    std::string line;
    int line_no = 0;
    while (std::getline(iss, line)) {
        ++line_no;
        std::size_t hash = line.find('#');
        if (hash != std::string::npos) line = line.substr(0, hash);
        line = trim(line);
        if (line.empty()) continue;
        std::size_t eq = line.find('=');
        if (eq == std::string::npos) {
            error = "line " + std::to_string(line_no) +
                    ": expected key=value";
            return Status::InvalidArgument;
        }
        std::string key = trim(line.substr(0, eq));
        std::string value = trim(line.substr(eq + 1));

        auto fail = [&](const char* what) {
            error = "line " + std::to_string(line_no) + ": invalid " +
                    what + " for key '" + key + "'";
            return Status::InvalidArgument;
        };

        if (key == "total_layers") {
            if (!parse_int(value, cfg.total_layers))
                return fail("integer");
        } else if (key == "min_exit_layer") {
            if (!parse_int(value, cfg.min_exit_layer))
                return fail("integer");
        } else if (key == "max_exit_layer") {
            if (!parse_int(value, cfg.max_exit_layer))
                return fail("integer");
        } else if (key == "layer_bytes") {
            if (!parse_u64(value, cfg.layer_bytes))
                return fail("uint64");
        } else if (key == "lm_head_bytes") {
            if (!parse_u64(value, cfg.lm_head_bytes))
                return fail("uint64");
        } else if (key == "final_norm_bytes") {
            if (!parse_u64(value, cfg.final_norm_bytes))
                return fail("uint64");
        } else if (key == "activation_bytes") {
            if (!parse_u64(value, cfg.activation_bytes))
                return fail("uint64");
        } else if (key == "max_step_bytes") {
            if (!parse_u64(value, cfg.max_step_bytes))
                return fail("uint64");
        } else if (key == "clamp_to_budget") {
            if (value == "1" || value == "true" || value == "yes") {
                cfg.clamp_to_budget = true;
            } else if (value == "0" || value == "false" || value == "no") {
                cfg.clamp_to_budget = false;
            } else {
                return fail("boolean");
            }
        } else if (key == "layer_bytes_override") {
            cfg.layer_bytes_override.clear();
            if (!value.empty()) {
                std::istringstream list(value);
                std::string item;
                while (std::getline(list, item, ',')) {
                    uint64_t v = 0;
                    if (!parse_u64(item, v)) return fail("uint64 list");
                    cfg.layer_bytes_override.push_back(v);
                }
                // getline drops a trailing empty item; reject explicit
                // trailing/empty items only when separators are malformed.
                if (!value.empty() && value.back() == ',') {
                    return fail("uint64 list");
                }
            }
        } else {
            error = "line " + std::to_string(line_no) + ": unknown key '" +
                    key + "'";
            return Status::InvalidArgument;
        }
    }
    Status st = cfg.validate();
    if (st != Status::Ok) {
        error = "invalid layer budget configuration";
        return st;
    }
    out = cfg;
    return Status::Ok;
}

Status LayerBudget::initialize(const LayerBudgetConfig& config) {
    Status st = config.validate();
    if (st != Status::Ok) return st;
    config_ = config;
    resolved_max_layer_ = config.max_exit_layer == -1
                              ? config.total_layers - 1
                              : config.max_exit_layer;
    fixed_bytes_ = saturating_add(config.lm_head_bytes, config.final_norm_bytes);
    fixed_bytes_ = saturating_add(fixed_bytes_, config.activation_bytes);
    initialized_ = true;
    return Status::Ok;
}

uint64_t LayerBudget::layer_bytes(int layer) const {
    if (layer < 0 || layer >= config_.total_layers) return 0;
    if (!config_.layer_bytes_override.empty()) {
        return config_.layer_bytes_override[static_cast<std::size_t>(layer)];
    }
    return config_.layer_bytes;
}

uint64_t LayerBudget::bytes_for_depth(int exit_layer) const {
    uint64_t total = fixed_bytes_;
    int last = std::min(exit_layer, config_.total_layers - 1);
    for (int l = 0; l <= last; ++l) {
        total = saturating_add(total, layer_bytes(l));
    }
    return total;
}

uint64_t LayerBudget::baseline_bytes() const {
    return bytes_for_depth(config_.total_layers - 1);
}

uint64_t LayerBudget::saved_bytes_for_depth(int exit_layer) const {
    uint64_t base = baseline_bytes();
    uint64_t actual = bytes_for_depth(exit_layer);
    return actual >= base ? 0 : base - actual;
}

int LayerBudget::max_affordable_exit_layer(uint64_t byte_budget,
                                           bool enforce_min) const {
    if (!initialized_) return -1;
    int deepest = -1;
    for (int l = 0; l <= resolved_max_layer_; ++l) {
        if (bytes_for_depth(l) <= byte_budget) {
            deepest = l;
        } else {
            // Layer bytes are non-negative so deeper layers cannot fit.
            break;
        }
    }
    if (deepest < 0) {
        return enforce_min ? config_.min_exit_layer : -1;
    }
    if (deepest < config_.min_exit_layer) {
        return enforce_min ? config_.min_exit_layer : -1;
    }
    return std::min(deepest, resolved_max_layer_);
}

int LayerBudget::budget_limited_exit_layer() const {
    if (!initialized_) return -1;
    if (config_.max_step_bytes == 0) return resolved_max_layer_;
    return max_affordable_exit_layer(config_.max_step_bytes, true);
}

bool LayerBudget::within_budget(int exit_layer) const {
    if (!initialized_) return false;
    if (exit_layer < config_.min_exit_layer ||
        exit_layer > resolved_max_layer_)
        return false;
    if (config_.max_step_bytes == 0) return true;
    return bytes_for_depth(exit_layer) <= config_.max_step_bytes;
}

int LayerBudget::clamp_exit_layer(int exit_layer, bool enforce_budget) const {
    if (!initialized_) return exit_layer;
    int layer = exit_layer < 0 ? resolved_max_layer_ : exit_layer;
    if (layer < config_.min_exit_layer) layer = config_.min_exit_layer;
    if (layer > resolved_max_layer_) layer = resolved_max_layer_;
    if (enforce_budget && config_.clamp_to_budget && config_.max_step_bytes != 0) {
        int limited = budget_limited_exit_layer();
        if (limited >= 0 && layer > limited) layer = limited;
        if (layer < config_.min_exit_layer) layer = config_.min_exit_layer;
    }
    return layer;
}

double LayerBudget::expected_depth(
    const std::vector<double>& exit_probabilities) const {
    if (!initialized_) return 0.0;
    double mass = 0.0;
    double weighted = 0.0;
    const std::size_t n =
        std::min(exit_probabilities.size(),
                 static_cast<std::size_t>(config_.total_layers));
    for (std::size_t i = 0; i < n; ++i) {
        double p = exit_probabilities[i];
        if (!(p > 0.0) || !std::isfinite(p)) continue;
        if (static_cast<int>(i) < config_.min_exit_layer) continue;
        if (static_cast<int>(i) > resolved_max_layer_) continue;
        mass += p;
        weighted += p * static_cast<double>(i + 1);
    }
    if (!(mass > 0.0)) return static_cast<double>(resolved_max_layer_ + 1);
    return weighted / mass;
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
