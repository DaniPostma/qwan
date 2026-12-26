#pragma once

#include "episode.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::fewshot {

struct Prototype {
    uint32_t class_id = 0;
    std::vector<float> vector;
    uint64_t count = 0;  // number of examples folded into the mean
};

// Prototype memory: class-conditional mean embeddings with deterministic
// insertion order. Supports running-mean accumulation, exponential moving
// updates and weighted merging of two memories.
class PrototypeMemory {
public:
    PrototypeMemory() = default;

    void clear();
    std::size_t size() const { return prototypes_.size(); }
    bool empty() const { return prototypes_.empty(); }
    const std::vector<Prototype>& prototypes() const { return prototypes_; }

    const Prototype* find(uint32_t class_id) const;
    Prototype* find(uint32_t class_id);

    // Adds one observation. For a new class the prototype is the embedding and
    // count becomes 1; for an existing class the running mean is updated and
    // count increments. Embeddings must be non-empty, finite, and match the
    // existing prototype dimension.
    bool add_example(uint32_t class_id,
                     const std::vector<float>& embedding,
                     std::string* error = nullptr);

    // Updates an existing class (or inserts it) using
    //   new = momentum * old + (1 - momentum) * embedding.
    // momentum must be in [0, 1). momentum == 0 applies a running mean.
    bool update(uint32_t class_id,
                const std::vector<float>& embedding,
                float momentum,
                std::string* error = nullptr);

    // Builds prototypes from an episode's support split, emitting classes in
    // episode.class_ids order. Requires every support example to carry a
    // finite, uniformly-dimensioned embedding and every episode class to have
    // at least one support example.
    bool build_from_support(const Episode& episode, std::string* error = nullptr);

    // Weighted merge: each prototype becomes
    //   (w_a * count_a * vec_a + w_b * count_b * vec_b) / (w_a*count_a + w_b*count_b)
    // with `weight` applied to `other`. New classes from `other` are appended.
    // Dimensions must agree; weight must be finite and > 0.
    bool merge(const PrototypeMemory& other, float weight = 1.0f, std::string* error = nullptr);

    // Removes a class. Returns true if it existed.
    bool remove(uint32_t class_id);

    // Reorders prototypes to match `class_ids` (which must be a permutation of
    // the stored classes, possibly with extra ids if `require_all` is false).
    bool reorder(const std::vector<uint32_t>& class_ids,
                 bool require_all = true,
                 std::string* error = nullptr);

    static std::vector<float> compute_prototype(const std::vector<const std::vector<float>*>& embeddings,
                                                std::size_t dim,
                                                std::string* error = nullptr);

private:
    std::vector<Prototype> prototypes_;
};

enum class DistanceMetric : uint8_t {
    Cosine = 0,
    Euclidean = 1,
};

struct PrototypeClassifierConfig {
    DistanceMetric metric = DistanceMetric::Cosine;
    float temperature = 1.0f;  // logits = raw_score / temperature, > 0
    bool normalize_embeddings = false;  // L2-normalize before Euclidean scoring too
};

bool validate_classifier_config(const PrototypeClassifierConfig& cfg, std::string* error = nullptr);

// Raw similarity/distance score for one query against one prototype:
//   Cosine    -> cosine similarity (zero-norm vectors score 0)
//   Euclidean -> -euclidean distance
// If normalize_embeddings is set and metric is Euclidean, both vectors are
// L2-normalized before the distance is measured.
double prototype_raw_score(const std::vector<float>& query,
                           const std::vector<float>& prototype,
                           const PrototypeClassifierConfig& cfg);

// Returns logits in prototype order (prototype_raw_score / temperature).
// Errors on empty memory, dimension mismatch, non-finite values, or invalid
// config.
bool prototype_scores(const std::vector<float>& query,
                      const PrototypeMemory& memory,
                      const PrototypeClassifierConfig& cfg,
                      std::vector<float>& scores,
                      std::string* error = nullptr);

struct ClassificationResult {
    uint32_t predicted_class_id = 0;
    std::vector<uint32_t> class_ids;   // aligned with scores/probabilities
    std::vector<float> scores;         // logits in prototype order
    std::vector<float> probabilities;  // softmax of scores
    float confidence = 0.0f;           // max probability
};

// Softmax nearest-prototype classifier. Ties resolve to the earliest prototype
// in memory order. The candidate set is always the full prototype memory.
bool classify_prototype(const std::vector<float>& query,
                        const PrototypeMemory& memory,
                        const PrototypeClassifierConfig& cfg,
                        ClassificationResult& out,
                        std::string* error = nullptr);

bool classify_batch(const std::vector<std::vector<float>>& queries,
                    const PrototypeMemory& memory,
                    const PrototypeClassifierConfig& cfg,
                    std::vector<ClassificationResult>& out,
                    std::string* error = nullptr);

// Stable softmax over logits; writes probabilities of the same length.
bool softmax_float(const std::vector<float>& logits,
                   std::vector<float>& probabilities,
                   std::string* error = nullptr);

}  // namespace qwan::train::fewshot
