#include "qbin/version.hpp"

#include "qbin/format.hpp"

namespace qbin {
namespace {

bool parse_u16(std::string_view text, std::uint16_t& out) {
    if (text.empty()) return false;
    std::uint32_t value = 0;
    for (char c : text) {
        if (c < '0' || c > '9') return false;
        value = value * 10u + static_cast<std::uint32_t>(c - '0');
        if (value > 0xFFFFu) return false;
    }
    out = static_cast<std::uint16_t>(value);
    return true;
}

}  // namespace

Status parse_version(std::string_view text, Version& out) {
    if (text.empty()) {
        return Status::error(ErrorCode::kInvalidFormat, "empty version string");
    }
    const std::size_t dot = text.find('.');
    std::string_view major_part = text;
    std::string_view minor_part;
    if (dot != std::string_view::npos) {
        major_part = text.substr(0, dot);
        minor_part = text.substr(dot + 1);
        if (minor_part.find('.') != std::string_view::npos) {
            return Status::error(ErrorCode::kInvalidFormat,
                                 "version has more than one '.'");
        }
    }
    Version parsed;
    if (!parse_u16(major_part, parsed.major)) {
        return Status::error(ErrorCode::kInvalidFormat,
                             "invalid version major component");
    }
    if (dot != std::string_view::npos &&
        !parse_u16(minor_part, parsed.minor)) {
        return Status::error(ErrorCode::kInvalidFormat,
                             "invalid version minor component");
    }
    out = parsed;
    return Status::success();
}

std::string format_version(const Version& version) {
    return std::to_string(version.major) + "." +
           std::to_string(version.minor);
}

int compare_version(const Version& a, const Version& b) {
    if (a.major != b.major) return a.major < b.major ? -1 : 1;
    if (a.minor != b.minor) return a.minor < b.minor ? -1 : 1;
    return 0;
}

bool version_compatible(const Version& reader, const Version& file) noexcept {
    return reader.major == file.major && reader.minor >= file.minor;
}

Status negotiate_version(const Version& reader, const Version& writer,
                         Version& negotiated) {
    if (reader.major != writer.major) {
        return Status::error(
            ErrorCode::kUnsupportedVersion,
            "incompatible qbin major version " +
                std::to_string(writer.major) + " (reader implements " +
                std::to_string(reader.major) + ")");
    }
    if (writer.minor > reader.minor) {
        return Status::error(
            ErrorCode::kUnsupportedVersion,
            "qbin minor version " + std::to_string(writer.minor) +
                " is newer than supported " + std::to_string(reader.minor));
    }
    negotiated = writer;
    return Status::success();
}

Status validate_header_flags(std::uint32_t flags,
                             std::uint64_t feature_bits) {
    const std::uint32_t required = kFlagLe | kFlagZeroCopyClean;
    if ((flags & required) != required) {
        return Status::error(ErrorCode::kInvalidFormat,
                             "header flags must set LE and ZERO_COPY_CLEAN");
    }
    if ((flags & ~kFlagKnownMask) != 0u) {
        return Status::error(ErrorCode::kInvalidFormat,
                             "unknown header flag bits set");
    }
    if ((feature_bits & ~kFeatureKnownMask) != 0ull) {
        return Status::error(ErrorCode::kInvalidFormat,
                             "reserved feature_bits set");
    }
    return Status::success();
}

}  // namespace qbin
