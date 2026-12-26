#include "qbin/section.hpp"

#include <cstring>
#include <limits>
#include <unordered_set>

#include "qbin/crc.hpp"
#include "qbin/version.hpp"

namespace qbin {
namespace {

struct KnownSection {
    std::uint32_t id;
    std::uint16_t kind;
    const char* name;
};

constexpr KnownSection kKnownSections[] = {
    {1, section_kind::kMetadata, "Meta"},
    {2, section_kind::kStrings, "Strings"},
    {16, section_kind::kTokenizer, "TokenizerConfig"},
    {17, section_kind::kTokenizer, "TokenizerVocab"},
    {18, section_kind::kTokenizer, "TokenizerMerges"},
    {19, section_kind::kTokenizer, "TokenizerScores"},
    {32, section_kind::kTensors, "TensorDirectory"},
    {33, section_kind::kTensors, "TensorData"},
    {48, section_kind::kGraph, "GraphMeta"},
    {49, section_kind::kGraph, "GraphNodes"},
    {50, section_kind::kGraph, "GraphEdges"},
    {51, section_kind::kGraph, "GraphAttrs"},
    {52, section_kind::kGraph, "GraphAttrData"},
    {64, section_kind::kIndex, "IndexConfig"},
    {65, section_kind::kIndex, "IndexDocs"},
    {66, section_kind::kIndex, "IndexDocContent"},
    {67, section_kind::kIndex, "IndexTerms"},
    {68, section_kind::kIndex, "IndexPostings"},
    {69, section_kind::kIndex, "IndexSkip"},
    {70, section_kind::kIndex, "IndexDocMap"},
    {80, section_kind::kPatterns, "PatternTable"},
    {82, section_kind::kPatterns, "Aliases"},
    {83, section_kind::kPatterns, "Pins"},
    {84, section_kind::kPatterns, "Cues"},
    {96, section_kind::kReasoning, "Symbols"},
    {97, section_kind::kReasoning, "SymbolEdgeOff"},
    {98, section_kind::kReasoning, "SymbolEdges"},
    {99, section_kind::kReasoning, "Rules"},
    {100, section_kind::kReasoning, "RuleConds"},
    {101, section_kind::kReasoning, "EvidenceLinks"},
    {102, section_kind::kReasoning, "TypeSchema"},
    {103, section_kind::kReasoning, "IntentSeeds"},
};

const KnownSection* find_known(std::uint32_t id) noexcept {
    for (const KnownSection& s : kKnownSections) {
        if (s.id == id) return &s;
    }
    return nullptr;
}

Status fail(ErrorCode code, const std::string& message) {
    return Status(code, message);
}

// Returns true iff all bytes in [begin, end) are zero.
bool range_is_zero(ByteView file, std::uint64_t begin,
                   std::uint64_t end) noexcept {
    if (begin >= end) return true;
    const std::size_t b = static_cast<std::size_t>(begin);
    const std::size_t e = static_cast<std::size_t>(end);
    for (std::size_t i = b; i < e; ++i) {
        if (file.data()[i] != 0) return false;
    }
    return true;
}

}  // namespace

bool is_known_section(std::uint32_t id) noexcept {
    return find_known(id) != nullptr;
}

std::uint16_t expected_section_kind(std::uint32_t id) noexcept {
    const KnownSection* s = find_known(id);
    return s ? s->kind : 0;
}

const char* section_name(std::uint32_t id) noexcept {
    const KnownSection* s = find_known(id);
    return s ? s->name : "unknown";
}

bool is_valid_section_kind(std::uint16_t kind) noexcept {
    return kind >= section_kind::kMin && kind <= section_kind::kMax;
}

// ---------------------------------------------------------------------------
// Header / footer validation
// ---------------------------------------------------------------------------

Status validate_header(const Header& h) {
    if (h.magic != kHeaderMagic) {
        return fail(ErrorCode::kBadMagic, "invalid qbin header magic");
    }
    Version negotiated;
    Status st = negotiate_version(
        kQbinVersion, Version{h.version_major, h.version_minor}, negotiated);
    if (!st.ok()) return st;
    if (h.header_size != kHeaderSize) {
        return fail(ErrorCode::kInvalidFormat,
                    "header_size must be 128");
    }
    if (h.section_count > kMaxSectionCount) {
        return fail(ErrorCode::kInvalidFormat,
                    "section_count exceeds 4096");
    }
    st = validate_header_flags(h.flags, h.feature_bits);
    if (!st.ok()) return st;
    if (h.checksum_alg != kChecksumAlgCrc32c) {
        return fail(ErrorCode::kInvalidFormat,
                    "checksum_alg must be 1 (CRC32C)");
    }
    const std::uint32_t expected_crc = compute_header_crc32c(h);
    if (h.header_crc32c != expected_crc) {
        return fail(ErrorCode::kChecksumMismatch,
                    "header CRC32C mismatch");
    }
    if (h.directory_offset != kDirectoryOffset) {
        return fail(ErrorCode::kInvalidFormat,
                    "directory_offset must be 128");
    }
    std::uint64_t expected_dir_size = 0;
    if (!checked_mul(h.section_count,
                     static_cast<std::uint64_t>(kSectionEntrySize),
                     expected_dir_size)) {
        return fail(ErrorCode::kOverflow, "directory size overflow");
    }
    if (h.directory_size != expected_dir_size) {
        return fail(ErrorCode::kInvalidFormat,
                    "directory_size must equal section_count * 64");
    }
    std::uint64_t dir_end = 0;
    if (!checked_add(h.directory_offset, h.directory_size, dir_end)) {
        return fail(ErrorCode::kOverflow, "directory end overflow");
    }
    std::uint64_t expected_first = 0;
    if (!align_up(dir_end, kMinSectionAlignment, expected_first)) {
        return fail(ErrorCode::kOverflow, "first_section_offset overflow");
    }
    if (h.first_section_offset != expected_first) {
        return fail(ErrorCode::kInvalidFormat,
                    "first_section_offset must equal align64(128 + "
                    "directory_size)");
    }
    if (h.file_size < kFooterSize) {
        return fail(ErrorCode::kInvalidFormat, "file_size smaller than footer");
    }
    std::uint64_t footer_end = 0;
    if (!checked_add(h.footer_offset, static_cast<std::uint64_t>(kFooterSize),
                     footer_end)) {
        return fail(ErrorCode::kOverflow, "footer end overflow");
    }
    if (footer_end != h.file_size) {
        return fail(ErrorCode::kInvalidFormat,
                    "file_size must equal footer_offset + 64");
    }
    if (h.footer_offset < h.first_section_offset) {
        return fail(ErrorCode::kInvalidFormat,
                    "footer_offset precedes first_section_offset");
    }
    if (h.footer_offset < dir_end) {
        return fail(ErrorCode::kInvalidFormat,
                    "footer_offset overlaps the section directory");
    }
    return Status::success();
}

Status validate_footer(const Header& h, const Footer& f) {
    if (f.magic != kFooterMagic) {
        return fail(ErrorCode::kBadMagic, "invalid qbin footer magic");
    }
    if (f.end_magic != kFooterEndMagic) {
        return fail(ErrorCode::kBadMagic, "invalid qbin footer end magic");
    }
    if (f.footer_size != kFooterSize) {
        return fail(ErrorCode::kInvalidFormat, "footer_size must be 64");
    }
    if (f.checksum_alg != kChecksumAlgCrc32c) {
        return fail(ErrorCode::kInvalidFormat,
                    "footer checksum_alg must be 1 (CRC32C)");
    }
    if (f.directory_offset != h.directory_offset ||
        f.directory_size != h.directory_size ||
        f.directory_crc32c != h.directory_crc32c ||
        f.file_size != h.file_size) {
        return fail(ErrorCode::kInvalidFormat,
                    "footer fields do not match header");
    }
    const std::uint32_t expected = compute_footer_crc32c(f);
    if (f.footer_crc32c != expected) {
        return fail(ErrorCode::kChecksumMismatch, "footer CRC32C mismatch");
    }
    return Status::success();
}

// ---------------------------------------------------------------------------
// Directory / section validation
// ---------------------------------------------------------------------------

Status validate_directory(ByteView file, const Header& h,
                          std::vector<SectionEntry>& out) {
    if (h.section_count > kMaxSectionCount) {
        return fail(ErrorCode::kInvalidFormat,
                    "section_count exceeds 4096");
    }
    if (h.directory_offset != kDirectoryOffset) {
        return fail(ErrorCode::kInvalidFormat,
                    "directory_offset must be 128");
    }
    std::uint64_t expected_dir_size = 0;
    if (!checked_mul(h.section_count,
                     static_cast<std::uint64_t>(kSectionEntrySize),
                     expected_dir_size) ||
        h.directory_size != expected_dir_size) {
        return fail(ErrorCode::kInvalidFormat,
                    "directory_size must equal section_count * 64");
    }
    std::uint64_t dir_end = 0;
    if (!checked_add(h.directory_offset, h.directory_size, dir_end) ||
        dir_end > h.first_section_offset || dir_end > h.footer_offset) {
        return fail(ErrorCode::kInvalidFormat,
                    "directory extends past first section/footer");
    }
    std::uint64_t expected_first = 0;
    if (!align_up(dir_end, kMinSectionAlignment, expected_first) ||
        h.first_section_offset != expected_first) {
        return fail(ErrorCode::kInvalidFormat,
                    "first_section_offset mismatch");
    }
    if (h.footer_offset > file.size() ||
        h.first_section_offset > file.size()) {
        return fail(ErrorCode::kTruncated, "file shorter than header layout");
    }
    ByteView dir_bytes;
    if (!file.slice(static_cast<std::size_t>(h.directory_offset),
                    static_cast<std::size_t>(h.directory_size), dir_bytes)) {
        return fail(ErrorCode::kTruncated, "section directory out of bounds");
    }
    if (crc32c(dir_bytes) != h.directory_crc32c) {
        return fail(ErrorCode::kChecksumMismatch,
                    "directory CRC32C mismatch");
    }
    std::vector<SectionEntry> entries;
    Status st = parse_directory(dir_bytes, h.section_count, entries);
    if (!st.ok()) return st;

    std::unordered_set<std::uint32_t> seen_ids;
    seen_ids.reserve(entries.size());
    std::uint64_t cursor = h.first_section_offset;
    std::uint64_t prev_offset = 0;
    bool have_prev = false;

    for (std::size_t i = 0; i < entries.size(); ++i) {
        const SectionEntry& e = entries[i];
        const std::string label =
            "section " + std::to_string(e.id) + " (" +
            section_name(e.id) + ")";

        if (e.id == 0) {
            return fail(ErrorCode::kInvalidFormat,
                        "section id 0 is not valid");
        }
        if (!is_valid_section_kind(e.kind)) {
            return fail(ErrorCode::kInvalidFormat,
                        label + ": unknown section kind");
        }
        if ((e.flags & ~section_flags::kValidMask) != 0) {
            return fail(ErrorCode::kInvalidFormat,
                        label + ": reserved or compressed section flag set");
        }
        if (!is_power_of_two(e.alignment) ||
            e.alignment < kMinSectionAlignment) {
            return fail(ErrorCode::kMisaligned,
                        label + ": alignment must be a power of two >= 64");
        }
        if (e.payload_version != kSectionPayloadVersion) {
            return fail(ErrorCode::kUnsupportedVersion,
                        label + ": unsupported payload_version");
        }
        const std::uint16_t expect = expected_section_kind(e.id);
        if (expect != 0) {
            if (e.kind != expect) {
                return fail(ErrorCode::kInvalidFormat,
                            label + ": kind does not match section id");
            }
        } else if ((e.flags & section_flags::kRequired) != 0) {
            return fail(ErrorCode::kUnsupported,
                        label + ": unknown REQUIRED section");
        }

        if (!seen_ids.insert(e.id).second) {
            return fail(ErrorCode::kDuplicateId,
                        label + ": duplicate section id");
        }
        if (have_prev && e.offset < prev_offset) {
            return fail(ErrorCode::kUnsorted,
                        label + ": directory not sorted by ascending offset");
        }
        const std::uint64_t align =
            e.alignment < kMinSectionAlignment ? kMinSectionAlignment
                                               : e.alignment;
        if (e.offset % align != 0) {
            return fail(ErrorCode::kMisaligned,
                        label + ": payload offset not aligned");
        }
        if (e.offset < h.first_section_offset) {
            return fail(ErrorCode::kBounds,
                        label + ": payload starts inside header/directory");
        }
        if (e.offset > h.footer_offset) {
            return fail(ErrorCode::kBounds,
                        label + ": payload offset past footer");
        }
        if (e.size > h.footer_offset - e.offset) {
            return fail(ErrorCode::kBounds,
                        label + ": payload extends past footer");
        }
        if (e.size > std::numeric_limits<std::uint64_t>::max() - e.offset) {
            return fail(ErrorCode::kOverflow, label + ": payload end overflow");
        }
        if (e.offset < cursor) {
            return fail(ErrorCode::kOverlap,
                        label + ": payload overlaps previous section");
        }
        if (!range_is_zero(file, cursor, e.offset)) {
            return fail(ErrorCode::kInvalidFormat,
                        label + ": non-zero padding before section");
        }
        cursor = e.offset + e.size;
        prev_offset = e.offset;
        have_prev = true;
    }

    std::uint64_t expected_footer = 0;
    if (!align_up(cursor, kMinSectionAlignment, expected_footer)) {
        return fail(ErrorCode::kOverflow, "footer offset overflow");
    }
    if (h.footer_offset != expected_footer) {
        return fail(ErrorCode::kInvalidFormat,
                    "footer_offset must equal align64(last_section_end)");
    }
    if (!range_is_zero(file, cursor, h.footer_offset)) {
        return fail(ErrorCode::kInvalidFormat,
                    "non-zero padding before footer");
    }
    out = std::move(entries);
    return Status::success();
}

Status verify_section_checksum(ByteView payload, const SectionEntry& entry) {
    const std::uint32_t c = crc32c(payload);
    if (c != entry.crc32c) {
        return fail(ErrorCode::kChecksumMismatch,
                    "section " + std::to_string(entry.id) +
                        ": CRC32C mismatch");
    }
    const std::uint32_t i = crc32(payload);
    if (i != entry.crc32) {
        return fail(ErrorCode::kChecksumMismatch,
                    "section " + std::to_string(entry.id) +
                        ": CRC32 mismatch");
    }
    return Status::success();
}

Status section_payload(ByteView file, const SectionEntry& entry,
                       ByteView& out) {
    if (entry.offset > file.size() ||
        entry.size > file.size() - static_cast<std::size_t>(entry.offset)) {
        return fail(ErrorCode::kBounds,
                    "section " + std::to_string(entry.id) +
                        ": payload out of file bounds");
    }
    if (!file.slice(static_cast<std::size_t>(entry.offset),
                    static_cast<std::size_t>(entry.size), out)) {
        return fail(ErrorCode::kBounds,
                    "section " + std::to_string(entry.id) +
                        ": payload slice out of bounds");
    }
    return Status::success();
}

Status verify_section_checksums(ByteView file, const SectionEntry& entry) {
    ByteView payload;
    Status st = section_payload(file, entry, payload);
    if (!st.ok()) return st;
    return verify_section_checksum(payload, entry);
}

const SectionEntry* find_section(const std::vector<SectionEntry>& entries,
                                 std::uint32_t id) noexcept {
    for (const SectionEntry& e : entries) {
        if (e.id == id) return &e;
    }
    return nullptr;
}

// ---------------------------------------------------------------------------
// Whole-file validation
// ---------------------------------------------------------------------------

Status validate_file(ByteView file, ParsedFile& out, bool verify_checksums) {
    Header header;
    Status st = parse_header(file, header);
    if (!st.ok()) return st;
    st = validate_header(header);
    if (!st.ok()) return st;
    if (file.size() != header.file_size) {
        return fail(file.size() < header.file_size ? ErrorCode::kTruncated
                                                   : ErrorCode::kInvalidFormat,
                    "file size does not match header file_size");
    }
    ByteView footer_bytes;
    if (!file.slice(static_cast<std::size_t>(header.footer_offset),
                    kFooterSize, footer_bytes)) {
        return fail(ErrorCode::kTruncated, "footer out of bounds");
    }
    Footer footer;
    st = parse_footer(footer_bytes, footer);
    if (!st.ok()) return st;
    st = validate_footer(header, footer);
    if (!st.ok()) return st;

    ByteView body;
    if (!file.slice(0, static_cast<std::size_t>(header.footer_offset), body)) {
        return fail(ErrorCode::kTruncated, "file body out of bounds");
    }
    if (crc32c(body) != footer.file_crc32c) {
        return fail(ErrorCode::kChecksumMismatch, "file CRC32C mismatch");
    }

    std::vector<SectionEntry> entries;
    st = validate_directory(file, header, entries);
    if (!st.ok()) return st;
    if (verify_checksums) {
        for (const SectionEntry& e : entries) {
            st = verify_section_checksums(file, e);
            if (!st.ok()) return st;
        }
    }

    out.header = header;
    out.footer = footer;
    out.sections = std::move(entries);
    return Status::success();
}

}  // namespace qbin
