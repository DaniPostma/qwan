#pragma once

#include "tokenizer_types.hpp"

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace qwan::tokenizer {

struct VocabEntry {
    int32_t id = 0;
    std::string token;
    TokenType type = TokenType::Normal;
    double score = 0.0;
};

struct MergeRule {
    int32_t left = 0;
    int32_t right = 0;
    int32_t result = 0;
    int32_t rank = 0;
};

class VocabTable {
public:
    VocabTable() = default;

    void clear();
    size_t size() const { return entries_.size(); }
    bool empty() const { return entries_.empty(); }

    const std::vector<VocabEntry>& entries() const { return entries_; }
    const VocabEntry* entry(int32_t id) const;
    const std::string* token(int32_t id) const;
    TokenType token_type(int32_t id) const;
    double score(int32_t id) const;

    int32_t find(const std::string& token) const;
    int32_t add_token(const std::string& token, TokenType type, double score = 0.0);
    bool set_type(int32_t id, TokenType type);
    bool set_score(int32_t id, double score);

    const std::vector<MergeRule>& merges() const { return merges_; }
    void set_merges(const std::vector<MergeRule>& merges);
    void add_merge(int32_t left, int32_t right, int32_t result, int32_t rank);
    bool find_merge(int32_t left, int32_t right, int32_t& result, int32_t& rank) const;
    int32_t merge_result(int32_t left, int32_t right) const;

    bool validate(const TokenizerConfig& config,
                  const SpecialTokens& special,
                  std::string* error = nullptr) const;

    // Assigns ids for non-empty special strings, adding missing Control (or
    // Unknown for unk) entries in deterministic order: unk, bos, eos, pad, mask.
    void ensure_special_tokens(SpecialTokens& special);

    // Looks up special ids from the existing vocabulary without adding entries.
    bool remap_special_tokens(SpecialTokens& special) const;

private:
    struct PairInfo {
        int32_t result = -1;
        int32_t rank = 0x7FFFFFFF;
    };

    static uint64_t pair_key(int32_t left, int32_t right);
    void rebuild_merge_index();

    std::vector<VocabEntry> entries_;
    std::unordered_map<std::string, int32_t> index_;
    std::vector<MergeRule> merges_;
    std::unordered_map<uint64_t, PairInfo> merge_index_;
};

}  // namespace qwan::tokenizer
