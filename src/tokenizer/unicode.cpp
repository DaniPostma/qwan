#include "unicode.hpp"

namespace qwan::tokenizer::unicode {

namespace {

struct ByteUnicodeTables {
    uint32_t byte_to_cp[256];
    int cp_to_byte[324];

    ByteUnicodeTables() {
        for (int i = 0; i < 324; ++i) {
            cp_to_byte[i] = -1;
        }
        bool direct[256] = {false};
        for (uint32_t b = 33; b <= 126; ++b) direct[b] = true;
        for (uint32_t b = 161; b <= 172; ++b) direct[b] = true;
        for (uint32_t b = 174; b <= 255; ++b) direct[b] = true;
        uint32_t next_cp = 256;
        for (uint32_t b = 0; b < 256; ++b) {
            uint32_t cp = direct[b] ? b : next_cp++;
            byte_to_cp[b] = cp;
            cp_to_byte[cp] = static_cast<int>(b);
        }
    }
};

const ByteUnicodeTables& tables() {
    static const ByteUnicodeTables t;
    return t;
}

bool in_range(uint32_t cp, uint32_t lo, uint32_t hi) {
    return cp >= lo && cp <= hi;
}

int hex_value(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

}  // namespace

Rune decode_rune(const uint8_t* data, size_t size) {
    Rune r;
    if (data == nullptr || size == 0) {
        return r;
    }
    uint8_t b0 = data[0];
    if (b0 < 0x80) {
        r.cp = b0;
        r.bytes = 1;
        r.valid = true;
        return r;
    }
    size_t need = 0;
    uint32_t cp = 0;
    uint32_t min_cp = 0;
    if (b0 >= 0xC2 && b0 <= 0xDF) {
        need = 2;
        cp = b0 & 0x1F;
        min_cp = 0x80;
    } else if (b0 >= 0xE0 && b0 <= 0xEF) {
        need = 3;
        cp = b0 & 0x0F;
        min_cp = 0x800;
    } else if (b0 >= 0xF0 && b0 <= 0xF4) {
        need = 4;
        cp = b0 & 0x07;
        min_cp = 0x10000;
    } else {
        r.cp = 0xFFFD;
        r.bytes = 1;
        r.valid = false;
        return r;
    }
    if (size < need) {
        r.cp = 0xFFFD;
        r.bytes = 1;
        r.valid = false;
        return r;
    }
    for (size_t i = 1; i < need; ++i) {
        uint8_t bx = data[i];
        if ((bx & 0xC0) != 0x80) {
            r.cp = 0xFFFD;
            r.bytes = 1;
            r.valid = false;
            return r;
        }
        cp = (cp << 6) | (bx & 0x3F);
    }
    if (cp < min_cp || cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
        r.cp = 0xFFFD;
        r.bytes = 1;
        r.valid = false;
        return r;
    }
    r.cp = cp;
    r.bytes = static_cast<uint8_t>(need);
    r.valid = true;
    return r;
}

Rune decode_rune(const char* data, size_t size) {
    return decode_rune(reinterpret_cast<const uint8_t*>(data), size);
}

void append_utf8(std::string& out, uint32_t cp) {
    if (cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
        cp = 0xFFFD;
    }
    if (cp < 0x80) {
        out.push_back(static_cast<char>(cp));
    } else if (cp < 0x800) {
        out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp < 0x10000) {
        out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else {
        out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    }
}

std::string encode_utf8(uint32_t cp) {
    std::string out;
    append_utf8(out, cp);
    return out;
}

size_t utf8_strlen(const std::string& s) {
    size_t count = 0;
    const uint8_t* p = reinterpret_cast<const uint8_t*>(s.data());
    size_t i = 0;
    while (i < s.size()) {
        Rune r = decode_rune(p + i, s.size() - i);
        size_t step = r.bytes == 0 ? 1 : r.bytes;
        i += step;
        ++count;
    }
    return count;
}

bool is_valid_utf8(const std::string& s) {
    const uint8_t* p = reinterpret_cast<const uint8_t*>(s.data());
    size_t i = 0;
    while (i < s.size()) {
        Rune r = decode_rune(p + i, s.size() - i);
        if (!r.valid) return false;
        i += r.bytes == 0 ? 1 : r.bytes;
    }
    return true;
}

std::string normalize_nfc(const std::string& input) {
    return input;
}

std::string sanitize_utf8(const std::string& input, bool replace_invalid) {
    if (!replace_invalid) return input;
    std::string out;
    out.reserve(input.size());
    const uint8_t* p = reinterpret_cast<const uint8_t*>(input.data());
    size_t i = 0;
    while (i < input.size()) {
        Rune r = decode_rune(p + i, input.size() - i);
        if (!r.valid) {
            append_utf8(out, 0xFFFD);
            i += 1;
        } else {
            out.append(input.data() + i, r.bytes);
            i += r.bytes;
        }
    }
    return out;
}

bool is_whitespace(uint32_t cp) {
    if (cp == 0x09 || cp == 0x0A || cp == 0x0B || cp == 0x0C || cp == 0x0D || cp == 0x20) {
        return true;
    }
    if (cp == 0x85 || cp == 0xA0 || cp == 0x1680) return true;
    if (cp >= 0x2000 && cp <= 0x200A) return true;
    if (cp == 0x2028 || cp == 0x2029 || cp == 0x202F || cp == 0x205F || cp == 0x3000) return true;
    return false;
}

bool is_punctuation(uint32_t cp) {
    if (cp <= 0x7F) {
        return in_range(cp, 33, 47) || in_range(cp, 58, 64) ||
               in_range(cp, 91, 96) || in_range(cp, 123, 126);
    }
    if (in_range(cp, 0xA1, 0xBF)) return true;
    if (cp == 0xD7 || cp == 0xF7) return true;
    if (in_range(cp, 0x2010, 0x206F)) return true;
    if (in_range(cp, 0x2E00, 0x2E7F)) return true;
    if (in_range(cp, 0x3001, 0x303F)) return true;
    if (in_range(cp, 0xFE10, 0xFE1F)) return true;
    if (in_range(cp, 0xFE30, 0xFE6F)) return true;
    if (in_range(cp, 0xFF01, 0xFF0F)) return true;
    if (in_range(cp, 0xFF1A, 0xFF20)) return true;
    if (in_range(cp, 0xFF3B, 0xFF40)) return true;
    if (in_range(cp, 0xFF5B, 0xFF65)) return true;
    return false;
}

bool is_letter(uint32_t cp) {
    if (cp <= 0x7F) {
        return in_range(cp, 'A', 'Z') || in_range(cp, 'a', 'z');
    }
    if (in_range(cp, 0x00C0, 0x00FF)) {
        return cp != 0xD7 && cp != 0xF7;
    }
    if (in_range(cp, 0x0100, 0x02AF)) return true;
    if (in_range(cp, 0x0370, 0x03FF)) return true;
    if (in_range(cp, 0x0400, 0x052F)) return true;
    if (in_range(cp, 0x0590, 0x05FF)) return true;
    if (in_range(cp, 0x0600, 0x06FF)) return true;
    if (in_range(cp, 0x0900, 0x0DFF)) return true;
    if (in_range(cp, 0x0E00, 0x0E7F)) return true;
    if (in_range(cp, 0x10A0, 0x10FF)) return true;
    if (in_range(cp, 0x1E00, 0x1EFF)) return true;
    if (in_range(cp, 0x3040, 0x30FF)) return true;
    if (in_range(cp, 0x3400, 0x4DBF)) return true;
    if (in_range(cp, 0x4E00, 0x9FFF)) return true;
    if (in_range(cp, 0xAC00, 0xD7AF)) return true;
    if (in_range(cp, 0xF900, 0xFAFF)) return true;
    if (in_range(cp, 0x20000, 0x2FA1F)) return true;
    return false;
}

bool is_digit(uint32_t cp) {
    if (cp >= '0' && cp <= '9') return true;
    if (in_range(cp, 0x0660, 0x0669)) return true;
    if (in_range(cp, 0x06F0, 0x06F9)) return true;
    if (in_range(cp, 0x0966, 0x096F)) return true;
    if (in_range(cp, 0xFF10, 0xFF19)) return true;
    return false;
}

bool is_word_char(uint32_t cp) {
    if (cp == '_') return true;
    if (in_range(cp, 0x0300, 0x036F)) return true;
    return is_letter(cp) || is_digit(cp);
}

uint32_t byte_to_unicode_cp(uint8_t b) {
    return tables().byte_to_cp[b];
}

int unicode_cp_to_byte(uint32_t cp) {
    if (cp >= 324) return -1;
    return tables().cp_to_byte[cp];
}

std::string byte_to_unicode_string(uint8_t b) {
    return encode_utf8(byte_to_unicode_cp(b));
}

bool unicode_string_to_byte(const std::string& token, uint8_t& out) {
    Rune r = decode_rune(token.data(), token.size());
    if (!r.valid || r.bytes != token.size()) return false;
    int b = unicode_cp_to_byte(r.cp);
    if (b < 0) return false;
    out = static_cast<uint8_t>(b);
    return true;
}

std::string bytes_to_unicode(const std::string& bytes) {
    std::string out;
    out.reserve(bytes.size() * 2);
    for (unsigned char b : bytes) {
        append_utf8(out, byte_to_unicode_cp(b));
    }
    return out;
}

bool unicode_to_bytes(const std::string& mapped, std::string& out) {
    out.clear();
    const uint8_t* p = reinterpret_cast<const uint8_t*>(mapped.data());
    size_t i = 0;
    while (i < mapped.size()) {
        Rune r = decode_rune(p + i, mapped.size() - i);
        if (!r.valid) return false;
        int b = unicode_cp_to_byte(r.cp);
        if (b < 0) return false;
        out.push_back(static_cast<char>(b));
        i += r.bytes;
    }
    return true;
}

std::string byte_fallback_token(uint8_t b) {
    static const char* kHex = "0123456789ABCDEF";
    std::string s = "<0x";
    s.push_back(kHex[(b >> 4) & 0x0F]);
    s.push_back(kHex[b & 0x0F]);
    s.push_back('>');
    return s;
}

bool parse_byte_fallback_token(const std::string& token, uint8_t& out) {
    if (token.size() != 6) return false;
    if (token[0] != '<' || token[1] != '0' || token[2] != 'x' || token[5] != '>') return false;
    int hi = hex_value(token[3]);
    int lo = hex_value(token[4]);
    if (hi < 0 || lo < 0) return false;
    out = static_cast<uint8_t>((hi << 4) | lo);
    return true;
}

}  // namespace qwan::tokenizer::unicode
