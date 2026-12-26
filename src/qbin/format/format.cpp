#include "qbin/format.hpp"

#include <cstring>
#include <limits>

#include "qbin/crc.hpp"

namespace qbin {
namespace {

constexpr std::size_t kHeaderCrcOffset = 28;
constexpr std::size_t kFooterCrcOffset = 36;

}  // namespace

// --- Header ----------------------------------------------------------------

Header make_header() {
    Header h;
    h.magic = kHeaderMagic;
    h.version_major = kQbinVersion.major;
    h.version_minor = kQbinVersion.minor;
    h.header_size = static_cast<std::uint32_t>(kHeaderSize);
    h.flags = header_flags::kLe | header_flags::kZeroCopyClean;
    h.checksum_alg = kChecksumAlgCrc32c;
    h.directory_offset = kDirectoryOffset;
    h.directory_size = 0;
    h.first_section_offset = align64(kDirectoryOffset);
    return h;
}

Footer make_footer() {
    Footer f;
    f.magic = kFooterMagic;
    f.footer_size = static_cast<std::uint32_t>(kFooterSize);
    f.checksum_alg = kChecksumAlgCrc32c;
    f.end_magic = kFooterEndMagic;
    return f;
}

void serialize_header(const Header& h, std::uint8_t* out) {
    std::memset(out, 0, kHeaderSize);
    std::memcpy(out + 0, h.magic.data(), 8);
    write_le16(out + 8, h.version_major);
    write_le16(out + 10, h.version_minor);
    write_le32(out + 12, h.header_size);
    write_le32(out + 16, h.section_count);
    write_le32(out + 20, h.flags);
    write_le32(out + 24, h.checksum_alg);
    write_le32(out + kHeaderCrcOffset, 0);
    write_le64(out + 32, h.directory_offset);
    write_le64(out + 40, h.directory_size);
    write_le32(out + 48, h.directory_crc32c);
    write_le32(out + 52, h.reserved0);
    write_le64(out + 56, h.file_size);
    write_le64(out + 64, h.footer_offset);
    write_le64(out + 72, h.created_unix);
    write_le64(out + 80, h.feature_bits);
    write_le64(out + 88, h.first_section_offset);
    write_le64(out + 96, h.reserved1);
    write_le64(out + 104, h.reserved2);
    write_le64(out + 112, h.reserved3);
    write_le64(out + 120, h.reserved4);
    const std::uint32_t crc =
        crc32c(out, kHeaderSize, 0);
    write_le32(out + kHeaderCrcOffset, crc);
}

std::uint32_t compute_header_crc32c(const Header& header) {
    std::uint8_t bytes[kHeaderSize];
    serialize_header(header, bytes);
    return read_le32(bytes + kHeaderCrcOffset);
}

Status parse_header(ByteView bytes, Header& out) {
    if (bytes.size() < kHeaderSize) {
        return Status::error(ErrorCode::kTruncated,
                             "input shorter than 128-byte header");
    }
    const std::uint8_t* p = bytes.data();
    if (std::memcmp(p, kHeaderMagic.data(), kHeaderMagic.size()) != 0) {
        return Status::error(ErrorCode::kBadMagic, "bad qbin header magic");
    }
    Header h;
    std::memcpy(h.magic.data(), p, 8);
    h.version_major = read_le16(p + 8);
    h.version_minor = read_le16(p + 10);
    h.header_size = read_le32(p + 12);
    h.section_count = read_le32(p + 16);
    h.flags = read_le32(p + 20);
    h.checksum_alg = read_le32(p + 24);
    h.header_crc32c = read_le32(p + 28);
    h.directory_offset = read_le64(p + 32);
    h.directory_size = read_le64(p + 40);
    h.directory_crc32c = read_le32(p + 48);
    h.reserved0 = read_le32(p + 52);
    h.file_size = read_le64(p + 56);
    h.footer_offset = read_le64(p + 64);
    h.created_unix = read_le64(p + 72);
    h.feature_bits = read_le64(p + 80);
    h.first_section_offset = read_le64(p + 88);
    h.reserved1 = read_le64(p + 96);
    h.reserved2 = read_le64(p + 104);
    h.reserved3 = read_le64(p + 112);
    h.reserved4 = read_le64(p + 120);
    out = h;
    return Status::success();
}

// --- Footer ----------------------------------------------------------------

void serialize_footer(const Footer& f, std::uint8_t* out) {
    std::memset(out, 0, kFooterSize);
    std::memcpy(out + 0, f.magic.data(), 8);
    write_le32(out + 8, f.footer_size);
    write_le32(out + 12, f.checksum_alg);
    write_le64(out + 16, f.directory_offset);
    write_le64(out + 24, f.directory_size);
    write_le32(out + 32, f.directory_crc32c);
    write_le32(out + kFooterCrcOffset, 0);
    write_le64(out + 40, f.file_size);
    write_le32(out + 48, f.file_crc32c);
    write_le32(out + 52, f.reserved);
    std::memcpy(out + 56, f.end_magic.data(), 8);
    const std::uint32_t crc = crc32c(out, kFooterSize, 0);
    write_le32(out + kFooterCrcOffset, crc);
}

std::uint32_t compute_footer_crc32c(const Footer& footer) {
    std::uint8_t bytes[kFooterSize];
    serialize_footer(footer, bytes);
    return read_le32(bytes + kFooterCrcOffset);
}

Status parse_footer(ByteView bytes, Footer& out) {
    if (bytes.size() < kFooterSize) {
        return Status::error(ErrorCode::kTruncated,
                             "input shorter than 64-byte footer");
    }
    const std::uint8_t* p = bytes.data();
    if (std::memcmp(p, kFooterMagic.data(), kFooterMagic.size()) != 0) {
        return Status::error(ErrorCode::kBadMagic, "bad qbin footer magic");
    }
    if (std::memcmp(p + 56, kFooterEndMagic.data(), 8) != 0) {
        return Status::error(ErrorCode::kBadMagic,
                             "bad qbin footer end magic");
    }
    Footer f;
    std::memcpy(f.magic.data(), p, 8);
    f.footer_size = read_le32(p + 8);
    f.checksum_alg = read_le32(p + 12);
    f.directory_offset = read_le64(p + 16);
    f.directory_size = read_le64(p + 24);
    f.directory_crc32c = read_le32(p + 32);
    f.footer_crc32c = read_le32(p + 36);
    f.file_size = read_le64(p + 40);
    f.file_crc32c = read_le32(p + 48);
    f.reserved = read_le32(p + 52);
    std::memcpy(f.end_magic.data(), p + 56, 8);
    out = f;
    return Status::success();
}

// --- Section directory entry ----------------------------------------------

void serialize_section_entry(const SectionEntry& e, std::uint8_t* out) {
    std::memset(out, 0, kSectionEntrySize);
    write_le32(out + 0, e.id);
    write_le16(out + 4, e.kind);
    write_le16(out + 6, e.flags);
    write_le64(out + 8, e.offset);
    write_le64(out + 16, e.size);
    write_le64(out + 24, e.count);
    write_le32(out + 32, e.crc32c);
    write_le32(out + 36, e.crc32);
    write_le32(out + 40, e.alignment);
    write_le32(out + 44, e.payload_version);
    write_le64(out + 48, e.reserved0);
    write_le64(out + 56, e.reserved1);
}

Status parse_section_entry(ByteView bytes, SectionEntry& out) {
    if (bytes.size() < kSectionEntrySize) {
        return Status::error(ErrorCode::kTruncated,
                             "input shorter than 64-byte section entry");
    }
    const std::uint8_t* p = bytes.data();
    SectionEntry e;
    e.id = read_le32(p + 0);
    e.kind = read_le16(p + 4);
    e.flags = read_le16(p + 6);
    e.offset = read_le64(p + 8);
    e.size = read_le64(p + 16);
    e.count = read_le64(p + 24);
    e.crc32c = read_le32(p + 32);
    e.crc32 = read_le32(p + 36);
    e.alignment = read_le32(p + 40);
    e.payload_version = read_le32(p + 44);
    e.reserved0 = read_le64(p + 48);
    e.reserved1 = read_le64(p + 56);
    out = e;
    return Status::success();
}

std::vector<std::uint8_t> serialize_directory(
    const std::vector<SectionEntry>& entries) {
    if (entries.size() >
        std::numeric_limits<std::size_t>::max() / kSectionEntrySize) {
        return {};
    }
    std::vector<std::uint8_t> out(entries.size() * kSectionEntrySize);
    for (std::size_t i = 0; i < entries.size(); ++i) {
        serialize_section_entry(entries[i], out.data() + i * kSectionEntrySize);
    }
    return out;
}

Status parse_directory(ByteView bytes, std::uint64_t count,
                       std::vector<SectionEntry>& out) {
    std::uint64_t total = 0;
    if (!checked_mul(count, static_cast<std::uint64_t>(kSectionEntrySize),
                     total)) {
        return Status::error(ErrorCode::kOverflow,
                             "section directory size overflow");
    }
    if (total > std::numeric_limits<std::size_t>::max()) {
        return Status::error(ErrorCode::kOverflow,
                             "section directory exceeds addressable memory");
    }
    if (total > static_cast<std::uint64_t>(bytes.size())) {
        return Status::error(ErrorCode::kTruncated,
                             "section directory truncated");
    }
    std::vector<SectionEntry> entries;
    entries.resize(static_cast<std::size_t>(count));
    for (std::size_t i = 0; i < entries.size(); ++i) {
        Status st = parse_section_entry(
            ByteView(bytes.data() + i * kSectionEntrySize, kSectionEntrySize),
            entries[i]);
        if (!st.ok()) return st;
    }
    out = std::move(entries);
    return Status::success();
}

}  // namespace qbin
