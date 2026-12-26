#pragma once

// QWAN Run 3 A33 — deterministic I/O, checksum and text helpers used by the
// instant-train pipeline. C++17 standard library only.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::pipeline {

uint32_t crc32c(const uint8_t* data, std::size_t size);
uint32_t crc32c(const std::string& data);
uint32_t crc32c(const std::vector<uint8_t>& data);
uint32_t crc32_ieee(const uint8_t* data, std::size_t size);
uint32_t crc32_ieee(const std::string& data);
uint32_t crc32_ieee(const std::vector<uint8_t>& data);

// Hex encoding with two lowercase hex digits per byte.
std::string hex_encode(const uint8_t* data, std::size_t size);
std::string hex_encode(const std::string& data);
std::string hex_encode(const std::vector<uint8_t>& data);
bool hex_decode(const std::string& hex, std::vector<uint8_t>& out);
bool hex_decode_string(const std::string& hex, std::string* out);

// Token-safe encoding for line-oriented state files: empty => "-", otherwise
// lowercase hex. decode_token reverses it.
std::string encode_token(const std::string& value);
bool decode_token(const std::string& token, std::string* out);
std::string encode_bytes_token(const std::vector<uint8_t>& bytes);
bool decode_bytes_token(const std::string& token, std::vector<uint8_t>* out);

// Deterministic JSON helpers. Non-finite numbers serialize as null.
std::string json_escape(const std::string& text);
std::string json_string(const std::string& text);
std::string json_number(double value);

// Deterministic double formatting/parsing used by state checkpoints.
std::string format_double(double value);
bool parse_double_token(const std::string& token, double* out);
std::string format_bool(bool value);

// Overflow-safe arithmetic helpers.
uint64_t sat_add_u64(uint64_t a, uint64_t b);
uint64_t sat_mul_u64(uint64_t a, uint64_t b);
uint64_t sat_sub_u64(uint64_t a, uint64_t b);
double finite_or_zero(double value);

// Split / path utilities.
std::vector<std::string> split_tokens_ws(const std::string& text);
std::vector<std::string> split_lines_keep_empty(const std::string& text);
std::string join_path(const std::string& directory, const std::string& name);
std::string sanitize_filename(const std::string& text);
std::string base_name(const std::string& path);

// Atomic file write: writes to a sibling temporary path, flushes, then renames
// over the destination. Creates parent directories. Never leaves a partially
// written destination on success paths.
bool atomic_write_file(const std::string& path, const std::string& data,
                       std::string* error = nullptr);
bool atomic_write_bytes(const std::string& path, const std::vector<uint8_t>& data,
                        std::string* error = nullptr);
bool read_file_bytes(const std::string& path, std::vector<uint8_t>& out,
                     std::string* error = nullptr);
bool read_file_text(const std::string& path, std::string& out,
                    std::string* error = nullptr);
bool path_exists(const std::string& path);
bool ensure_directory(const std::string& path, std::string* error = nullptr);

// Lightweight UTF-8-ish ASCII whitespace tokenizer used for corpus statistics
// and retrieval indexing. Deterministic; treats bytes >= 0x80 as word bytes.
std::vector<std::string> tokenize_ascii_lower(const std::string& text);
uint64_t estimate_token_count(const std::string& text);

// Oracle-safe little-endian writers/readers for artifact envelopes.
void append_u32_le(std::string& out, uint32_t value);
void append_u64_le(std::string& out, uint64_t value);
bool read_u32_le(const std::string& in, std::size_t offset, uint32_t* out);
bool read_u64_le(const std::string& in, std::size_t offset, uint64_t* out);

}  // namespace qwan::train::pipeline
