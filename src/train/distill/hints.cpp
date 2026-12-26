#include "hints.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <limits>

namespace qwan::train::distill {

namespace {

bool ends_with(const std::string& s, const std::string& suffix) {
    return s.size() >= suffix.size() &&
           s.compare(s.size() - suffix.size(), suffix.size(), suffix) == 0;
}

std::string strip_prefixes(std::string s) {
    static const char* prefixes[] = {"module.", "model.", "transformer.",
                                     "encoder.", "decoder.", "network."};
    bool changed = true;
    while (changed) {
        changed = false;
        for (const char* p : prefixes) {
            std::string ps(p);
            if (ends_with(ps, ".") && s.size() > ps.size() &&
                s.compare(0, ps.size(), ps) == 0) {
                s = s.substr(ps.size());
                changed = true;
            }
        }
    }
    return s;
}

double dot_product(const float* a, const float* b, std::size_t n) {
    double sum = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        sum += static_cast<double>(a[i]) * static_cast<double>(b[i]);
    }
    return sum;
}

}  // namespace

std::string normalize_layer_name(const std::string& name) {
    std::string out;
    out.reserve(name.size());
    bool last_dot = false;
    for (char ch : name) {
        unsigned char c = static_cast<unsigned char>(ch);
        char lowered = static_cast<char>(std::tolower(c));
        if (lowered == '-' || lowered == '_' || lowered == '/' || lowered == ' ') {
            lowered = '.';
        }
        if (lowered == '.') {
            if (out.empty() || last_dot) continue;
            last_dot = true;
        } else {
            last_dot = false;
        }
        out += lowered;
    }
    while (!out.empty() && out.back() == '.') out.pop_back();
    return strip_prefixes(out);
}

bool parse_layer_index(const std::string& name, uint32_t* index) {
    long long best = -1;
    long long cur = -1;
    for (char ch : name) {
        if (ch >= '0' && ch <= '9') {
            if (cur < 0) cur = 0;
            cur = cur * 10 + (ch - '0');
            if (cur > 100000000LL) cur = 100000000LL;
        } else if (cur >= 0) {
            best = cur;
            cur = -1;
        }
    }
    if (cur >= 0) best = cur;
    if (best < 0) return false;
    if (index) *index = static_cast<uint32_t>(best);
    return true;
}

const LayerMapEntry* find_layer_map(const LayerMapping& mapping,
                                    const std::string& teacher_name,
                                    const std::string& student_name) {
    const std::string tn = normalize_layer_name(teacher_name);
    const std::string sn = normalize_layer_name(student_name);
    for (const auto& e : mapping.entries) {
        if (normalize_layer_name(e.teacher) == tn && normalize_layer_name(e.student) == sn) {
            return &e;
        }
    }
    const LayerMapEntry* found = nullptr;
    for (const auto& e : mapping.entries) {
        const std::string et = normalize_layer_name(e.teacher);
        const std::string es = normalize_layer_name(e.student);
        bool tm = !et.empty() && !tn.empty() && (ends_with(tn, et) || ends_with(et, tn));
        bool sm = !es.empty() && !sn.empty() && (ends_with(sn, es) || ends_with(es, sn));
        if (tm && sm) {
            if (found) return nullptr;  // ambiguous suffix match
            found = &e;
        }
    }
    return found;
}

float hint_weight_at_step(const DistillationConfig& cfg, float base_weight,
                          uint64_t step) {
    if (base_weight == 0.0f || (cfg.hint_warmup_steps == 0 &&
                                    cfg.hint_decay_start == 0)) {
        return base_weight;
    }
    double scale = 1.0;
    if (cfg.hint_warmup_steps > 0 && step < cfg.hint_warmup_steps) {
        scale = static_cast<double>(step) / static_cast<double>(cfg.hint_warmup_steps);
    }
    if (cfg.hint_decay_start > 0 && step > cfg.hint_decay_start) {
        uint64_t elapsed = step - cfg.hint_decay_start;
        double decay = 1.0;
        if (cfg.hint_decay_steps > 0) {
            decay = elapsed >= cfg.hint_decay_steps
                        ? 0.0
                        : 1.0 - static_cast<double>(elapsed) /
                                    static_cast<double>(cfg.hint_decay_steps);
        }
        scale *= decay;
    }
    return static_cast<float>(static_cast<double>(base_weight) * scale);
}

bool FeatureProjector::create(uint32_t in_dim_in, uint32_t out_dim_in,
                              uint64_t seed_in, FeatureProjector& out,
                              std::size_t max_elements, std::string* error) {
    if (in_dim_in == 0 || out_dim_in == 0) {
        if (error) *error = "FeatureProjector: dimensions must be > 0";
        return false;
    }
    const uint64_t product = static_cast<uint64_t>(in_dim_in) * out_dim_in;
    if (product > max_elements) {
        if (error) *error = "FeatureProjector: projection exceeds element limit";
        return false;
    }
    out.in_dim = in_dim_in;
    out.out_dim = out_dim_in;
    out.seed = seed_in;
    out.matrix.clear();
    if (in_dim_in == out_dim_in) {
        return true;
    }
    out.matrix.resize(static_cast<std::size_t>(product));
    SplitMix64 rng(SplitMix64::mix(seed_in, SplitMix64::mix(in_dim_in, out_dim_in)));
    const float scale = 1.0f / std::sqrt(static_cast<float>(in_dim_in));
    for (std::size_t i = 0; i < out.matrix.size(); ++i) {
        out.matrix[i] = rng.next_gaussian() * scale;
    }
    return true;
}

bool FeatureProjector::project(const float* in, std::size_t rows, float* out_buf,
                               std::string* error) const {
    if (in_dim == 0 || out_dim == 0) {
        if (error) *error = "FeatureProjector: uninitialized projector";
        return false;
    }
    if (!in || !out_buf) {
        if (error) *error = "FeatureProjector: null buffer";
        return false;
    }
    if (in_dim == out_dim) {
        if (in != out_buf) {
            std::copy(in, in + rows * in_dim, out_buf);
        }
        return true;
    }
    if (matrix.size() != static_cast<std::size_t>(in_dim) * out_dim) {
        if (error) *error = "FeatureProjector: matrix shape mismatch";
        return false;
    }
    for (std::size_t r = 0; r < rows; ++r) {
        const float* x = in + r * in_dim;
        float* y = out_buf + r * out_dim;
        for (std::size_t o = 0; o < out_dim; ++o) {
            const float* row = matrix.data() + o * in_dim;
            double acc = 0.0;
            for (std::size_t i = 0; i < in_dim; ++i) {
                acc += static_cast<double>(row[i]) * static_cast<double>(x[i]);
            }
            y[o] = static_cast<float>(acc);
        }
    }
    return true;
}

bool feature_mse_loss_grad(const float* student, const float* teacher,
                           std::size_t count, float* grad_student,
                           double* mean_loss, bool accumulate,
                           std::string* error) {
    if (count == 0) {
        if (error) *error = "feature_mse_loss_grad: empty tensor";
        return false;
    }
    if (!student || !teacher) {
        if (error) *error = "feature_mse_loss_grad: null tensor";
        return false;
    }
    double sum_sq = 0.0;
    for (std::size_t i = 0; i < count; ++i) {
        if (!std::isfinite(student[i]) || !std::isfinite(teacher[i])) {
            if (error) *error = "feature_mse_loss_grad: non-finite value";
            return false;
        }
        double d = static_cast<double>(student[i]) - static_cast<double>(teacher[i]);
        sum_sq += d * d;
    }
    if (mean_loss) *mean_loss = 0.5 * sum_sq / static_cast<double>(count);
    if (grad_student) {
        const float inv = 1.0f / static_cast<float>(count);
        if (!accumulate) {
            for (std::size_t i = 0; i < count; ++i) {
                grad_student[i] = (student[i] - teacher[i]) * inv;
            }
        } else {
            for (std::size_t i = 0; i < count; ++i) {
                grad_student[i] += (student[i] - teacher[i]) * inv;
            }
        }
    }
    return true;
}

bool feature_cosine_loss_grad(const float* student, const float* teacher,
                              std::size_t rows, std::size_t dim,
                              float* grad_student, double* mean_loss,
                              uint32_t* used_rows, bool accumulate,
                              std::string* error) {
    if (rows == 0 || dim == 0) {
        if (error) *error = "feature_cosine_loss_grad: empty tensor";
        return false;
    }
    if (!student || !teacher) {
        if (error) *error = "feature_cosine_loss_grad: null tensor";
        return false;
    }
    const double eps = 1.0e-12;
    for (std::size_t i = 0; i < rows * dim; ++i) {
        if (!std::isfinite(student[i]) || !std::isfinite(teacher[i])) {
            if (error) *error = "feature_cosine_loss_grad: non-finite value";
            return false;
        }
    }
    if (grad_student && !accumulate) {
        std::fill(grad_student, grad_student + rows * dim, 0.0f);
    }
    // Pre-count rows with non-zero norms so the mean gradient scaling is known
    // before writing gradients (also keeps accumulate mode correct).
    std::uint64_t used = 0;
    for (std::size_t r = 0; r < rows; ++r) {
        double ns = std::sqrt(dot_product(student + r * dim, student + r * dim, dim));
        double nt = std::sqrt(dot_product(teacher + r * dim, teacher + r * dim, dim));
        if (ns > eps && nt > eps) ++used;
    }
    double loss_sum = 0.0;
    const float inv = used > 0 ? static_cast<float>(1.0 / static_cast<double>(used)) : 0.0f;
    for (std::size_t r = 0; r < rows; ++r) {
        const float* s = student + r * dim;
        const float* t = teacher + r * dim;
        double ns = std::sqrt(dot_product(s, s, dim));
        double nt = std::sqrt(dot_product(t, t, dim));
        if (ns <= eps || nt <= eps) continue;
        double dp = dot_product(s, t, dim);
        double cos = dp / (ns * nt);
        cos = std::max(-1.0, std::min(1.0, cos));
        loss_sum += 1.0 - cos;
        if (grad_student) {
            float* g = grad_student + r * dim;
            for (std::size_t i = 0; i < dim; ++i) {
                double term = static_cast<double>(t[i]) / (ns * nt) -
                              (cos / (ns * ns)) * static_cast<double>(s[i]);
                float gc = static_cast<float>(-term) * inv;
                if (accumulate) {
                    g[i] += gc;
                } else {
                    g[i] = gc;
                }
            }
        }
    }
    if (mean_loss) *mean_loss = used > 0 ? loss_sum / static_cast<double>(used) : 0.0;
    if (used_rows) *used_rows = static_cast<uint32_t>(used);
    return true;
}

bool attention_mse_loss_grad(const float* student_logits,
                             const float* teacher_probs,
                             std::size_t rows, std::size_t cols,
                             const std::vector<uint8_t>* valid_rows,
                             float* grad_logits, double* mean_loss,
                             uint64_t* used_rows, bool accumulate,
                             std::string* error) {
    if (rows == 0 || cols == 0) {
        if (error) *error = "attention_mse_loss_grad: empty attention map";
        return false;
    }
    if (!student_logits || !teacher_probs) {
        if (error) *error = "attention_mse_loss_grad: null attention map";
        return false;
    }
    if (valid_rows && !valid_rows->empty() && valid_rows->size() != rows) {
        if (error) *error = "attention_mse_loss_grad: valid_rows size mismatch";
        return false;
    }
    const std::size_t total = rows * cols;
    if (grad_logits && !accumulate) {
        std::fill(grad_logits, grad_logits + total, 0.0f);
    }
    std::uint64_t valid = 0;
    for (std::size_t r = 0; r < rows; ++r) {
        if (valid_rows && !valid_rows->empty() && (*valid_rows)[r] == 0) continue;
        ++valid;
    }
    std::vector<float> probs(cols);
    double loss_sum = 0.0;
    for (std::size_t r = 0; r < rows; ++r) {
        if (valid_rows && !valid_rows->empty() && (*valid_rows)[r] == 0) continue;
        const float* sr = student_logits + r * cols;
        const float* tr = teacher_probs + r * cols;
        for (std::size_t c = 0; c < cols; ++c) {
            if (!std::isfinite(sr[c]) || !std::isfinite(tr[c]) || tr[c] < 0.0f) {
                if (error) *error = "attention_mse_loss_grad: invalid attention value";
                return false;
            }
        }
        if (!softmax_row(sr, cols, 1.0f, probs.data(), error)) return false;
        double row_sq = 0.0;
        std::vector<float> diff(cols);
        for (std::size_t c = 0; c < cols; ++c) {
            diff[c] = probs[c] - tr[c];
            row_sq += static_cast<double>(diff[c]) * static_cast<double>(diff[c]);
        }
        loss_sum += 0.5 * row_sq;
        if (grad_logits && valid > 0) {
            double dp = 0.0;
            for (std::size_t c = 0; c < cols; ++c) {
                dp += static_cast<double>(probs[c]) * static_cast<double>(diff[c]);
            }
            const float scale = 1.0f / static_cast<float>(valid);
            float* g = grad_logits + r * cols;
            for (std::size_t c = 0; c < cols; ++c) {
                float gc = static_cast<float>(
                    static_cast<double>(probs[c]) *
                    (static_cast<double>(diff[c]) - dp)) * scale;
                if (accumulate) {
                    g[c] += gc;
                } else {
                    g[c] = gc;
                }
            }
        }
    }
    if (mean_loss) {
        *mean_loss = valid > 0 ? loss_sum / static_cast<double>(valid) : 0.0;
    }
    if (used_rows) *used_rows = valid;
    return true;
}

bool attention_kl_loss_grad(const float* student_logits,
                            const float* teacher_probs,
                            std::size_t rows, std::size_t cols,
                            const std::vector<uint8_t>* valid_rows,
                            float temperature, float* grad_logits,
                            double* mean_loss, uint64_t* used_rows,
                            bool accumulate, std::string* error) {
    if (rows == 0 || cols == 0) {
        if (error) *error = "attention_kl_loss_grad: empty attention map";
        return false;
    }
    if (!student_logits || !teacher_probs) {
        if (error) *error = "attention_kl_loss_grad: null attention map";
        return false;
    }
    if (!std::isfinite(temperature) || temperature <= 0.0f) {
        if (error) *error = "attention_kl_loss_grad: temperature must be > 0";
        return false;
    }
    if (valid_rows && !valid_rows->empty() && valid_rows->size() != rows) {
        if (error) *error = "attention_kl_loss_grad: valid_rows size mismatch";
        return false;
    }
    const std::size_t total = rows * cols;
    if (grad_logits && !accumulate) {
        std::fill(grad_logits, grad_logits + total, 0.0f);
    }
    std::uint64_t valid = 0;
    for (std::size_t r = 0; r < rows; ++r) {
        if (valid_rows && !valid_rows->empty() && (*valid_rows)[r] == 0) continue;
        ++valid;
    }
    if (valid == 0) {
        if (mean_loss) *mean_loss = 0.0;
        if (used_rows) *used_rows = 0;
        return true;
    }
    const double t = static_cast<double>(temperature);
    const float inv_valid = 1.0f / static_cast<float>(valid);
    std::vector<float> probs(cols);
    double loss_sum = 0.0;
    for (std::size_t r = 0; r < rows; ++r) {
        if (valid_rows && !valid_rows->empty() && (*valid_rows)[r] == 0) continue;
        const float* sr = student_logits + r * cols;
        const float* tr = teacher_probs + r * cols;
        for (std::size_t c = 0; c < cols; ++c) {
            if (!std::isfinite(sr[c]) || !std::isfinite(tr[c]) || tr[c] < 0.0f) {
                if (error) *error = "attention_kl_loss_grad: invalid attention value";
                return false;
            }
        }
        if (!softmax_row(sr, cols, temperature, probs.data(), error)) return false;
        double kl = 0.0;
        // Teacher probabilities may not sum exactly to 1: normalize defensively
        // while tracking the raw mass so zero-mass rows skip.
        double mass = 0.0;
        for (std::size_t c = 0; c < cols; ++c) mass += tr[c];
        if (mass <= 0.0) continue;
        for (std::size_t c = 0; c < cols; ++c) {
            double pti = static_cast<double>(tr[c]) / mass;
            if (pti > 0.0) {
                kl += pti * (std::log(pti) -
                             std::log(std::max(static_cast<double>(probs[c]), 1.0e-300)));
            }
        }
        if (kl < 0.0 && kl > -1.0e-7) kl = 0.0;
        loss_sum += t * t * kl;
        if (grad_logits) {
            float* g = grad_logits + r * cols;
            const float t32 = static_cast<float>(temperature);
            for (std::size_t c = 0; c < cols; ++c) {
                double pti = static_cast<double>(tr[c]) / mass;
                float gc = t32 * (probs[c] - static_cast<float>(pti)) * inv_valid;
                if (accumulate) {
                    g[c] += gc;
                } else {
                    g[c] = gc;
                }
            }
        }
    }
    if (mean_loss) *mean_loss = loss_sum / static_cast<double>(valid);
    if (used_rows) *used_rows = valid;
    return true;
}

}  // namespace qwan::train::distill
