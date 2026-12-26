#pragma once

// Deterministic hashing and text-similarity primitives for reasoning traces:
// SHA-256 content addresses, CRC32C/CRC32 for qbin v3 hooks, FNV-1a,
// token/n-gram normalization, MinHash signatures, SimHash, TF vectors and
// cosine similarity. C++17 standard library only.

#include <array>
#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan {
namespace reasoning {
namespace cache {

using Sha256Digest = std::array<std::uint8_t, 32>;

Sha256Digest sha256_raw(std::string_view data);
std::string sha256_hex(std::string_view data);
std::string sha256_hex_bytes(const std::string& raw_bytes);

std::uint32_t crc32c(std::string_view data) noexcept;
std::uint32_t crc32c_update(std::uint32_t crc, std::string_view data) noexcept;
std::uint32_t crc32(std::string_view data) noexcept;
std::uint32_t crc32_update(std::uint32_t crc, std::string_view data) noexcept;

std::uint64_t fnv1a64(std::string_view data) noexcept;
std::uint64_t splitmix64(std::uint64_t value) noexcept;

// Normalized tokenization (ASCII/UTF-8 lowercased word tokens).
std::vector<std::string> tokenize(std::string_view text);

// N-gram shingles over tokens. Falls back to character 5-grams when the text
// has no token characters. Returns 64-bit hashes of each shingle.
std::vector<std::uint64_t> shingle_hashes(std::string_view text,
                                          std::size_t shingle_size = 3);

// MinHash over token shingles. Signature length k in [1, 512].
std::vector<std::uint64_t> minhash_signature(std::string_view text,
                                             std::size_t k = 64,
                                             std::size_t shingle_size = 3);

double minhash_jaccard(const std::vector<std::uint64_t>& a,
                       const std::vector<std::uint64_t>& b) noexcept;

std::uint64_t simhash64(std::string_view text);
double simhash_similarity(std::uint64_t a, std::uint64_t b) noexcept;

using TermVector = std::map<std::string, double>;

TermVector term_vector(std::string_view text);
double cosine_similarity(const TermVector& a, const TermVector& b) noexcept;

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
