#pragma once

// QWAN qbin v2 version identifiers, feature flags and negotiation.
// Authority: docs/spec/qbin-v2.md sections 3 and 7.

#include <cstdint>
#include <string>
#include <string_view>

#include "qbin/status.hpp"

namespace qbin {

struct Version {
    std::uint16_t major = 0;
    std::uint16_t minor = 0;
};

// The version implemented by this format core.
inline constexpr Version kQbinVersion{2, 0};
inline constexpr std::uint16_t kQbinMajor = 2;
inline constexpr std::uint16_t kQbinMinor = 0;

// Header `flags` bits (section 3). Values are kept here so version handling
// can reason about them without depending on the full format record layout.
inline constexpr std::uint32_t kFlagLe = 1u << 0;
inline constexpr std::uint32_t kFlagZeroCopyClean = 1u << 1;
inline constexpr std::uint32_t kFlagStrictChecksums = 1u << 2;
inline constexpr std::uint32_t kFlagDeterministicBuild = 1u << 3;
inline constexpr std::uint32_t kFlagKnownMask = 0xFu;
inline constexpr std::uint32_t kFlagRequiredMask = kFlagLe | kFlagZeroCopyClean;

// Informational header `feature_bits` (section 3).
inline constexpr std::uint64_t kFeatureMeta = 1ull << 0;
inline constexpr std::uint64_t kFeatureStrings = 1ull << 1;
inline constexpr std::uint64_t kFeatureTokenizer = 1ull << 2;
inline constexpr std::uint64_t kFeatureTensors = 1ull << 3;
inline constexpr std::uint64_t kFeatureGraph = 1ull << 4;
inline constexpr std::uint64_t kFeatureIndex = 1ull << 5;
inline constexpr std::uint64_t kFeaturePatterns = 1ull << 6;
inline constexpr std::uint64_t kFeatureReasoning = 1ull << 7;
inline constexpr std::uint64_t kFeatureKnownMask = 0xFFull;

// Parses "MAJOR" or "MAJOR.MINOR" decimal text into `out`.
Status parse_version(std::string_view text, Version& out);

// Canonical "MAJOR.MINOR" text.
std::string format_version(const Version& version);

// Lexicographic (major, minor) comparison: <0, 0, >0.
int compare_version(const Version& a, const Version& b);

inline bool operator==(const Version& a, const Version& b) noexcept {
    return a.major == b.major && a.minor == b.minor;
}
inline bool operator!=(const Version& a, const Version& b) noexcept {
    return !(a == b);
}
inline bool operator<(const Version& a, const Version& b) noexcept {
    return compare_version(a, b) < 0;
}
inline bool operator<=(const Version& a, const Version& b) noexcept {
    return compare_version(a, b) <= 0;
}
inline bool operator>(const Version& a, const Version& b) noexcept {
    return compare_version(a, b) > 0;
}
inline bool operator>=(const Version& a, const Version& b) noexcept {
    return compare_version(a, b) >= 0;
}

// True if a reader implementing `reader` can read a file written as `file`:
// same major, reader minor >= file minor.
bool version_compatible(const Version& reader, const Version& file) noexcept;

// Negotiates the version to interpret a file with.
//  - different major versions => ErrorCode::kUnsupportedVersion
//  - file minor newer than reader => ErrorCode::kUnsupportedVersion
//  - otherwise succeeds and returns the file's (major, minor) as negotiated.
Status negotiate_version(const Version& reader, const Version& writer,
                         Version& negotiated);

// Validates header flags and feature bits for this format version.
Status validate_header_flags(std::uint32_t flags, std::uint64_t feature_bits);

}  // namespace qbin
