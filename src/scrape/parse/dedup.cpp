#include "dedup.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <cstring>
#include <set>

namespace qwan::scrape {
namespace {

inline uint32_t rotr32(uint32_t x, uint32_t n) { return (x >> n) | (x << (32 - n)); }

void sha256_block(uint32_t state[8], const uint8_t block[64]) {
    static const uint32_t k[64] = {
        0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu,
        0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u, 0xd807aa98u, 0x12835b01u,
        0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u,
        0xc19bf174u, 0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
        0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau, 0x983e5152u,
        0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u,
        0x06ca6351u, 0x14292967u, 0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu,
        0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
        0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u,
        0xd6990624u, 0xf40e3585u, 0x106aa070u, 0x19a4c116u, 0x1e376c08u,
        0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu,
        0x682e6ff3u, 0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
        0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u,
    };
    uint32_t w[64];
    for (int i = 0; i < 16; ++i) {
        w[i] = (static_cast<uint32_t>(block[i * 4]) << 24) |
               (static_cast<uint32_t>(block[i * 4 + 1]) << 16) |
               (static_cast<uint32_t>(block[i * 4 + 2]) << 8) |
               static_cast<uint32_t>(block[i * 4 + 3]);
    }
    for (int i = 16; i < 64; ++i) {
        uint32_t s0 = rotr32(w[i - 15], 7) ^ rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = rotr32(w[i - 2], 17) ^ rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
    uint32_t e = state[4], f = state[5], g = state[6], h = state[7];
    for (int i = 0; i < 64; ++i) {
        uint32_t s1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
        uint32_t ch = (e & f) ^ (~e & g);
        uint32_t t1 = h + s1 + ch + k[i] + w[i];
        uint32_t s0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t t2 = s0 + maj;
        h = g;
        g = f;
        f = e;
        e = d + t1;
        d = c;
        c = b;
        b = a;
        a = t1 + t2;
    }
    state[0] += a;
    state[1] += b;
    state[2] += c;
    state[3] += d;
    state[4] += e;
    state[5] += f;
    state[6] += g;
    state[7] += h;
}

inline uint64_t mix64(uint64_t x) {
    x ^= x >> 30;
    x *= 0xbf58476d1ce4e5b9ull;
    x ^= x >> 27;
    x *= 0x94d049bb133111ebull;
    x ^= x >> 31;
    return x;
}

uint64_t fnv1a64(const std::string& s) {
    uint64_t h = 1469598103934665603ull;
    for (unsigned char c : s) {
        h ^= c;
        h *= 1099511628211ull;
    }
    return h;
}

inline bool is_ascii_alnum(unsigned char c) {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') ||
           (c >= 'A' && c <= 'Z');
}

}  // namespace

std::string sha256_hex(const uint8_t* data, std::size_t size) {
    uint32_t state[8] = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
                         0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
    std::size_t offset = 0;
    while (size - offset >= 64) {
        sha256_block(state, data + offset);
        offset += 64;
    }
    uint8_t tail[128];
    std::memset(tail, 0, sizeof(tail));
    std::size_t remaining = size - offset;
    if (remaining > 0) std::memcpy(tail, data + offset, remaining);
    tail[remaining] = 0x80;
    std::size_t total_blocks = (remaining + 1 + 8 <= 64) ? 1 : 2;
    uint64_t bit_len = static_cast<uint64_t>(size) * 8ull;
    std::size_t len_pos = total_blocks * 64 - 8;
    for (int i = 0; i < 8; ++i) {
        tail[len_pos + static_cast<std::size_t>(i)] =
            static_cast<uint8_t>((bit_len >> (56 - i * 8)) & 0xFF);
    }
    sha256_block(state, tail);
    if (total_blocks == 2) sha256_block(state, tail + 64);

    static const char* hex = "0123456789abcdef";
    std::string out;
    out.resize(64);
    for (int i = 0; i < 8; ++i) {
        for (int j = 0; j < 4; ++j) {
            uint8_t byte = static_cast<uint8_t>((state[i] >> (24 - j * 8)) & 0xFF);
            out[static_cast<std::size_t>(i * 8 + j * 2)] = hex[byte >> 4];
            out[static_cast<std::size_t>(i * 8 + j * 2 + 1)] = hex[byte & 0x0F];
        }
    }
    return out;
}

std::string sha256_hex(const std::string& data) {
    return sha256_hex(reinterpret_cast<const uint8_t*>(data.data()), data.size());
}

std::string normalize_text_for_hash(const std::string& text, std::size_t max_chars) {
    std::string out;
    out.reserve(std::min<std::size_t>(text.size(), max_chars));
    bool pending_space = false;
    for (unsigned char c : text) {
        if (out.size() >= max_chars) break;
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' ||
            c == '\v' || c == 0xC2) {
            // 0xC2 alone is not whitespace; keep non-ASCII bytes below. Only
            // standard ASCII whitespace is folded here.
            if (c == 0xC2) {
                if (pending_space && !out.empty()) out.push_back(' ');
                pending_space = false;
                out.push_back(static_cast<char>(c));
                continue;
            }
            pending_space = !out.empty();
            continue;
        }
        if (c < 0x20 || c == 0x7F) continue;
        if (pending_space && !out.empty()) {
            out.push_back(' ');
            pending_space = false;
            if (out.size() >= max_chars) break;
        }
        if (c >= 'A' && c <= 'Z') {
            out.push_back(static_cast<char>(c - 'A' + 'a'));
        } else {
            out.push_back(static_cast<char>(c));
        }
    }
    return out;
}

std::vector<std::string> tokenize_for_dedup(const std::string& text,
                                            std::size_t max_tokens) {
    std::vector<std::string> tokens;
    std::string current;
    auto flush = [&]() {
        if (!current.empty()) {
            if (tokens.size() < max_tokens) tokens.push_back(current);
            current.clear();
        }
    };
    for (unsigned char c : text) {
        if (is_ascii_alnum(c)) {
            if (c >= 'A' && c <= 'Z') c = static_cast<unsigned char>(c - 'A' + 'a');
            current.push_back(static_cast<char>(c));
        } else if (c >= 0x80) {
            // Keep multi-byte UTF-8 runs grouped as part of the current token so
            // non-Latin scripts produce meaningful shingles.
            current.push_back(static_cast<char>(c));
        } else {
            flush();
        }
        if (tokens.size() >= max_tokens && current.empty()) break;
    }
    flush();
    return tokens;
}

TextFingerprint compute_fingerprint(const std::string& text,
                                    const DedupConfig& config) {
    TextFingerprint fp;
    fp.sha256_hex = sha256_hex(text);
    std::string normalized = normalize_text_for_hash(text, config.max_text_chars);
    fp.normalized_hash = sha256_hex(normalized);

    std::vector<std::string> tokens = tokenize_for_dedup(normalized);
    fp.token_count = tokens.size();

    // SimHash over token bigrams (or single tokens when short) weighted by
    // occurrence frequency.
    uint64_t ones = 0;
    std::array<int, 64> weights{};
    weights.fill(0);
    if (!tokens.empty()) {
        std::map<std::string, int> freq;
        for (const auto& t : tokens) ++freq[t];
        for (const auto& kv : freq) {
            uint64_t h = mix64(fnv1a64(kv.first));
            int w = kv.second;
            for (int bit = 0; bit < 64; ++bit) {
                if ((h >> bit) & 1ull) {
                    weights[static_cast<std::size_t>(bit)] += w;
                } else {
                    weights[static_cast<std::size_t>(bit)] -= w;
                }
            }
        }
        for (int bit = 0; bit < 64; ++bit) {
            if (weights[static_cast<std::size_t>(bit)] > 0) {
                ones |= (1ull << bit);
            }
        }
    }
    fp.simhash = ones;

    std::size_t shingle_size = config.shingle_size == 0 ? 1 : config.shingle_size;
    std::size_t hash_count = config.minhash_hashes == 0 ? 1 : config.minhash_hashes;
    hash_count = std::min<std::size_t>(hash_count, 256);
    if (tokens.size() >= shingle_size) {
        fp.shingle_count = tokens.size() - shingle_size + 1;
        fp.near_ready = fp.token_count >= config.min_tokens_for_near &&
                        fp.shingle_count > 0;
        if (fp.near_ready) {
            fp.minhash.assign(hash_count, 0xFFFFFFFFu);
            std::string shingle;
            for (std::size_t i = 0; i < tokens.size(); ++i) {
                shingle.clear();
                std::size_t end = std::min(tokens.size(), i + shingle_size);
                if (i > 0 && i + shingle_size > tokens.size()) break;
                for (std::size_t j = i; j < end; ++j) {
                    if (j != i) shingle.push_back('\x1f');
                    shingle += tokens[j];
                }
                uint64_t base = fnv1a64(shingle);
                for (std::size_t h = 0; h < hash_count; ++h) {
                    uint64_t mixed = mix64(base + 0x9e3779b97f4a7c15ull *
                                                      (h + 1));
                    uint32_t v = static_cast<uint32_t>(mixed & 0xFFFFFFFFu);
                    if (v < fp.minhash[h]) fp.minhash[h] = v;
                }
            }
        }
    }
    return fp;
}

double minhash_similarity(const std::vector<uint32_t>& a,
                          const std::vector<uint32_t>& b) {
    if (a.empty() || b.empty()) return 0.0;
    std::size_t n = std::min(a.size(), b.size());
    if (n == 0) return 0.0;
    std::size_t equal = 0;
    for (std::size_t i = 0; i < n; ++i) {
        if (a[i] == b[i]) ++equal;
    }
    return static_cast<double>(equal) / static_cast<double>(n);
}

double simhash_similarity(uint64_t a, uint64_t b) {
    uint64_t x = a ^ b;
    unsigned diff = 0;
    while (x != 0) {
        x &= (x - 1);
        ++diff;
    }
    return 1.0 - static_cast<double>(diff) / 64.0;
}

Deduplicator::Deduplicator(DedupConfig config) : config_(config) {
    if (config_.shingle_size == 0) config_.shingle_size = 1;
    if (config_.minhash_hashes == 0) config_.minhash_hashes = 1;
    if (config_.minhash_hashes > 256) config_.minhash_hashes = 256;
    if (config_.lsh_rows == 0) config_.lsh_rows = 1;
    if (config_.lsh_bands == 0) config_.lsh_bands = 1;
    if (config_.lsh_bands * config_.lsh_rows > config_.minhash_hashes) {
        config_.lsh_bands =
            std::max<std::size_t>(1, config_.minhash_hashes / config_.lsh_rows);
    }
}

uint64_t Deduplicator::band_key(const uint32_t* values, std::size_t count) const {
    uint64_t h = 1469598103934665603ull;
    for (std::size_t i = 0; i < count; ++i) {
        h ^= values[i];
        h *= 1099511628211ull;
    }
    return mix64(h);
}

DedupDecision Deduplicator::check(const TextFingerprint& fp) const {
    DedupDecision decision;
    if (fp.normalized_hash.empty()) {
        decision.duplicate = true;
        decision.exact = true;
        decision.reason = "empty";
        decision.similarity = 1.0;
        return decision;
    }

    auto raw_it = raw_hash_index_.find(fp.sha256_hex);
    if (raw_it != raw_hash_index_.end()) {
        decision.duplicate = true;
        decision.exact = true;
        decision.reason = "exact";
        decision.matched_id = raw_it->second;
        decision.similarity = 1.0;
        return decision;
    }
    auto norm_it = normalized_hash_index_.find(fp.normalized_hash);
    if (norm_it != normalized_hash_index_.end()) {
        decision.duplicate = true;
        decision.exact = true;
        decision.reason = "normalized";
        decision.matched_id = norm_it->second;
        decision.similarity = 1.0;
        return decision;
    }

    if (fp.minhash.empty() || fp.minhash.size() < config_.lsh_bands * config_.lsh_rows) {
        return decision;
    }

    std::set<std::size_t> candidate_indices;
    const std::size_t rows = config_.lsh_rows;
    const std::size_t bands = config_.lsh_bands;
    for (std::size_t band = 0; band < bands; ++band) {
        const uint32_t* values = fp.minhash.data() + band * rows;
        uint64_t key = band_key(values, rows);
        uint64_t combined = mix64(key ^ (static_cast<uint64_t>(band) * 0x9e3779b97f4a7c15ull));
        auto it = lsh_.find(combined);
        if (it == lsh_.end()) continue;
        std::size_t taken = 0;
        for (std::size_t idx : it->second) {
            if (idx < entries_.size()) {
                candidate_indices.insert(idx);
                if (++taken >= config_.max_candidates_per_band) break;
            }
        }
    }
    // Small corpora: also consider all entries so simhash can catch near
    // duplicates that happen to miss every MinHash band.
    if (entries_.size() <= 512) {
        for (std::size_t i = 0; i < entries_.size(); ++i) {
            candidate_indices.insert(i);
        }
    }

    std::size_t best_idx = entries_.size();
    double best_similarity = 0.0;
    for (std::size_t idx : candidate_indices) {
        const TextFingerprint& other = entries_[idx].fingerprint;
        if (other.minhash.empty()) continue;
        double jaccard = minhash_similarity(fp.minhash, other.minhash);
        double same_hash_sim = simhash_similarity(fp.simhash, other.simhash);
        double similarity = std::max(jaccard, same_hash_sim);
        bool match = jaccard >= config_.jaccard_threshold ||
                     same_hash_sim >= 1.0 - config_.simhash_max_hamming_ratio;
        if (match && similarity > best_similarity) {
            best_similarity = similarity;
            best_idx = idx;
        }
    }
    if (best_idx < entries_.size()) {
        decision.duplicate = true;
        decision.near = true;
        decision.reason = "near";
        decision.matched_id = entries_[best_idx].id;
        decision.similarity = best_similarity;
    }
    return decision;
}

DedupDecision Deduplicator::check_text(const std::string& text) const {
    return check(compute_fingerprint(text, config_));
}

bool Deduplicator::add(const std::string& id, const TextFingerprint& fp) {
    if (raw_hash_index_.find(fp.sha256_hex) != raw_hash_index_.end()) return false;
    if (normalized_hash_index_.find(fp.normalized_hash) != normalized_hash_index_.end()) {
        return false;
    }
    std::size_t idx = entries_.size();
    entries_.push_back(Entry{id, fp});
    if (!fp.sha256_hex.empty()) raw_hash_index_[fp.sha256_hex] = id;
    if (!fp.normalized_hash.empty()) normalized_hash_index_[fp.normalized_hash] = id;
    const std::size_t rows = config_.lsh_rows;
    const std::size_t bands = config_.lsh_bands;
    if (!fp.minhash.empty() && fp.minhash.size() >= rows * bands) {
        for (std::size_t band = 0; band < bands; ++band) {
            uint64_t key = band_key(fp.minhash.data() + band * rows, rows);
            uint64_t combined =
                mix64(key ^ (static_cast<uint64_t>(band) * 0x9e3779b97f4a7c15ull));
            lsh_[combined].push_back(idx);
        }
    }
    return true;
}

bool Deduplicator::add_text(const std::string& id, const std::string& text) {
    return add(id, compute_fingerprint(text, config_));
}

void Deduplicator::clear() {
    entries_.clear();
    raw_hash_index_.clear();
    normalized_hash_index_.clear();
    lsh_.clear();
    simhash_index_.clear();
}

}  // namespace qwan::scrape
