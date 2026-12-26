#include "vocab_table.hpp"

#include <cmath>
#include <cstdint>
#include <limits>
#include <utility>

namespace qwan::tokenizer {

void VocabTable::clear() {
    entries_.clear();
    index_.clear();
    merges_.clear();
    merge_index_.clear();
}

uint64_t VocabTable::pair_key(int32_t left, int32_t right) {
    return (static_cast<uint64_t>(static_cast<uint32_t>(left)) << 32) |
           static_cast<uint64_t>(static_cast<uint32_t>(right));
}

const VocabEntry* VocabTable::entry(int32_t id) const {
    if (id < 0) return nullptr;
    size_t u = static_cast<size_t>(id);
    if (u >= entries_.size()) return nullptr;
    return &entries_[u];
}

const std::string* VocabTable::token(int32_t id) const {
    const VocabEntry* e = entry(id);
    return e ? &e->token : nullptr;
}

TokenType VocabTable::token_type(int32_t id) const {
    const VocabEntry* e = entry(id);
    return e ? e->type : TokenType::Unknown;
}

double VocabTable::score(int32_t id) const {
    const VocabEntry* e = entry(id);
    return e ? e->score : 0.0;
}

int32_t VocabTable::find(const std::string& token) const {
    auto it = index_.find(token);
    if (it == index_.end()) return -1;
    return it->second;
}

int32_t VocabTable::add_token(const std::string& token, TokenType type, double score) {
    auto it = index_.find(token);
    if (it != index_.end()) {
        return it->second;
    }
    int32_t id = static_cast<int32_t>(entries_.size());
    VocabEntry e;
    e.id = id;
    e.token = token;
    e.type = type;
    e.score = score;
    entries_.push_back(std::move(e));
    index_[token] = id;
    return id;
}

bool VocabTable::set_type(int32_t id, TokenType type) {
    if (id < 0 || static_cast<size_t>(id) >= entries_.size()) return false;
    entries_[static_cast<size_t>(id)].type = type;
    return true;
}

bool VocabTable::set_score(int32_t id, double score) {
    if (id < 0 || static_cast<size_t>(id) >= entries_.size()) return false;
    entries_[static_cast<size_t>(id)].score = score;
    return true;
}

void VocabTable::rebuild_merge_index() {
    merge_index_.clear();
    merge_index_.reserve(merges_.size());
    for (const MergeRule& m : merges_) {
        PairInfo info;
        info.result = m.result;
        info.rank = m.rank;
        merge_index_[pair_key(m.left, m.right)] = info;
    }
}

void VocabTable::set_merges(const std::vector<MergeRule>& merges) {
    merges_ = merges;
    rebuild_merge_index();
}

void VocabTable::add_merge(int32_t left, int32_t right, int32_t result, int32_t rank) {
    MergeRule m;
    m.left = left;
    m.right = right;
    m.result = result;
    m.rank = rank;
    merges_.push_back(m);
    PairInfo info;
    info.result = result;
    info.rank = rank;
    merge_index_[pair_key(left, right)] = info;
}

bool VocabTable::find_merge(int32_t left, int32_t right, int32_t& result, int32_t& rank) const {
    auto it = merge_index_.find(pair_key(left, right));
    if (it == merge_index_.end()) return false;
    result = it->second.result;
    rank = it->second.rank;
    return true;
}

int32_t VocabTable::merge_result(int32_t left, int32_t right) const {
    int32_t result = -1;
    int32_t rank = 0;
    if (!find_merge(left, right, result, rank)) return -1;
    return result;
}

bool VocabTable::validate(const TokenizerConfig& config,
                          const SpecialTokens& special,
                          std::string* error) const {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (entries_.empty()) return fail("empty vocabulary");
    for (size_t i = 0; i < entries_.size(); ++i) {
        const VocabEntry& e = entries_[i];
        if (e.id != static_cast<int32_t>(i)) return fail("vocab id is not dense/sequential");
        if (e.token.empty()) return fail("vocab contains empty token string");
        if (static_cast<uint8_t>(e.type) > static_cast<uint8_t>(TokenType::UserDefined)) {
            return fail("vocab token type out of range");
        }
        if (!std::isfinite(e.score)) return fail("vocab score is not finite");
        if (e.type == TokenType::Byte && e.token.empty()) return fail("empty byte token");
    }
    if (index_.size() != entries_.size()) return fail("vocab index size mismatch");

    if (special.unk.empty()) return fail("unknown special token string is empty");
    std::vector<const std::string*> specials = {
        &special.unk, &special.bos, &special.eos, &special.pad, &special.mask};
    const int32_t ids[5] = {
        special.unk_id, special.bos_id, special.eos_id, special.pad_id, special.mask_id};
    for (size_t i = 0; i < specials.size(); ++i) {
        const std::string& name = *specials[i];
        int32_t id = ids[i];
        if (name.empty()) {
            if (id != -1) return fail("disabled special token has a non -1 id");
            continue;
        }
        if (id < 0 || static_cast<size_t>(id) >= entries_.size()) {
            return fail("special token id is out of range");
        }
        if (entries_[static_cast<size_t>(id)].token != name) {
            return fail("special token id does not match its string");
        }
        for (size_t j = 0; j < i; ++j) {
            if (*specials[j] == name) return fail("duplicate special token strings");
        }
    }
    if (special.unk_id < 0) return fail("unk special token must be bound");

    if (static_cast<uint8_t>(config.type) > static_cast<uint8_t>(TokenizerType::Unigram)) {
        return fail("tokenizer type out of range");
    }

    std::vector<uint8_t> seen_rank(merges_.size(), 0);
    for (const MergeRule& m : merges_) {
        if (m.left < 0 || m.right < 0 || m.result < 0 ||
            static_cast<size_t>(m.left) >= entries_.size() ||
            static_cast<size_t>(m.right) >= entries_.size() ||
            static_cast<size_t>(m.result) >= entries_.size()) {
            return fail("merge rule references out-of-range id");
        }
        if (m.rank < 0 || static_cast<size_t>(m.rank) >= merges_.size()) {
            return fail("merge rank out of range");
        }
        if (seen_rank[static_cast<size_t>(m.rank)]) return fail("duplicate merge rank");
        seen_rank[static_cast<size_t>(m.rank)] = 1;
        const std::string& ls = entries_[static_cast<size_t>(m.left)].token;
        const std::string& rs = entries_[static_cast<size_t>(m.right)].token;
        const std::string& out = entries_[static_cast<size_t>(m.result)].token;
        if (ls.size() + rs.size() != out.size() || out.compare(0, ls.size(), ls) != 0 ||
            out.compare(ls.size(), rs.size(), rs) != 0) {
            return fail("merge result token is not left+right concatenation");
        }
        TokenType rt = entries_[static_cast<size_t>(m.result)].type;
        if (rt != TokenType::Normal && rt != TokenType::UserDefined) {
            return fail("merge result token has invalid type");
        }
    }
    if (merge_index_.size() != merges_.size()) {
        // A repeated (left,right) pair would have failed rank uniqueness only if
        // same pair; reject duplicates explicitly.
        return fail("duplicate merge pair");
    }
    return true;
}

void VocabTable::ensure_special_tokens(SpecialTokens& special) {
    if (special.unk.empty()) special.unk = "<unk>";
    struct Item {
        std::string* name;
        int32_t* id;
        TokenType type;
    };
    Item items[5] = {
        {&special.unk, &special.unk_id, TokenType::Unknown},
        {&special.bos, &special.bos_id, TokenType::Control},
        {&special.eos, &special.eos_id, TokenType::Control},
        {&special.pad, &special.pad_id, TokenType::Control},
        {&special.mask, &special.mask_id, TokenType::Control},
    };
    for (Item& it : items) {
        if (it.name->empty()) {
            *it.id = -1;
            continue;
        }
        int32_t id = find(*it.name);
        if (id < 0) {
            id = add_token(*it.name, it.type, 0.0);
        }
        *it.id = id;
    }
}

bool VocabTable::remap_special_tokens(SpecialTokens& special) const {
    bool ok = true;
    struct Item {
        const std::string* name;
        int32_t* id;
    };
    Item items[5] = {
        {&special.unk, &special.unk_id},
        {&special.bos, &special.bos_id},
        {&special.eos, &special.eos_id},
        {&special.pad, &special.pad_id},
        {&special.mask, &special.mask_id},
    };
    for (Item& it : items) {
        if (it.name->empty()) {
            *it.id = -1;
            continue;
        }
        int32_t id = find(*it.name);
        *it.id = id;
        if (id < 0) ok = false;
    }
    return ok;
}

}  // namespace qwan::tokenizer
