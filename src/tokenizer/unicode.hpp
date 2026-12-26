#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::tokenizer::unicode {

struct Rune {
    uint32_t cp = 0;
    uint8_t bytes = 0;
    bool valid = false;
};

Rune decode_rune(const uint8_t* data, size_t size);
Rune decode_rune(const char* data, size_t size);

std::string encode_utf8(uint32_t cp);
void append_utf8(std::string& out, uint32_t cp);

size_t utf8_strlen(const std::string& s);
bool is_valid_utf8(const std::string& s);

// No full NFC tables/dependencies are bundled. normalize_nfc() is an explicit
// byte-preserving identity; callers that need canonical composition must
// normalize before tokenization. sanitize_utf8() optionally replaces invalid
// byte sequences with U+FFFD, while byte-level tokenizers preserve the raw
// bytes through their byte alphabet/fallback tokens.
std::string normalize_nfc(const std::string& input);
std::string sanitize_utf8(const std::string& input, bool replace_invalid = false);

bool is_whitespace(uint32_t cp);
bool is_punctuation(uint32_t cp);
bool is_letter(uint32_t cp);
bool is_digit(uint32_t cp);
bool is_word_char(uint32_t cp);

// Reversible byte-level alphabet mapping (the byte-to-unicode bijection used
// by byte-level BPE). Directly printable bytes map to themselves; remaining
// bytes map to contiguous codepoints starting at U+0100.
uint32_t byte_to_unicode_cp(uint8_t b);
int unicode_cp_to_byte(uint32_t cp);
std::string byte_to_unicode_string(uint8_t b);

bool unicode_string_to_byte(const std::string& token, uint8_t& out);
std::string bytes_to_unicode(const std::string& bytes);
bool unicode_to_bytes(const std::string& mapped, std::string& out);

// Unigram-style byte fallback token spelling: "<0x00>" .. "<0xFF>".
std::string byte_fallback_token(uint8_t b);
bool parse_byte_fallback_token(const std::string& token, uint8_t& out);

}  // namespace qwan::tokenizer::unicode
