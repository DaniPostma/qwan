#include "embedding.hpp"

#include <algorithm>
#include <cmath>

namespace qwan::ingest {

namespace {

void normalize_deterministic(std::vector<float>& vec, uint32_t dimension, uint64_t fallback_key) {
    double sum_sq = 0.0;
    for (float v : vec) sum_sq += static_cast<double>(v) * static_cast<double>(v);
    if (sum_sq > 1e-24) {
        const double inv = 1.0 / std::sqrt(sum_sq);
        for (float& v : vec) v = static_cast<float>(static_cast<double>(v) * inv);
        return;
    }
    vec.assign(dimension, 0.0f);
    if (dimension > 0) {
        const uint64_t h = splitmix64(fallback_key);
        vec[static_cast<size_t>(h % dimension)] = 1.0f;
    }
}

bool vector_finite(const std::vector<float>& vec) noexcept {
    for (float v : vec) {
        if (!std::isfinite(v)) return false;
    }
    return true;
}

}  // namespace

const char* encoder_kind_name(EncoderKind kind) noexcept {
    switch (kind) {
        case EncoderKind::hashing: return "hashing";
        case EncoderKind::projection: return "projection";
    }
    return "unknown";
}

bool parse_encoder_kind(std::string_view name, EncoderKind& out) noexcept {
    if (name == "hashing" || name == "hash" || name == "0") {
        out = EncoderKind::hashing;
        return true;
    }
    if (name == "projection" || name == "proj" || name == "1") {
        out = EncoderKind::projection;
        return true;
    }
    return false;
}

HashingEmbeddingEncoder::HashingEmbeddingEncoder(uint32_t dimension, uint64_t seed,
                                                 AnalyzerConfig analyzer)
    : dimension_(dimension == 0 ? 1 : dimension), seed_(seed), analyzer_(analyzer) {}

void HashingEmbeddingEncoder::encode(std::string_view text, std::vector<float>& out) const {
    out.assign(dimension_, 0.0f);
    const TermFreqMap freqs = analyzer_.term_freqs(text, nullptr);
    for (const auto& item : freqs) {
        const std::string& term = item.first;
        const uint32_t tf = item.second;
        const double weight = 1.0 + std::log(1.0 + static_cast<double>(tf));
        const uint64_t h = fnv1a64(term.data(), term.size(), seed_ ^ 0xD6E8FEB86659FD93ULL);
        const size_t idx = static_cast<size_t>(h % dimension_);
        const double sign = ((h >> 63) & 1ULL) ? -1.0 : 1.0;
        out[idx] = static_cast<float>(static_cast<double>(out[idx]) + sign * weight);
    }
    normalize_deterministic(out, dimension_, fnv1a64(text.data(), text.size(), seed_));
}

ProjectionEmbeddingEncoder::ProjectionEmbeddingEncoder(uint32_t dimension, uint64_t seed,
                                                       AnalyzerConfig analyzer)
    : dimension_(dimension == 0 ? 1 : dimension), seed_(seed), analyzer_(analyzer) {}

void ProjectionEmbeddingEncoder::encode(std::string_view text, std::vector<float>& out) const {
    out.assign(dimension_, 0.0f);
    const TermFreqMap freqs = analyzer_.term_freqs(text, nullptr);
    constexpr uint32_t kProjectionsPerTerm = 4;
    for (const auto& item : freqs) {
        const std::string& term = item.first;
        const uint32_t tf = item.second;
        const double weight = 1.0 + std::log(1.0 + static_cast<double>(tf));
        const uint64_t base = fnv1a64(term.data(), term.size(), seed_);
        for (uint32_t j = 0; j < kProjectionsPerTerm; ++j) {
            const uint64_t r = splitmix64(base ^ (0x9E3779B97F4A7C15ULL * (j + 1)));
            const size_t idx = static_cast<size_t>(r % dimension_);
            const double sign = ((r >> 63) & 1ULL) ? -1.0 : 1.0;
            const double frac = static_cast<double>((r >> 11) & 0xFFFFULL) / 65535.0;
            const double magnitude = 0.5 + 0.5 * frac;
            out[idx] = static_cast<float>(static_cast<double>(out[idx]) +
                                          sign * weight * magnitude);
        }
    }
    normalize_deterministic(out, dimension_, fnv1a64(text.data(), text.size(), seed_));
}

std::unique_ptr<EmbeddingEncoder> make_embedding_encoder(EncoderKind kind, uint32_t dimension,
                                                         uint64_t seed, AnalyzerConfig analyzer) {
    if (dimension == 0) dimension = 1;
    if (kind == EncoderKind::projection) {
        return std::unique_ptr<EmbeddingEncoder>(
            new ProjectionEmbeddingEncoder(dimension, seed, analyzer));
    }
    return std::unique_ptr<EmbeddingEncoder>(
        new HashingEmbeddingEncoder(dimension, seed, analyzer));
}

double cosine_similarity(const std::vector<float>& a, const std::vector<float>& b) noexcept {
    if (a.size() != b.size() || a.empty()) return 0.0;
    double dot = 0.0;
    double na = 0.0;
    double nb = 0.0;
    for (size_t i = 0; i < a.size(); ++i) {
        const double x = static_cast<double>(a[i]);
        const double y = static_cast<double>(b[i]);
        dot += x * y;
        na += x * x;
        nb += y * y;
    }
    if (na <= 1e-24 || nb <= 1e-24) return 0.0;
    return dot / (std::sqrt(na) * std::sqrt(nb));
}

void EmbeddingStore::reset(uint32_t dimension) {
    dimension_ = dimension;
    entries_.clear();
    ++version_;
}

void EmbeddingStore::clear() {
    entries_.clear();
    ++version_;
}

uint64_t EmbeddingStore::bytes() const noexcept {
    uint64_t total = 0;
    for (const auto& item : entries_) {
        total += static_cast<uint64_t>(item.second.size()) * sizeof(float);
    }
    return total;
}

Status EmbeddingStore::put(uint32_t id, const std::vector<float>& vec) {
    if (dimension_ == 0) return Status::failure(ErrorCode::invalid_argument, "embedding store has zero dimension");
    if (vec.size() != dimension_) {
        return Status::failure(ErrorCode::invalid_argument, "embedding dimension mismatch");
    }
    if (!vector_finite(vec)) {
        return Status::failure(ErrorCode::invalid_argument, "embedding contains non-finite values");
    }
    entries_[id] = vec;
    ++version_;
    return Status::success();
}

Status EmbeddingStore::put(uint32_t id, std::vector<float>&& vec) {
    if (dimension_ == 0) return Status::failure(ErrorCode::invalid_argument, "embedding store has zero dimension");
    if (vec.size() != dimension_) {
        return Status::failure(ErrorCode::invalid_argument, "embedding dimension mismatch");
    }
    if (!vector_finite(vec)) {
        return Status::failure(ErrorCode::invalid_argument, "embedding contains non-finite values");
    }
    entries_[id] = std::move(vec);
    ++version_;
    return Status::success();
}

bool EmbeddingStore::erase(uint32_t id) {
    const auto it = entries_.find(id);
    if (it == entries_.end()) return false;
    entries_.erase(it);
    ++version_;
    return true;
}

bool EmbeddingStore::contains(uint32_t id) const noexcept {
    return entries_.find(id) != entries_.end();
}

const std::vector<float>* EmbeddingStore::get(uint32_t id) const noexcept {
    const auto it = entries_.find(id);
    return it == entries_.end() ? nullptr : &it->second;
}

std::vector<std::pair<uint32_t, float>> EmbeddingStore::search(
    const std::vector<float>& query, size_t limit,
    const std::function<bool(uint32_t)>& filter) const {
    std::vector<std::pair<uint32_t, float>> results;
    if (limit == 0 || query.size() != dimension_ || dimension_ == 0) return results;

    double query_norm = 0.0;
    for (float v : query) query_norm += static_cast<double>(v) * static_cast<double>(v);
    if (query_norm <= 1e-24) return results;

    for (const auto& item : entries_) {
        if (filter && !filter(item.first)) continue;
        const double score = cosine_similarity(query, item.second);
        results.emplace_back(item.first, static_cast<float>(score));
    }
    std::sort(results.begin(), results.end(),
              [](const std::pair<uint32_t, float>& a, const std::pair<uint32_t, float>& b) {
                  if (a.second != b.second) return a.second > b.second;
                  return a.first < b.first;
              });
    if (results.size() > limit) results.resize(limit);
    return results;
}

}  // namespace qwan::ingest
