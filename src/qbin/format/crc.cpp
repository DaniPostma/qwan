#include "qbin/crc.hpp"

#include <array>

namespace qbin {
namespace {

constexpr std::array<std::uint32_t, 256> make_table(std::uint32_t poly) {
    std::array<std::uint32_t, 256> table{};
    for (std::uint32_t i = 0; i < 256; ++i) {
        std::uint32_t c = i;
        for (int k = 0; k < 8; ++k) {
            c = (c & 1u) ? ((c >> 1) ^ poly) : (c >> 1);
        }
        table[i] = c;
    }
    return table;
}

constexpr std::array<std::uint32_t, 256> kCrc32cTable = make_table(0x82F63B78u);
constexpr std::array<std::uint32_t, 256> kCrc32Table = make_table(0xEDB88320u);

}  // namespace

// --- Crc32c ----------------------------------------------------------------

void Crc32c::reset(std::uint32_t initial_crc) noexcept {
    state_ = initial_crc ^ 0xFFFFFFFFu;
}

void Crc32c::update_byte(std::uint8_t byte) noexcept {
    state_ = kCrc32cTable[(state_ ^ byte) & 0xFFu] ^ (state_ >> 8);
}

void Crc32c::update(const void* data, std::size_t length) noexcept {
    if (length == 0 || data == nullptr) return;
    const auto* bytes = static_cast<const std::uint8_t*>(data);
    std::uint32_t crc = state_;
    for (std::size_t i = 0; i < length; ++i) {
        crc = kCrc32cTable[(crc ^ bytes[i]) & 0xFFu] ^ (crc >> 8);
    }
    state_ = crc;
}

std::uint32_t Crc32c::value() const noexcept {
    return state_ ^ 0xFFFFFFFFu;
}

// --- Crc32 (IEEE) ----------------------------------------------------------

void Crc32::reset(std::uint32_t initial_crc) noexcept {
    state_ = initial_crc ^ 0xFFFFFFFFu;
}

void Crc32::update_byte(std::uint8_t byte) noexcept {
    state_ = kCrc32Table[(state_ ^ byte) & 0xFFu] ^ (state_ >> 8);
}

void Crc32::update(const void* data, std::size_t length) noexcept {
    if (length == 0 || data == nullptr) return;
    const auto* bytes = static_cast<const std::uint8_t*>(data);
    std::uint32_t crc = state_;
    for (std::size_t i = 0; i < length; ++i) {
        crc = kCrc32Table[(crc ^ bytes[i]) & 0xFFu] ^ (crc >> 8);
    }
    state_ = crc;
}

std::uint32_t Crc32::value() const noexcept {
    return state_ ^ 0xFFFFFFFFu;
}

// --- One-shot helpers ------------------------------------------------------

std::uint32_t crc32c(const void* data, std::size_t length,
                     std::uint32_t initial_crc) noexcept {
    Crc32c crc(initial_crc);
    crc.update(data, length);
    return crc.value();
}

std::uint32_t crc32(const void* data, std::size_t length,
                    std::uint32_t initial_crc) noexcept {
    Crc32 crc(initial_crc);
    crc.update(data, length);
    return crc.value();
}

}  // namespace qbin
