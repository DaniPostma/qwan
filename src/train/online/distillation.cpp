#include "distillation.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan::train::online {

namespace {

constexpr uint32_t kDistillSerializeVersion = 1;

bool fail(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
    return false;
}

void log_softmax_scaled(const std::vector<float>& logits, double temperature,
                        std::vector<double>& log_probs, std::vector<double>& probs,
                        bool& ok) {
    const std::size_t n = logits.size();
    log_probs.assign(n, 0.0);
    probs.assign(n, 0.0);
    ok = false;
    if (n == 0 || !(temperature > 0.0) || !std::isfinite(temperature)) {
        return;
    }
    double max_scaled = -std::numeric_limits<double>::infinity();
    std::vector<double> scaled(n, 0.0);
    for (std::size_t i = 0; i < n; ++i) {
        if (!std::isfinite(logits[i])) {
            return;
        }
        scaled[i] = static_cast<double>(logits[i]) / temperature;
        if (scaled[i] > max_scaled) {
            max_scaled = scaled[i];
        }
    }
    double sum = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        probs[i] = std::exp(scaled[i] - max_scaled);
        sum += probs[i];
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) {
        return;
    }
    double log_sum = std::log(sum);
    for (std::size_t i = 0; i < n; ++i) {
        probs[i] /= sum;
        log_probs[i] = scaled[i] - max_scaled - log_sum;
    }
    ok = true;
}

}  // namespace

bool validate_distillation_config(const DistillationConfig& cfg, std::string* error) {
    if (!std::isfinite(cfg.weight) || cfg.weight < 0.0) {
        return fail(error, "distill: weight must be finite and >= 0");
    }
    if (!std::isfinite(cfg.temperature) || cfg.temperature <= 0.0) {
        return fail(error, "distill: temperature must be finite and > 0");
    }
    return true;
}

bool self_distillation_grad(const std::vector<float>& teacher_logits,
                            const std::vector<float>& student_logits,
                            float temperature, double weight,
                            std::vector<float>& grad_student, double* loss_out,
                            std::string* error) {
    if (teacher_logits.empty() || teacher_logits.size() != student_logits.size()) {
        return fail(error, "distill: logits must be non-empty and equal length");
    }
    if (!std::isfinite(temperature) || temperature <= 0.0f) {
        return fail(error, "distill: temperature must be finite and > 0");
    }
    if (!std::isfinite(weight) || weight < 0.0) {
        return fail(error, "distill: weight must be finite and >= 0");
    }
    grad_student.assign(student_logits.size(), 0.0f);
    if (weight == 0.0) {
        if (loss_out) {
            *loss_out = 0.0;
        }
        return true;
    }
    const double t = static_cast<double>(temperature);
    std::vector<double> t_logp, t_p, s_logp, s_p;
    bool ok_t = false;
    bool ok_s = false;
    log_softmax_scaled(teacher_logits, t, t_logp, t_p, ok_t);
    log_softmax_scaled(student_logits, t, s_logp, s_p, ok_s);
    if (!ok_t || !ok_s) {
        return fail(error, "distill: non-finite logits");
    }
    double kl = 0.0;
    for (std::size_t i = 0; i < teacher_logits.size(); ++i) {
        if (t_p[i] > 0.0) {
            kl += t_p[i] * (t_logp[i] - s_logp[i]);
        }
        const double g = weight * t * (s_p[i] - t_p[i]);
        if (!std::isfinite(g)) {
            return fail(error, "distill: non-finite gradient");
        }
        grad_student[i] = static_cast<float>(g);
    }
    if (kl < 0.0 && kl > -1.0e-9) {
        kl = 0.0;
    }
    const double loss = weight * t * t * kl;
    if (!std::isfinite(loss)) {
        return fail(error, "distill: non-finite loss");
    }
    if (loss_out) {
        *loss_out = loss;
    }
    return true;
}

SelfDistiller::SelfDistiller(DistillationConfig config) : cfg_(config) {}

void SelfDistiller::clear() { anchors_.clear(); }

bool SelfDistiller::capture(uint64_t example_id, const std::vector<float>& teacher_logits) {
    if (teacher_logits.empty()) {
        return false;
    }
    for (float v : teacher_logits) {
        if (!std::isfinite(v)) {
            return false;
        }
    }
    anchors_[example_id] = teacher_logits;
    return true;
}

bool SelfDistiller::capture_examples(const std::vector<OnlineExample>& examples,
                                     const std::vector<float>& teacher_logits_flat,
                                     std::size_t dim) {
    if (examples.empty() || dim == 0 ||
        teacher_logits_flat.size() != examples.size() * dim) {
        return false;
    }
    for (std::size_t i = 0; i < examples.size(); ++i) {
        std::vector<float> row(teacher_logits_flat.begin() +
                                   static_cast<std::ptrdiff_t>(i * dim),
                               teacher_logits_flat.begin() +
                                   static_cast<std::ptrdiff_t>((i + 1) * dim));
        if (!capture(examples[i].id, row)) {
            return false;
        }
    }
    return true;
}

void SelfDistiller::remove(uint64_t example_id) { anchors_.erase(example_id); }

bool SelfDistiller::has_anchor(uint64_t example_id) const {
    return anchors_.find(example_id) != anchors_.end();
}

const std::vector<float>* SelfDistiller::anchor(uint64_t example_id) const {
    const auto it = anchors_.find(example_id);
    return it == anchors_.end() ? nullptr : &it->second;
}

bool SelfDistiller::compute_grad_from_anchor(const std::vector<float>& anchor_logits,
                                             const std::vector<float>& student_logits,
                                             std::vector<float>& grad_out,
                                             double* loss_out,
                                             std::string* error) const {
    return self_distillation_grad(anchor_logits, student_logits,
                                  static_cast<float>(cfg_.temperature), cfg_.weight,
                                  grad_out, loss_out, error);
}

bool SelfDistiller::compute_grad(uint64_t example_id,
                                 const std::vector<float>& student_logits,
                                 std::vector<float>& grad_out, double* loss_out,
                                 std::string* error) const {
    const std::vector<float>* a = anchor(example_id);
    if (!a) {
        return fail(error, "distill: no anchor logits for example");
    }
    return compute_grad_from_anchor(*a, student_logits, grad_out, loss_out, error);
}

void SelfDistiller::write(ByteWriter& out) const {
    out.u32(kDistillSerializeVersion);
    out.f64(cfg_.weight);
    out.f64(cfg_.temperature);
    out.u64(static_cast<uint64_t>(anchors_.size()));
    for (const auto& kv : anchors_) {
        out.u64(kv.first);
        out.vec_f32(kv.second);
    }
}

bool SelfDistiller::read(ByteReader& in) {
    const uint32_t version = in.u32();
    if (!in.ok() || version != kDistillSerializeVersion) {
        return false;
    }
    DistillationConfig cfg;
    cfg.weight = in.f64();
    cfg.temperature = in.f64();
    if (!in.ok() || !validate_distillation_config(cfg, nullptr)) {
        return false;
    }
    const uint64_t count = in.u64();
    if (!in.ok() || count > in.remaining() / 16 + 1 || count > (1ULL << 20)) {
        return false;
    }
    std::map<uint64_t, std::vector<float>> anchors;
    std::size_t dim = 0;
    for (uint64_t i = 0; i < count; ++i) {
        const uint64_t id = in.u64();
        std::vector<float> vals;
        if (!in.vec_f32(vals) || vals.empty()) {
            return false;
        }
        if (dim == 0) {
            dim = vals.size();
        } else if (vals.size() != dim) {
            return false;
        }
        for (float v : vals) {
            if (!std::isfinite(static_cast<double>(v))) {
                return false;
            }
        }
        if (!anchors.emplace(id, std::move(vals)).second) {
            return false;
        }
    }
    cfg_ = cfg;
    anchors_ = std::move(anchors);
    return true;
}

std::vector<uint8_t> SelfDistiller::serialize() const {
    ByteWriter w;
    write(w);
    return w.data;
}

bool SelfDistiller::deserialize(const std::vector<uint8_t>& bytes, std::string* error) {
    ByteReader r(bytes);
    SelfDistiller tmp;
    if (!tmp.read(r) || !r.empty_left()) {
        return fail(error, "distill: failed to decode serialized anchors");
    }
    *this = std::move(tmp);
    return true;
}

}  // namespace qwan::train::online
