#pragma once

// Near-duplicate and exact-duplicate detection for scraped text.
// Standard library only: SHA-256 (exact/normalized text), 3-shingle MinHash
// with LSH banding (near duplicate candidate generation), and 64-bit SimHash.
// These are content fingerprints, not cryptographic authenticity proofs.

#include <array>
#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <unordered_map>
#include <vector>

namespace qwan::scrape {

struct DedupConfig {
    // Normalized-text exact hashing is always applied. Near-duplicate matching
    // is only attempted once a document has at least this many tokens.
    std::size_t min_tokens_for_near = 20;
    std::size_t shingle_size = 3;
    std::size_t minhash_hashes = 32;
    std::size_t lsh_bands = 8;  // lsh_bands * rows <= minhash_hashes
    std::size_t lsh_rows = 4;
    double jaccard_threshold = 0.82;
    double simhash_max_hamming_ratio = 0.12;  // 1 - similarity
    std::size_t max_candidates_per_band = 256;
    std::size_t max_text_chars = 4 * 1024 * 1024;
};

struct TextFingerprint {
    std::string sha256_hex;        // raw bytes SHA-256 (lower-case hex)
    std::string normalized_hash;   // SHA-256 of normalized text (lower-case hex)
    uint64_t simhash = 0;
    std::vector<uint32_t> minhash;
    std::size_t token_count = 0;
    std::size_t shingle_count = 0;
    bool near_ready = false;
};

// SHA-256 of arbitrary bytes as 64 lower-case hex characters.
std::string sha256_hex(const std::string& data);
std::string sha256_hex(const uint8_t* data, std::size_t size);

// Lower-cases ASCII, folds common whitespace/line endings into single spaces,
// drops control characters, and trims. Used for duplicate comparisons.
std::string normalize_text_for_hash(const std::string& text,
                                    std::size_t max_chars = 4 * 1024 * 1024);

// Unicode-aware-ish word tokenization: ASCII alphanumeric runs plus every
// non-ASCII UTF-8 byte sequence is treated as part of a token (so CJK text
// still produces shingles). Tokens are lower-cased ASCII.
std::vector<std::string> tokenize_for_dedup(const std::string& text,
                                            std::size_t max_tokens = 200000);

TextFingerprint compute_fingerprint(const std::string& text,
                                    const DedupConfig& config = DedupConfig());

double minhash_similarity(const std::vector<uint32_t>& a,
                          const std::vector<uint32_t>& b);
double simhash_similarity(uint64_t a, uint64_t b);

struct DedupDecision {
    bool duplicate = false;
    bool exact = false;
    bool near = false;
    std::string reason;       // "exact", "normalized", "near", "empty"
    std::string matched_id;
    double similarity = 0.0;  // 1.0 for exact matches
    bool has_match() const { return duplicate; }
};

class Deduplicator {
 public:
    explicit Deduplicator(DedupConfig config = DedupConfig());

    // Checks a fingerprint against previously added documents. Does nothing
    // when text is too short/empty, except the empty-text rule.
    DedupDecision check(const TextFingerprint& fingerprint) const;

    // Convenience: computes a fingerprint and checks it.
    DedupDecision check_text(const std::string& text) const;

    // Records a document for future duplicate detection. Returns false if an
    // id was already recorded.
    bool add(const std::string& id, const TextFingerprint& fingerprint);
    bool add_text(const std::string& id, const std::string& text);

    std::size_t size() const { return entries_.size(); }
    const DedupConfig& config() const { return config_; }
    void clear();

 private:
    struct Entry {
        std::string id;
        TextFingerprint fingerprint;
    };

    uint64_t band_key(const uint32_t* values, std::size_t count) const;

    DedupConfig config_;
    std::vector<Entry> entries_;
    std::map<std::string, std::string> raw_hash_index_;
    std::map<std::string, std::string> normalized_hash_index_;
    std::unordered_map<uint64_t, std::vector<std::size_t>> lsh_;
    std::map<uint64_t, std::string> simhash_index_;  // not used for lookups
};

}  // namespace qwan::scrape
