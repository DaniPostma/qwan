// QWAN Qbin v2 index layer — in-memory inverted index implementation.
#include "inverted_index.hpp"

#include <algorithm>
#include <limits>
#include <unordered_map>
#include <unordered_set>

#include "codec.hpp"

namespace qbin {
namespace index {

// ---------------------------------------------------------------------------
// PostingCursor
// ---------------------------------------------------------------------------

PostingCursor::PostingCursor(const InvertedIndex* index, TermId term_id)
    : index_(index), term_id_(term_id) {
    reset();
}

void PostingCursor::reset() {
    term_ = nullptr;
    skips_ = nullptr;
    block_cursor_ = kInvalidBlock;
    pos_ = 0;
    ended_ = false;
    block_.clear();
    if (index_ == nullptr) return;
    const TermInfo* info = index_->term_info(term_id_);
    if (info == nullptr || info->block_count == 0) {
        ended_ = true;
        return;
    }
    size_t count = 0;
    const SkipEntry* arr = index_->skip_entries(term_id_, count);
    if (arr == nullptr || count == 0) {
        ended_ = true;
        return;
    }
    term_ = info;
    skips_ = arr;
}

bool PostingCursor::valid() const noexcept {
    return term_ != nullptr && !ended_ && block_cursor_ != kInvalidBlock && pos_ < block_.size();
}

DocId PostingCursor::doc_id() const noexcept {
    return valid() ? block_[pos_].doc_id : kInvalidDocId;
}

const Posting& PostingCursor::posting() const noexcept {
    static const Posting kEmpty{};
    return valid() ? block_[pos_] : kEmpty;
}

bool PostingCursor::load_block(uint32_t ordinal) {
    if (index_ == nullptr || term_ == nullptr || skips_ == nullptr) return false;
    if (ordinal >= term_->block_count) return false;
    size_t count = 0;
    const SkipEntry* arr = index_->skip_entries(term_->term_id, count);
    if (arr == nullptr || ordinal >= count) return false;
    std::vector<Posting> decoded;
    if (!index_->load_block_for(arr[ordinal], decoded)) return false;
    if (decoded.empty()) return false;
    block_.swap(decoded);
    block_cursor_ = ordinal;
    pos_ = 0;
    return true;
}

bool PostingCursor::next() {
    if (term_ == nullptr || ended_) return false;
    if (block_cursor_ == kInvalidBlock) {
        if (!load_block(0)) {
            ended_ = true;
            block_.clear();
            pos_ = 0;
            return false;
        }
        return valid();
    }
    if (pos_ + 1 < block_.size()) {
        ++pos_;
        return true;
    }
    if (block_cursor_ + 1 >= term_->block_count) {
        ended_ = true;
        block_cursor_ = kInvalidBlock;
        pos_ = 0;
        block_.clear();
        return false;
    }
    if (!load_block(block_cursor_ + 1)) {
        ended_ = true;
        block_cursor_ = kInvalidBlock;
        pos_ = 0;
        block_.clear();
        return false;
    }
    return valid();
}

bool PostingCursor::seek(DocId target) {
    if (term_ == nullptr || ended_ || skips_ == nullptr) return false;
    if (block_cursor_ == kInvalidBlock) {
        if (!load_block(0)) {
            ended_ = true;
            return false;
        }
        if (block_[0].doc_id >= target) return true;
    }
    if (valid() && doc_id() >= target) return true;

    const uint32_t block_count = term_->block_count;
    uint32_t cur = block_cursor_;
    if (cur >= block_count) {
        ended_ = true;
        block_cursor_ = kInvalidBlock;
        pos_ = 0;
        block_.clear();
        return false;
    }

    if (skips_[cur].last_doc_id >= target) {
        const size_t start = valid() ? pos_ + 1 : pos_;
        for (size_t j = start; j < block_.size(); ++j) {
            if (block_[j].doc_id >= target) {
                pos_ = j;
                return true;
            }
        }
        ++cur;
    } else {
        ++cur;
    }

    if (cur >= block_count) {
        ended_ = true;
        block_cursor_ = kInvalidBlock;
        pos_ = 0;
        block_.clear();
        return false;
    }

    // Binary search skip entries for the first block whose last_doc_id >= target.
    uint32_t lo = cur;
    uint32_t hi = block_count;
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2;
        if (skips_[mid].last_doc_id < target) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    if (lo >= block_count) {
        ended_ = true;
        block_cursor_ = kInvalidBlock;
        pos_ = 0;
        block_.clear();
        return false;
    }
    if (!load_block(lo)) {
        ended_ = true;
        block_cursor_ = kInvalidBlock;
        pos_ = 0;
        block_.clear();
        return false;
    }
    for (size_t j = 0; j < block_.size(); ++j) {
        if (block_[j].doc_id >= target) {
            pos_ = j;
            return true;
        }
    }
    ended_ = true;
    block_cursor_ = kInvalidBlock;
    pos_ = 0;
    block_.clear();
    return false;
}

// ---------------------------------------------------------------------------
// InvertedIndex
// ---------------------------------------------------------------------------

void InvertedIndex::clear() {
    analyzer_config_ = AnalyzerConfig{};
    doc_recs_.clear();
    content_blob_.clear();
    term_str_blob_.clear();
    terms_.clear();
    term_strings_.clear();
    postings_.clear();
    skips_.clear();
    doc_map_.clear();
    total_terms_ = 0;
    avgdl_ = 0.0;
}

void InvertedIndex::build_from_raw(const std::vector<Document>& documents, AnalyzerConfig cfg) {
    build_from_documents(documents, cfg);
}

void InvertedIndex::build_from_documents(const std::vector<Document>& documents, AnalyzerConfig cfg) {
    clear();
    analyzer_config_ = cfg;

    if (documents.size() > static_cast<size_t>(UINT32_MAX)) {
        throw_index_error(IndexErrorCode::invalid_layout, "too many documents for u32 doc ids");
    }

    const Analyzer analyzer = make_analyzer(cfg);
    doc_recs_.reserve(documents.size());
    doc_map_.reserve(documents.size());

    std::unordered_map<std::string, std::vector<Posting>> lists;
    std::unordered_set<std::string> seen_ids;
    seen_ids.reserve(documents.size());

    uint64_t total_terms = 0;

    for (size_t i = 0; i < documents.size(); ++i) {
        const Document& doc = documents[i];
        if (doc.id.empty()) {
            throw_index_error(IndexErrorCode::invalid_layout, "document id must not be empty");
        }
        if (doc.id.size() > static_cast<size_t>(UINT32_MAX)) {
            throw_index_error(IndexErrorCode::invalid_layout, "document id exceeds u32 length");
        }
        if (!seen_ids.insert(doc.id).second) {
            throw_index_error(IndexErrorCode::invalid_layout, "duplicate document id: " + doc.id);
        }

        std::unordered_map<std::string, uint32_t> tf;
        uint32_t doc_len = 0;
        analyzer(doc.text, [&tf, &doc_len](std::string_view tok) {
            if (tok.empty()) return;
            std::string key(tok);
            auto it = tf.find(key);
            if (it == tf.end()) {
                tf.emplace(std::move(key), 1u);
            } else {
                ++it->second;
            }
            ++doc_len;
        });

        DocRec rec;
        rec.internal_id = static_cast<uint32_t>(i);
        rec.flags = 0;
        rec.id_off = content_blob_.size();
        rec.id_len = doc.id.size();
        content_blob_.insert(content_blob_.end(), doc.id.begin(), doc.id.end());
        rec.content_off = content_blob_.size();
        rec.content_len = doc.text.size();
        content_blob_.insert(content_blob_.end(), doc.text.begin(), doc.text.end());
        rec.meta_off = content_blob_.size();
        rec.meta_len = doc.metadata.size();
        content_blob_.insert(content_blob_.end(), doc.metadata.begin(), doc.metadata.end());
        rec.content_crc32c = crc32c(doc.text.data(), doc.text.size());
        rec.doc_len = doc_len;
        doc_recs_.push_back(rec);

        total_terms += static_cast<uint64_t>(doc_len);

        for (const auto& kv : tf) {
            lists[kv.first].push_back(Posting{static_cast<DocId>(i), kv.second});
        }
    }

    // External id -> internal id map, sorted by external id bytes.
    for (const DocRec& rec : doc_recs_) {
        DocIdEntry e;
        e.internal_id = rec.internal_id;
        e.id_len = static_cast<uint32_t>(rec.id_len);
        e.id_off = rec.id_off;
        e.content_off = rec.content_off;
        e.content_len = rec.content_len;
        doc_map_.push_back(e);
    }
    std::sort(doc_map_.begin(), doc_map_.end(),
              [this](const DocIdEntry& a, const DocIdEntry& b) {
                  const std::string_view av = entry_id_view(a);
                  const std::string_view bv = entry_id_view(b);
                  if (av != bv) return av < bv;
                  return a.internal_id < b.internal_id;
              });

    // Sort terms lexicographically so term ids are deterministic.
    std::vector<std::string> names;
    names.reserve(lists.size());
    for (const auto& kv : lists) names.push_back(kv.first);
    std::sort(names.begin(), names.end());
    term_strings_ = names;
    terms_.reserve(names.size());
    term_str_blob_.reserve(term_str_blob_.size());
    postings_.reserve(documents.size() * 8 + 64);

    for (size_t ti = 0; ti < names.size(); ++ti) {
        const std::string& name = names[ti];
        auto found = lists.find(name);
        if (found == lists.end() || found->second.empty()) {
            throw_index_error(IndexErrorCode::invalid_layout, "internal term list missing");
        }
        const std::vector<Posting>& list = found->second;
        if (list.size() > static_cast<size_t>(UINT32_MAX)) {
            throw_index_error(IndexErrorCode::invalid_layout, "term doc frequency exceeds u32");
        }
        if (name.size() > static_cast<size_t>(UINT32_MAX) ||
            term_str_blob_.size() > static_cast<size_t>(UINT32_MAX) ||
            term_str_blob_.size() + name.size() > static_cast<size_t>(UINT32_MAX)) {
            throw_index_error(IndexErrorCode::invalid_layout, "term string blob exceeds u32 offsets");
        }
        if (skips_.size() > static_cast<size_t>(UINT32_MAX)) {
            throw_index_error(IndexErrorCode::invalid_layout, "skip table exceeds u32 offsets");
        }

        TermInfo info;
        info.term_id = static_cast<TermId>(ti);
        info.doc_freq = static_cast<uint32_t>(list.size());
        info.postings_off = postings_.size();
        info.block_start = static_cast<uint32_t>(skips_.size());
        info.term_off = static_cast<uint32_t>(term_str_blob_.size());
        info.term_len = static_cast<uint32_t>(name.size());
        term_str_blob_.append(name);

        uint32_t block_index = 0;
        uint32_t prefix_count = 0;
        for (size_t start = 0; start < list.size(); start += kPostingBlockSize) {
            const size_t count =
                std::min<size_t>(kPostingBlockSize, list.size() - start);
            if (skips_.size() >= static_cast<size_t>(UINT32_MAX)) {
                throw_index_error(IndexErrorCode::invalid_layout, "skip table exceeds u32 offsets");
            }
            const uint64_t block_off = postings_.size();
            const PostingBlockHeader hdr =
                append_posting_block(postings_, list.data() + start, count);
            prefix_count += static_cast<uint32_t>(count);
            SkipEntry sk;
            sk.term_id = info.term_id;
            sk.block_index = block_index++;
            sk.last_doc_id = hdr.last_doc_id;
            sk.prefix_count = prefix_count;
            sk.postings_off = block_off;
            skips_.push_back(sk);
        }
        info.block_count = block_index;

        if (terms_.size() != ti) {
            throw_index_error(IndexErrorCode::invalid_layout, "term table ordering invariant");
        }
        terms_.push_back(info);
    }

    total_terms_ = total_terms;
    avgdl_ = doc_recs_.empty()
                 ? 0.0
                 : static_cast<double>(total_terms) / static_cast<double>(doc_recs_.size());
}

BM25Stats InvertedIndex::bm25_stats() const noexcept {
    BM25Stats stats;
    stats.doc_count = doc_count();
    stats.total_terms = total_terms_;
    stats.avgdl = avgdl_;
    return stats;
}

const TermInfo* InvertedIndex::lookup(std::string_view term) const {
    auto it = std::lower_bound(
        term_strings_.begin(), term_strings_.end(), term,
        [](const std::string& a, std::string_view b) { return std::string_view(a) < b; });
    if (it == term_strings_.end() || std::string_view(*it) != term) return nullptr;
    const size_t index = static_cast<size_t>(it - term_strings_.begin());
    if (index >= terms_.size()) return nullptr;
    return &terms_[index];
}

const TermInfo* InvertedIndex::term_info(TermId id) const noexcept {
    if (id >= terms_.size()) return nullptr;
    return &terms_[id];
}

std::string_view InvertedIndex::term_string(TermId id) const {
    const TermInfo* info = term_info(id);
    if (info == nullptr) return {};
    if (info->term_off > term_str_blob_.size() ||
        info->term_len > term_str_blob_.size() - info->term_off) {
        return {};
    }
    if (info->term_len == 0) return {};
    return std::string_view(term_str_blob_.data() + info->term_off, info->term_len);
}

uint32_t InvertedIndex::doc_freq(TermId id) const noexcept {
    const TermInfo* info = term_info(id);
    return info == nullptr ? 0u : info->doc_freq;
}

bool InvertedIndex::load_block_for(const SkipEntry& skip, std::vector<Posting>& out) const {
    if (skip.postings_off > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        return false;
    }
    size_t next_offset = 0;
    PostingBlockHeader header;
    if (!decode_posting_block(postings_.data(), postings_.size(),
                              static_cast<size_t>(skip.postings_off), next_offset, header, out,
                              true, nullptr)) {
        return false;
    }
    if (header.last_doc_id != skip.last_doc_id) return false;
    return true;
}

std::vector<Posting> InvertedIndex::decode_postings(TermId id) const {
    const TermInfo* info = term_info(id);
    if (info == nullptr) {
        throw_index_error(IndexErrorCode::term_not_found, "unknown term id");
    }
    std::vector<Posting> out;
    out.reserve(info->doc_freq);
    PostingCursor cursor(this, id);
    while (cursor.next()) out.push_back(cursor.posting());
    return out;
}

std::vector<Posting> InvertedIndex::decode_postings(std::string_view term) const {
    const TermInfo* info = lookup(term);
    if (info == nullptr) {
        throw_index_error(IndexErrorCode::term_not_found, "term not found");
    }
    return decode_postings(info->term_id);
}

bool InvertedIndex::for_each_posting(std::string_view term,
                                     const std::function<void(const Posting&)>& fn) const {
    const TermInfo* info = lookup(term);
    if (info == nullptr) return false;
    PostingCursor cursor(this, info->term_id);
    while (cursor.next()) fn(cursor.posting());
    return true;
}

const SkipEntry* InvertedIndex::skip_entries(TermId id, size_t& count) const noexcept {
    count = 0;
    const TermInfo* info = term_info(id);
    if (info == nullptr || info->block_count == 0) return nullptr;
    if (info->block_start > skips_.size() ||
        static_cast<size_t>(info->block_count) > skips_.size() - info->block_start) {
        return nullptr;
    }
    count = info->block_count;
    return skips_.data() + info->block_start;
}

std::vector<std::string> InvertedIndex::terms_with_prefix(std::string_view prefix,
                                                          size_t max_results) const {
    std::vector<std::string> out;
    if (max_results == 0) return out;
    auto it = std::lower_bound(
        term_strings_.begin(), term_strings_.end(), prefix,
        [](const std::string& a, std::string_view b) { return std::string_view(a) < b; });
    for (; it != term_strings_.end() && out.size() < max_results; ++it) {
        const std::string_view sv(*it);
        if (sv.size() < prefix.size() || sv.substr(0, prefix.size()) != prefix) break;
        out.push_back(*it);
    }
    return out;
}

PostingCursor InvertedIndex::posting_cursor(TermId id) const {
    return PostingCursor(this, id);
}

PostingCursor InvertedIndex::posting_cursor(std::string_view term) const {
    const TermInfo* info = lookup(term);
    if (info == nullptr) return PostingCursor();
    return PostingCursor(this, info->term_id);
}

std::vector<DocId> InvertedIndex::intersect(const std::vector<TermId>& term_ids) const {
    std::vector<DocId> result;
    if (term_ids.empty()) return result;
    for (TermId id : term_ids) {
        if (term_info(id) == nullptr) {
            throw_index_error(IndexErrorCode::term_not_found, "unknown term id in intersect");
        }
    }

    std::vector<PostingCursor> cursors;
    cursors.reserve(term_ids.size());
    for (TermId id : term_ids) {
        PostingCursor cursor(this, id);
        if (!cursor.seek(0)) return result;
        cursors.push_back(std::move(cursor));
    }

    while (true) {
        DocId target = 0;
        for (const PostingCursor& c : cursors) {
            if (!c.valid()) return result;
            if (c.doc_id() > target) target = c.doc_id();
        }
        bool all_same = true;
        for (PostingCursor& c : cursors) {
            if (c.doc_id() != target) {
                all_same = false;
                if (!c.seek(target)) return result;
            }
        }
        if (all_same) {
            result.push_back(target);
            for (PostingCursor& c : cursors) {
                if (!c.next()) return result;
            }
        }
    }
}

std::string_view InvertedIndex::content_view(uint64_t off, uint64_t len) const noexcept {
    if (len == 0) return {};
    if (off > content_blob_.size() || len > content_blob_.size() - off) return {};
    return std::string_view(reinterpret_cast<const char*>(content_blob_.data() + off),
                            static_cast<size_t>(len));
}

std::string_view InvertedIndex::entry_id_view(const DocIdEntry& entry) const noexcept {
    return content_view(entry.id_off, entry.id_len);
}

uint32_t InvertedIndex::doc_length(DocId id) const noexcept {
    if (id >= doc_recs_.size()) return 0;
    return doc_recs_[id].doc_len;
}

std::string_view InvertedIndex::external_id(DocId id) const noexcept {
    if (id >= doc_recs_.size()) return {};
    const DocRec& rec = doc_recs_[id];
    return content_view(rec.id_off, rec.id_len);
}

std::string_view InvertedIndex::document_content(DocId id) const noexcept {
    if (id >= doc_recs_.size()) return {};
    const DocRec& rec = doc_recs_[id];
    return content_view(rec.content_off, rec.content_len);
}

std::string_view InvertedIndex::document_metadata(DocId id) const noexcept {
    if (id >= doc_recs_.size()) return {};
    const DocRec& rec = doc_recs_[id];
    return content_view(rec.meta_off, rec.meta_len);
}

Document InvertedIndex::fetch_document(DocId id) const {
    if (id >= doc_recs_.size()) {
        throw_index_error(IndexErrorCode::doc_not_found, "unknown document id");
    }
    Document doc;
    const std::string_view ext = external_id(id);
    const std::string_view text = document_content(id);
    const std::string_view meta = document_metadata(id);
    if (!ext.empty()) doc.id.assign(ext.data(), ext.size());
    if (!text.empty()) doc.text.assign(text.data(), text.size());
    if (!meta.empty()) doc.metadata.assign(meta.data(), meta.size());
    return doc;
}

DocId InvertedIndex::internal_id_for(std::string_view external_id_value) const noexcept {
    auto it = std::lower_bound(
        doc_map_.begin(), doc_map_.end(), external_id_value,
        [this](const DocIdEntry& entry, std::string_view value) {
            return entry_id_view(entry) < value;
        });
    if (it == doc_map_.end()) return kInvalidDocId;
    if (entry_id_view(*it) != external_id_value) return kInvalidDocId;
    return it->internal_id;
}

}  // namespace index
}  // namespace qbin
