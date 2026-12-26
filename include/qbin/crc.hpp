#pragma once

// Table-driven CRC32C (Castagnoli, reflected 0x82F63B78) and CRC32 (IEEE,
// reflected 0xEDB88320), with incremental APIs. Both use initial value
// 0xFFFFFFFF and final XOR 0xFFFFFFFF.

#include <cstddef>
#include <cstdint>

#include "qbin/format.hpp"

namespace qbin {

class Crc32c {
   public:
    Crc32c() noexcept { reset(); }
    explicit Crc32c(std::uint32_t initial_crc) noexcept { reset(initial_crc); }

    void reset(std::uint32_t initial_crc = 0) noexcept;
    void update(const void* data, std::size_t length) noexcept;
    void update(ByteView view) noexcept { update(view.data(), view.size()); }
    void update_byte(std::uint8_t byte) noexcept;

    // Finalized CRC of all bytes fed so far (applies final XOR).
    std::uint32_t value() const noexcept;
    std::uint32_t finalize() const noexcept { return value(); }

   private:
    std::uint32_t state_ = 0xFFFFFFFFu;
};

class Crc32 {
   public:
    Crc32() noexcept { reset(); }
    explicit Crc32(std::uint32_t initial_crc) noexcept { reset(initial_crc); }

    void reset(std::uint32_t initial_crc = 0) noexcept;
    void update(const void* data, std::size_t length) noexcept;
    void update(ByteView view) noexcept { update(view.data(), view.size()); }
    void update_byte(std::uint8_t byte) noexcept;

    std::uint32_t value() const noexcept;
    std::uint32_t finalize() const noexcept { return value(); }

   private:
    std::uint32_t state_ = 0xFFFFFFFFu;
};

// One-shot checksums. `initial_crc` is a previously finalized CRC, allowing
// crc32c(b, n, crc32c(a, m)) to chain across buffers.
std::uint32_t crc32c(const void* data, std::size_t length,
                     std::uint32_t initial_crc = 0) noexcept;
inline std::uint32_t crc32c(ByteView view,
                            std::uint32_t initial_crc = 0) noexcept {
    return crc32c(view.data(), view.size(), initial_crc);
}

std::uint32_t crc32(const void* data, std::size_t length,
                    std::uint32_t initial_crc = 0) noexcept;
inline std::uint32_t crc32(ByteView view,
                           std::uint32_t initial_crc = 0) noexcept {
    return crc32(view.data(), view.size(), initial_crc);
}

}  // namespace qbin
