#pragma once

#include "json.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::pipeline {

struct DedupConfig {
    bool exact = true;
    bool near_duplicate = true;
    bool document_exact = true;
    uint32_t shingle_size = 5;          // word shingles
    uint32_t minhash_permutations = 64; // <= 64
    uint32_t lsh_bands = 16;
    uint32_t lsh_rows = 4;              // lsh_bands * lsh_rows <= permutations
    double similarity_threshold = 0.85; // Jaccard threshold in [0,1]
    bool require_simhash = false;
    uint32_t simhash_max_hamming = 12;
};

bool validate_dedup_config(const DedupConfig& config, std::string* error = nullptr);

struct DedupDecision {
    bool duplicate = false;
    bool exact = false;
    bool near = false;
    std::string matched_id;
    double similarity = 0.0;
    std::string reason;  // "exact" | "near" | ""
};

// Deterministic exact + near-duplicate index.
//
// Exact dedup uses SHA-256 over normalized whitespace/case text. Near-duplicate
// detection builds word shingles, a MinHash signature with deterministic
// permutations, LSH band buckets for candidate generation, and a 64-bit SimHash
// fingerprint. Candidates are verified by exact Jaccard similarity over their
// shingle sets; all ties are broken by lowest insertion index.
class DedupIndex {
public:
    explicit DedupIndex(DedupConfig config = {});

    const DedupConfig& config() const { return config_; }

    DedupDecision check(std::string_view id, std::string_view text) const;
    DedupDecision check_and_insert(const std::string& id, std::string_view text);

    bool check_document(const std::string& doc_hash, std::string* matched_doc = nullptr) const;
    void insert_document(const std::string& doc_hash, const std::string& doc_id);

    size_t chunk_count() const { return entries_.size(); }
    size_t document_count() const { return doc_hashes_.size(); }
    void clear();

    JsonValue to_json() const;
    bool from_json(const JsonValue& value, std::string* error = nullptr);

    // Exposed for callers that want to precompute fingerprints (e.g. manifest
    // stats or external dedup adapters).
    struct Fingerprint {
        std::string exact_hash;
        std::vector<uint64_t> shingles;
        std::vector<uint32_t> minhash;
        uint64_t simhash = 0;
    };
    Fingerprint fingerprint(std::string_view text) const;

private:
    struct Entry {
        std::string id;
        std::string exact_hash;
        std::vector<uint64_t> shingles;
        std::vector<uint32_t> minhash;
        uint64_t simhash = 0;
    };

    DedupDecision check_internal(std::string_view id, std::string_view text,
                                 Fingerprint* fp_out) const;
    void insert_entry(const std::string& id, Fingerprint&& fp);
    std::string band_key(const Entry& entry, uint32_t band) const;

    DedupConfig config_;
    std::vector<Entry> entries_;
    std::map<std::string, size_t> exact_index_;
    std::map<std::string, std::vector<size_t>> lsh_;
    std::map<std::string, std::string> doc_hashes_;
};

std::string normalize_dedup_text(std::string_view text);
double jaccard_similarity(const std::vector<uint64_t>& a, const std::vector<uint64_t>& b);
uint32_t hamming_distance64(uint64_t a, uint64_t b);

}  // namespace qwan::pipeline
