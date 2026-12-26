#pragma once

// Shared status/error type for the qbin format core.

#include <cstdint>
#include <string>
#include <utility>

namespace qbin {

enum class ErrorCode : std::uint32_t {
    kOk = 0,
    kInvalidArgument,
    kTruncated,
    kBounds,
    kOverflow,
    kBadMagic,
    kUnsupportedVersion,
    kInvalidFormat,
    kChecksumMismatch,
    kDuplicateId,
    kUnsorted,
    kMisaligned,
    kOverlap,
    kIoError,
    kUnsupported,
};

struct Status {
    ErrorCode code = ErrorCode::kOk;
    std::string message;

    Status() = default;
    Status(ErrorCode c, std::string m) : code(c), message(std::move(m)) {}

    bool ok() const noexcept { return code == ErrorCode::kOk; }
    explicit operator bool() const noexcept { return ok(); }

    static Status success() { return Status(); }
    static Status error(ErrorCode c, std::string m) {
        return Status(c, std::move(m));
    }
};

inline Status ok_status() { return Status(); }
inline Status make_error(ErrorCode code, std::string message) {
    return Status(code, std::move(message));
}

}  // namespace qbin
