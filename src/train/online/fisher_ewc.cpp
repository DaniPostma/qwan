#include "fisher_ewc.hpp"

#include <algorithm>
#include <cmath>

namespace qwan::train::online {

namespace {

constexpr uint32_t kFisherSerializeVersion = 1;

}  // namespace

FisherEwc::FisherEwc(FisherConfig config) : cfg_(config) {}

void FisherEwc::reset() {
    fisher_.clear();
    anchors_.clear();
    has_anchor_ = false;
    updates_ = 0;
}

double FisherEwc::total_fisher() const {
    double total = 0.0;
    for (const auto& kv : fisher_) {
        for (float v : kv.second) {
            total += static_cast<double>(v);
        }
    }
    return total;
}

std::size_t FisherEwc::accumulate_fisher(const std::vector<Parameter>& params,
                                         double scale) {
    if (!std::isfinite(scale) || scale < 0.0) {
        scale = 0.0;
    }
    std::size_t touched = 0;
    const double keep = cfg_.decay;
    const double add = 1.0 - keep;
    for (const auto& p : params) {
        if (p.grad.empty()) {
            continue;
        }
        auto it = fisher_.find(p.name);
        bool fresh = (it == fisher_.end());
        if (fresh) {
            it = fisher_.emplace(p.name, std::vector<float>(p.values.size(), 0.0f)).first;
        }
        if (it->second.size() != p.grad.size()) {
            it->second.assign(p.grad.size(), 0.0f);
            fresh = true;
        }
        std::vector<float>& f = it->second;
        for (std::size_t i = 0; i < p.grad.size(); ++i) {
            const double g = static_cast<double>(p.grad[i]);
            double contribution = (std::isfinite(g) ? g * g : 0.0) * scale;
            if (!std::isfinite(contribution) || contribution < 0.0) {
                contribution = 0.0;
            }
            if (cfg_.normalize && !p.grad.empty()) {
                contribution /= static_cast<double>(p.grad.size());
            }
            double next = fresh ? contribution : keep * static_cast<double>(f[i]) + add * contribution;
            if (!std::isfinite(next) || next > cfg_.max_fisher) {
                next = cfg_.max_fisher;
            }
            f[i] = static_cast<float>(next);
        }
        ++touched;
    }
    ++updates_;
    return touched;
}

bool FisherEwc::anchor(const std::vector<Parameter>& params) {
    if (params.empty()) {
        return false;
    }
    std::map<std::string, std::vector<float>> next;
    for (const auto& p : params) {
        next[p.name] = p.values;
    }
    anchors_ = std::move(next);
    has_anchor_ = true;
    return true;
}

void FisherEwc::clear_anchor() {
    anchors_.clear();
    has_anchor_ = false;
}

double FisherEwc::penalty(const std::vector<Parameter>& params) const {
    if (!has_anchor_ || cfg_.ewc_lambda <= 0.0) {
        return 0.0;
    }
    double sum = 0.0;
    for (const auto& p : params) {
        const auto fit = fisher_.find(p.name);
        if (fit == fisher_.end()) {
            continue;
        }
        const auto ait = anchors_.find(p.name);
        if (ait == anchors_.end() ||
            fit->second.size() != p.values.size() ||
            ait->second.size() != p.values.size()) {
            continue;
        }
        for (std::size_t i = 0; i < p.values.size(); ++i) {
            const double diff = static_cast<double>(p.values[i]) -
                                static_cast<double>(ait->second[i]);
            sum += static_cast<double>(fit->second[i]) * diff * diff;
        }
    }
    return 0.5 * cfg_.ewc_lambda * sum;
}

double FisherEwc::accumulate_penalty_grad(std::vector<Parameter>& params) const {
    if (!has_anchor_ || cfg_.ewc_lambda <= 0.0) {
        return 0.0;
    }
    double sum = 0.0;
    for (auto& p : params) {
        const auto fit = fisher_.find(p.name);
        if (fit == fisher_.end()) {
            continue;
        }
        const auto ait = anchors_.find(p.name);
        if (ait == anchors_.end() ||
            fit->second.size() != p.values.size() ||
            ait->second.size() != p.values.size()) {
            continue;
        }
        if (!p.ensure_grad_sized()) {
            continue;
        }
        for (std::size_t i = 0; i < p.values.size(); ++i) {
            const double diff = static_cast<double>(p.values[i]) -
                                static_cast<double>(ait->second[i]);
            const double f = static_cast<double>(fit->second[i]);
            const double g = cfg_.ewc_lambda * f * diff;
            if (std::isfinite(g)) {
                p.grad[i] += static_cast<float>(g);
            }
            sum += f * diff * diff;
        }
    }
    return 0.5 * cfg_.ewc_lambda * sum;
}

double FisherEwc::anchor_distance(const std::vector<Parameter>& params) const {
    if (!has_anchor_) {
        return 0.0;
    }
    double sum = 0.0;
    for (const auto& p : params) {
        const auto fit = fisher_.find(p.name);
        if (fit == fisher_.end()) {
            continue;
        }
        const auto ait = anchors_.find(p.name);
        if (ait == anchors_.end() ||
            fit->second.size() != p.values.size() ||
            ait->second.size() != p.values.size()) {
            continue;
        }
        for (std::size_t i = 0; i < p.values.size(); ++i) {
            const double diff = static_cast<double>(p.values[i]) -
                                static_cast<double>(ait->second[i]);
            sum += static_cast<double>(fit->second[i]) * diff * diff;
        }
    }
    return std::sqrt(sum > 0.0 ? sum : 0.0);
}

void FisherEwc::write_map(ByteWriter& out,
                          const std::map<std::string, std::vector<float>>& m) const {
    out.u64(static_cast<uint64_t>(m.size()));
    for (const auto& kv : m) {
        out.str(kv.first);
        out.vec_f32(kv.second);
    }
}

bool FisherEwc::read_map(ByteReader& in,
                         std::map<std::string, std::vector<float>>& m) const {
    const uint64_t count = in.u64();
    if (!in.ok() || count > in.remaining() / 16 + 1 || count > (1ULL << 20)) {
        return false;
    }
    m.clear();
    for (uint64_t i = 0; i < count; ++i) {
        std::string name;
        if (!in.str(name)) {
            return false;
        }
        std::vector<float> vals;
        if (!in.vec_f32(vals)) {
            return false;
        }
        m[std::move(name)] = std::move(vals);
    }
    return in.ok();
}

void FisherEwc::write(ByteWriter& out) const {
    out.u32(kFisherSerializeVersion);
    out.f64(cfg_.decay);
    out.f64(cfg_.ewc_lambda);
    out.f64(cfg_.eps);
    out.f64(cfg_.max_fisher);
    out.u8(cfg_.normalize ? 1 : 0);
    out.u64(updates_);
    out.u8(has_anchor_ ? 1 : 0);
    write_map(out, fisher_);
    write_map(out, anchors_);
}

bool FisherEwc::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kFisherSerializeVersion) {
        return false;
    }
    FisherConfig cfg;
    cfg.decay = in.f64();
    cfg.ewc_lambda = in.f64();
    cfg.eps = in.f64();
    cfg.max_fisher = in.f64();
    cfg.normalize = in.u8() != 0;
    const uint64_t updates = in.u64();
    const bool has_anchor = in.u8() != 0;
    if (!in.ok() || !validate_fisher_config(cfg, nullptr)) {
        return false;
    }
    std::map<std::string, std::vector<float>> fisher;
    std::map<std::string, std::vector<float>> anchors;
    if (!read_map(in, fisher) || !read_map(in, anchors)) {
        return false;
    }
    for (const auto& kv : fisher) {
        for (float v : kv.second) {
            if (!std::isfinite(static_cast<double>(v)) || v < 0.0f) {
                return false;
            }
        }
    }
    for (const auto& kv : anchors) {
        for (float v : kv.second) {
            if (!std::isfinite(static_cast<double>(v))) {
                return false;
            }
        }
    }
    cfg_ = cfg;
    updates_ = updates;
    has_anchor_ = has_anchor;
    fisher_ = std::move(fisher);
    anchors_ = std::move(anchors);
    return true;
}

std::vector<uint8_t> FisherEwc::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool FisherEwc::deserialize(const std::vector<uint8_t>& bytes, std::string* error) {
    ByteReader r(bytes);
    FisherEwc tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        if (error) {
            *error = "fisher: failed to decode serialized state";
        }
        return false;
    }
    *this = std::move(tmp);
    return true;
}

}  // namespace qwan::train::online
