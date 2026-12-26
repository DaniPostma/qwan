// QWAN compiler backend — self-contained CRC32C (Castagnoli) and CRC32 (IEEE).
// Local implementation so the backend does not depend on A02 symbols. The
// table lives in an internal namespace to avoid ODR clashes if another module
// defines equivalent helpers.
#ifndef QWAN_COMPILER_BACKEND_CHECKSUM_HPP
#define QWAN_COMPILER_BACKEND_CHECKSUM_HPP

#include <cstddef>
#include <cstdint>

namespace qwan {
namespace compiler {
namespace backend {

// Compute CRC32C (reflected poly 0x82F63B78) over [data, data + size).
std::uint32_t crc32c(const void* data, std::size_t size);

// Incremental CRC32C. Start with update() calls then value().
class Crc32c {
public:
    Crc32c();
    void update(const void* data, std::size_t size);
    std::uint32_t value() const;
    void reset();

private:
    std::uint32_t state_;
};

// Compute CRC32 (IEEE 802.3, reflected poly 0xEDB88320) over [data, size).
std::uint32_t crc32(const void* data, std::size_t size);

// Incremental CRC32 (IEEE).
class Crc32 {
public:
    Crc32();
    void update(const void* data, std::size_t size);
    std::uint32_t value() const;
    void reset();

private:
    std::uint32_t state_;
};

// Helpers used by the emitter.
std::uint32_t crc32cRange(const std::uint8_t* data, std::size_t begin,
                          std::size_t end);
std::uint32_t crc32Range(const std::uint8_t* data, std::size_t begin,
                         std::size_t end);

// FNV-1a 64-bit hash (used for deterministic build identifiers and hashes
// documented in qbin v2 section 15).
std::uint64_t fnv1a64(const void* data, std::size_t size);
std::uint64_t fnv1a64(const std::uint8_t* data, std::size_t size);

namespace detail {
const std::uint32_t* crc32cTable();
const std::uint32_t* crc32Table();
} // namespace detail

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_CHECKSUM_HPP
