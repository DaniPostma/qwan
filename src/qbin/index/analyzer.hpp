// QWAN Qbin v2 index layer — pluggable analyzer.
//
// The index layer deliberately has no hard dependency on A07's tokenizer.
// Callers may supply any `Analyzer` callback; `make_analyzer` provides a
// deterministic byte-oriented default with configurable lowercase and ASCII
// folding. The analyzer callback emits tokens synchronously as string_views;
// the view is valid only for the duration of the callback invocation.
#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <string_view>
#include <vector>

namespace qbin {
namespace index {

struct AnalyzerConfig {
    bool lowercase = true;   // fold ASCII A-Z to a-z
    bool ascii_fold = true;  // fold common Latin-1 UTF-8 letters to ASCII

    bool operator==(const AnalyzerConfig& other) const noexcept {
        return lowercase == other.lowercase && ascii_fold == other.ascii_fold;
    }
    bool operator!=(const AnalyzerConfig& other) const noexcept { return !(*this == other); }
};

using TokenSink = std::function<void(std::string_view)>;
using Analyzer = std::function<void(std::string_view, const TokenSink&)>;

namespace detail {

inline bool ascii_alnum(unsigned char c) noexcept {
    return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z');
}

inline unsigned char ascii_lower(unsigned char c) noexcept {
    return (c >= 'A' && c <= 'Z') ? static_cast<unsigned char>(c - 'A' + 'a') : c;
}

inline unsigned char ascii_upper(unsigned char c) noexcept {
    return (c >= 'a' && c <= 'z') ? static_cast<unsigned char>(c - 'a' + 'A') : c;
}

// Decodes one UTF-8 scalar value starting at s[pos]. Returns false for invalid
// or truncated sequences (pos is left unchanged on failure).
inline bool decode_utf8(std::string_view s, size_t pos, uint32_t& cp, size_t& seq_len) noexcept {
    if (pos >= s.size()) return false;
    const unsigned char b0 = static_cast<unsigned char>(s[pos]);
    if (b0 < 0x80) {
        cp = b0;
        seq_len = 1;
        return true;
    }
    if ((b0 & 0xE0) == 0xC0) {
        if (pos + 1 >= s.size()) return false;
        const unsigned char b1 = static_cast<unsigned char>(s[pos + 1]);
        if ((b1 & 0xC0) != 0x80) return false;
        const uint32_t v = ((static_cast<uint32_t>(b0 & 0x1F)) << 6) | static_cast<uint32_t>(b1 & 0x3F);
        if (v < 0x80) return false;
        cp = v;
        seq_len = 2;
        return true;
    }
    if ((b0 & 0xF0) == 0xE0) {
        if (pos + 2 >= s.size()) return false;
        const unsigned char b1 = static_cast<unsigned char>(s[pos + 1]);
        const unsigned char b2 = static_cast<unsigned char>(s[pos + 2]);
        if ((b1 & 0xC0) != 0x80 || (b2 & 0xC0) != 0x80) return false;
        const uint32_t v = ((static_cast<uint32_t>(b0 & 0x0F)) << 12) |
                           ((static_cast<uint32_t>(b1 & 0x3F)) << 6) |
                           static_cast<uint32_t>(b2 & 0x3F);
        if (v < 0x800 || (v >= 0xD800 && v <= 0xDFFF)) return false;
        cp = v;
        seq_len = 3;
        return true;
    }
    if ((b0 & 0xF8) == 0xF0) {
        if (pos + 3 >= s.size()) return false;
        const unsigned char b1 = static_cast<unsigned char>(s[pos + 1]);
        const unsigned char b2 = static_cast<unsigned char>(s[pos + 2]);
        const unsigned char b3 = static_cast<unsigned char>(s[pos + 3]);
        if ((b1 & 0xC0) != 0x80 || (b2 & 0xC0) != 0x80 || (b3 & 0xC0) != 0x80) return false;
        const uint32_t v = ((static_cast<uint32_t>(b0 & 0x07)) << 18) |
                           ((static_cast<uint32_t>(b1 & 0x3F)) << 12) |
                           ((static_cast<uint32_t>(b2 & 0x3F)) << 6) |
                           static_cast<uint32_t>(b3 & 0x3F);
        if (v < 0x10000 || v > 0x10FFFF) return false;
        cp = v;
        seq_len = 4;
        return true;
    }
    return false;
}

// Result of folding a scalar value into ASCII.
enum class FoldKind : uint8_t { unmapped, separator, mapped };

// Maps common Latin-1 letters (U+00C0..U+00FF) to ASCII base letters.
// `out` receives the folded bytes; case is lowercased when `lowercase` is true
// and uppercased otherwise.
inline FoldKind fold_latin1(uint32_t cp, bool lowercase, std::string& out) {
    if (cp < 0x00C0 || cp > 0x00FF) return FoldKind::unmapped;
    // 0x00D7 (multiplication sign) and 0x00F7 (division sign) are separators.
    if (cp == 0x00D7 || cp == 0x00F7) return FoldKind::separator;
    const char* base = nullptr;
    char single = 0;
    switch (cp) {
        case 0x00C0: case 0x00C1: case 0x00C2: case 0x00C3: case 0x00C4: case 0x00C5:
        case 0x00E0: case 0x00E1: case 0x00E2: case 0x00E3: case 0x00E4: case 0x00E5:
            single = 'a'; break;
        case 0x00C6: case 0x00E6: base = "ae"; break;
        case 0x00C7: case 0x00E7: single = 'c'; break;
        case 0x00C8: case 0x00C9: case 0x00CA: case 0x00CB:
        case 0x00E8: case 0x00E9: case 0x00EA: case 0x00EB:
            single = 'e'; break;
        case 0x00CC: case 0x00CD: case 0x00CE: case 0x00CF:
        case 0x00EC: case 0x00ED: case 0x00EE: case 0x00EF:
            single = 'i'; break;
        case 0x00D0: case 0x00F0: single = 'd'; break;
        case 0x00D1: case 0x00F1: single = 'n'; break;
        case 0x00D2: case 0x00D3: case 0x00D4: case 0x00D5: case 0x00D6:
        case 0x00F2: case 0x00F3: case 0x00F4: case 0x00F5: case 0x00F6:
            single = 'o'; break;
        case 0x00D8: case 0x00F8: single = 'o'; break;
        case 0x00D9: case 0x00DA: case 0x00DB: case 0x00DC:
        case 0x00F9: case 0x00FA: case 0x00FB: case 0x00FC:
            single = 'u'; break;
        case 0x00DD: case 0x00FD: case 0x00FF: single = 'y'; break;
        case 0x00DE: case 0x00FE: base = "th"; break;
        case 0x00DF: base = "ss"; break;
        default: return FoldKind::unmapped;
    }
    // Determine whether the source letter is an uppercase letter.
    const bool is_upper_source = (cp >= 0x00C0 && cp <= 0x00DE && cp != 0x00D7);
    if (base != nullptr) {
        for (const char* p = base; *p != '\0'; ++p) {
            unsigned char c = static_cast<unsigned char>(*p);
            if (is_upper_source && !lowercase) c = ascii_upper(c);
            out.push_back(static_cast<char>(c));
        }
    } else {
        unsigned char c = static_cast<unsigned char>(single);
        if (is_upper_source && !lowercase) c = ascii_upper(c);
        out.push_back(static_cast<char>(c));
    }
    return FoldKind::mapped;
}

}  // namespace detail

// Creates the default analyzer. Token characters are ASCII alphanumerics and
// (optionally folded) UTF-8 letters; all other bytes separate tokens. Invalid
// UTF-8 bytes act as separators. Output tokens are non-empty.
inline Analyzer make_analyzer(AnalyzerConfig cfg) {
    return [cfg](std::string_view text, const TokenSink& sink) {
        std::string token;
        auto flush = [&]() {
            if (!token.empty()) {
                sink(std::string_view(token));
                token.clear();
            }
        };

        size_t i = 0;
        while (i < text.size()) {
            const unsigned char b = static_cast<unsigned char>(text[i]);
            if (b < 0x80) {
                if (detail::ascii_alnum(b)) {
                    token.push_back(static_cast<char>(cfg.lowercase ? detail::ascii_lower(b) : b));
                } else {
                    flush();
                }
                ++i;
                continue;
            }

            uint32_t cp = 0;
            size_t seq_len = 0;
            if (!detail::decode_utf8(text, i, cp, seq_len)) {
                flush();
                ++i;
                continue;
            }

            if (cfg.ascii_fold) {
                std::string folded;
                const detail::FoldKind kind = detail::fold_latin1(cp, cfg.lowercase, folded);
                if (kind == detail::FoldKind::mapped) {
                    token.append(folded);
                } else if (kind == detail::FoldKind::separator) {
                    flush();
                } else {
                    // Unmapped non-Latin scalar: preserve its original bytes.
                    token.append(text.data() + i, seq_len);
                }
            } else {
                token.append(text.data() + i, seq_len);
            }
            i += seq_len;
        }
        flush();
    };
}

inline std::vector<std::string> analyze_to_vector(std::string_view text, AnalyzerConfig cfg) {
    std::vector<std::string> out;
    const Analyzer analyzer = make_analyzer(cfg);
    analyzer(text, [&out](std::string_view tok) { out.emplace_back(tok); });
    return out;
}

inline std::vector<std::string> tokenize_query(std::string_view query, AnalyzerConfig cfg) {
    return analyze_to_vector(query, cfg);
}

}  // namespace index
}  // namespace qbin
