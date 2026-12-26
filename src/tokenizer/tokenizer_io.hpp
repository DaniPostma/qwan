#pragma once

#include "tokenizer_types.hpp"
#include "vocab_table.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::tokenizer::io {

constexpr uint32_t kFormatVersionMajor = 1;
constexpr uint32_t kFormatVersionMinor = 0;
constexpr uint32_t kHeaderSize = 128;
constexpr uint32_t kSpecialCount = 5;

uint32_t crc32c(const uint8_t* data, size_t size);
uint32_t crc32_ieee(const uint8_t* data, size_t size);

// Deterministic self-contained tokenizer section blob:
//   128-byte header + vocab records + merge records + 5 special records.
std::vector<uint8_t> encode_section(const TokenizerConfig& config,
                                    const VocabTable& vocab);

bool decode_section(const uint8_t* data,
                    size_t size,
                    TokenizerConfig& config,
                    VocabTable& vocab,
                    std::string* error = nullptr);

bool decode_section(ByteSpan bytes,
                    TokenizerConfig& config,
                    VocabTable& vocab,
                    std::string* error = nullptr);

bool validate_section(const uint8_t* data, size_t size, std::string* error = nullptr);

}  // namespace qwan::tokenizer::io
