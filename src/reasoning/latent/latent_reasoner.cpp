#include "latent_reasoner.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <utility>

#include "latent_hooks.hpp"

namespace qwan {
namespace reasoning {
namespace latent {

uint64_t fnv1a_bytes(const void* data, size_t bytes, uint64_t seed) {
    const uint8_t* p = static_cast<const uint8_t*>(data);
    uint64_t h = seed;
    for (size_t i = 0; i < bytes; ++i) {
        h ^= static_cast<uint64_t>(p[i]);
        h *= 0x100000001b3ull;
    }
    return h;
}

namespace {

void add_sat(uint64_t& target, uint64_t value) {
    target = AccountingStats::sat_add(target, value);
}

void mix_u32(uint64_t& h, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        h ^= static_cast<uint64_t>((v >> (i * 8)) & 0xFFu);
        h *= 0x100000001b3ull;
    }
}

void mix_u64(uint64_t& h, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        h ^= static_cast<uint64_t>((v >> (i * 8)) & 0xFFull);
        h *= 0x100000001b3ull;
    }
}

void mix_f32(uint64_t& h, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    mix_u32(h, bits);
}

uint64_t weights_fingerprint(const LatentWeights& w) {
    uint64_t h = 0xcbf29ce484222325ull;
    auto mix_matrix = [&h](const Matrix& m) {
        mix_u32(h, m.rows);
        mix_u32(h, m.cols);
        for (float v : m.data) mix_f32(h, v);
    };
    auto mix_vec = [&h](const std::vector<float>& v) {
        mix_u64(h, static_cast<uint64_t>(v.size()));
        for (float x : v) mix_f32(h, x);
    };
    mix_matrix(w.init_proj);
    mix_vec(w.init_bias);
    mix_u64(h, static_cast<uint64_t>(w.blocks.size()));
    for (const auto& b : w.blocks) {
        mix_matrix(b.wq);
        mix_matrix(b.wk);
        mix_matrix(b.wv);
        mix_matrix(b.wo);
        mix_matrix(b.w1);
        mix_matrix(b.w2);
    }
    mix_matrix(w.readout_proj);
    mix_vec(w.readout_bias);
    mix_vec(w.halting.w);
    mix_f32(h, w.halting.bias);
    return h;
}

struct Rng {
    uint64_t state = 0;
    explicit Rng(uint64_t seed) : state(seed) {}
    uint64_t next_u64() {
        state += 0x9e3779b97f4a7c15ull;
        uint64_t z = state;
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ull;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebull;
        return z ^ (z >> 31);
    }
    float uniform_signed() {
        const uint64_t v = next_u64() >> 40;  // 24 bits
        const float u = static_cast<float>(v) * (1.0f / 16777216.0f);
        return u * 2.0f - 1.0f;
    }
};

bool all_finite(const std::vector<float>& v) {
    for (float x : v) {
        if (!std::isfinite(x)) return false;
    }
    return true;
}

bool matrix_valid_shape(const Matrix& m, uint32_t rows, uint32_t cols) {
    return m.rows == rows && m.cols == cols && m.valid() && all_finite(m.data);
}

void matvec(const float* x, const Matrix& w, float* y) {
    const uint32_t rows = w.rows;
    const uint32_t cols = w.cols;
    const float* data = w.data.data();
    for (uint32_t r = 0; r < rows; ++r) {
        const float* row = data + static_cast<size_t>(r) * cols;
        float sum = 0.0f;
        for (uint32_t c = 0; c < cols; ++c) {
            sum += x[c] * row[c];
        }
        y[r] = sum;
    }
}

struct EngineDims {
    uint32_t dim = 0;
    uint32_t slots = 0;
    uint32_t heads = 0;
    uint32_t head_dim = 0;
    uint32_t hidden = 0;
    float rms_eps = 1e-5f;
    float step_size = 1.0f;
};

struct BlockScratch {
    std::vector<float> xn;       // [slots, dim]
    std::vector<float> q;        // [slots, dim]
    std::vector<float> k;        // [slots, dim]
    std::vector<float> v;        // [slots, dim]
    std::vector<float> attn;     // [slots, dim]
    std::vector<float> proj;     // [slots, dim]
    std::vector<float> up;       // [slots, hidden]
    std::vector<float> mid;      // [slots, hidden]
    std::vector<float> down;     // [slots, dim]
    std::vector<float> probs;    // [slots]

    void resize(const EngineDims& ed) {
        const size_t sd = static_cast<size_t>(ed.slots) * ed.dim;
        const size_t sh = static_cast<size_t>(ed.slots) * ed.hidden;
        xn.resize(sd);
        q.resize(sd);
        k.resize(sd);
        v.resize(sd);
        attn.resize(sd);
        proj.resize(sd);
        up.resize(sh);
        mid.resize(sh);
        down.resize(sd);
        probs.resize(ed.slots);
    }
};

void rmsnorm(const float* x, float* y, uint32_t dim, float eps) {
    double sum_sq = 0.0;
    for (uint32_t i = 0; i < dim; ++i) {
        const double v = static_cast<double>(x[i]);
        sum_sq += v * v;
    }
    const float inv = 1.0f / std::sqrt(static_cast<float>(sum_sq / dim) + eps);
    for (uint32_t i = 0; i < dim; ++i) y[i] = x[i] * inv;
}

float silu(float x) {
    return x / (1.0f + std::exp(-x));
}

void apply_block(const RecurrentBlockWeights& bw, const EngineDims& ed,
                 LatentState& state, BlockScratch& sc,
                 AccountingStats& acct) {
    const uint32_t D = ed.dim;
    const uint32_t S = ed.slots;
    const uint32_t H = ed.heads;
    const uint32_t HD = ed.head_dim;
    const uint32_t F = ed.hidden;

    // Weight traffic and matmul accounting for this block.
    const uint64_t block_macs =
        static_cast<uint64_t>(4) * D * D * S +                       // q,k,v,o
        static_cast<uint64_t>(2) * S * S * D +                       // QK + AV
        static_cast<uint64_t>(2) * F * D * S;                        // FFN
    add_sat(acct.matmul_macs, block_macs);
    const uint64_t weight_floats =
        static_cast<uint64_t>(4) * D * D + static_cast<uint64_t>(2) * F * D;
    add_sat(acct.latent_weight_bytes_read, weight_floats * sizeof(float));
    // Logical state traffic per block: 4 reads (two norms, two residual
    // reads) and 2 writes (two residual updates). Transient scratch excluded.
    const uint64_t state_bytes = static_cast<uint64_t>(S) * D * sizeof(float);
    add_sat(acct.latent_state_bytes_read, 4 * state_bytes);
    add_sat(acct.latent_state_bytes_written, 2 * state_bytes);
    add_sat(acct.elementwise_flops,
            static_cast<uint64_t>(3) * D * S +  // attention rmsnorm
                static_cast<uint64_t>(5) * H * S * S +  // softmax
                static_cast<uint64_t>(2) * D * S +  // attention residual
                static_cast<uint64_t>(3) * D * S +  // ffn rmsnorm
                static_cast<uint64_t>(4) * F * S +  // silu
                static_cast<uint64_t>(2) * D * S);  // ffn residual

    // 1. Pre-norm.
    for (uint32_t s = 0; s < S; ++s) {
        rmsnorm(state.slot(s), sc.xn.data() + static_cast<size_t>(s) * D, D,
                ed.rms_eps);
    }

    // 2. Q/K/V projections.
    for (uint32_t s = 0; s < S; ++s) {
        const float* x = sc.xn.data() + static_cast<size_t>(s) * D;
        matvec(x, bw.wq, sc.q.data() + static_cast<size_t>(s) * D);
        matvec(x, bw.wk, sc.k.data() + static_cast<size_t>(s) * D);
        matvec(x, bw.wv, sc.v.data() + static_cast<size_t>(s) * D);
    }

    // 3. Multi-head self-attention over latent slots.
    std::fill(sc.attn.begin(), sc.attn.end(), 0.0f);
    const float scale = 1.0f / std::sqrt(static_cast<float>(HD));
    for (uint32_t h = 0; h < H; ++h) {
        const uint32_t offset = h * HD;
        for (uint32_t i = 0; i < S; ++i) {
            const float* qi = sc.q.data() + static_cast<size_t>(i) * D + offset;
            float max_logit = -std::numeric_limits<float>::infinity();
            for (uint32_t j = 0; j < S; ++j) {
                const float* kj =
                    sc.k.data() + static_cast<size_t>(j) * D + offset;
                float dot = 0.0f;
                for (uint32_t d = 0; d < HD; ++d) dot += qi[d] * kj[d];
                const float logit = dot * scale;
                sc.probs[j] = logit;
                if (logit > max_logit) max_logit = logit;
            }
            float sum = 0.0f;
            for (uint32_t j = 0; j < S; ++j) {
                const float e = std::exp(sc.probs[j] - max_logit);
                sc.probs[j] = e;
                sum += e;
            }
            const float inv_sum = sum > 0.0f ? 1.0f / sum : 0.0f;
            float* out = sc.attn.data() + static_cast<size_t>(i) * D + offset;
            for (uint32_t j = 0; j < S; ++j) {
                const float p = sc.probs[j] * inv_sum;
                const float* vj =
                    sc.v.data() + static_cast<size_t>(j) * D + offset;
                for (uint32_t d = 0; d < HD; ++d) out[d] += p * vj[d];
            }
        }
    }

    // 4. Output projection + residual.
    for (uint32_t s = 0; s < S; ++s) {
        const float* a = sc.attn.data() + static_cast<size_t>(s) * D;
        float* p = sc.proj.data() + static_cast<size_t>(s) * D;
        matvec(a, bw.wo, p);
        float* hs = state.slot(s);
        for (uint32_t d = 0; d < D; ++d) hs[d] += ed.step_size * p[d];
    }

    // 5. FFN pre-norm, SiLU, down projection + residual.
    for (uint32_t s = 0; s < S; ++s) {
        rmsnorm(state.slot(s), sc.xn.data() + static_cast<size_t>(s) * D, D,
                ed.rms_eps);
        const float* x = sc.xn.data() + static_cast<size_t>(s) * D;
        float* up = sc.up.data() + static_cast<size_t>(s) * F;
        float* mid = sc.mid.data() + static_cast<size_t>(s) * F;
        float* down = sc.down.data() + static_cast<size_t>(s) * D;
        matvec(x, bw.w1, up);
        for (uint32_t f = 0; f < F; ++f) mid[f] = silu(up[f]);
        matvec(mid, bw.w2, down);
        float* hs = state.slot(s);
        for (uint32_t d = 0; d < D; ++d) hs[d] += ed.step_size * down[d];
    }
}

void add_hook_accounting(AccountingStats& acct, const HookAccounting& h) {
    add_sat(acct.hook_bytes_read, h.bytes_read);
    add_sat(acct.hook_bytes_written, h.bytes_written);
    add_sat(acct.hook_macs, h.macs);
    add_sat(acct.hook_flops, h.flops);
}

void add_hook_totals(HookAccounting& total, const HookAccounting& h) {
    add_sat(total.bytes_read, h.bytes_read);
    add_sat(total.bytes_written, h.bytes_written);
    add_sat(total.macs, h.macs);
    add_sat(total.flops, h.flops);
}

void finalize_accounting(const LatentConfig& cfg, AccountingStats& acct,
                         uint32_t baseline_steps) {
    acct.token_space_baseline_steps = baseline_steps;
    acct.tokens_emitted = 0;
    acct.token_space_tokens =
        AccountingStats::sat_mul(baseline_steps,
                                 cfg.token_model.tokens_per_thought_step);
    const uint64_t per_token = AccountingStats::sat_add(
        cfg.token_model.weight_bytes_per_token,
        cfg.token_model.kv_bytes_per_token);
    uint64_t baseline = AccountingStats::sat_mul(acct.token_space_tokens, per_token);
    baseline = AccountingStats::sat_add(
        baseline,
        AccountingStats::sat_mul(baseline_steps,
                                 cfg.token_model.fixed_bytes_per_step));
    acct.token_space_bytes = baseline;
    const uint64_t latent = acct.latent_bytes();
    acct.bytes_saved = baseline > latent ? baseline - latent : 0;
    if (baseline > 0) {
        acct.bandwidth_ratio =
            static_cast<float>(static_cast<double>(latent) /
                               static_cast<double>(baseline));
    } else {
        acct.bandwidth_ratio = 0.0f;
    }
}

void fill_thought(ThoughtState& thought, const LatentConfig& cfg,
                  uint64_t query_hash, uint64_t fingerprint, uint32_t steps,
                  HaltReason halt, float difficulty, float last_delta,
                  const LatentState& state, const std::vector<float>& readout) {
    thought.query_hash = query_hash;
    thought.config_hash = fingerprint;
    thought.dim = cfg.dim;
    thought.slots = cfg.slots;
    thought.steps = steps;
    thought.halt_reason = halt;
    thought.difficulty = difficulty;
    thought.last_delta = last_delta;
    thought.latent = state.data;
    thought.readout = readout;
}

}  // namespace

LatentReasoner::LatentReasoner() : cache_(cfg_.cache) {}

LatentReasoner::LatentReasoner(const LatentConfig& cfg) : cache_(cfg.cache) {
    init_status_ = initialize(cfg);
}

Status LatentReasoner::validate_config(const LatentConfig& cfg) const {
    if (cfg.dim == 0 || cfg.slots == 0) return Status::InvalidArgument;
    if (cfg.heads == 0 || cfg.dim % cfg.heads != 0) return Status::InvalidArgument;
    const uint32_t hidden = resolved_hidden_dim(cfg);
    const uint32_t readout = resolved_readout_dim(cfg);
    if (hidden == 0 || readout == 0) return Status::InvalidArgument;
    if (cfg.recurrent_blocks == 0) return Status::InvalidArgument;
    if (!std::isfinite(cfg.step_size) || cfg.step_size <= 0.0f)
        return Status::InvalidArgument;
    if (!std::isfinite(cfg.rms_eps) || cfg.rms_eps <= 0.0f)
        return Status::InvalidArgument;
    if (cfg.readout_mode != ReadoutMode::MeanPool &&
        cfg.readout_mode != ReadoutMode::LastSlot &&
        cfg.readout_mode != ReadoutMode::FirstSlot) {
        return Status::InvalidArgument;
    }
    const HaltingConfig& h = cfg.halting;
    if (!std::isfinite(h.fast_path_threshold) ||
        !std::isfinite(h.difficulty_scale) || h.difficulty_scale <= 0.0f ||
        !std::isfinite(h.halt_threshold) || !std::isfinite(h.convergence_eps) ||
        h.convergence_eps < 0.0f) {
        return Status::InvalidArgument;
    }
    if (!std::isfinite(cfg.cache.similarity_threshold) ||
        cfg.cache.similarity_threshold < -1.0f ||
        cfg.cache.similarity_threshold > 1.0f) {
        return Status::InvalidArgument;
    }
    return Status::Ok;
}

Status LatentReasoner::prepare_weights(const LatentConfig& cfg,
                                       const LatentWeights& in,
                                       LatentWeights& out) const {
    const uint32_t D = cfg.dim;
    const uint32_t F = resolved_hidden_dim(cfg);
    const uint32_t R = resolved_readout_dim(cfg);

    out = in;

    if (!out.init_proj.empty()) {
        if (out.init_proj.rows != D || out.init_proj.cols == 0 ||
            !out.init_proj.valid() || !all_finite(out.init_proj.data)) {
            return Status::ShapeMismatch;
        }
    }
    if (!out.init_bias.empty()) {
        if (out.init_bias.size() != D || !all_finite(out.init_bias))
            return Status::ShapeMismatch;
    }

    if (!out.readout_proj.empty()) {
        if (out.readout_proj.rows != R || out.readout_proj.cols != D ||
            !out.readout_proj.valid() || !all_finite(out.readout_proj.data)) {
            return Status::ShapeMismatch;
        }
    } else if (R != D) {
        return Status::ShapeMismatch;
    }
    if (!out.readout_bias.empty()) {
        if (out.readout_bias.size() != R || !all_finite(out.readout_bias))
            return Status::ShapeMismatch;
    }

    if (!out.halting.w.empty()) {
        if (out.halting.w.size() != D || !all_finite(out.halting.w))
            return Status::ShapeMismatch;
    }
    if (!std::isfinite(out.halting.bias)) return Status::InvalidArgument;

    if (out.blocks.size() < cfg.recurrent_blocks) {
        if (!out.blocks.empty()) return Status::ShapeMismatch;
        Rng rng(cfg.seed);
        auto make_matrix = [&rng](uint32_t rows, uint32_t cols) {
            Matrix m;
            m.rows = rows;
            m.cols = cols;
            m.data.resize(static_cast<size_t>(rows) * cols);
            const float scale = 1.0f / std::sqrt(static_cast<float>(cols));
            for (float& v : m.data) v = rng.uniform_signed() * scale;
            return m;
        };
        out.blocks.resize(cfg.recurrent_blocks);
        for (uint32_t b = 0; b < cfg.recurrent_blocks; ++b) {
            RecurrentBlockWeights& bw = out.blocks[b];
            bw.wq = make_matrix(D, D);
            bw.wk = make_matrix(D, D);
            bw.wv = make_matrix(D, D);
            bw.wo = make_matrix(D, D);
            bw.w1 = make_matrix(F, D);
            bw.w2 = make_matrix(D, F);
        }
    }

    for (size_t b = 0; b < out.blocks.size(); ++b) {
        const RecurrentBlockWeights& bw = out.blocks[b];
        if (!matrix_valid_shape(bw.wq, D, D) ||
            !matrix_valid_shape(bw.wk, D, D) ||
            !matrix_valid_shape(bw.wv, D, D) ||
            !matrix_valid_shape(bw.wo, D, D) ||
            !matrix_valid_shape(bw.w1, F, D) ||
            !matrix_valid_shape(bw.w2, D, F)) {
            return Status::ShapeMismatch;
        }
    }
    return Status::Ok;
}

uint64_t LatentReasoner::compute_config_fingerprint(const LatentConfig& cfg) {
    uint64_t h = 0xcbf29ce484222325ull;
    mix_u32(h, cfg.dim);
    mix_u32(h, cfg.slots);
    mix_u32(h, resolved_hidden_dim(cfg));
    mix_u32(h, cfg.heads);
    mix_u32(h, resolved_readout_dim(cfg));
    mix_u32(h, static_cast<uint32_t>(cfg.readout_mode));
    mix_u32(h, cfg.max_thought_steps);
    mix_u32(h, cfg.recurrent_blocks);
    mix_f32(h, cfg.step_size);
    mix_f32(h, cfg.rms_eps);
    mix_u64(h, cfg.seed);
    mix_u32(h, static_cast<uint32_t>(cfg.halting.enabled));
    mix_u32(h, static_cast<uint32_t>(cfg.halting.fast_path_enabled));
    mix_f32(h, cfg.halting.fast_path_threshold);
    mix_f32(h, cfg.halting.difficulty_scale);
    mix_u32(h, static_cast<uint32_t>(cfg.halting.use_halting_head));
    mix_f32(h, cfg.halting.halt_threshold);
    mix_u32(h, static_cast<uint32_t>(cfg.halting.use_convergence));
    mix_f32(h, cfg.halting.convergence_eps);
    mix_u32(h, cfg.halting.min_steps);
    return h;
}

Status LatentReasoner::initialize(const LatentConfig& cfg,
                                  const LatentWeights& weights) {
    initialized_ = false;
    init_status_ = Status::InvalidState;
    const Status vs = validate_config(cfg);
    if (vs != Status::Ok) {
        init_status_ = vs;
        return vs;
    }
    LatentWeights prepared;
    const Status ws = prepare_weights(cfg, weights, prepared);
    if (ws != Status::Ok) {
        init_status_ = ws;
        return ws;
    }
    cfg_ = cfg;
    weights_ = std::move(prepared);
    fingerprint_ = compute_config_fingerprint(cfg_) ^ (weights_fingerprint(weights_) << 1);
    cache_.clear();
    cache_.configure(cfg_.cache);
    initialized_ = true;
    init_status_ = Status::Ok;
    return Status::Ok;
}

Status LatentReasoner::set_weights(const LatentWeights& weights) {
    if (!initialized_) return Status::InvalidState;
    LatentWeights prepared;
    const Status ws = prepare_weights(cfg_, weights, prepared);
    if (ws != Status::Ok) return ws;
    weights_ = std::move(prepared);
    fingerprint_ = compute_config_fingerprint(cfg_) ^ (weights_fingerprint(weights_) << 1);
    cache_.clear();
    return Status::Ok;
}

uint64_t LatentReasoner::hash_embedding(const float* data, size_t count,
                                        uint64_t seed) {
    uint64_t h = seed;
    if (data != nullptr) {
        for (size_t i = 0; i < count; ++i) {
            uint32_t bits = 0;
            std::memcpy(&bits, &data[i], sizeof(bits));
            mix_u32(h, bits);
        }
    }
    mix_u64(h, static_cast<uint64_t>(count));
    return h;
}

Status LatentReasoner::init_state(const ReasonRequest& req, LatentState& state,
                                  AccountingStats& acct) const {
    const uint32_t D = cfg_.dim;
    const uint32_t S = cfg_.slots;
    std::vector<float> vec(D, 0.0f);

    add_sat(acct.input_embedding_bytes_read,
            static_cast<uint64_t>(req.input_dim) * sizeof(float));

    if (weights_.init_proj.empty()) {
        if (req.input_dim != D) return Status::ShapeMismatch;
        for (uint32_t i = 0; i < D; ++i) vec[i] = req.input_embedding[i];
    } else {
        matvec(req.input_embedding, weights_.init_proj, vec.data());
        add_sat(acct.matmul_macs,
                static_cast<uint64_t>(D) * weights_.init_proj.cols);
        add_sat(acct.latent_weight_bytes_read,
                static_cast<uint64_t>(weights_.init_proj.data.size()) *
                    sizeof(float));
    }

    if (!weights_.init_bias.empty()) {
        for (uint32_t i = 0; i < D; ++i) vec[i] += weights_.init_bias[i];
        add_sat(acct.elementwise_flops, D);
        add_sat(acct.latent_weight_bytes_read,
                static_cast<uint64_t>(weights_.init_bias.size()) * sizeof(float));
    }

    state.dim = D;
    state.slots = S;
    state.data.resize(static_cast<size_t>(S) * D);
    for (uint32_t s = 0; s < S; ++s) {
        std::memcpy(state.slot(s), vec.data(), static_cast<size_t>(D) * sizeof(float));
    }
    add_sat(acct.latent_state_bytes_written,
            static_cast<uint64_t>(S) * D * sizeof(float));
    return Status::Ok;
}

void LatentReasoner::pool_state(const LatentState& state,
                                std::vector<float>& out,
                                AccountingStats& acct) const {
    const uint32_t D = cfg_.dim;
    const uint32_t S = cfg_.slots;
    out.assign(D, 0.0f);
    switch (cfg_.readout_mode) {
        case ReadoutMode::FirstSlot:
            for (uint32_t d = 0; d < D; ++d) out[d] = state.slot(0)[d];
            add_sat(acct.latent_state_bytes_read,
                    static_cast<uint64_t>(D) * sizeof(float));
            break;
        case ReadoutMode::LastSlot:
            for (uint32_t d = 0; d < D; ++d) out[d] = state.slot(S - 1)[d];
            add_sat(acct.latent_state_bytes_read,
                    static_cast<uint64_t>(D) * sizeof(float));
            break;
        case ReadoutMode::MeanPool:
        default:
            for (uint32_t s = 0; s < S; ++s) {
                const float* row = state.slot(s);
                for (uint32_t d = 0; d < D; ++d) out[d] += row[d];
            }
            if (S > 1) {
                const float inv = 1.0f / static_cast<float>(S);
                for (uint32_t d = 0; d < D; ++d) out[d] *= inv;
            }
            add_sat(acct.latent_state_bytes_read,
                    static_cast<uint64_t>(S) * D * sizeof(float));
            add_sat(acct.elementwise_flops,
                    static_cast<uint64_t>(S) * D);
            break;
    }
}

float LatentReasoner::compute_difficulty(const std::vector<float>& pooled) const {
    double sum_sq = 0.0;
    for (float v : pooled) sum_sq += static_cast<double>(v) * v;
    const float norm = static_cast<float>(std::sqrt(sum_sq));
    if (!std::isfinite(norm) || norm <= 0.0f) return 0.0f;
    const float scale = cfg_.halting.difficulty_scale > 0.0f
                            ? cfg_.halting.difficulty_scale
                            : 1.0f;
    const float diff = norm / (norm + scale);
    if (diff < 0.0f) return 0.0f;
    if (diff > 1.0f) return 1.0f;
    return diff;
}

float LatentReasoner::halting_probability(const std::vector<float>& pooled,
                                          AccountingStats& acct) const {
    if (weights_.halting.w.empty() ||
        weights_.halting.w.size() != cfg_.dim) {
        return 0.0f;
    }
    float dot = 0.0f;
    for (uint32_t d = 0; d < cfg_.dim; ++d) {
        dot += weights_.halting.w[d] * pooled[d];
    }
    add_sat(acct.matmul_macs, cfg_.dim);
    add_sat(acct.elementwise_flops,
            static_cast<uint64_t>(cfg_.dim) + 4);
    add_sat(acct.latent_weight_bytes_read,
            static_cast<uint64_t>(weights_.halting.w.size()) * sizeof(float));
    const float logit = dot + weights_.halting.bias;
    return 1.0f / (1.0f + std::exp(-logit));
}

bool LatentReasoner::is_fast_path(uint8_t override_mode, float difficulty,
                                  const std::vector<float>& pooled,
                                  AccountingStats& acct) const {
    if (override_mode == 1) return true;
    if (override_mode == 2) return false;
    if (!cfg_.halting.fast_path_enabled) return false;
    if (cfg_.halting.use_halting_head && !weights_.halting.w.empty()) {
        const float p = halting_probability(pooled, acct);
        if (p >= cfg_.halting.halt_threshold) return true;
    }
    return difficulty <= cfg_.halting.fast_path_threshold;
}

Status LatentReasoner::run_readout(const LatentState& state,
                                   std::vector<float>& readout,
                                   AccountingStats& acct) const {
    const uint32_t D = cfg_.dim;
    const uint32_t R = resolved_readout_dim(cfg_);
    std::vector<float> pooled;
    pool_state(state, pooled, acct);
    readout.assign(R, 0.0f);
    if (weights_.readout_proj.empty()) {
        if (R != D) return Status::ShapeMismatch;
        for (uint32_t r = 0; r < R; ++r) readout[r] = pooled[r];
    } else {
        matvec(pooled.data(), weights_.readout_proj, readout.data());
        add_sat(acct.matmul_macs,
                static_cast<uint64_t>(R) * weights_.readout_proj.cols);
        add_sat(acct.latent_weight_bytes_read,
                static_cast<uint64_t>(weights_.readout_proj.data.size()) *
                    sizeof(float));
    }
    if (!weights_.readout_bias.empty()) {
        for (uint32_t r = 0; r < R; ++r) readout[r] += weights_.readout_bias[r];
        add_sat(acct.elementwise_flops, R);
        add_sat(acct.latent_weight_bytes_read,
                static_cast<uint64_t>(weights_.readout_bias.size()) *
                    sizeof(float));
    }
    add_sat(acct.latent_state_bytes_written,
            static_cast<uint64_t>(R) * sizeof(float));
    return Status::Ok;
}

Status LatentReasoner::reason(const ReasonRequest& req, ReasonResult& out) {
    out = ReasonResult();
    if (!initialized_) {
        out.status = Status::InvalidState;
        return Status::InvalidState;
    }
    if (req.input_embedding == nullptr || req.input_dim == 0) {
        out.status = Status::InvalidArgument;
        return Status::InvalidArgument;
    }
    if (req.fast_path_override > 2) {
        out.status = Status::InvalidArgument;
        return Status::InvalidArgument;
    }

    const uint32_t D = cfg_.dim;
    const uint32_t S = cfg_.slots;
    const uint32_t R = resolved_readout_dim(cfg_);
    const uint32_t budget =
        req.thought_budget >= 0
            ? static_cast<uint32_t>(req.thought_budget)
            : cfg_.max_thought_steps;
    const uint64_t query_hash =
        req.has_query_hash
            ? req.query_hash
            : hash_embedding(req.input_embedding, req.input_dim, cfg_.seed);

    HookQueryInfo hook_info;
    hook_info.query_hash = query_hash;
    hook_info.input_dim = req.input_dim;
    hook_info.dim = D;
    hook_info.slots = S;
    hook_info.readout_dim = R;
    hook_info.thought_budget = budget;

    AccountingStats acct;
    acct.budget_steps = budget;
    out.thought_budget = budget;

    // 1. Internal thought cache (hash + embedding similarity).
    if (req.allow_cache && cfg_.use_thought_cache && cfg_.cache.enabled) {
        ThoughtCacheEntry entry;
        CacheLookupInfo cinfo;
        if (cache_.lookup(query_hash, fingerprint_, req.input_embedding,
                          req.input_dim, entry, &cinfo)) {
            add_sat(acct.cache_lookup_bytes, cinfo.bytes_compared);
            add_sat(acct.cache_lookup_macs, cinfo.macs);
            add_sat(acct.input_embedding_bytes_read,
                    static_cast<uint64_t>(req.input_dim) * sizeof(float));
            if (entry.dim != D || entry.slots != S ||
                entry.latent.size() != static_cast<size_t>(D) * S ||
                entry.readout.size() != R) {
                // Defensive: ignore incompatible cache payload.
            } else {
                add_sat(acct.cache_lookup_bytes,
                        static_cast<uint64_t>(entry.latent.size() +
                                              entry.readout.size()) *
                            sizeof(float));
                out.final_state.dim = D;
                out.final_state.slots = S;
                out.final_state.data = entry.latent;
                out.readout = entry.readout;
                out.steps_executed = 0;
                out.halt_reason = HaltReason::CacheHit;
                out.difficulty = entry.difficulty;
                out.last_delta = 0.0f;
                out.cache_hit = true;
                out.fast_path = false;
                acct.cache_hit = true;
                acct.thought_steps = 0;
                acct.budget_unused = budget;
                fill_thought(out.thought, cfg_, query_hash, fingerprint_, 0,
                             HaltReason::CacheHit, out.difficulty, 0.0f,
                             out.final_state, out.readout);
                finalize_accounting(cfg_, acct, entry.steps);
                out.accounting = acct;
                out.status = Status::Ok;
                return Status::Ok;
            }
        } else {
            add_sat(acct.cache_lookup_bytes, cinfo.bytes_compared);
            add_sat(acct.cache_lookup_macs, cinfo.macs);
        }
    }

    // 2. External trace cache hook.
    if (req.allow_cache && cfg_.use_trace_cache && tc_hook_ != nullptr) {
        HookAccounting hacct;
        TraceRecord rec;
        bool found = false;
        const Status hs = tc_hook_->lookup(hook_info, rec, found, hacct);
        add_hook_accounting(acct, hacct);
        if (hs != Status::Ok) {
            out.status = Status::HookError;
            return Status::HookError;
        }
        if (found && rec.dim == D && rec.slots == S &&
            rec.latent.size() == static_cast<size_t>(D) * S &&
            rec.readout.size() == R) {
            add_sat(acct.input_embedding_bytes_read,
                    static_cast<uint64_t>(req.input_dim) * sizeof(float));
            out.final_state.dim = D;
            out.final_state.slots = S;
            out.final_state.data = rec.latent;
            out.readout = rec.readout;
            out.steps_executed = 0;
            out.halt_reason = HaltReason::TraceCacheHit;
            out.difficulty = rec.difficulty;
            out.last_delta = 0.0f;
            out.trace_cache_hit = true;
            out.fast_path = false;
            acct.trace_cache_hit = true;
            acct.thought_steps = 0;
            acct.budget_unused = budget;
            fill_thought(out.thought, cfg_, query_hash, fingerprint_, 0,
                         HaltReason::TraceCacheHit, out.difficulty, 0.0f,
                         out.final_state, out.readout);
            finalize_accounting(cfg_, acct, rec.steps);
            out.accounting = acct;
            out.status = Status::Ok;
            return Status::Ok;
        }
    }

    // 3. Latent state init.
    LatentState state;
    Status st = init_state(req, state, acct);
    if (st != Status::Ok) {
        out.status = st;
        return st;
    }

    std::vector<float> pooled;
    pool_state(state, pooled, acct);
    const float difficulty = compute_difficulty(pooled);
    const bool fast = is_fast_path(req.fast_path_override, difficulty, pooled, acct);

    uint32_t steps_executed = 0;
    float last_delta = 0.0f;
    HaltReason halt = HaltReason::None;

    if (fast) {
        halt = HaltReason::FastPath;
    } else if (budget == 0) {
        halt = HaltReason::StepBudget;
    } else {
        const EngineDims ed{D, S, cfg_.heads, D / cfg_.heads,
                            resolved_hidden_dim(cfg_), cfg_.rms_eps,
                            cfg_.step_size};
        BlockScratch scratch;
        scratch.resize(ed);

        bool hook_begun = false;
        HookAccounting hook_total;
        if (fw_hook_ != nullptr) {
            HookAccounting hacct;
            const Status hs = fw_hook_->begin_query(hook_info, hacct);
            add_hook_accounting(acct, hacct);
            add_hook_totals(hook_total, hacct);
            if (hs != Status::Ok) {
                out.status = Status::HookError;
                return Status::HookError;
            }
            hook_begun = true;
        }

        for (uint32_t step = 1; step <= budget; ++step) {
            if (req.cancel_fn != nullptr && req.cancel_fn(req.cancel_ctx)) {
                halt = HaltReason::Cancelled;
                break;
            }

            HookStepInfo step_info;
            step_info.query_hash = query_hash;
            step_info.step = step;
            step_info.max_steps = budget;
            step_info.block_index = 0;
            step_info.blocks_per_step = cfg_.recurrent_blocks;
            step_info.dim = D;
            step_info.slots = S;

            if (fw_hook_ != nullptr) {
                HookAccounting hacct;
                const Status hs =
                    fw_hook_->before_step(state, step_info, hacct);
                add_hook_accounting(acct, hacct);
                add_hook_totals(hook_total, hacct);
                if (hs != Status::Ok) {
                    if (hook_begun) fw_hook_->end_query(hook_info, hook_total);
                    out.status = Status::HookError;
                    return Status::HookError;
                }
            }

            const std::vector<float> prev = state.data;
            for (uint32_t b = 0; b < cfg_.recurrent_blocks; ++b) {
                apply_block(weights_.blocks[b], ed, state, scratch, acct);
            }

            double diff_sq = 0.0;
            double norm_sq = 0.0;
            for (size_t i = 0; i < state.data.size(); ++i) {
                const double d = static_cast<double>(state.data[i] - prev[i]);
                const double p = static_cast<double>(prev[i]);
                diff_sq += d * d;
                norm_sq += p * p;
            }
            last_delta = static_cast<float>(
                std::sqrt(diff_sq) / (std::sqrt(norm_sq) + 1e-6));
            ++steps_executed;

            if (fw_hook_ != nullptr) {
                HookAccounting hacct;
                const Status hs =
                    fw_hook_->after_step(state, step_info, hacct);
                add_hook_accounting(acct, hacct);
                add_hook_totals(hook_total, hacct);
                if (hs != Status::Ok) {
                    if (hook_begun) fw_hook_->end_query(hook_info, hook_total);
                    out.status = Status::HookError;
                    return Status::HookError;
                }
            }

            if (cfg_.halting.enabled &&
                steps_executed >= cfg_.halting.min_steps) {
                ++acct.halting_checks;
                if (cfg_.halting.use_convergence &&
                    last_delta <= cfg_.halting.convergence_eps) {
                    halt = HaltReason::Converged;
                    break;
                }
                if (cfg_.halting.use_halting_head &&
                    !weights_.halting.w.empty()) {
                    pool_state(state, pooled, acct);
                    const float p = halting_probability(pooled, acct);
                    if (p >= cfg_.halting.halt_threshold) {
                        halt = HaltReason::HaltingHead;
                        break;
                    }
                }
            }
            if (step == budget) halt = HaltReason::StepBudget;
        }

        if (fw_hook_ != nullptr && hook_begun) {
            fw_hook_->end_query(hook_info, hook_total);
        }
    }

    // 4. Readout.
    std::vector<float> readout;
    st = run_readout(state, readout, acct);
    if (st != Status::Ok) {
        out.status = st;
        return st;
    }

    out.final_state = state;
    out.readout = readout;
    out.steps_executed = steps_executed;
    out.halt_reason = halt;
    out.difficulty = difficulty;
    out.last_delta = last_delta;
    out.cache_hit = false;
    out.trace_cache_hit = false;
    out.fast_path = fast;

    acct.thought_steps = steps_executed;
    acct.budget_steps = budget;
    acct.budget_unused = budget > steps_executed ? budget - steps_executed : 0;
    acct.fast_path = fast;

    fill_thought(out.thought, cfg_, query_hash, fingerprint_, steps_executed,
                 halt, difficulty, last_delta, state, readout);

    // 5. Store in thought cache (computed results only).
    if (req.allow_cache && cfg_.use_thought_cache && cfg_.cache.enabled) {
        ThoughtCacheEntry ce;
        ce.query_hash = query_hash;
        ce.config_hash = fingerprint_;
        ce.embedding.assign(req.input_embedding,
                            req.input_embedding + req.input_dim);
        ce.embedding_dim = req.input_dim;
        ce.latent = state.data;
        ce.readout = readout;
        ce.slots = S;
        ce.dim = D;
        ce.steps = steps_executed;
        ce.halt_reason = halt;
        ce.difficulty = difficulty;
        cache_.insert(ce);
    }

    // 6. Store in external trace cache hook.
    if (req.allow_cache && cfg_.use_trace_cache && tc_hook_ != nullptr) {
        TraceRecord rec;
        rec.query_hash = query_hash;
        rec.dim = D;
        rec.slots = S;
        rec.input_embedding.assign(req.input_embedding,
                                   req.input_embedding + req.input_dim);
        rec.latent = state.data;
        rec.readout = readout;
        rec.steps = steps_executed;
        rec.halt_reason = halt;
        rec.difficulty = difficulty;
        HookAccounting hacct;
        const Status hs = tc_hook_->store(rec, hacct);
        add_hook_accounting(acct, hacct);
        if (hs != Status::Ok) {
            out.accounting = acct;
            out.status = Status::HookError;
            return Status::HookError;
        }
    }

    finalize_accounting(cfg_, acct, steps_executed);
    out.accounting = acct;
    out.status = Status::Ok;
    return Status::Ok;
}

}  // namespace latent
}  // namespace reasoning
}  // namespace qwan
