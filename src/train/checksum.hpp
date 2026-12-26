#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace qwan::train {

// qbin v2 checksum primitives (docs/spec/qbin-v2.md section 5).
// CRC32C (Castagnoli, reflected 0x82F63B78) and CRC32 (IEEE, reflected
// 0xEDB88320). Both use init 0xFFFFFFFF and final XOR 0xFFFFFFFF.

inline const std::array<uint32_t, 256>& crc32c_table() {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int b = 0; b < 8; ++b) {
                c = (c & 1u) ? ((c >> 1) ^ 0x82F63B78u) : (c >> 1);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

inline const std::array<uint32_t, 256>& crc32_table() {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int b = 0; b < 8; ++b) {
                c = (c & 1u) ? ((c >> 1) ^ 0xEDB88320u) : (c >> 1);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

inline uint32_t crc32c_update(uint32_t crc, const uint8_t* data, std::size_t len) {
    const auto& table = crc32c_table();
    for (std::size_t i = 0; i < len; ++i) {
        crc = table[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
    }
    return crc;
}

inline uint32_t crc32_update(uint32_t crc, const uint8_t* data, std::size_t len) {
    const auto& table = crc32_table();
    for (std::size_t i = 0; i < len; ++i) {
        crc = table[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
    }
    return crc;
}

inline uint32_t crc32c(const uint8_t* data, std::size_t len) {
    return crc32c_update(0xFFFFFFFFu, data, len) ^ 0xFFFFFFFFu;
}

inline uint32_t crc32(const uint8_t* data, std::size_t len) {
    return crc32_update(0xFFFFFFFFu, data, len) ^ 0xFFFFFFFFu;
}

}  // namespace qwan::train
