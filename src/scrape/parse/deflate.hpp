#pragma once

// Self-contained RFC 1951 (raw DEFLATE), RFC 1950 (zlib) and RFC 1952 (gzip)
// decompression using a puff-style canonical Huffman decoder. C++17 standard
// library only; no zlib dependency. Output size is bounded by max_out.

#include <cstddef>
#include <cstdint>
#include <string>

namespace qwan::scrape {

// Returns true on success. On failure returns false, fills *error when
// non-null, and sets *truncated when the failure was due to the output limit.
bool raw_inflate(const uint8_t* data, std::size_t size, std::string& out,
                 std::size_t max_out, std::string* error = nullptr,
                 bool* truncated = nullptr);
bool zlib_inflate(const uint8_t* data, std::size_t size, std::string& out,
                  std::size_t max_out, std::string* error = nullptr,
                  bool* truncated = nullptr);
bool gzip_inflate(const uint8_t* data, std::size_t size, std::string& out,
                  std::size_t max_out, std::string* error = nullptr,
                  bool* truncated = nullptr);

// Convenience overloads for std::string inputs.
bool raw_inflate(const std::string& in, std::string& out, std::size_t max_out,
                 std::string* error = nullptr, bool* truncated = nullptr);
bool zlib_inflate(const std::string& in, std::string& out, std::size_t max_out,
                  std::string* error = nullptr, bool* truncated = nullptr);
bool gzip_inflate(const std::string& in, std::string& out, std::size_t max_out,
                  std::string* error = nullptr, bool* truncated = nullptr);

}  // namespace qwan::scrape
