#include "checksum.hpp"

#include <array>

namespace qwan {
namespace compiler {
namespace backend {
namespace detail {

namespace {

template <std::uint32_t Poly>
const std::array<std::uint32_t, 256>& buildTable() {
    static const std::array<std::uint32_t, 256> table = [] {
        std::array<std::uint32_t, 256> t{};
        for (std::uint32_t i = 0; i < 256; ++i) {
            std::uint32_t c = i;
            for (int bit = 0; bit < 8; ++bit) {
                c = (c & 1u) ? ((c >> 1) ^ Poly) : (c >> 1);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

} // namespace

const std::uint32_t* crc32cTable() { return buildTable<0x82F63B78u>().data(); }
const std::uint32_t* crc32Table() { return buildTable<0xEDB88320u>().data(); }

} // namespace detail

std::uint32_t crc32c(const void* data, std::size_t size) {
    Crc32c c;
    c.update(data, size);
    return c.value();
}

Crc32c::Crc32c() : state_(0xFFFFFFFFu) {}

void Crc32c::update(const void* data, std::size_t size) {
    const std::uint8_t* p = static_cast<const std::uint8_t*>(data);
    const std::uint32_t* table = detail::crc32cTable();
    std::uint32_t crc = state_;
    for (std::size_t i = 0; i < size; ++i) {
        crc = table[(crc ^ p[i]) & 0xFFu] ^ (crc >> 8);
    }
    state_ = crc;
}

std::uint32_t Crc32c::value() const { return state_ ^ 0xFFFFFFFFu; }

void Crc32c::reset() { state_ = 0xFFFFFFFFu; }

std::uint32_t crc32(const void* data, std::size_t size) {
    Crc32 c;
    c.update(data, size);
    return c.value();
}

Crc32::Crc32() : state_(0xFFFFFFFFu) {}

void Crc32::update(const void* data, std::size_t size) {
    const std::uint8_t* p = static_cast<const std::uint8_t*>(data);
    const std::uint32_t* table = detail::crc32Table();
    std::uint32_t crc = state_;
    for (std::size_t i = 0; i < size; ++i) {
        crc = table[(crc ^ p[i]) & 0xFFu] ^ (crc >> 8);
    }
    state_ = crc;
}

std::uint32_t Crc32::value() const { return state_ ^ 0xFFFFFFFFu; }

void Crc32::reset() { state_ = 0xFFFFFFFFu; }

std::uint32_t crc32cRange(const std::uint8_t* data, std::size_t begin,
                          std::size_t end) {
    if (end < begin) {
        return 0;
    }
    return crc32c(data + begin, end - begin);
}

std::uint32_t crc32Range(const std::uint8_t* data, std::size_t begin,
                         std::size_t end) {
    if (end < begin) {
        return 0;
    }
    return crc32(data + begin, end - begin);
}

std::uint64_t fnv1a64(const void* data, std::size_t size) {
    const std::uint8_t* p = static_cast<const std::uint8_t*>(data);
    return fnv1a64(p, size);
}

std::uint64_t fnv1a64(const std::uint8_t* data, std::size_t size) {
    std::uint64_t hash = 0xcbf29ce484222325ull;
    for (std::size_t i = 0; i < size; ++i) {
        hash ^= static_cast<std::uint64_t>(data[i]);
        hash *= 0x100000001b3ull;
    }
    return hash;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
