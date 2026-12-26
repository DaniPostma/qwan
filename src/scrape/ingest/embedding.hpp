// Deterministic neural embedding encoder interface and in-memory store.
//
// "Neural" here is a deterministic, self-contained feature encoder (hashing or
// signed random projection). No external model, network, or third-party AI
// runtime is used; callers may supply their own EmbeddingEncoder subclass.
#pragma once

#include <functional>
#include <map>
#include <memory>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "chunker.hpp"
#include "common.hpp"

namespace qwan::ingest {

enum class EncoderKind : uint32_t {
    hashing = 0,
    projection = 1,
};

const char* encoder_kind_name(EncoderKind kind) noexcept;
bool parse_encoder_kind(std::string_view name, EncoderKind& out) noexcept;

class EmbeddingEncoder {
   public:
    virtual ~EmbeddingEncoder() = default;

    virtual EncoderKind kind() const noexcept = 0;
    virtual std::string name() const = 0;
    virtual uint32_t dimension() const noexcept = 0;
    virtual uint64_t seed() const noexcept = 0;

    // Fills `out` with exactly dimension() finite floats. L2-normalized unless
    // the input produces a zero vector, in which case a deterministic basis
    // vector is emitted.
    virtual void encode(std::string_view text, std::vector<float>& out) const = 0;
};

class HashingEmbeddingEncoder final : public EmbeddingEncoder {
   public:
    HashingEmbeddingEncoder(uint32_t dimension, uint64_t seed,
                            AnalyzerConfig analyzer = {});

    EncoderKind kind() const noexcept override { return EncoderKind::hashing; }
    std::string name() const override { return "hashing"; }
    uint32_t dimension() const noexcept override { return dimension_; }
    uint64_t seed() const noexcept override { return seed_; }
    void encode(std::string_view text, std::vector<float>& out) const override;

   private:
    uint32_t dimension_;
    uint64_t seed_;
    Analyzer analyzer_;
};

class ProjectionEmbeddingEncoder final : public EmbeddingEncoder {
   public:
    ProjectionEmbeddingEncoder(uint32_t dimension, uint64_t seed,
                               AnalyzerConfig analyzer = {});

    EncoderKind kind() const noexcept override { return EncoderKind::projection; }
    std::string name() const override { return "projection"; }
    uint32_t dimension() const noexcept override { return dimension_; }
    uint64_t seed() const noexcept override { return seed_; }
    void encode(std::string_view text, std::vector<float>& out) const override;

   private:
    uint32_t dimension_;
    uint64_t seed_;
    Analyzer analyzer_;
};

std::unique_ptr<EmbeddingEncoder> make_embedding_encoder(EncoderKind kind,
                                                         uint32_t dimension,
                                                         uint64_t seed,
                                                         AnalyzerConfig analyzer = {});

// Cosine similarity using double accumulation. Returns 0 for zero/mismatched
// vectors.
double cosine_similarity(const std::vector<float>& a, const std::vector<float>& b) noexcept;

// Dense embedding store keyed by dense chunk/record ID. Iteration is by
// ascending ID so scoring/search results are deterministic.
class EmbeddingStore {
   public:
    EmbeddingStore() = default;
    explicit EmbeddingStore(uint32_t dimension) : dimension_(dimension) {}

    void reset(uint32_t dimension);
    void clear();

    uint32_t dimension() const noexcept { return dimension_; }
    size_t size() const noexcept { return entries_.size(); }
    uint64_t bytes() const noexcept;

    // Stores a vector. The vector must have exactly dimension() finite values.
    Status put(uint32_t id, const std::vector<float>& vec);
    Status put(uint32_t id, std::vector<float>&& vec);
    bool erase(uint32_t id);
    bool contains(uint32_t id) const noexcept;
    const std::vector<float>* get(uint32_t id) const noexcept;

    // Top-k cosine search. `filter`, when set, receives the entry ID and must
    // return true to include it. Ties break by ascending ID. limit == 0
    // returns no results.
    std::vector<std::pair<uint32_t, float>> search(
        const std::vector<float>& query, size_t limit,
        const std::function<bool(uint32_t)>& filter = nullptr) const;

    const std::map<uint32_t, std::vector<float>>& entries() const noexcept {
        return entries_;
    }

    uint64_t version() const noexcept { return version_; }

   private:
    uint32_t dimension_ = 0;
    std::map<uint32_t, std::vector<float>> entries_;
    uint64_t version_ = 0;
};

}  // namespace qwan::ingest
