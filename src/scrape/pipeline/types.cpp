#include "types.hpp"

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <sstream>

namespace qwan::pipeline {

std::string trim_copy(std::string_view s) {
    size_t begin = 0;
    size_t end = s.size();
    auto is_space = [](unsigned char c) {
        return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
    };
    while (begin < end && is_space(static_cast<unsigned char>(s[begin]))) ++begin;
    while (end > begin && is_space(static_cast<unsigned char>(s[end - 1]))) --end;
    return std::string(s.substr(begin, end - begin));
}

std::string trim_right_copy(std::string_view s) {
    size_t end = s.size();
    auto is_space = [](unsigned char c) {
        return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
    };
    while (end > 0 && is_space(static_cast<unsigned char>(s[end - 1]))) --end;
    return std::string(s.substr(0, end));
}

std::string lower_ascii(std::string_view s) {
    std::string out(s);
    for (char& c : out) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return out;
}

std::string upper_ascii(std::string_view s) {
    std::string out(s);
    for (char& c : out) {
        if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
    }
    return out;
}

bool starts_with(std::string_view s, std::string_view prefix) {
    return s.size() >= prefix.size() && s.substr(0, prefix.size()) == prefix;
}

bool ends_with(std::string_view s, std::string_view suffix) {
    return s.size() >= suffix.size() && s.substr(s.size() - suffix.size()) == suffix;
}

std::vector<std::string> split_lines(std::string_view s) {
    std::vector<std::string> out;
    size_t start = 0;
    for (size_t i = 0; i <= s.size(); ++i) {
        if (i == s.size() || s[i] == '\n') {
            size_t end = i;
            if (end > start && s[end - 1] == '\r') --end;
            out.emplace_back(s.substr(start, end - start));
            start = i + 1;
        }
    }
    if (!out.empty() && out.back().empty() && !s.empty() && s.back() == '\n') {
        out.pop_back();
    }
    return out;
}

std::vector<std::string> split_whitespace(std::string_view s) {
    std::vector<std::string> out;
    size_t i = 0;
    while (i < s.size()) {
        while (i < s.size() && (s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r' ||
                                s[i] == '\f' || s[i] == '\v')) {
            ++i;
        }
        if (i >= s.size()) break;
        size_t start = i;
        while (i < s.size() && !(s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r' ||
                                 s[i] == '\f' || s[i] == '\v')) {
            ++i;
        }
        out.emplace_back(s.substr(start, i - start));
    }
    return out;
}

std::string join_strings(const std::vector<std::string>& parts, std::string_view sep) {
    std::string out;
    for (size_t i = 0; i < parts.size(); ++i) {
        if (i) out.append(sep);
        out.append(parts[i]);
    }
    return out;
}

size_t utf8_codepoint_length(unsigned char lead) {
    if (lead < 0x80) return 1;
    if ((lead & 0xE0) == 0xC0) return 2;
    if ((lead & 0xF0) == 0xE0) return 3;
    if ((lead & 0xF8) == 0xF0) return 4;
    return 1;
}

static bool valid_utf8_sequence(const unsigned char* p, size_t remaining, size_t* len_out) {
    unsigned char c = p[0];
    if (c < 0x80) {
        *len_out = 1;
        return true;
    }
    if ((c & 0xE0) == 0xC0) {
        if (remaining < 2 || (p[1] & 0xC0) != 0x80) return false;
        uint32_t cp = ((c & 0x1F) << 6) | (p[1] & 0x3F);
        if (cp < 0x80) return false;
        *len_out = 2;
        return true;
    }
    if ((c & 0xF0) == 0xE0) {
        if (remaining < 3 || (p[1] & 0xC0) != 0x80 || (p[2] & 0xC0) != 0x80) return false;
        uint32_t cp = ((c & 0x0F) << 12) | ((p[1] & 0x3F) << 6) | (p[2] & 0x3F);
        if (cp < 0x800 || (cp >= 0xD800 && cp <= 0xDFFF)) return false;
        *len_out = 3;
        return true;
    }
    if ((c & 0xF8) == 0xF0) {
        if (remaining < 4 || (p[1] & 0xC0) != 0x80 || (p[2] & 0xC0) != 0x80 ||
            (p[3] & 0xC0) != 0x80) {
            return false;
        }
        uint32_t cp = ((c & 0x07) << 18) | ((p[1] & 0x3F) << 12) | ((p[2] & 0x3F) << 6) |
                      (p[3] & 0x3F);
        if (cp < 0x10000 || cp > 0x10FFFF) return false;
        *len_out = 4;
        return true;
    }
    return false;
}

bool is_valid_utf8(std::string_view input) {
    const unsigned char* p = reinterpret_cast<const unsigned char*>(input.data());
    size_t i = 0;
    while (i < input.size()) {
        size_t len = 0;
        if (!valid_utf8_sequence(p + i, input.size() - i, &len)) return false;
        i += len;
    }
    return true;
}

std::string sanitize_utf8(std::string_view input, uint64_t* replaced) {
    std::string out;
    out.reserve(input.size());
    const unsigned char* p = reinterpret_cast<const unsigned char*>(input.data());
    size_t i = 0;
    uint64_t replacements = 0;
    while (i < input.size()) {
        size_t len = 0;
        if (valid_utf8_sequence(p + i, input.size() - i, &len)) {
            out.append(input.data() + i, len);
            i += len;
        } else {
            out.append("\xEF\xBF\xBD");
            ++i;
            ++replacements;
        }
    }
    if (replaced) *replaced = replacements;
    return out;
}

size_t utf8_floor_boundary(std::string_view text, size_t pos) {
    if (pos >= text.size()) return text.size();
    while (pos > 0 && (static_cast<unsigned char>(text[pos]) & 0xC0) == 0x80) --pos;
    return pos;
}

size_t utf8_ceil_boundary(std::string_view text, size_t pos) {
    if (pos >= text.size()) return text.size();
    while (pos < text.size() && (static_cast<unsigned char>(text[pos]) & 0xC0) == 0x80) ++pos;
    return pos;
}

static void append_utf8_codepoint(std::string& out, uint32_t cp) {
    if (cp == 0) return;
    if (cp < 0x80) {
        out.push_back(static_cast<char>(cp));
    } else if (cp < 0x800) {
        out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp < 0x10000) {
        out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0x10FFFF) {
        out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    }
}

static std::string decode_html_entities(std::string_view in) {
    std::string out;
    out.reserve(in.size());
    size_t i = 0;
    while (i < in.size()) {
        if (in[i] != '&') {
            out.push_back(in[i++]);
            continue;
        }
        size_t semi = in.find(';', i + 1);
        if (semi == std::string_view::npos || semi - i > 12) {
            out.push_back(in[i++]);
            continue;
        }
        std::string_view ent = in.substr(i + 1, semi - i - 1);
        if (ent == "amp") { out.push_back('&'); i = semi + 1; continue; }
        if (ent == "lt") { out.push_back('<'); i = semi + 1; continue; }
        if (ent == "gt") { out.push_back('>'); i = semi + 1; continue; }
        if (ent == "quot") { out.push_back('"'); i = semi + 1; continue; }
        if (ent == "apos" || ent == "#39" || ent == "#x27") {
            out.push_back('\'');
            i = semi + 1;
            continue;
        }
        if (ent == "nbsp") { out.push_back(' '); i = semi + 1; continue; }
        if (ent == "mdash" || ent == "ndash") { out.append("-"); i = semi + 1; continue; }
        if (ent == "hellip") { out.append("..."); i = semi + 1; continue; }
        if (!ent.empty() && ent[0] == '#') {
            bool hex = ent.size() > 2 && (ent[1] == 'x' || ent[1] == 'X');
            uint32_t cp = 0;
            bool valid = true;
            size_t start = hex ? 2 : 1;
            if (start >= ent.size()) valid = false;
            for (size_t k = start; valid && k < ent.size(); ++k) {
                char c = ent[k];
                uint32_t d = 0;
                if (c >= '0' && c <= '9') d = static_cast<uint32_t>(c - '0');
                else if (hex && c >= 'a' && c <= 'f') d = static_cast<uint32_t>(10 + c - 'a');
                else if (hex && c >= 'A' && c <= 'F') d = static_cast<uint32_t>(10 + c - 'A');
                else { valid = false; break; }
                cp = cp * (hex ? 16u : 10u) + d;
                if (cp > 0x10FFFF) { valid = false; break; }
            }
            if (valid && cp < 0xD800 || (valid && cp > 0xDFFF && cp <= 0x10FFFF)) {
                append_utf8_codepoint(out, cp);
                i = semi + 1;
                continue;
            }
        }
        out.push_back(in[i++]);
    }
    return out;
}

std::string html_to_text(std::string_view html) {
    std::string stripped;
    stripped.reserve(html.size());
    std::string lower_input = lower_ascii(html);
    size_t i = 0;
    auto skip_block = [&](const std::string& tag) {
        const std::string open = "<" + tag;
        const std::string close = "</" + tag;
        size_t start = lower_input.find(open, i);
        if (start == std::string::npos) return false;
        size_t end = lower_input.find(close, start);
        if (end == std::string::npos) {
            i = html.size();
        } else {
            end = lower_input.find('>', end);
            i = (end == std::string::npos) ? html.size() : end + 1;
        }
        return true;
    };
    while (i < html.size()) {
        char c = html[i];
        if (c == '<') {
            size_t tag_end = html.find('>', i + 1);
            if (tag_end == std::string_view::npos) {
                i = html.size();
                break;
            }
            std::string tag = lower_input.substr(i + 1, std::min<size_t>(tag_end - i - 1, 16));
            if (starts_with(tag, "script") || starts_with(tag, "style") ||
                starts_with(tag, "noscript")) {
                std::string name = tag.substr(0, tag.find_first_of(" \t\r\n/>"));
                if (skip_block(name)) continue;
            }
            bool is_block = starts_with(tag, "p") || starts_with(tag, "div") ||
                            starts_with(tag, "br") || starts_with(tag, "li") ||
                            starts_with(tag, "tr") || starts_with(tag, "h1") ||
                            starts_with(tag, "h2") || starts_with(tag, "h3") ||
                            starts_with(tag, "h4") || starts_with(tag, "article") ||
                            starts_with(tag, "section") || starts_with(tag, "title");
            if (is_block) stripped.push_back('\n');
            i = tag_end + 1;
            continue;
        }
        stripped.push_back(c);
        ++i;
    }
    return decode_html_entities(stripped);
}

std::string json_escape_short(std::string_view s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '"': out.append("\\\""); break;
            case '\\': out.append("\\\\"); break;
            case '\n': out.append("\\n"); break;
            case '\r': out.append("\\r"); break;
            case '\t': out.append("\\t"); break;
            default:
                if (static_cast<unsigned char>(c) < 0x20) {
                    out.append("\\u00");
                    static const char* hex = "0123456789abcdef";
                    out.push_back(hex[(static_cast<unsigned char>(c) >> 4) & 0xF]);
                    out.push_back(hex[static_cast<unsigned char>(c) & 0xF]);
                } else {
                    out.push_back(c);
                }
        }
    }
    return out;
}

uint64_t splitmix64(uint64_t x) {
    x += 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    return x ^ (x >> 31);
}

uint64_t hash_combine(uint64_t a, uint64_t b) {
    return splitmix64(a ^ splitmix64(b + 0x9E3779B97F4A7C15ULL));
}

uint64_t fnv1a64(std::string_view data) {
    uint64_t h = 1469598103934665603ULL;
    for (unsigned char c : data) {
        h ^= static_cast<uint64_t>(c);
        h *= 1099511628211ULL;
    }
    return h;
}

std::string hex_u64(uint64_t v) {
    static const char* digits = "0123456789abcdef";
    std::string out(16, '0');
    for (int i = 15; i >= 0; --i) {
        out[i] = digits[v & 0xFULL];
        v >>= 4;
    }
    return out;
}

std::string hex_bytes(const uint8_t* data, size_t size) {
    static const char* digits = "0123456789abcdef";
    std::string out(size * 2, '0');
    for (size_t i = 0; i < size; ++i) {
        out[i * 2] = digits[(data[i] >> 4) & 0xF];
        out[i * 2 + 1] = digits[data[i] & 0xF];
    }
    return out;
}

bool parse_hex_bytes(std::string_view hex, std::vector<uint8_t>* out) {
    if (!out) return false;
    out->clear();
    if (hex.size() % 2 != 0) return false;
    auto nibble = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return 10 + c - 'a';
        if (c >= 'A' && c <= 'F') return 10 + c - 'A';
        return -1;
    };
    out->reserve(hex.size() / 2);
    for (size_t i = 0; i < hex.size(); i += 2) {
        int hi = nibble(hex[i]);
        int lo = nibble(hex[i + 1]);
        if (hi < 0 || lo < 0) return false;
        out->push_back(static_cast<uint8_t>((hi << 4) | lo));
    }
    return true;
}

std::string format_double(double value, int precision) {
    if (!std::isfinite(value)) return "0";
    std::ostringstream ss;
    ss.setf(std::ios::fixed);
    ss << std::setprecision(precision) << value;
    std::string s = ss.str();
    while (s.size() > 1 && s.back() == '0' && s[s.size() - 2] != '.') s.pop_back();
    if (!s.empty() && s.back() == '.') s.push_back('0');
    return s;
}

double clamp01(double v) {
    if (!std::isfinite(v)) return 0.0;
    if (v < 0.0) return 0.0;
    if (v > 1.0) return 1.0;
    return v;
}

uint64_t saturating_add(uint64_t a, uint64_t b) {
    if (a > std::numeric_limits<uint64_t>::max() - b) {
        return std::numeric_limits<uint64_t>::max();
    }
    return a + b;
}

// SHA-256 --------------------------------------------------------------------

static const uint32_t kSha256K[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u,
    0x923f82a4u, 0xab1c5ed5u, 0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
    0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u, 0xe49b69c1u, 0xefbe4786u,
    0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u,
    0x06ca6351u, 0x14292967u, 0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
    0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u, 0xa2bfe8a1u, 0xa81a664bu,
    0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au,
    0x5b9cca4fu, 0x682e6ff3u, 0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
    0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u};

static inline uint32_t rotr32(uint32_t x, uint32_t n) {
    return (x >> n) | (x << (32 - n));
}

static void sha256_transform(Sha256State& state, const uint8_t block[64]) {
    uint32_t w[64];
    for (int i = 0; i < 16; ++i) {
        w[i] = (static_cast<uint32_t>(block[i * 4]) << 24) |
               (static_cast<uint32_t>(block[i * 4 + 1]) << 16) |
               (static_cast<uint32_t>(block[i * 4 + 2]) << 8) |
               static_cast<uint32_t>(block[i * 4 + 3]);
    }
    for (int i = 16; i < 64; ++i) {
        uint32_t s0 = rotr32(w[i - 15], 7) ^ rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = rotr32(w[i - 2], 17) ^ rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = state.h[0], b = state.h[1], c = state.h[2], d = state.h[3];
    uint32_t e = state.h[4], f = state.h[5], g = state.h[6], h = state.h[7];
    for (int i = 0; i < 64; ++i) {
        uint32_t s1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t temp1 = h + s1 + ch + kSha256K[i] + w[i];
        uint32_t s0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t temp2 = s0 + maj;
        h = g;
        g = f;
        f = e;
        e = d + temp1;
        d = c;
        c = b;
        b = a;
        a = temp1 + temp2;
    }
    state.h[0] += a;
    state.h[1] += b;
    state.h[2] += c;
    state.h[3] += d;
    state.h[4] += e;
    state.h[5] += f;
    state.h[6] += g;
    state.h[7] += h;
}

void sha256_init(Sha256State& state) {
    state.h = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
               0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
    state.total_bytes = 0;
    state.block.fill(0);
    state.block_len = 0;
}

void sha256_update(Sha256State& state, const uint8_t* data, size_t size) {
    state.total_bytes += static_cast<uint64_t>(size);
    size_t offset = 0;
    if (state.block_len > 0) {
        size_t need = 64 - state.block_len;
        size_t take = std::min(need, size);
        std::memcpy(state.block.data() + state.block_len, data, take);
        state.block_len += static_cast<uint32_t>(take);
        offset += take;
        if (state.block_len == 64) {
            sha256_transform(state, state.block.data());
            state.block_len = 0;
        }
    }
    while (offset + 64 <= size) {
        sha256_transform(state, data + offset);
        offset += 64;
    }
    if (offset < size) {
        size_t remain = size - offset;
        std::memcpy(state.block.data(), data + offset, remain);
        state.block_len = static_cast<uint32_t>(remain);
    }
}

void sha256_update(Sha256State& state, std::string_view text) {
    sha256_update(state, reinterpret_cast<const uint8_t*>(text.data()), text.size());
}

void sha256_final(const Sha256State& original, uint8_t out[32]) {
    Sha256State state = original;
    uint64_t total_bits = state.total_bytes * 8ULL;
    uint8_t pad[72];
    std::memset(pad, 0, sizeof(pad));
    pad[0] = 0x80;
    size_t pad_len = (state.block_len < 56) ? (56 - state.block_len)
                                             : (120 - state.block_len);
    sha256_update(state, pad, pad_len);
    uint8_t len_bytes[8];
    for (int i = 0; i < 8; ++i) {
        len_bytes[7 - i] = static_cast<uint8_t>((total_bits >> (i * 8)) & 0xFFu);
    }
    sha256_update(state, len_bytes, 8);
    for (int i = 0; i < 8; ++i) {
        out[i * 4] = static_cast<uint8_t>((state.h[i] >> 24) & 0xFFu);
        out[i * 4 + 1] = static_cast<uint8_t>((state.h[i] >> 16) & 0xFFu);
        out[i * 4 + 2] = static_cast<uint8_t>((state.h[i] >> 8) & 0xFFu);
        out[i * 4 + 3] = static_cast<uint8_t>(state.h[i] & 0xFFu);
    }
}

std::string sha256_state_to_hex(const Sha256State& state) {
    std::string out;
    out.reserve(8 * 8 + 16 + 8 + state.block_len * 2);
    for (uint32_t v : state.h) out += hex_u64(v).substr(8);
    out += hex_u64(state.total_bytes);
    out += hex_u64(state.block_len);
    out += hex_bytes(state.block.data(), state.block_len);
    return out;
}

bool sha256_state_from_hex(std::string_view hex, Sha256State* out) {
    if (!out || hex.size() < 8 * 8 + 16 + 8) return false;
    size_t pos = 0;
    auto parse_u32 = [&](uint32_t* v) -> bool {
        if (pos + 8 > hex.size()) return false;
        uint32_t acc = 0;
        for (int i = 0; i < 8; ++i) {
            char c = hex[pos++];
            int d = -1;
            if (c >= '0' && c <= '9') d = c - '0';
            else if (c >= 'a' && c <= 'f') d = 10 + c - 'a';
            else if (c >= 'A' && c <= 'F') d = 10 + c - 'A';
            if (d < 0) return false;
            acc = (acc << 4) | static_cast<uint32_t>(d);
        }
        *v = acc;
        return true;
    };
    auto parse_u64 = [&](uint64_t* v) -> bool {
        uint32_t hi = 0, lo = 0;
        if (!parse_u32(&hi) || !parse_u32(&lo)) return false;
        *v = (static_cast<uint64_t>(hi) << 32) | lo;
        return true;
    };
    Sha256State s;
    for (int i = 0; i < 8; ++i) {
        if (!parse_u32(&s.h[i])) return false;
    }
    if (!parse_u64(&s.total_bytes)) return false;
    uint32_t block_len32 = 0;
    if (!parse_u32(&block_len32) || block_len32 > 64) return false;
    s.block.fill(0);
    s.block_len = block_len32;
    if (hex.size() != pos + static_cast<size_t>(block_len32) * 2) return false;
    std::vector<uint8_t> bytes;
    if (!parse_hex_bytes(hex.substr(pos), &bytes)) return false;
    if (!bytes.empty()) std::memcpy(s.block.data(), bytes.data(), bytes.size());
    *out = s;
    return true;
}

std::string sha256_hex(std::string_view data) {
    return sha256_hex(reinterpret_cast<const uint8_t*>(data.data()), data.size());
}

std::string sha256_hex(const uint8_t* data, size_t size) {
    Sha256State state;
    sha256_init(state);
    sha256_update(state, data, size);
    uint8_t out[32];
    sha256_final(state, out);
    return hex_bytes(out, 32);
}

bool read_file_binary(const std::string& path, std::string* out, std::string* error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        if (error) *error = "cannot open file for reading: " + path;
        return false;
    }
    in.seekg(0, std::ios::end);
    std::streamoff size = in.tellg();
    if (size < 0) {
        if (error) *error = "cannot determine size of file: " + path;
        return false;
    }
    in.seekg(0, std::ios::beg);
    out->resize(static_cast<size_t>(size));
    if (size > 0 && !in.read(&(*out)[0], size)) {
        if (error) *error = "failed reading file: " + path;
        return false;
    }
    return true;
}

bool write_file_atomic(const std::string& path, std::string_view data, bool /*fsync_hint*/,
                       std::string* error) {
    namespace fs = std::filesystem;
    std::error_code ec;
    fs::path target(path);
    if (target.has_parent_path()) {
        fs::create_directories(target.parent_path(), ec);
        if (ec) {
            if (error) *error = "cannot create parent directory for " + path + ": " + ec.message();
            return false;
        }
    }
    std::string tmp = path + ".tmp." + hex_u64(splitmix64(fnv1a64(path)));
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) {
            if (error) *error = "cannot open temporary file for writing: " + tmp;
            return false;
        }
        if (!data.empty()) out.write(data.data(), static_cast<std::streamsize>(data.size()));
        out.flush();
        if (!out) {
            if (error) *error = "failed writing temporary file: " + tmp;
            out.close();
            std::remove(tmp.c_str());
            return false;
        }
    }
    if (std::rename(tmp.c_str(), path.c_str()) != 0) {
        int err = errno;
        std::remove(tmp.c_str());
        if (error) *error = "failed to atomically replace " + path + ": " + std::strerror(err);
        return false;
    }
    return true;
}

}  // namespace qwan::pipeline
