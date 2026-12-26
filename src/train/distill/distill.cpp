#include "distill.hpp"

#include "sampling.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <sstream>

namespace qwan::train::distill {

namespace {

uint64_t fnv1a_update(uint64_t h, const void* data, std::size_t n) {
    const uint8_t* p = static_cast<const uint8_t*>(data);
    for (std::size_t i = 0; i < n; ++i) {
        h ^= p[i];
        h *= 1099511628211ULL;
    }
    return h;
}

const FeatureMap* find_teacher_feature(const std::vector<FeatureMap>& teacher,
                                       uint32_t layer, uint32_t rows,
                                       uint32_t cols) {
    const FeatureMap* fallback_same_layer = nullptr;
    for (const auto& f : teacher) {
        if (f.layer_id != layer) continue;
        if (f.rows == rows && f.cols == cols) return &f;
        if (!fallback_same_layer && f.rows == rows) fallback_same_layer = &f;
    }
    return fallback_same_layer;
}

const AttentionMap* find_teacher_attention(const std::vector<AttentionMap>& teacher,
                                           uint32_t layer, uint32_t head) {
    const AttentionMap* only_for_layer = nullptr;
    uint32_t layer_matches = 0;
    for (const auto& a : teacher) {
        if (a.layer_id != layer) continue;
        ++layer_matches;
        only_for_layer = &a;
        if (a.head == head) return &a;
    }
    if (layer_matches == 1) return only_for_layer;
    return nullptr;
}

}  // namespace

Distiller::Distiller(const DistillationConfig& config, const LayerMapping& mapping,
                     StudentHooks hooks, BudgetConfig budget,
                     uint64_t active_params)
    : config_(config), mapping_(mapping), hooks_(std::move(hooks)),
      budget_(budget), active_params_(active_params) {}

std::vector<Distiller::IdMapping> Distiller::resolve_id_mapping(std::string* error) const {
    std::vector<IdMapping> out;
    if (mapping_.entries.empty()) {
        // Identity mapping is synthesized lazily per student map.
        return out;
    }
    for (const auto& e : mapping_.entries) {
        uint32_t ti = 0, si = 0;
        if (!parse_layer_index(e.teacher, &ti) || !parse_layer_index(e.student, &si)) {
            if (error) {
                *error = "distill: layer mapping entry lacks numeric layer index: " +
                         e.teacher + " -> " + e.student;
            }
            return {};
        }
        IdMapping m;
        m.teacher_layer = ti;
        m.student_layer = si;
        m.attention_scale = e.attention_scale;
        m.feature_scale = e.feature_scale;
        m.use_attention = e.use_attention;
        m.use_features = e.use_features;
        out.push_back(m);
    }
    return out;
}

bool Distiller::can_distill_record(const TraceRecord& record,
                                   std::string* error) const {
    if (!validate_trace_record(record, error)) return false;
    const uint64_t flops = 0;
    (void)flops;
    // Precise flops need student vocab/rows, available in the record.
    uint64_t est = estimate_distill_flops(active_params_, record.rows, record.vocab,
                                          true, true);
    uint64_t trace_bytes = estimate_trace_record_bytes(record);
    if (!budget_.can_consume(record.rows, 1, est, trace_bytes, 1)) {
        if (error) *error = "distill: budget exhausted";
        return false;
    }
    return true;
}

bool Distiller::distill_record(const TraceRecord& record,
                               DistillStepStats* stats_out,
                               std::string* error) {
    if (!validate_distillation_config(config_, error)) return false;
    if (!validate_trace_record(record, error)) return false;
    if (!hooks_.forward || !hooks_.backward) {
        if (error) *error = "distill: missing student forward/backward hooks";
        return false;
    }
    if (hooks_.batch_size > 0 && hooks_.seq_len > 0) {
        uint64_t expected = static_cast<uint64_t>(hooks_.batch_size) * hooks_.seq_len;
        if (record.rows != expected) {
            if (error) *error = "distill: record rows != batch_size*seq_len";
            return false;
        }
    }
    const uint64_t est_flops =
        estimate_distill_flops(active_params_, record.rows, record.vocab, true, true);
    const uint64_t trace_bytes = estimate_trace_record_bytes(record);
    if (!budget_.can_consume(record.rows, 1, est_flops, trace_bytes, 1)) {
        if (error) *error = "distill: budget exhausted";
        return false;
    }
    std::string map_error;
    std::vector<IdMapping> id_map = resolve_id_mapping(&map_error);
    if (!map_error.empty()) {
        if (error) *error = map_error;
        return false;
    }
    const uint64_t step = step_index_;
    StudentOutput so;
    if (!hooks_.forward(record.input_ids, record.labels, true, so, error)) {
        if (error && error->empty()) *error = "distill: student forward failed";
        return false;
    }
    if (so.rows != record.rows || so.vocab == 0) {
        if (error) *error = "distill: student output rows mismatch";
        return false;
    }
    if (so.vocab != record.vocab) {
        if (error) *error = "distill: student vocab != teacher vocab";
        return false;
    }
    const std::size_t rows = record.rows;
    const std::size_t vocab = record.vocab;
    if (rows > std::numeric_limits<std::size_t>::max() / vocab) {
        if (error) *error = "distill: logits shape overflow";
        return false;
    }
    const std::size_t total = rows * vocab;
    if (so.logits.size() != total) {
        if (error) *error = "distill: student logits size mismatch";
        return false;
    }
    for (float v : so.logits) {
        if (!std::isfinite(v)) {
            if (error) *error = "distill: non-finite student logit";
            return false;
        }
    }

    StudentGradients grads;
    grads.logits.assign(total, 0.0f);

    DistillStepStats st;
    st.step = step;
    st.samples = 1;
    st.tokens = rows;
    st.flops = est_flops;
    st.trace_bytes = trace_bytes;

    // ---- Logit distillation (KD and hard CE) ----
    const bool sparse_kd = config_.sparse_top_k > 0 || config_.sparse_prob_threshold > 0.0f;
    if (!sparse_kd) {
        ObjectiveStats os;
        if (!objective_loss_grad(so.logits.data(), record.teacher_logits.data(),
                                 rows, vocab, record.labels.data(), -100,
                                 &record.valid_rows, config_.kd_weight,
                                 config_.hard_weight, config_, grads.logits.data(),
                                 &os, false, error)) {
            return false;
        }
        st.kd_loss = os.kd_loss;
        st.hard_loss = os.hard_loss;
        st.teacher_entropy = os.teacher_entropy;
    } else {
        if (config_.kd_weight > 0.0f) {
            std::vector<float> tmp(total, 0.0f);
            SparseKDStats ss;
            if (!sparse_kd_loss_grad(so.logits.data(), record.teacher_logits.data(),
                                     rows, vocab, &record.valid_rows, config_,
                                     tmp.data(), &ss, false, error)) {
                return false;
            }
            st.kd_loss = ss.kd_loss;
            const float w = config_.kd_weight;
            for (std::size_t i = 0; i < total; ++i) grads.logits[i] += tmp[i] * w;
        }
        if (config_.hard_weight > 0.0f) {
            std::vector<float> tmp(total, 0.0f);
            double hl = 0.0;
            uint64_t valid = 0;
            if (!hard_ce_loss_grad(so.logits.data(), rows, vocab, record.labels.data(),
                                   -100, &record.valid_rows, tmp.data(), &hl, &valid,
                                   false, error)) {
                return false;
            }
            st.hard_loss = hl;
            const float w = config_.hard_weight;
            for (std::size_t i = 0; i < total; ++i) grads.logits[i] += tmp[i] * w;
        }
        // Teacher entropy diagnostic (temperature-scaled) on valid rows.
        if (config_.kd_weight > 0.0f) {
            std::vector<float> te(vocab);
            double ent = 0.0;
            uint64_t nv = 0;
            for (std::size_t r = 0; r < rows; ++r) {
                if (!record.row_valid(static_cast<uint32_t>(r))) continue;
                if (!softmax_row(record.teacher_logits.data() + r * vocab, vocab,
                                 config_.temperature, te.data(), error)) {
                    return false;
                }
                double e = 0.0;
                for (float p : te) {
                    if (p > 0.0f) e -= static_cast<double>(p) * std::log(static_cast<double>(p));
                }
                ent += e;
                ++nv;
            }
            st.teacher_entropy = nv > 0 ? ent / static_cast<double>(nv) : 0.0;
        }
    }

    // ---- Layer-mapped hints ----
    const float attn_weight = hint_weight_at_step(config_, config_.attention_weight, step);
    const float feat_weight = hint_weight_at_step(config_, config_.feature_weight, step);

    std::vector<uint8_t> row_mask(rows, 0);
    for (std::size_t r = 0; r < rows; ++r) {
        row_mask[r] = record.row_valid(static_cast<uint32_t>(r)) ? 1 : 0;
    }

    double attn_total = 0.0;
    double feat_total = 0.0;

    // Attention hints.
    if (attn_weight > 0.0f && !so.attentions.empty()) {
        for (const auto& sa : so.attentions) {
            IdMapping m;
            bool mapped = false;
            if (!mapping_.entries.empty()) {
                for (const auto& cand : id_map) {
                    if (cand.student_layer == sa.layer_id) {
                        m = cand;
                        mapped = true;
                        break;
                    }
                }
            } else {
                m.teacher_layer = sa.layer_id;
                m.student_layer = sa.layer_id;
                mapped = true;
            }
            if (!mapped || !m.use_attention || m.attention_scale <= 0.0f) continue;
            const AttentionMap* ta = find_teacher_attention(
                record.teacher_attentions, m.teacher_layer, sa.head);
            if (!ta) continue;
            if (ta->rows != sa.rows || ta->cols != sa.cols) {
                if (error) *error = "distill: attention hint shape mismatch";
                return false;
            }
            const std::size_t n = static_cast<std::size_t>(sa.rows) * sa.cols;
            std::vector<float> ag(n, 0.0f);
            double loss = 0.0;
            if (!attention_mse_loss_grad(sa.values.data(), ta->values.data(),
                                         sa.rows, sa.cols, &row_mask, ag.data(),
                                         &loss, nullptr, false, error)) {
                return false;
            }
            const float scale = attn_weight * m.attention_scale;
            for (std::size_t i = 0; i < n; ++i) ag[i] *= scale;
            bool merged = false;
            for (auto& existing : grads.attentions) {
                if (existing.layer_id == sa.layer_id && existing.head == sa.head) {
                    if (existing.values.size() != n) {
                        if (error) *error = "distill: duplicate attention map size mismatch";
                        return false;
                    }
                    for (std::size_t i = 0; i < n; ++i) existing.values[i] += ag[i];
                    merged = true;
                    break;
                }
            }
            if (!merged) {
                AttentionGradient g;
                g.layer_id = sa.layer_id;
                g.head = sa.head;
                g.rows = sa.rows;
                g.cols = sa.cols;
                g.values = std::move(ag);
                grads.attentions.push_back(std::move(g));
            }
            attn_total += loss * static_cast<double>(scale);
        }
    }

    // Feature hints.
    if (feat_weight > 0.0f && !so.features.empty()) {
        for (const auto& sf : so.features) {
            if (sf.rows == 0 || sf.cols == 0 ||
                sf.values.size() != static_cast<std::size_t>(sf.rows) * sf.cols) {
                if (error) *error = "distill: malformed student feature map";
                return false;
            }
            IdMapping m;
            bool mapped = false;
            if (!mapping_.entries.empty()) {
                for (const auto& cand : id_map) {
                    if (cand.student_layer == sf.layer_id) {
                        m = cand;
                        mapped = true;
                        break;
                    }
                }
            } else {
                m.teacher_layer = sf.layer_id;
                m.student_layer = sf.layer_id;
                mapped = true;
            }
            if (!mapped || !m.use_features || m.feature_scale <= 0.0f) continue;
            const FeatureMap* tf =
                find_teacher_feature(record.teacher_features, m.teacher_layer,
                                     sf.rows, sf.cols);
            if (!tf) {
                // Allow shape mismatch only when same layer exists and rows match.
                const FeatureMap* any = nullptr;
                for (const auto& f : record.teacher_features) {
                    if (f.layer_id == m.teacher_layer && f.rows == sf.rows) {
                        any = &f;
                        break;
                    }
                }
                if (!any) continue;
                tf = any;
            }
            if (tf->rows != sf.rows) {
                if (error) *error = "distill: feature hint row mismatch";
                return false;
            }
            std::vector<float> projected;
            const float* teacher_ptr = tf->values.data();
            if (tf->cols != sf.cols) {
                const uint64_t key = (static_cast<uint64_t>(m.teacher_layer) << 48) ^
                                     (static_cast<uint64_t>(m.student_layer) << 32) ^
                                     (static_cast<uint64_t>(tf->cols) << 16) ^
                                     static_cast<uint64_t>(sf.cols);
                auto it = projectors_.find(key);
                if (it == projectors_.end()) {
                    FeatureProjector proj;
                    if (!FeatureProjector::create(tf->cols, sf.cols, config_.seed ^ key,
                                                  proj, 16u * 1024u * 1024u, error)) {
                        return false;
                    }
                    it = projectors_.emplace(key, std::move(proj)).first;
                }
                projected.resize(static_cast<std::size_t>(sf.rows) * sf.cols);
                if (!it->second.project(tf->values.data(), sf.rows, projected.data(), error)) {
                    return false;
                }
                teacher_ptr = projected.data();
            }
            const std::size_t n = static_cast<std::size_t>(sf.rows) * sf.cols;
            std::vector<float> fg(n, 0.0f);
            double loss = 0.0;
            if (config_.use_cosine_feature) {
                if (!feature_cosine_loss_grad(sf.values.data(), teacher_ptr, sf.rows,
                                              sf.cols, fg.data(), &loss, nullptr,
                                              false, error)) {
                    return false;
                }
            } else {
                if (!feature_mse_loss_grad(sf.values.data(), teacher_ptr, n, fg.data(),
                                           &loss, false, error)) {
                    return false;
                }
            }
            const float scale = feat_weight * m.feature_scale;
            for (std::size_t i = 0; i < n; ++i) fg[i] *= scale;
            bool merged = false;
            for (auto& existing : grads.features) {
                if (existing.layer_id == sf.layer_id &&
                    existing.rows == sf.rows && existing.cols == sf.cols) {
                    for (std::size_t i = 0; i < n; ++i) existing.values[i] += fg[i];
                    merged = true;
                    break;
                }
            }
            if (!merged) {
                FeatureGradient g;
                g.layer_id = sf.layer_id;
                g.rows = sf.rows;
                g.cols = sf.cols;
                g.values = std::move(fg);
                grads.features.push_back(std::move(g));
            }
            feat_total += loss * static_cast<double>(scale);
        }
    }

    if (!hooks_.backward(grads, error)) {
        if (error && error->empty()) *error = "distill: student backward failed";
        return false;
    }

    st.attention_loss = attn_total;
    st.feature_loss = feat_total;
    st.total_loss = static_cast<double>(config_.kd_weight) * st.kd_loss +
                    static_cast<double>(config_.hard_weight) * st.hard_loss +
                    attn_total + feat_total;

    if (!budget_.consume(rows, 1, est_flops, trace_bytes, 1)) {
        if (error) *error = "distill: budget consumption failed";
        return false;
    }
    ++step_index_;
    ++total_samples_;
    total_tokens_ += rows;
    total_flops_ += est_flops;
    total_trace_bytes_ += trace_bytes;
    sum_kd_ += st.kd_loss;
    sum_hard_ += st.hard_loss;
    sum_feature_ += st.feature_loss;
    sum_attention_ += st.attention_loss;
    sum_moe_ += st.moe_aux_loss;
    sum_total_ += st.total_loss;
    history_.push_back(st);
    if (stats_out) *stats_out = st;
    return true;
}

bool Distiller::distill_records(const std::vector<TraceRecord>& records,
                                std::size_t* processed,
                                std::string* error) {
    std::size_t done = 0;
    for (const auto& rec : records) {
        std::string why;
        if (!can_distill_record(rec, &why)) {
            if (why == "distill: budget exhausted") {
                if (processed) *processed = done;
                if (error) error->clear();
                return true;
            }
            if (error) *error = why;
            return false;
        }
        std::string step_err;
        if (!distill_record(rec, nullptr, &step_err)) {
            if (step_err == "distill: budget exhausted") {
                if (processed) *processed = done;
                if (error) error->clear();
                return true;
            }
            if (error) *error = step_err;
            return false;
        }
        ++done;
    }
    if (processed) *processed = done;
    return true;
}

bool Distiller::distill_indices(const std::vector<TraceRecord>& records,
                                const std::vector<uint32_t>& indices,
                                std::size_t* processed, std::string* error) {
    std::size_t done = 0;
    for (uint32_t idx : indices) {
        if (idx >= records.size()) {
            if (error) *error = "distill: trace index out of range";
            return false;
        }
        std::string why;
        if (!can_distill_record(records[idx], &why)) {
            if (why == "distill: budget exhausted") {
                if (processed) *processed = done;
                if (error) error->clear();
                return true;
            }
            if (error) *error = why;
            return false;
        }
        std::string step_err;
        if (!distill_record(records[idx], nullptr, &step_err)) {
            if (step_err == "distill: budget exhausted") {
                if (processed) *processed = done;
                if (error) error->clear();
                return true;
            }
            if (error) *error = step_err;
            return false;
        }
        ++done;
    }
    if (processed) *processed = done;
    return true;
}

DistillSummary Distiller::summary() const {
    DistillSummary s;
    s.steps = step_index_;
    s.samples = total_samples_;
    s.tokens = total_tokens_;
    s.flops = total_flops_;
    s.trace_bytes = total_trace_bytes_;
    if (step_index_ > 0) {
        const double n = static_cast<double>(step_index_);
        s.mean_kd_loss = sum_kd_ / n;
        s.mean_hard_loss = sum_hard_ / n;
        s.mean_feature_loss = sum_feature_ / n;
        s.mean_attention_loss = sum_attention_ / n;
        s.mean_moe_aux_loss = sum_moe_ / n;
        s.mean_total_loss = sum_total_ / n;
    }
    for (const auto& h : history_) s.loss_history.push_back(h.total_loss);
    (void)total_routed_slots_;
    return s;
}

bool Distiller::build_artifact(const std::vector<Parameter>& parameters,
                               uint32_t quant_bits,
                               const std::map<std::string, std::string>& metadata,
                               DistillArtifact& out, std::string* error) const {
    DistillArtifact a;
    a.config = config_;
    a.parameters = parameters;
    a.metadata = metadata;
    auto fit = metadata.find("teacher_fingerprint");
    if (fit != metadata.end()) a.teacher_fingerprint = fit->second;
    a.budget = budget_.snapshot();
    a.summary = summary();
    a.quant_bits = quant_bits;
    if (!a.validate(error)) return false;
    out = std::move(a);
    return true;
}

std::string trace_cache_fingerprint(const TraceCacheHeader& header) {
    uint64_t h = 1469598103934665603ULL;
    uint64_t v = header.record_count;
    h = fnv1a_update(h, &v, sizeof(v));
    uint32_t vocab = header.teacher_vocab;
    h = fnv1a_update(h, &vocab, sizeof(vocab));
    uint32_t hidden = header.hidden_size;
    h = fnv1a_update(h, &hidden, sizeof(hidden));
    for (const auto& kv : header.metadata) {
        h = fnv1a_update(h, kv.first.data(), kv.first.size());
        h = fnv1a_update(h, "=", 1);
        h = fnv1a_update(h, kv.second.data(), kv.second.size());
        h = fnv1a_update(h, ";", 1);
    }
    std::ostringstream oss;
    oss << "qwtc1-" << std::hex << h;
    return oss.str();
}

}  // namespace qwan::train::distill
