#include "fast_model.hpp"

#include "../self_supervised.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <exception>
#include <limits>

namespace qwan::train::onepass {

namespace {

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

}  // namespace

bool validate_fast_model_config(const FastModelConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.vocab_size == 0) {
        return fail("onepass: model vocab_size must be >= 1");
    }
    if (cfg.embedding_dim == 0) {
        return fail("onepass: embedding_dim must be >= 1");
    }
    if (!finite_f(cfg.init_std) || cfg.init_std < 0.0f) {
        return fail("onepass: init_std must be finite and >= 0");
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool FastWeightModel::initialize(const FastModelConfig& cfg, std::string* error) {
    if (!validate_fast_model_config(cfg, error)) {
        return false;
    }
    cfg_ = cfg;
    const std::size_t vocab = static_cast<std::size_t>(cfg_.vocab_size);
    const std::size_t dim = static_cast<std::size_t>(cfg_.embedding_dim);
    params_.clear();
    params_.reserve(3);
    params_.emplace_back("onepass.embed", vocab * dim);
    params_.emplace_back("onepass.proj", dim * vocab);
    params_.emplace_back("onepass.bias", vocab);

    SplitMix64 rng(cfg_.init_seed);
    for (std::size_t i = 0; i < vocab * dim; ++i) {
        params_[0].values[i] = rng.next_gaussian() * cfg_.init_std;
    }
    for (std::size_t i = 0; i < dim * vocab; ++i) {
        params_[1].values[i] = rng.next_gaussian() * cfg_.init_std;
    }
    for (std::size_t i = 0; i < vocab; ++i) {
        params_[2].values[i] = 0.0f;
    }
    initialized_ = true;
    if (error) {
        error->clear();
    }
    return true;
}

void FastWeightModel::zero_grads() {
    for (Parameter& p : params_) {
        p.zero_grad();
    }
}

bool FastWeightModel::check_context_rows(const std::vector<PredictionRow>& rows,
                                         std::string* error) const {
    if (!initialized_) {
        if (error) *error = "onepass: model is not initialized";
        return false;
    }
    const std::size_t vocab = static_cast<std::size_t>(cfg_.vocab_size);
    for (const PredictionRow& row : rows) {
        if (row.target < 0 || static_cast<std::size_t>(row.target) >= vocab) {
            if (error) *error = "onepass: prediction row target out of vocab range";
            return false;
        }
    }
    if (error) error->clear();
    return true;
}

bool FastWeightModel::forward_logits(const std::vector<PredictionRow>& rows,
                                     std::vector<float>& logits, std::string* error) const {
    if (!initialized_) {
        if (error) *error = "onepass: model is not initialized";
        return false;
    }
    const std::size_t vocab = static_cast<std::size_t>(cfg_.vocab_size);
    const std::size_t dim = static_cast<std::size_t>(cfg_.embedding_dim);
    const std::size_t n = rows.size();
    logits.assign(n * vocab, 0.0f);
    if (n == 0) {
        if (error) error->clear();
        return true;
    }
    const std::vector<float>& embed = params_[0].values;
    const std::vector<float>& proj = params_[1].values;
    const std::vector<float>& bias = params_[2].values;
    std::vector<double> h(dim, 0.0);
    for (std::size_t r = 0; r < n; ++r) {
        std::fill(h.begin(), h.end(), 0.0);
        std::size_t count = 0;
        for (int32_t tok : rows[r].context) {
            if (tok < 0 || static_cast<std::size_t>(tok) >= vocab) {
                continue;
            }
            const float* e = embed.data() + static_cast<std::size_t>(tok) * dim;
            for (std::size_t j = 0; j < dim; ++j) {
                h[j] += static_cast<double>(e[j]);
            }
            ++count;
        }
        if (count > 0) {
            const double inv = 1.0 / static_cast<double>(count);
            for (std::size_t j = 0; j < dim; ++j) {
                h[j] *= inv;
            }
        }
        float* out = logits.data() + r * vocab;
        for (std::size_t v = 0; v < vocab; ++v) {
            double val = static_cast<double>(bias[v]);
            for (std::size_t j = 0; j < dim; ++j) {
                val += h[j] * static_cast<double>(proj[j * vocab + v]);
            }
            out[v] = static_cast<float>(val);
        }
    }
    if (error) error->clear();
    return true;
}

bool FastWeightModel::loss_and_grad(const std::vector<PredictionRow>& rows, bool accumulate_grads,
                                    double* out_loss, uint64_t* out_valid_rows,
                                    std::string* error) {
    if (out_loss) *out_loss = 0.0;
    if (out_valid_rows) *out_valid_rows = 0;
    if (!check_context_rows(rows, error)) {
        return false;
    }
    if (!accumulate_grads) {
        zero_grads();
    }
    const std::size_t vocab = static_cast<std::size_t>(cfg_.vocab_size);
    const std::size_t dim = static_cast<std::size_t>(cfg_.embedding_dim);
    const std::size_t n = rows.size();
    if (n == 0) {
        if (error) error->clear();
        return true;
    }
    const std::vector<float>& embed = params_[0].values;
    const std::vector<float>& proj = params_[1].values;
    const std::vector<float>& bias = params_[2].values;
    std::vector<float>& grad_embed = params_[0].grad;
    std::vector<float>& grad_proj = params_[1].grad;
    std::vector<float>& grad_bias = params_[2].grad;
    if (grad_embed.size() != embed.size() || grad_proj.size() != proj.size() ||
        grad_bias.size() != bias.size()) {
        if (error) *error = "onepass: model gradient buffer size mismatch";
        return false;
    }

    // Hidden activations per row plus logits for cross-entropy.
    std::vector<double> hidden(n * dim, 0.0);
    std::vector<float> logits(n * vocab, 0.0f);
    std::vector<int32_t> labels(n, -1);
    for (std::size_t r = 0; r < n; ++r) {
        double* h = hidden.data() + r * dim;
        std::size_t count = 0;
        for (int32_t tok : rows[r].context) {
            if (tok < 0 || static_cast<std::size_t>(tok) >= vocab) {
                continue;
            }
            const float* e = embed.data() + static_cast<std::size_t>(tok) * dim;
            for (std::size_t j = 0; j < dim; ++j) {
                h[j] += static_cast<double>(e[j]);
            }
            ++count;
        }
        if (count > 0) {
            const double inv = 1.0 / static_cast<double>(count);
            for (std::size_t j = 0; j < dim; ++j) {
                h[j] *= inv;
            }
        }
        float* out = logits.data() + r * vocab;
        for (std::size_t v = 0; v < vocab; ++v) {
            double val = static_cast<double>(bias[v]);
            for (std::size_t j = 0; j < dim; ++j) {
                val += h[j] * static_cast<double>(proj[j * vocab + v]);
            }
            out[v] = static_cast<float>(val);
        }
        labels[r] = rows[r].target;
    }

    std::vector<float> grad_logits(n * vocab, 0.0f);
    CrossEntropyResult ce;
    try {
        ce = cross_entropy_loss_grad(logits.data(), n, vocab, labels.data(), -1,
                                     grad_logits.data(), false);
    } catch (const std::exception& ex) {
        if (error) *error = std::string("onepass: cross entropy failed: ") + ex.what();
        return false;
    }
    if (!std::isfinite(ce.loss)) {
        if (error) *error = "onepass: non-finite training loss";
        return false;
    }
    if (out_loss) *out_loss = ce.loss;
    if (out_valid_rows) *out_valid_rows = ce.valid_tokens;
    if (ce.valid_tokens == 0) {
        if (error) error->clear();
        return true;
    }

    std::vector<double> dh(dim, 0.0);
    for (std::size_t r = 0; r < n; ++r) {
        const float* dl = grad_logits.data() + r * vocab;
        const double* h = hidden.data() + r * dim;
        std::fill(dh.begin(), dh.end(), 0.0);
        for (std::size_t j = 0; j < dim; ++j) {
            const float* prow = proj.data() + j * vocab;
            float* gprow = grad_proj.data() + j * vocab;
            double acc = 0.0;
            const double hj = h[j];
            for (std::size_t v = 0; v < vocab; ++v) {
                const double g = static_cast<double>(dl[v]);
                acc += static_cast<double>(prow[v]) * g;
                gprow[v] = static_cast<float>(static_cast<double>(gprow[v]) + hj * g);
            }
            dh[j] = acc;
        }
        for (std::size_t v = 0; v < vocab; ++v) {
            grad_bias[v] = static_cast<float>(static_cast<double>(grad_bias[v]) +
                                              static_cast<double>(dl[v]));
        }
        std::size_t count = 0;
        for (int32_t tok : rows[r].context) {
            if (tok < 0 || static_cast<std::size_t>(tok) >= vocab) {
                continue;
            }
            ++count;
        }
        if (count == 0) {
            continue;
        }
        const double inv = 1.0 / static_cast<double>(count);
        for (int32_t tok : rows[r].context) {
            if (tok < 0 || static_cast<std::size_t>(tok) >= vocab) {
                continue;
            }
            float* ge = grad_embed.data() + static_cast<std::size_t>(tok) * dim;
            for (std::size_t j = 0; j < dim; ++j) {
                ge[j] = static_cast<float>(static_cast<double>(ge[j]) + dh[j] * inv);
            }
        }
    }
    if (error) error->clear();
    return true;
}

bool FastWeightModel::predict_topk(const std::vector<int32_t>& context, uint32_t k,
                                   std::vector<std::pair<int32_t, float>>& out,
                                   std::string* error) const {
    out.clear();
    if (!initialized_) {
        if (error) *error = "onepass: model is not initialized";
        return false;
    }
    const std::size_t vocab = static_cast<std::size_t>(cfg_.vocab_size);
    const std::size_t dim = static_cast<std::size_t>(cfg_.embedding_dim);
    if (vocab == 0) {
        if (error) *error = "onepass: model vocab_size is zero";
        return false;
    }
    if (k == 0) {
        if (error) error->clear();
        return true;
    }
    const std::vector<float>& embed = params_[0].values;
    const std::vector<float>& proj = params_[1].values;
    const std::vector<float>& bias = params_[2].values;
    std::vector<double> h(dim, 0.0);
    std::size_t count = 0;
    for (int32_t tok : context) {
        if (tok < 0 || static_cast<std::size_t>(tok) >= vocab) {
            continue;
        }
        const float* e = embed.data() + static_cast<std::size_t>(tok) * dim;
        for (std::size_t j = 0; j < dim; ++j) {
            h[j] += static_cast<double>(e[j]);
        }
        ++count;
    }
    if (count > 0) {
        const double inv = 1.0 / static_cast<double>(count);
        for (std::size_t j = 0; j < dim; ++j) {
            h[j] *= inv;
        }
    }
    std::vector<double> logits(vocab, 0.0);
    double max_val = -std::numeric_limits<double>::infinity();
    for (std::size_t v = 0; v < vocab; ++v) {
        double val = static_cast<double>(bias[v]);
        for (std::size_t j = 0; j < dim; ++j) {
            val += h[j] * static_cast<double>(proj[j * vocab + v]);
        }
        logits[v] = val;
        if (val > max_val) max_val = val;
    }
    double sum_exp = 0.0;
    for (std::size_t v = 0; v < vocab; ++v) {
        logits[v] = std::exp(logits[v] - max_val);
        sum_exp += logits[v];
    }
    const double inv_sum = sum_exp > 0.0 ? 1.0 / sum_exp : 0.0;
    std::vector<std::pair<double, int32_t>> scored;
    scored.reserve(vocab);
    for (std::size_t v = 0; v < vocab; ++v) {
        scored.emplace_back(logits[v] * inv_sum, static_cast<int32_t>(v));
    }
    const std::size_t take = std::min<std::size_t>(static_cast<std::size_t>(k), vocab);
    std::partial_sort(scored.begin(), scored.begin() + static_cast<std::ptrdiff_t>(take),
                      scored.end(), [](const std::pair<double, int32_t>& a,
                                       const std::pair<double, int32_t>& b) {
                          if (a.first != b.first) return a.first > b.first;
                          return a.second < b.second;
                      });
    out.reserve(take);
    for (std::size_t i = 0; i < take; ++i) {
        out.emplace_back(scored[i].second, static_cast<float>(scored[i].first));
    }
    if (error) error->clear();
    return true;
}

bool FastWeightModel::copy_values_from(const FastWeightModel& other, std::string* error) {
    if (!initialized_ || !other.initialized_) {
        if (error) *error = "onepass: cannot copy values from uninitialized model";
        return false;
    }
    if (params_.size() != other.params_.size()) {
        if (error) *error = "onepass: model parameter count mismatch";
        return false;
    }
    for (std::size_t i = 0; i < params_.size(); ++i) {
        if (params_[i].values.size() != other.params_[i].values.size()) {
            if (error) *error = "onepass: model parameter size mismatch";
            return false;
        }
    }
    for (std::size_t i = 0; i < params_.size(); ++i) {
        params_[i].values = other.params_[i].values;
    }
    if (error) error->clear();
    return true;
}

bool FastWeightModel::all_finite() const {
    for (const Parameter& p : params_) {
        for (float v : p.values) {
            if (!std::isfinite(static_cast<double>(v))) {
                return false;
            }
        }
    }
    return true;
}

}  // namespace qwan::train::onepass
