// QWAN Qbin v2 index layer — self-contained index section serialization.
//
// Assumed qbin section 64..70 composite layout (see docs/swarm/A04-report.md):
//   IndexHeader (128 B) + IndexDocs + IndexDocContent + term string blob +
//   IndexTerms + IndexPostings + IndexSkip + IndexDocMap.
#include "index_io.hpp"

#include <algorithm>
#include <cstring>
#include <fstream>
#include <limits>
#include <utility>

#include "codec.hpp"

namespace qbin {
namespace index {

// Friend accessor allowing index_io to populate InvertedIndex private state.
struct IndexIoAccess {
    static void assign(InvertedIndex& idx, AnalyzerConfig cfg, std::vector<DocRec> docs,
                       std::vector<uint8_t> content, std::string termstr,
                       std::vector<TermInfo> terms, std::vector<std::string> term_strings,
                       std::vector<uint8_t> postings, std::vector<SkipEntry> skips,
                       std::vector<DocIdEntry> docmap, uint64_t total_terms, double avgdl) {
        idx.analyzer_config_ = cfg;
        idx.doc_recs_ = std::move(docs);
        idx.content_blob_ = std::move(content);
        idx.term_str_blob_ = std::move(termstr);
        idx.terms_ = std::move(terms);
        idx.term_strings_ = std::move(term_strings);
        idx.postings_ = std::move(postings);
        idx.skips_ = std::move(skips);
        idx.doc_map_ = std::move(docmap);
        idx.total_terms_ = total_terms;
        idx.avgdl_ = avgdl;
    }
};

namespace {

void set_error(IndexError* err, IndexErrorCode code, const std::string& message) {
    if (err != nullptr) {
        err->code = code;
        err->message = message;
    }
}

bool range_ok(uint64_t off, uint64_t len, uint64_t total) noexcept {
    return off <= total && len <= total - off;
}

bool parse_index_payload(const uint8_t* data, size_t size, InvertedIndex* out, IndexError* err) {
    auto fail = [err](IndexErrorCode code, const char* msg) {
        set_error(err, code, msg);
        return false;
    };

    if (data == nullptr) return fail(IndexErrorCode::truncated_data, "null index payload");
    if (size < IndexHeader::kSize) {
        return fail(IndexErrorCode::truncated_data, "index payload shorter than header");
    }
    if (std::memcmp(data, IndexHeader::kMagic, 8) != 0) {
        return fail(IndexErrorCode::invalid_magic, "bad index payload magic");
    }
    const uint16_t version_major = get_u16(data + 8);
    const uint16_t version_minor = get_u16(data + 10);
    if (version_major != 2 || version_minor != 0) {
        return fail(IndexErrorCode::unsupported_version, "unsupported index payload version");
    }
    if (get_u32(data + 12) != IndexHeader::kSize) {
        return fail(IndexErrorCode::invalid_header, "invalid index header size field");
    }
    const uint32_t flags = get_u32(data + 16);
    if ((flags & ~kAnalyzerKnownFlags) != 0) {
        return fail(IndexErrorCode::invalid_header, "unknown index header flags");
    }

    const uint32_t doc_count = get_u32(data + 20);
    const uint32_t term_count = get_u32(data + 24);
    const uint32_t block_count = get_u32(data + 28);
    const uint32_t skip_count = get_u32(data + 32);
    const uint32_t docmap_count = get_u32(data + 36);

    const uint64_t total_terms = get_u64(data + 48);
    const uint64_t content_bytes = get_u64(data + 56);
    const uint64_t docs_bytes = get_u64(data + 64);
    const uint64_t termstr_bytes = get_u64(data + 72);
    const uint64_t terms_bytes = get_u64(data + 80);
    const uint64_t postings_bytes = get_u64(data + 88);
    const uint64_t skips_bytes = get_u64(data + 96);
    const uint64_t docmap_bytes = get_u64(data + 104);
    const uint32_t payload_crc = get_u32(data + 112);
    const uint32_t header_crc = get_u32(data + 116);

    // Header CRC32C over the 128 header bytes with the CRC field zeroed.
    uint8_t header_copy[IndexHeader::kSize];
    std::memcpy(header_copy, data, IndexHeader::kSize);
    std::memset(header_copy + 116, 0, 4);
    if (crc32c(header_copy, sizeof(header_copy)) != header_crc) {
        return fail(IndexErrorCode::crc_mismatch, "index header CRC mismatch");
    }

    const uint64_t payload_size = static_cast<uint64_t>(size) - IndexHeader::kSize;
    if (crc32c(data + IndexHeader::kSize, static_cast<size_t>(payload_size)) != payload_crc) {
        return fail(IndexErrorCode::crc_mismatch, "index payload CRC mismatch");
    }

    // Size-table consistency.
    uint64_t expected = 0;
    if (!checked_mul_u64(doc_count, DocRec::kSize, expected) || expected != docs_bytes) {
        return fail(IndexErrorCode::invalid_layout, "docs_bytes inconsistent with doc_count");
    }
    if (!checked_mul_u64(term_count, 32, expected) || expected != terms_bytes) {
        return fail(IndexErrorCode::invalid_layout, "terms_bytes inconsistent with term_count");
    }
    if (!checked_mul_u64(skip_count, 24, expected) || expected != skips_bytes) {
        return fail(IndexErrorCode::invalid_layout, "skips_bytes inconsistent with skip_count");
    }
    uint64_t entries_bytes = 0;
    if (!checked_mul_u64(docmap_count, DocIdEntry::kSize, entries_bytes)) {
        return fail(IndexErrorCode::integer_overflow, "docmap size overflow");
    }
    uint64_t docmap_expected = 0;
    if (!checked_add_u64(DocIdMapHeader::kSize, entries_bytes, docmap_expected) ||
        docmap_expected != docmap_bytes) {
        return fail(IndexErrorCode::invalid_layout, "docmap_bytes inconsistent with docmap_count");
    }
    if (docmap_count != doc_count) {
        return fail(IndexErrorCode::invalid_layout, "docmap_count must equal doc_count");
    }
    if (skip_count != block_count) {
        return fail(IndexErrorCode::invalid_layout, "skip_count must equal block_count");
    }

    uint64_t payload_sum = 0;
    const uint64_t parts[7] = {docs_bytes, content_bytes, termstr_bytes, terms_bytes,
                               postings_bytes, skips_bytes, docmap_bytes};
    for (uint64_t part : parts) {
        if (!checked_add_u64(payload_sum, part, payload_sum)) {
            return fail(IndexErrorCode::integer_overflow, "index payload size overflow");
        }
    }
    if (payload_sum != payload_size) {
        return fail(IndexErrorCode::invalid_layout, "index sub-table sizes do not sum to payload");
    }

    // Sub-table offsets.
    uint64_t off_docs = IndexHeader::kSize;
    uint64_t off_content = 0, off_termstr = 0, off_terms = 0, off_postings = 0, off_skips = 0,
             off_docmap = 0, end_off = 0;
    if (!checked_add_u64(off_docs, docs_bytes, off_content) ||
        !checked_add_u64(off_content, content_bytes, off_termstr) ||
        !checked_add_u64(off_termstr, termstr_bytes, off_terms) ||
        !checked_add_u64(off_terms, terms_bytes, off_postings) ||
        !checked_add_u64(off_postings, postings_bytes, off_skips) ||
        !checked_add_u64(off_skips, skips_bytes, off_docmap) ||
        !checked_add_u64(off_docmap, docmap_bytes, end_off) || end_off != size) {
        return fail(IndexErrorCode::invalid_layout, "index sub-table offsets out of bounds");
    }

    const uint8_t* content_ptr = data + off_content;
    const uint8_t* termstr_ptr = data + off_termstr;
    const uint8_t* postings_ptr = data + off_postings;

    // ---- Documents + content blob -----------------------------------------
    std::vector<DocRec> doc_recs;
    doc_recs.reserve(doc_count);
    uint64_t doc_len_sum = 0;
    for (uint32_t i = 0; i < doc_count; ++i) {
        const uint8_t* p = data + off_docs + static_cast<uint64_t>(i) * DocRec::kSize;
        DocRec rec;
        rec.internal_id = get_u32(p + 0);
        rec.flags = get_u32(p + 4);
        rec.id_off = get_u64(p + 8);
        rec.id_len = get_u64(p + 16);
        rec.content_off = get_u64(p + 24);
        rec.content_len = get_u64(p + 32);
        rec.meta_off = get_u64(p + 40);
        rec.meta_len = get_u64(p + 48);
        rec.content_crc32c = get_u32(p + 56);
        rec.doc_len = get_u32(p + 60);
        if (rec.internal_id != i) {
            return fail(IndexErrorCode::invalid_layout, "doc record internal id mismatch");
        }
        if (rec.flags != 0) {
            return fail(IndexErrorCode::invalid_layout, "nonzero doc record flags");
        }
        if (!range_ok(rec.id_off, rec.id_len, content_bytes) ||
            !range_ok(rec.content_off, rec.content_len, content_bytes) ||
            !range_ok(rec.meta_off, rec.meta_len, content_bytes)) {
            return fail(IndexErrorCode::invalid_layout, "doc record range out of bounds");
        }
        if (rec.id_len == 0) {
            return fail(IndexErrorCode::invalid_layout, "empty document external id");
        }
        const uint32_t actual_crc =
            rec.content_len == 0
                ? crc32c(nullptr, 0)
                : crc32c(content_ptr + rec.content_off, static_cast<size_t>(rec.content_len));
        if (actual_crc != rec.content_crc32c) {
            return fail(IndexErrorCode::crc_mismatch, "document content CRC mismatch");
        }
        if (!checked_add_u64(doc_len_sum, rec.doc_len, doc_len_sum)) {
            return fail(IndexErrorCode::integer_overflow, "document length sum overflow");
        }
        doc_recs.push_back(rec);
    }
    if (doc_len_sum != total_terms) {
        return fail(IndexErrorCode::invalid_layout, "total_terms does not match document lengths");
    }

    // ---- Terms ------------------------------------------------------------
    std::vector<TermInfo> terms;
    terms.reserve(term_count);
    std::vector<std::string> term_strings;
    term_strings.reserve(term_count);
    for (uint32_t i = 0; i < term_count; ++i) {
        const uint8_t* p = data + off_terms + static_cast<uint64_t>(i) * 32;
        TermInfo info;
        info.term_id = get_u32(p + 0);
        info.doc_freq = get_u32(p + 4);
        info.postings_off = get_u64(p + 8);
        info.block_start = get_u32(p + 16);
        info.block_count = get_u32(p + 20);
        info.term_off = get_u32(p + 24);
        info.term_len = get_u32(p + 28);
        if (info.term_id != i) {
            return fail(IndexErrorCode::invalid_layout, "term record id mismatch");
        }
        if (info.term_len == 0 || !range_ok(info.term_off, info.term_len, termstr_bytes)) {
            return fail(IndexErrorCode::invalid_layout, "term string range out of bounds");
        }
        if (info.doc_freq == 0 || info.block_count == 0) {
            return fail(IndexErrorCode::invalid_layout, "term has no postings");
        }
        if (info.postings_off > postings_bytes) {
            return fail(IndexErrorCode::invalid_layout, "term postings offset out of bounds");
        }
        if (static_cast<uint64_t>(info.block_start) + info.block_count > skip_count) {
            return fail(IndexErrorCode::invalid_layout, "term skip range out of bounds");
        }
        const std::string_view sv(termstr_ptr + info.term_off, info.term_len);
        if (!term_strings.empty() && !(std::string_view(term_strings.back()) < sv)) {
            return fail(IndexErrorCode::invalid_layout, "term dictionary not strictly sorted");
        }
        term_strings.emplace_back(sv);
        terms.push_back(info);
    }

    // ---- Skip records + posting blocks ------------------------------------
    std::vector<SkipEntry> skips;
    skips.reserve(skip_count);
    for (uint32_t i = 0; i < skip_count; ++i) {
        skips.push_back(read_skip_entry(data + off_skips + static_cast<uint64_t>(i) * 24));
    }

    uint64_t coverage_cursor = 0;
    uint64_t blocks_seen = 0;
    std::vector<Posting> tmp_postings;
    for (uint32_t ti = 0; ti < term_count; ++ti) {
        const TermInfo& info = terms[ti];
        if (info.block_start != blocks_seen) {
            return fail(IndexErrorCode::invalid_layout, "skip records not contiguous per term");
        }
        uint64_t running = 0;
        uint64_t prev_last = 0;
        for (uint32_t j = 0; j < info.block_count; ++j) {
            const SkipEntry& sk = skips[static_cast<size_t>(info.block_start) + j];
            if (sk.term_id != ti || sk.block_index != j) {
                return fail(IndexErrorCode::invalid_layout, "skip record term/block mismatch");
            }
            if (j == 0 && sk.postings_off != info.postings_off) {
                return fail(IndexErrorCode::invalid_layout, "term postings offset mismatch");
            }
            if (j > 0 && sk.last_doc_id <= prev_last) {
                return fail(IndexErrorCode::invalid_layout,
                            "skip last_doc_id not strictly ascending");
            }
            if (sk.postings_off != coverage_cursor) {
                return fail(IndexErrorCode::invalid_layout,
                            "posting blocks not contiguous from offset zero");
            }
            if (sk.postings_off > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
                return fail(IndexErrorCode::integer_overflow, "posting offset exceeds size_t");
            }
            size_t next_offset = 0;
            PostingBlockHeader hdr;
            IndexError decode_err;
            if (!decode_posting_block(postings_ptr, static_cast<size_t>(postings_bytes),
                                      static_cast<size_t>(sk.postings_off), next_offset, hdr,
                                      tmp_postings, true, &decode_err)) {
                return fail(decode_err.code == IndexErrorCode::ok ? IndexErrorCode::invalid_layout
                                                                  : decode_err.code,
                            "invalid posting block");
            }
            if (hdr.last_doc_id != sk.last_doc_id) {
                return fail(IndexErrorCode::invalid_layout, "skip/postings last_doc_id mismatch");
            }
            if (tmp_postings.empty() ||
                tmp_postings.back().doc_id >= doc_count) {
                return fail(IndexErrorCode::invalid_layout, "posting doc id out of range");
            }
            running += tmp_postings.size();
            if (running != sk.prefix_count || running > info.doc_freq) {
                return fail(IndexErrorCode::invalid_layout, "skip prefix count mismatch");
            }
            prev_last = sk.last_doc_id;
            coverage_cursor = next_offset;
        }
        if (running != info.doc_freq) {
            return fail(IndexErrorCode::invalid_layout, "term doc_freq mismatch with postings");
        }
        blocks_seen += info.block_count;
    }
    if (blocks_seen != skip_count || coverage_cursor != postings_bytes) {
        return fail(IndexErrorCode::invalid_layout, "posting/skip coverage mismatch");
    }
    if (term_count == 0 && (postings_bytes != 0 || skip_count != 0 || termstr_bytes != 0)) {
        return fail(IndexErrorCode::invalid_layout, "empty term table with nonzero payload");
    }

    // ---- Doc id map -------------------------------------------------------
    if (docmap_bytes < DocIdMapHeader::kSize) {
        return fail(IndexErrorCode::invalid_layout, "docmap header truncated");
    }
    const uint8_t* dm = data + off_docmap;
    if (std::memcmp(dm, DocIdMapHeader::kMagic, 8) != 0) {
        return fail(IndexErrorCode::invalid_magic, "bad doc id map magic");
    }
    if (get_u32(dm + 8) != docmap_count || get_u32(dm + 12) != 0) {
        return fail(IndexErrorCode::invalid_layout, "docmap header count/reserved mismatch");
    }
    if (get_u64(dm + 16) != entries_bytes || get_u32(dm + 28) != 0) {
        return fail(IndexErrorCode::invalid_layout, "docmap header size mismatch");
    }
    const uint8_t* dm_entries = dm + DocIdMapHeader::kSize;
    if (crc32c(dm_entries, static_cast<size_t>(entries_bytes)) != get_u32(dm + 24)) {
        return fail(IndexErrorCode::crc_mismatch, "docmap CRC mismatch");
    }

    std::vector<DocIdEntry> docmap;
    docmap.reserve(docmap_count);
    std::vector<uint8_t> seen(doc_count, 0);
    std::string_view prev_id;
    for (uint32_t i = 0; i < docmap_count; ++i) {
        const uint8_t* p = dm_entries + static_cast<uint64_t>(i) * DocIdEntry::kSize;
        DocIdEntry e;
        e.internal_id = get_u32(p + 0);
        e.id_len = get_u32(p + 4);
        e.id_off = get_u64(p + 8);
        e.content_off = get_u64(p + 16);
        e.content_len = get_u64(p + 24);
        if (e.internal_id >= doc_count) {
            return fail(IndexErrorCode::invalid_layout, "docmap internal id out of range");
        }
        if (seen[e.internal_id] != 0) {
            return fail(IndexErrorCode::invalid_layout, "duplicate docmap internal id");
        }
        seen[e.internal_id] = 1;
        const DocRec& rec = doc_recs[e.internal_id];
        if (rec.id_len > UINT32_MAX || e.id_len != static_cast<uint32_t>(rec.id_len) ||
            e.id_off != rec.id_off || e.content_off != rec.content_off ||
            e.content_len != rec.content_len) {
            return fail(IndexErrorCode::invalid_layout, "docmap entry inconsistent with doc record");
        }
        if (e.id_len == 0 || !range_ok(e.id_off, e.id_len, content_bytes)) {
            return fail(IndexErrorCode::invalid_layout, "docmap entry id out of bounds");
        }
        const std::string_view id(content_ptr + e.id_off, e.id_len);
        if (i > 0 && !(prev_id < id)) {
            return fail(IndexErrorCode::invalid_layout, "docmap not strictly sorted/unique");
        }
        prev_id = id;
        docmap.push_back(e);
    }
    for (uint32_t i = 0; i < doc_count; ++i) {
        if (seen[i] == 0) {
            return fail(IndexErrorCode::invalid_layout, "docmap missing document id");
        }
    }

    if (out != nullptr) {
        std::vector<uint8_t> content(content_ptr, content_ptr + content_bytes);
        std::string termstr(reinterpret_cast<const char*>(termstr_ptr), termstr_bytes);
        std::vector<uint8_t> postings(postings_ptr, postings_ptr + postings_bytes);
        const double avgdl =
            doc_count == 0
                ? 0.0
                : static_cast<double>(total_terms) / static_cast<double>(doc_count);
        IndexIoAccess::assign(*out, analyzer_config_from_flags(flags), std::move(doc_recs),
                              std::move(content), std::move(termstr), std::move(terms),
                              std::move(term_strings), std::move(postings), std::move(skips),
                              std::move(docmap), total_terms, avgdl);
    }
    return true;
}

}  // namespace

// ---------------------------------------------------------------------------
// Serialization
// ---------------------------------------------------------------------------

bool serialize_index(const InvertedIndex& index, std::vector<uint8_t>& out, IndexError* err) {
    try {
        const std::vector<DocRec>& doc_recs = index.doc_records();
        const std::vector<uint8_t>& content = index.content_blob();
        const std::string& term_str = index.term_string_blob();
        const std::vector<TermInfo>& terms = index.terms();
        const std::vector<uint8_t>& postings = index.postings_bytes();
        const std::vector<SkipEntry>& skips = index.skips();
        const std::vector<DocIdEntry>& docmap = index.doc_map();

        if (doc_recs.size() > static_cast<size_t>(UINT32_MAX) ||
            terms.size() > static_cast<size_t>(UINT32_MAX) ||
            skips.size() > static_cast<size_t>(UINT32_MAX) ||
            docmap.size() > static_cast<size_t>(UINT32_MAX)) {
            set_error(err, IndexErrorCode::invalid_layout, "index table count exceeds u32");
            return false;
        }
        if (docmap.size() != doc_recs.size()) {
            set_error(err, IndexErrorCode::invalid_layout, "docmap size does not match doc count");
            return false;
        }

        const uint64_t docs_bytes = static_cast<uint64_t>(doc_recs.size()) * DocRec::kSize;
        const uint64_t content_bytes = content.size();
        const uint64_t termstr_bytes = term_str.size();
        const uint64_t terms_bytes = static_cast<uint64_t>(terms.size()) * 32u;
        const uint64_t postings_bytes = postings.size();
        const uint64_t skips_bytes = static_cast<uint64_t>(skips.size()) * 24u;
        const uint64_t entries_bytes = static_cast<uint64_t>(docmap.size()) * DocIdEntry::kSize;
        const uint64_t docmap_bytes = DocIdMapHeader::kSize + entries_bytes;

        uint64_t payload_size = 0;
        const uint64_t parts[7] = {docs_bytes, content_bytes, termstr_bytes, terms_bytes,
                                   postings_bytes, skips_bytes, docmap_bytes};
        for (uint64_t part : parts) {
            if (!checked_add_u64(payload_size, part, payload_size)) {
                set_error(err, IndexErrorCode::integer_overflow, "index payload size overflow");
                return false;
            }
        }
        uint64_t total_size = 0;
        if (!checked_add_u64(IndexHeader::kSize, payload_size, total_size) ||
            total_size > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
            set_error(err, IndexErrorCode::integer_overflow, "index total size overflow");
            return false;
        }

        out.assign(static_cast<size_t>(total_size), 0);

        // Header (payload CRC and header CRC filled in after body is written).
        std::memcpy(out.data(), IndexHeader::kMagic, 8);
        put_u16(out.data() + 8, 2);
        put_u16(out.data() + 10, 0);
        put_u32(out.data() + 12, IndexHeader::kSize);
        put_u32(out.data() + 16, analyzer_flags(index.analyzer_config()));
        put_u32(out.data() + 20, static_cast<uint32_t>(doc_recs.size()));
        put_u32(out.data() + 24, static_cast<uint32_t>(terms.size()));
        put_u32(out.data() + 28, static_cast<uint32_t>(skips.size()));
        put_u32(out.data() + 32, static_cast<uint32_t>(skips.size()));
        put_u32(out.data() + 36, static_cast<uint32_t>(docmap.size()));
        put_u32(out.data() + 40, 0);
        put_u32(out.data() + 44, 0);
        put_u64(out.data() + 48, index.total_terms());
        put_u64(out.data() + 56, content_bytes);
        put_u64(out.data() + 64, docs_bytes);
        put_u64(out.data() + 72, termstr_bytes);
        put_u64(out.data() + 80, terms_bytes);
        put_u64(out.data() + 88, postings_bytes);
        put_u64(out.data() + 96, skips_bytes);
        put_u64(out.data() + 104, docmap_bytes);

        const uint64_t off_docs = IndexHeader::kSize;
        const uint64_t off_content = off_docs + docs_bytes;
        const uint64_t off_termstr = off_content + content_bytes;
        const uint64_t off_terms = off_termstr + termstr_bytes;
        const uint64_t off_postings = off_terms + terms_bytes;
        const uint64_t off_skips = off_postings + postings_bytes;
        const uint64_t off_docmap = off_skips + skips_bytes;

        // Documents.
        for (size_t i = 0; i < doc_recs.size(); ++i) {
            const DocRec& rec = doc_recs[i];
            uint8_t* p = out.data() + off_docs + static_cast<uint64_t>(i) * DocRec::kSize;
            put_u32(p + 0, rec.internal_id);
            put_u32(p + 4, rec.flags);
            put_u64(p + 8, rec.id_off);
            put_u64(p + 16, rec.id_len);
            put_u64(p + 24, rec.content_off);
            put_u64(p + 32, rec.content_len);
            put_u64(p + 40, rec.meta_off);
            put_u64(p + 48, rec.meta_len);
            put_u32(p + 56, rec.content_crc32c);
            put_u32(p + 60, rec.doc_len);
        }
        if (!content.empty()) {
            std::memcpy(out.data() + off_content, content.data(), content.size());
        }
        if (!term_str.empty()) {
            std::memcpy(out.data() + off_termstr, term_str.data(), term_str.size());
        }

        // Terms.
        for (size_t i = 0; i < terms.size(); ++i) {
            const TermInfo& t = terms[i];
            uint8_t* p = out.data() + off_terms + static_cast<uint64_t>(i) * 32;
            put_u32(p + 0, t.term_id);
            put_u32(p + 4, t.doc_freq);
            put_u64(p + 8, t.postings_off);
            put_u32(p + 16, t.block_start);
            put_u32(p + 20, t.block_count);
            put_u32(p + 24, t.term_off);
            put_u32(p + 28, t.term_len);
        }
        if (!postings.empty()) {
            std::memcpy(out.data() + off_postings, postings.data(), postings.size());
        }

        // Skip records.
        for (size_t i = 0; i < skips.size(); ++i) {
            write_skip_entry(out.data() + off_skips + static_cast<uint64_t>(i) * 24, skips[i]);
        }

        // Doc id map.
        uint8_t* dm = out.data() + off_docmap;
        std::memcpy(dm, DocIdMapHeader::kMagic, 8);
        put_u32(dm + 8, static_cast<uint32_t>(docmap.size()));
        put_u32(dm + 12, 0);
        put_u64(dm + 16, entries_bytes);
        put_u32(dm + 28, 0);
        uint8_t* dm_entries = dm + DocIdMapHeader::kSize;
        for (size_t i = 0; i < docmap.size(); ++i) {
            const DocIdEntry& e = docmap[i];
            uint8_t* p = dm_entries + static_cast<uint64_t>(i) * DocIdEntry::kSize;
            put_u32(p + 0, e.internal_id);
            put_u32(p + 4, e.id_len);
            put_u64(p + 8, e.id_off);
            put_u64(p + 16, e.content_off);
            put_u64(p + 24, e.content_len);
        }
        put_u32(dm + 24,
                crc32c(dm_entries, static_cast<size_t>(entries_bytes)));

        // Checksums.
        const uint32_t payload_crc =
            crc32c(out.data() + IndexHeader::kSize, static_cast<size_t>(payload_size));
        put_u32(out.data() + 112, payload_crc);
        const uint32_t header_crc = crc32c(out.data(), IndexHeader::kSize);
        put_u32(out.data() + 116, header_crc);
        return true;
    } catch (const IndexException& e) {
        set_error(err, e.code(), e.what());
        return false;
    } catch (const std::exception& e) {
        set_error(err, IndexErrorCode::io_error, e.what());
        return false;
    }
}

std::vector<uint8_t> serialize_index(const InvertedIndex& index) {
    std::vector<uint8_t> out;
    IndexError err;
    if (!serialize_index(index, out, &err)) {
        throw IndexException(err.code, err.message);
    }
    return out;
}

// ---------------------------------------------------------------------------
// Deserialization
// ---------------------------------------------------------------------------

bool load_index_from_bytes(const uint8_t* data, size_t size, InvertedIndex& out,
                           IndexError* err) {
    InvertedIndex parsed;
    if (!parse_index_payload(data, size, &parsed, err)) return false;
    out = std::move(parsed);
    return true;
}

bool load_from_qbin_view(QbinIndexView view, InvertedIndex& out, IndexError* err) {
    return load_index_from_bytes(view.data, view.size, out, err);
}

bool validate_index_bytes(const uint8_t* data, size_t size, IndexError* err) {
    IndexError local;
    return parse_index_payload(data, size, nullptr, err != nullptr ? err : &local);
}

InvertedIndex load_index_from_bytes(const uint8_t* data, size_t size) {
    InvertedIndex out;
    IndexError err;
    if (!load_index_from_bytes(data, size, out, &err)) {
        throw IndexException(err.code, err.message);
    }
    return out;
}

InvertedIndex load_index_from_bytes(const std::vector<uint8_t>& bytes) {
    return load_index_from_bytes(bytes.data(), bytes.size());
}

InvertedIndex load_from_qbin_view(QbinIndexView view) {
    return load_index_from_bytes(view.data, view.size);
}

InvertedIndex load_index_from_file(const std::string& path) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in) {
        throw_index_error(IndexErrorCode::io_error, "cannot open index file: " + path);
    }
    const std::streamoff end = in.tellg();
    if (end < 0) {
        throw_index_error(IndexErrorCode::io_error, "cannot determine index file size: " + path);
    }
    if (static_cast<uint64_t>(end) > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        throw_index_error(IndexErrorCode::integer_overflow, "index file too large: " + path);
    }
    std::vector<uint8_t> buffer(static_cast<size_t>(end));
    in.seekg(0, std::ios::beg);
    if (!buffer.empty()) {
        in.read(reinterpret_cast<char*>(buffer.data()),
                static_cast<std::streamsize>(buffer.size()));
        if (!in) {
            throw_index_error(IndexErrorCode::io_error, "failed to read index file: " + path);
        }
    }
    return load_index_from_bytes(buffer);
}

std::vector<uint8_t> build_index_bytes_from_raw(const std::vector<Document>& documents,
                                                AnalyzerConfig cfg) {
    InvertedIndex index;
    index.build_from_raw(documents, cfg);
    return serialize_index(index);
}

}  // namespace index
}  // namespace qbin
