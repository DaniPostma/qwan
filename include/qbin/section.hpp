#pragma once

// QWAN qbin v2 section identifiers, section flags, directory validation,
// checksum verification and whole-file container validation.
// Authority: docs/spec/qbin-v2.md sections 3-7.

#include <cstdint>
#include <string>
#include <vector>

#include "qbin/format.hpp"

namespace qbin {

// ---------------------------------------------------------------------------
// Section kinds (section 7)
// ---------------------------------------------------------------------------

enum class SectionKind : std::uint16_t {
    kMetadata = 1,
    kStrings = 2,
    kTokenizer = 3,
    kTensors = 4,
    kGraph = 5,
    kIndex = 6,
    kPatterns = 7,
    kReasoning = 8,
};

namespace section_kind {
constexpr std::uint16_t kMetadata = 1;
constexpr std::uint16_t kStrings = 2;
constexpr std::uint16_t kTokenizer = 3;
constexpr std::uint16_t kTensors = 4;
constexpr std::uint16_t kGraph = 5;
constexpr std::uint16_t kIndex = 6;
constexpr std::uint16_t kPatterns = 7;
constexpr std::uint16_t kReasoning = 8;
constexpr std::uint16_t kMin = 1;
constexpr std::uint16_t kMax = 8;
}  // namespace section_kind

// Section IDs in v2.0 (section 7).
namespace section_id {
constexpr std::uint32_t kMeta = 1;
constexpr std::uint32_t kStrings = 2;

constexpr std::uint32_t kTokenizerConfig = 16;
constexpr std::uint32_t kTokenizerVocab = 17;
constexpr std::uint32_t kTokenizerMerges = 18;
constexpr std::uint32_t kTokenizerScores = 19;

constexpr std::uint32_t kTensorDirectory = 32;
constexpr std::uint32_t kTensorData = 33;

constexpr std::uint32_t kGraphMeta = 48;
constexpr std::uint32_t kGraphNodes = 49;
constexpr std::uint32_t kGraphEdges = 50;
constexpr std::uint32_t kGraphAttrs = 51;
constexpr std::uint32_t kGraphAttrData = 52;

constexpr std::uint32_t kIndexConfig = 64;
constexpr std::uint32_t kIndexDocs = 65;
constexpr std::uint32_t kIndexDocContent = 66;
constexpr std::uint32_t kIndexTerms = 67;
constexpr std::uint32_t kIndexPostings = 68;
constexpr std::uint32_t kIndexSkip = 69;
constexpr std::uint32_t kIndexDocMap = 70;

constexpr std::uint32_t kPatternTable = 80;
constexpr std::uint32_t kAliases = 82;
constexpr std::uint32_t kPins = 83;
constexpr std::uint32_t kCues = 84;

constexpr std::uint32_t kSymbols = 96;
constexpr std::uint32_t kSymbolEdgeOff = 97;
constexpr std::uint32_t kSymbolEdges = 98;
constexpr std::uint32_t kRules = 99;
constexpr std::uint32_t kRuleConds = 100;
constexpr std::uint32_t kEvidenceLinks = 101;
constexpr std::uint32_t kTypeSchema = 102;
constexpr std::uint32_t kIntentSeeds = 103;

constexpr std::uint32_t kFirstExperimental = 256;
constexpr std::uint32_t kMax = 65535;
}  // namespace section_id

// Section entry flags (section 6).
namespace section_flags {
constexpr std::uint16_t kRequired = 1u << 0;
constexpr std::uint16_t kBlob = 1u << 1;
constexpr std::uint16_t kCompressed = 1u << 2;  // reserved, MUST be 0 in v2.0
constexpr std::uint16_t kValidMask = kRequired | kBlob;
}  // namespace section_flags

// --- Identifier helpers ----------------------------------------------------

bool is_known_section(std::uint32_t id) noexcept;
// Expected kind for a known v2.0 section ID, or 0 for unknown/reserved IDs.
std::uint16_t expected_section_kind(std::uint32_t id) noexcept;
// Human-readable name for known IDs, "unknown" otherwise.
const char* section_name(std::uint32_t id) noexcept;
// True iff `kind` is a defined SectionKind (1..8).
bool is_valid_section_kind(std::uint16_t kind) noexcept;

// --- Header / footer validation --------------------------------------------

// Validates header fields, version compatibility with this format core,
// flags, layout invariants and header CRC32C. Reserved fields are ignored on
// read as required by the spec.
Status validate_header(const Header& header);

// Validates footer consistency with the header, magic, layout fields, footer
// CRC32C. Does not check file_crc32c (requires the file body).
Status validate_footer(const Header& header, const Footer& footer);

// --- Directory / section validation ----------------------------------------

// Parses and validates the section directory from `file`:
//  - directory CRC32C
//  - unique IDs, ascending offset order
//  - known kind values, valid flags, alignment >=64 power of two
//  - payload_version == 1, known ID/kind agreement, unknown REQUIRED reject
//  - alignment, in-bounds (below footer), non-overlap, zero-filled gaps
//  - footer_offset == align64(last_section_end)
Status validate_directory(ByteView file, const Header& header,
                          std::vector<SectionEntry>& out);

// Checks crc32c and crc32 stored in `entry` against `payload`.
Status verify_section_checksum(ByteView payload, const SectionEntry& entry);

// Slices the section payload out of the file and verifies both checksums.
Status verify_section_checksums(ByteView file, const SectionEntry& entry);

// Bounds-checked access to a section payload (no checksum verification).
Status section_payload(ByteView file, const SectionEntry& entry,
                       ByteView& out);

// Finds the entry with `id`, or nullptr.
const SectionEntry* find_section(const std::vector<SectionEntry>& entries,
                                 std::uint32_t id) noexcept;

// --- Whole-file validation --------------------------------------------------

struct ParsedFile {
    Header header;
    Footer footer;
    std::vector<SectionEntry> sections;
};

// Full validation of a mapped/loaded qbin v2 file. Validates header, footer,
// directory, file CRC32C, and (unless verify_checksums is false) every
// section's CRC32C and CRC32.
Status validate_file(ByteView file, ParsedFile& out,
                     bool verify_checksums = true);

}  // namespace qbin
