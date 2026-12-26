#include "dedup.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <set>

namespace qwan::pipeline {

bool validate_dedup_config(const DedupConfig& c, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (c.shingle_size == 0) return fail("dedup.shingle_size must be > 0");
    if (c.minhash_permutations == 0 || c.minhash_permutations > 64) {
        return fail("dedup.minhash_permutations must be in [1,64]");
    }
    if (c.near_duplicate) {
        if (c.lsh_bands == 0 || c.lsh_rows == 0) {
            return fail("dedup.lsh_bands and lsh_rows must be > 0");
        }
        if (static_cast<uint64_t>(c.lsh_bands) * c.lsh_rows > c.minhash_permutations) {
            return fail("dedup.lsh_bands * lsh_rows must be <= minhash_permutations");
        }
        if (c.lsh_bands * c.lsh_rows != c.minhash_permutations) {
            return fail("dedup.lsh_bands * lsh_rows must equal minhash_permutations");
        }
    }
    if (c.similarity_threshold < 0.0 || c.similarity_threshold > 1.0) {
        return fail("dedup.similarity_threshold must be in [0,1]");
    }
    if (c.simhash_max_hamming > 64) {
        return fail("dedup.simhash_max_hamming must be <= 64");
    }
    return true;
}

std::string normalize_dedup_text(std::string_view text) {
    std::string out;
    out.reserve(text.size());
    bool pending_space = false;
    bool started = false;
    for (char ch : text) {
        unsigned char c = static_cast<unsigned char>(ch);
        bool ws = c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
        if (ws) {
            if (started) pending_space = true;
            continue;
        }
        if (pending_space) {
            out.push_back(' ');
            pending_space = false;
        }
        if (c >= 'A' && c <= 'Z') out.push_back(static_cast<char>(c - 'A' + 'a'));
        else out.push_back(static_cast<char>(c));
        started = true;
    }
    return out;
}

static bool word_byte(unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
           c == '\'' || c >= 0x80;
}

static std::vector<uint64_t> token_hashes(const std::string& normalized) {
    std::vector<uint64_t> tokens;
    std::string current;
    for (unsigned char c : normalized) {
        if (word_byte(c)) {
            current.push_back(static_cast<char>(c));
        } else if (!current.empty()) {
            tokens.push_back(fnv1a64(current));
            current.clear();
        }
    }
    if (!current.empty()) tokens.push_back(fnv1a64(current));
    return tokens;
}

DedupIndex::Fingerprint DedupIndex::fingerprint(std::string_view text) const {
    Fingerprint fp;
    std::string normalized = normalize_dedup_text(text);
    fp.exact_hash = sha256_hex(normalized);
    std::vector<uint64_t> tokens = token_hashes(normalized);
    if (tokens.size() >= config_.shingle_size && config_.shingle_size > 0) {
        std::set<uint64_t> unique_shingles;
        for (size_t i = 0; i + config_.shingle_size <= tokens.size(); ++i) {
            uint64_t h = 0x243F6A8885A308D3ULL;
            for (uint32_t k = 0; k < config_.shingle_size; ++k) {
                h = hash_combine(h, tokens[i + k]);
            }
            unique_shingles.insert(h);
        }
        fp.shingles.assign(unique_shingles.begin(), unique_shingles.end());
    } else {
        // Short chunks still get a deterministic shingle set of size one.
        fp.shingles.push_back(fnv1a64(normalized));
    }

    const uint32_t perms = config_.minhash_permutations;
    fp.minhash.assign(perms, 0xFFFFFFFFu);
    if (!fp.shingles.empty()) {
        for (uint32_t p = 0; p < perms; ++p) {
            uint64_t seed = splitmix64(0x9E3779B97F4A7C15ULL + static_cast<uint64_t>(p) * 0x100000001B3ULL);
            uint64_t best = 0xFFFFFFFFULL;
            for (uint64_t shingle : fp.shingles) {
                uint64_t v = splitmix64(shingle ^ seed);
                uint64_t v32 = (v >> 32) & 0xFFFFFFFFULL;
                if (v32 < best) best = v32;
            }
            fp.minhash[p] = static_cast<uint32_t>(best);
        }
    }

    std::array<int32_t, 64> accum{};
    accum.fill(0);
    for (uint64_t shingle : fp.shingles) {
        uint64_t h = splitmix64(shingle ^ 0xD6E8FEB86659FD93ULL);
        for (uint32_t bit = 0; bit < 64; ++bit) {
            if ((h >> bit) & 1ULL) ++accum[bit];
            else --accum[bit];
        }
    }
    uint64_t simhash = 0;
    for (uint32_t bit = 0; bit < 64; ++bit) {
        if (accum[bit] > 0) simhash |= (1ULL << bit);
    }
    fp.simhash = simhash;
    return fp;
}

static std::string minhash_hex(const std::vector<uint32_t>& minhash) {
    static const char* digits = "0123456789abcdef";
    std::string out;
    out.reserve(minhash.size() * 8);
    for (uint32_t v : minhash) {
        for (int shift = 28; shift >= 0; shift -= 4) {
            out.push_back(digits[(v >> shift) & 0xF]);
        }
    }
    return out;
}

static bool parse_minhash_hex(std::string_view hex, std::vector<uint32_t>* out) {
    if (!out || hex.size() % 8 != 0) return false;
    out->clear();
    out->reserve(hex.size() / 8);
    auto nibble = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return 10 + c - 'a';
        if (c >= 'A' && c <= 'F') return 10 + c - 'A';
        return -1;
    };
    for (size_t i = 0; i < hex.size(); i += 8) {
        uint32_t v = 0;
        for (size_t j = 0; j < 8; ++j) {
            int d = nibble(hex[i + j]);
            if (d < 0) return false;
            v = (v << 4) | static_cast<uint32_t>(d);
        }
        out->push_back(v);
    }
    return true;
}

std::string DedupIndex::band_key(const Entry& entry, uint32_t band) const {
    std::string key;
    key.reserve(config_.lsh_rows * 4);
    uint32_t start = band * config_.lsh_rows;
    for (uint32_t r = 0; r < config_.lsh_rows; ++r) {
        uint32_t v = entry.minhash[start + r];
        key.push_back(static_cast<char>((v >> 24) & 0xFF));
        key.push_back(static_cast<char>((v >> 16) & 0xFF));
        key.push_back(static_cast<char>((v >> 8) & 0xFF));
        key.push_back(static_cast<char>(v & 0xFF));
    }
    return key;
}

double jaccard_similarity(const std::vector<uint64_t>& a, const std::vector<uint64_t>& b) {
    if (a.empty() && b.empty()) return 1.0;
    if (a.empty() || b.empty()) return 0.0;
    size_t i = 0, j = 0, intersection = 0, union_count = 0;
    while (i < a.size() && j < b.size()) {
        if (a[i] == b[j]) {
            ++intersection;
            ++union_count;
            ++i;
            ++j;
        } else if (a[i] < b[j]) {
            ++union_count;
            ++i;
        } else {
            ++union_count;
            ++j;
        }
    }
    union_count += (a.size() - i) + (b.size() - j);
    if (union_count == 0) return 0.0;
    return static_cast<double>(intersection) / static_cast<double>(union_count);
}

uint32_t hamming_distance64(uint64_t a, uint64_t b) {
    uint64_t x = a ^ b;
    uint32_t count = 0;
    while (x) {
        x &= (x - 1);
        ++count;
    }
    return count;
}

DedupIndex::DedupIndex(DedupConfig config) : config_(config) {}

void DedupIndex::clear() {
    entries_.clear();
    exact_index_.clear();
    lsh_.clear();
    doc_hashes_.clear();
}

DedupDecision DedupIndex::check(std::string_view id, std::string_view text) const {
    return check_internal(id, text, nullptr);
}

DedupDecision DedupIndex::check_internal(std::string_view /*id*/, std::string_view text,
                                         Fingerprint* fp_out) const {
    DedupDecision decision;
    Fingerprint fp = fingerprint(text);
    if (fp_out) *fp_out = fp;
    if (config_.exact) {
        auto it = exact_index_.find(fp.exact_hash);
        if (it != exact_index_.end() && it->second < entries_.size()) {
            decision.duplicate = true;
            decision.exact = true;
            decision.matched_id = entries_[it->second].id;
            decision.similarity = 1.0;
            decision.reason = "exact";
            return decision;
        }
    }
    if (!config_.near_duplicate) return decision;

    std::set<size_t> candidates;
    for (uint32_t band = 0; band < config_.lsh_bands; ++band) {
        Entry tmp;
        tmp.minhash = fp.minhash;
        std::string key = band_key(tmp, band);
        auto it = lsh_.find(key);
        if (it == lsh_.end()) continue;
        for (size_t idx : it->second) candidates.insert(idx);
    }
    double best_similarity = -1.0;
    size_t best_index = entries_.size();
    for (size_t idx : candidates) {
        if (idx >= entries_.size()) continue;
        const Entry& other = entries_[idx];
        double sim = jaccard_similarity(fp.shingles, other.shingles);
        if (sim < config_.similarity_threshold) continue;
        if (config_.require_simhash &&
            hamming_distance64(fp.simhash, other.simhash) > config_.simhash_max_hamming) {
            continue;
        }
        if (sim > best_similarity || (sim == best_similarity && idx < best_index)) {
            best_similarity = sim;
            best_index = idx;
        }
    }
    if (best_index < entries_.size()) {
        decision.duplicate = true;
        decision.near = true;
        decision.matched_id = entries_[best_index].id;
        decision.similarity = best_similarity;
        decision.reason = "near";
    }
    return decision;
}

void DedupIndex::insert_entry(const std::string& id, Fingerprint&& fp) {
    Entry entry;
    entry.id = id;
    entry.exact_hash = fp.exact_hash;
    entry.shingles = std::move(fp.shingles);
    entry.minhash = std::move(fp.minhash);
    entry.simhash = fp.simhash;
    size_t index = entries_.size();
    entries_.push_back(std::move(entry));
    const Entry& stored = entries_.back();
    if (config_.exact && exact_index_.find(stored.exact_hash) == exact_index_.end()) {
        exact_index_[stored.exact_hash] = index;
    }
    if (config_.near_duplicate) {
        for (uint32_t band = 0; band < config_.lsh_bands; ++band) {
            lsh_[band_key(stored, band)].push_back(index);
        }
    }
}

DedupDecision DedupIndex::check_and_insert(const std::string& id, std::string_view text) {
    Fingerprint fp;
    DedupDecision decision = check_internal(id, text, &fp);
    if (decision.duplicate) return decision;
    insert_entry(id, std::move(fp));
    return decision;
}

bool DedupIndex::check_document(const std::string& doc_hash, std::string* matched_doc) const {
    if (!config_.document_exact) return false;
    auto it = doc_hashes_.find(doc_hash);
    if (it == doc_hashes_.end()) return false;
    if (matched_doc) *matched_doc = it->second;
    return true;
}

void DedupIndex::insert_document(const std::string& doc_hash, const std::string& doc_id) {
    if (!config_.document_exact) return;
    if (doc_hashes_.find(doc_hash) == doc_hashes_.end()) {
        doc_hashes_[doc_hash] = doc_id;
    }
}

JsonValue DedupIndex::to_json() const {
    JsonValue root = JsonValue::object();
    root.set("schema", JsonValue("qwan.dedup.state.v1"));
    JsonValue entries = JsonValue::array();
    for (const Entry& e : entries_) {
        JsonValue obj = JsonValue::object();
        obj.set("id", JsonValue(e.id));
        obj.set("exact", JsonValue(e.exact_hash));
        obj.set("simhash", JsonValue(hex_u64(e.simhash)));
        obj.set("minhash", JsonValue(minhash_hex(e.minhash)));
        std::string shingles;
        for (size_t i = 0; i < e.shingles.size(); ++i) {
            if (i) shingles.push_back(',');
            shingles += hex_u64(e.shingles[i]);
        }
        obj.set("shingles", JsonValue(std::move(shingles)));
        entries.push(std::move(obj));
    }
    root.set("entries", std::move(entries));
    JsonValue docs = JsonValue::object();
    for (const auto& kv : doc_hashes_) docs.set(kv.first, JsonValue(kv.second));
    root.set("doc_hashes", std::move(docs));
    return root;
}

bool DedupIndex::from_json(const JsonValue& value, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (!value.is_object()) return fail("dedup state is not an object");
    const JsonValue* entries = value.get_array("entries");
    if (!entries) return fail("dedup state missing entries array");
    clear();
    for (size_t i = 0; i < entries->items().size(); ++i) {
        const JsonValue& obj = entries->items()[i];
        if (!obj.is_object()) return fail("dedup entry is not an object");
        Entry e;
        e.id = obj.get_string("id");
        e.exact_hash = obj.get_string("exact");
        std::string sim_hex = obj.get_string("simhash");
        std::vector<uint8_t> sim_bytes;
        if (!parse_hex_bytes(sim_hex, &sim_bytes) || sim_bytes.size() != 8) {
            return fail("invalid dedup simhash in entry " + std::to_string(i));
        }
        e.simhash = 0;
        for (uint8_t b : sim_bytes) e.simhash = (e.simhash << 8) | b;
        if (!parse_minhash_hex(obj.get_string("minhash"), &e.minhash)) {
            return fail("invalid dedup minhash in entry " + std::to_string(i));
        }
        if (e.minhash.size() != config_.minhash_permutations) {
            return fail("dedup minhash length mismatch in entry " + std::to_string(i));
        }
        std::string shingle_str = obj.get_string("shingles");
        if (!shingle_str.empty()) {
            size_t start = 0;
            while (start <= shingle_str.size()) {
                size_t comma = shingle_str.find(',', start);
                std::string item = shingle_str.substr(
                    start, comma == std::string::npos ? std::string::npos : comma - start);
                if (item.size() != 16) return fail("invalid dedup shingle hex");
                uint64_t v = 0;
                for (char c : item) {
                    int d = -1;
                    if (c >= '0' && c <= '9') d = c - '0';
                    else if (c >= 'a' && c <= 'f') d = 10 + c - 'a';
                    else if (c >= 'A' && c <= 'F') d = 10 + c - 'A';
                    if (d < 0) return fail("invalid dedup shingle hex");
                    v = (v << 4) | static_cast<uint64_t>(d);
                }
                e.shingles.push_back(v);
                if (comma == std::string::npos) break;
                start = comma + 1;
            }
        }
        if (e.exact_hash.empty()) return fail("dedup entry missing exact hash");
        size_t index = entries_.size();
        entries_.push_back(std::move(e));
        const Entry& stored = entries_.back();
        if (config_.exact && exact_index_.find(stored.exact_hash) == exact_index_.end()) {
            exact_index_[stored.exact_hash] = index;
        }
        if (config_.near_duplicate) {
            for (uint32_t band = 0; band < config_.lsh_bands; ++band) {
                lsh_[band_key(stored, band)].push_back(index);
            }
        }
    }
    if (const JsonValue* docs = value.get_object("doc_hashes")) {
        for (const auto& kv : docs->members()) {
            doc_hashes_[kv.first] = kv.second.as_string_or();
        }
    }
    return true;
}

}  // namespace qwan::pipeline
