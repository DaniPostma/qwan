#include "prototype.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace qwan::train::fewshot {

namespace {

bool check_embedding(const std::vector<float>& v, std::string* error) {
    if (v.empty()) {
        if (error) *error = "embedding is empty";
        return false;
    }
    for (float x : v) {
        if (!std::isfinite(x)) {
            if (error) *error = "embedding contains non-finite value";
            return false;
        }
    }
    return true;
}

double dot_product(const std::vector<float>& a, const std::vector<float>& b) {
    double sum = 0.0;
    for (std::size_t i = 0; i < a.size(); ++i) {
        sum += static_cast<double>(a[i]) * static_cast<double>(b[i]);
    }
    return sum;
}

double l2_norm(const std::vector<float>& v) {
    return std::sqrt(dot_product(v, v));
}

void l2_normalize_copy(const std::vector<float>& in, std::vector<float>& out) {
    out = in;
    const double norm = l2_norm(in);
    if (norm > 0.0) {
        const double inv = 1.0 / norm;
        for (float& x : out) x = static_cast<float>(static_cast<double>(x) * inv);
    }
}

}  // namespace

void PrototypeMemory::clear() { prototypes_.clear(); }

const Prototype* PrototypeMemory::find(uint32_t class_id) const {
    for (const auto& p : prototypes_) {
        if (p.class_id == class_id) return &p;
    }
    return nullptr;
}

Prototype* PrototypeMemory::find(uint32_t class_id) {
    for (auto& p : prototypes_) {
        if (p.class_id == class_id) return &p;
    }
    return nullptr;
}

bool PrototypeMemory::add_example(uint32_t class_id,
                                  const std::vector<float>& embedding,
                                  std::string* error) {
    if (!check_embedding(embedding, error)) return false;
    Prototype* existing = find(class_id);
    if (existing == nullptr) {
        Prototype p;
        p.class_id = class_id;
        p.vector = embedding;
        p.count = 1;
        prototypes_.push_back(std::move(p));
        return true;
    }
    if (existing->vector.size() != embedding.size()) {
        if (error) *error = "prototype embedding dimension mismatch";
        return false;
    }
    const double old_count = static_cast<double>(existing->count);
    const double new_count = old_count + 1.0;
    for (std::size_t i = 0; i < embedding.size(); ++i) {
        const double mean = (static_cast<double>(existing->vector[i]) * old_count +
                             static_cast<double>(embedding[i])) /
                            new_count;
        existing->vector[i] = static_cast<float>(mean);
    }
    existing->count += 1;
    return true;
}

bool PrototypeMemory::update(uint32_t class_id,
                             const std::vector<float>& embedding,
                             float momentum,
                             std::string* error) {
    if (!check_embedding(embedding, error)) return false;
    if (!std::isfinite(momentum) || momentum < 0.0f || momentum >= 1.0f) {
        if (error) *error = "prototype update momentum must be in [0, 1)";
        return false;
    }
    if (momentum == 0.0f) {
        return add_example(class_id, embedding, error);
    }
    Prototype* existing = find(class_id);
    if (existing == nullptr) {
        Prototype p;
        p.class_id = class_id;
        p.vector = embedding;
        p.count = 1;
        prototypes_.push_back(std::move(p));
        return true;
    }
    if (existing->vector.size() != embedding.size()) {
        if (error) *error = "prototype embedding dimension mismatch";
        return false;
    }
    for (std::size_t i = 0; i < embedding.size(); ++i) {
        const double old_v = static_cast<double>(existing->vector[i]);
        const double new_v = static_cast<double>(momentum) * old_v +
                             static_cast<double>(1.0f - momentum) *
                                 static_cast<double>(embedding[i]);
        existing->vector[i] = static_cast<float>(new_v);
    }
    existing->count += 1;
    return true;
}

std::vector<float> PrototypeMemory::compute_prototype(
    const std::vector<const std::vector<float>*>& embeddings,
    std::size_t dim,
    std::string* error) {
    std::vector<float> out;
    if (embeddings.empty() || dim == 0) {
        if (error) *error = "cannot compute prototype without embeddings";
        return out;
    }
    out.assign(dim, 0.0f);
    double sum = 0.0;
    std::vector<double> acc(dim, 0.0);
    for (const auto* e : embeddings) {
        if (e == nullptr || e->size() != dim) {
            if (error) *error = "prototype source embedding dimension mismatch";
            out.clear();
            return out;
        }
        for (std::size_t i = 0; i < dim; ++i) {
            if (!std::isfinite((*e)[i])) {
                if (error) *error = "prototype source contains non-finite value";
                out.clear();
                return out;
            }
            acc[i] += static_cast<double>((*e)[i]);
        }
    }
    sum = static_cast<double>(embeddings.size());
    for (std::size_t i = 0; i < dim; ++i) {
        out[i] = static_cast<float>(acc[i] / sum);
    }
    return out;
}

bool PrototypeMemory::build_from_support(const Episode& episode, std::string* error) {
    prototypes_.clear();
    if (episode.support.empty()) {
        if (error) *error = "episode has empty support split";
        return false;
    }
    if (episode.class_ids.empty()) {
        if (error) *error = "episode has no class ids";
        return false;
    }
    std::size_t dim = 0;
    for (const auto& ex : episode.support) {
        if (!check_embedding(ex.embedding, error)) return false;
        if (dim == 0) {
            dim = ex.embedding.size();
        } else if (ex.embedding.size() != dim) {
            if (error) *error = "support embeddings have inconsistent dimensions";
            prototypes_.clear();
            return false;
        }
    }
    // Emit in episode.class_ids order.
    std::vector<uint32_t> ordered_classes;
    for (uint32_t c : episode.class_ids) {
        if (std::find(ordered_classes.begin(), ordered_classes.end(), c) == ordered_classes.end()) {
            ordered_classes.push_back(c);
        }
    }
    for (uint32_t c : episode.class_ids) {
        if (find(c) != nullptr) continue;
        std::vector<const std::vector<float>*> members;
        for (const auto& ex : episode.support) {
            if (ex.class_id == c) members.push_back(&ex.embedding);
        }
        if (members.empty()) {
            if (error) *error = "episode class has no support examples";
            prototypes_.clear();
            return false;
        }
        Prototype p;
        p.class_id = c;
        p.vector = compute_prototype(members, dim, error);
        if (p.vector.empty()) {
            prototypes_.clear();
            return false;
        }
        p.count = members.size();
        prototypes_.push_back(std::move(p));
    }
    return true;
}

bool PrototypeMemory::merge(const PrototypeMemory& other,
                            float weight,
                            std::string* error) {
    if (!std::isfinite(weight) || weight <= 0.0f) {
        if (error) *error = "prototype merge weight must be finite and > 0";
        return false;
    }
    for (const auto& op : other.prototypes_) {
        if (op.vector.empty() || op.count == 0) {
            if (error) *error = "prototype merge source is malformed";
            return false;
        }
        Prototype* existing = find(op.class_id);
        if (existing == nullptr) {
            if (!this->empty() && existing == nullptr &&
                !prototypes_.empty() &&
                prototypes_.front().vector.size() != op.vector.size()) {
                if (error) *error = "prototype merge dimension mismatch";
                return false;
            }
            Prototype p = op;
            // Rescale count by weight so future running means remain consistent.
            p.count = static_cast<uint64_t>(std::llround(static_cast<double>(op.count) * weight));
            if (p.count == 0) p.count = 1;
            prototypes_.push_back(std::move(p));
            continue;
        }
        if (existing->vector.size() != op.vector.size()) {
            if (error) *error = "prototype merge dimension mismatch";
            return false;
        }
        const double wa = static_cast<double>(existing->count);
        const double wb = static_cast<double>(op.count) * static_cast<double>(weight);
        const double denom = wa + wb;
        if (denom <= 0.0) {
            if (error) *error = "prototype merge has zero total weight";
            return false;
        }
        for (std::size_t i = 0; i < existing->vector.size(); ++i) {
            const double mixed = (static_cast<double>(existing->vector[i]) * wa +
                                  static_cast<double>(op.vector[i]) * wb) /
                                 denom;
            existing->vector[i] = static_cast<float>(mixed);
        }
        existing->count = static_cast<uint64_t>(std::llround(denom));
        if (existing->count == 0) existing->count = 1;
    }
    return true;
}

bool PrototypeMemory::remove(uint32_t class_id) {
    for (auto it = prototypes_.begin(); it != prototypes_.end(); ++it) {
        if (it->class_id == class_id) {
            prototypes_.erase(it);
            return true;
        }
    }
    return false;
}

bool PrototypeMemory::reorder(const std::vector<uint32_t>& class_ids,
                              bool require_all,
                              std::string* error) {
    std::vector<Prototype> reordered;
    reordered.reserve(prototypes_.size());
    std::vector<bool> used(prototypes_.size(), false);
    for (uint32_t c : class_ids) {
        bool found = false;
        for (std::size_t i = 0; i < prototypes_.size(); ++i) {
            if (!used[i] && prototypes_[i].class_id == c) {
                reordered.push_back(prototypes_[i]);
                used[i] = true;
                found = true;
                break;
            }
        }
        if (!found) {
            if (require_all) {
                if (error) *error = "reorder class id not found in prototype memory";
                return false;
            }
        }
    }
    if (require_all) {
        for (bool u : used) {
            if (!u) {
                if (error) *error = "reorder is missing prototype class ids";
                return false;
            }
        }
    } else {
        for (std::size_t i = 0; i < prototypes_.size(); ++i) {
            if (!used[i]) reordered.push_back(prototypes_[i]);
        }
    }
    prototypes_ = std::move(reordered);
    return true;
}

bool validate_classifier_config(const PrototypeClassifierConfig& cfg, std::string* error) {
    if (!std::isfinite(cfg.temperature) || cfg.temperature <= 0.0f) {
        if (error) *error = "classifier temperature must be finite and > 0";
        return false;
    }
    if (cfg.metric != DistanceMetric::Cosine && cfg.metric != DistanceMetric::Euclidean) {
        if (error) *error = "unknown prototype distance metric";
        return false;
    }
    return true;
}

double prototype_raw_score(const std::vector<float>& query,
                           const std::vector<float>& prototype,
                           const PrototypeClassifierConfig& cfg) {
    if (cfg.metric == DistanceMetric::Cosine) {
        const double nq = l2_norm(query);
        const double np = l2_norm(prototype);
        if (nq <= 0.0 || np <= 0.0) return 0.0;
        return dot_product(query, prototype) / (nq * np);
    }
    if (cfg.normalize_embeddings) {
        std::vector<float> q;
        std::vector<float> p;
        l2_normalize_copy(query, q);
        l2_normalize_copy(prototype, p);
        const double d = dot_product(q, p);
        // ||q - p||^2 = 2 - 2 q.p for unit vectors, clamped for rounding.
        const double dist2 = std::max(0.0, 2.0 - 2.0 * d);
        return -std::sqrt(dist2);
    }
    double dist2 = 0.0;
    for (std::size_t i = 0; i < query.size(); ++i) {
        const double diff = static_cast<double>(query[i]) - static_cast<double>(prototype[i]);
        dist2 += diff * diff;
    }
    return -std::sqrt(dist2);
}

bool prototype_scores(const std::vector<float>& query,
                      const PrototypeMemory& memory,
                      const PrototypeClassifierConfig& cfg,
                      std::vector<float>& scores,
                      std::string* error) {
    scores.clear();
    if (!validate_classifier_config(cfg, error)) return false;
    if (memory.empty()) {
        if (error) *error = "cannot classify against empty prototype memory";
        return false;
    }
    if (!check_embedding(query, error)) return false;
    const std::size_t dim = query.size();
    scores.resize(memory.prototypes().size(), 0.0f);
    for (std::size_t i = 0; i < memory.prototypes().size(); ++i) {
        const auto& p = memory.prototypes()[i];
        if (p.vector.size() != dim) {
            if (error) *error = "query dimension does not match prototype dimension";
            scores.clear();
            return false;
        }
        const double raw = prototype_raw_score(query, p.vector, cfg);
        if (!std::isfinite(raw)) {
            if (error) *error = "non-finite prototype score";
            scores.clear();
            return false;
        }
        scores[i] = static_cast<float>(raw / static_cast<double>(cfg.temperature));
    }
    return true;
}

bool softmax_float(const std::vector<float>& logits,
                   std::vector<float>& probabilities,
                   std::string* error) {
    probabilities.clear();
    if (logits.empty()) {
        if (error) *error = "softmax received empty logits";
        return false;
    }
    float max_logit = logits.front();
    for (float x : logits) {
        if (!std::isfinite(x)) {
            if (error) *error = "softmax received non-finite logit";
            return false;
        }
        if (x > max_logit) max_logit = x;
    }
    probabilities.resize(logits.size());
    double sum = 0.0;
    for (std::size_t i = 0; i < logits.size(); ++i) {
        const double e = std::exp(static_cast<double>(logits[i] - max_logit));
        probabilities[i] = static_cast<float>(e);
        sum += e;
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) {
        if (error) *error = "softmax denominator is invalid";
        probabilities.clear();
        return false;
    }
    for (float& p : probabilities) p = static_cast<float>(static_cast<double>(p) / sum);
    return true;
}

bool classify_prototype(const std::vector<float>& query,
                        const PrototypeMemory& memory,
                        const PrototypeClassifierConfig& cfg,
                        ClassificationResult& out,
                        std::string* error) {
    out = ClassificationResult{};
    if (!prototype_scores(query, memory, cfg, out.scores, error)) return false;
    if (!softmax_float(out.scores, out.probabilities, error)) return false;
    out.class_ids.reserve(memory.size());
    std::size_t best = 0;
    for (std::size_t i = 0; i < memory.size(); ++i) {
        out.class_ids.push_back(memory.prototypes()[i].class_id);
        if (out.probabilities[i] > out.probabilities[best]) best = i;
    }
    out.predicted_class_id = out.class_ids[best];
    out.confidence = out.probabilities[best];
    return true;
}

bool classify_batch(const std::vector<std::vector<float>>& queries,
                    const PrototypeMemory& memory,
                    const PrototypeClassifierConfig& cfg,
                    std::vector<ClassificationResult>& out,
                    std::string* error) {
    out.clear();
    out.reserve(queries.size());
    for (const auto& q : queries) {
        ClassificationResult r;
        if (!classify_prototype(q, memory, cfg, r, error)) {
            out.clear();
            return false;
        }
        out.push_back(std::move(r));
    }
    return true;
}

}  // namespace qwan::train::fewshot
