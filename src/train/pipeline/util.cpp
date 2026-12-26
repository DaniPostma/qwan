#include "util.hpp"

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <locale>
#include <sstream>

namespace qwan::train::pipeline {

namespace {

std::vector<uint32_t> make_crc_table(uint32_t poly) {
    std::vector<uint32_t> table(256);
    for (uint32_t i = 0; i < 256; ++i) {
        uint32_t c = i;
        for (int b = 0; b < 8; ++b) {
            c = (c & 1u) ? ((c >> 1) ^ poly) : (c >> 1);
        }
        table[i] = c;
    }
    return table;
}

uint32_t crc_impl(const uint8_t* data, std::size_t size, uint32_t poly) {
    static const std::vector<uint32_t> table_c = make_crc_table(0x82F63B78u);
    static const std::vector<uint32_t> table_i = make_crc_table(0xEDB88320u);
    const std::vector<uint32_t>& table = (poly == 0x82F63B78u) ? table_c : table_i;
    uint32_t crc = 0xFFFFFFFFu;
    if (data != nullptr) {
        for (std::size_t i = 0; i < size; ++i) {
            crc = table[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
        }
    }
    return crc ^ 0xFFFFFFFFu;
}

char hex_digit(uint8_t v) {
    return static_cast<char>(v < 10 ? ('0' + v) : ('a' + (v - 10)));
}

int from_hex(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

}  // namespace

uint32_t crc32c(const uint8_t* data, std::size_t size) {
    return crc_impl(data, size, 0x82F63B78u);
}

uint32_t crc32c(const std::string& data) {
    return crc32c(reinterpret_cast<const uint8_t*>(data.data()), data.size());
}

uint32_t crc32c(const std::vector<uint8_t>& data) {
    return crc32c(data.data(), data.size());
}

uint32_t crc32_ieee(const uint8_t* data, std::size_t size) {
    return crc_impl(data, size, 0xEDB88320u);
}

uint32_t crc32_ieee(const std::string& data) {
    return crc32_ieee(reinterpret_cast<const uint8_t*>(data.data()), data.size());
}

uint32_t crc32_ieee(const std::vector<uint8_t>& data) {
    return crc32_ieee(data.data(), data.size());
}

std::string hex_encode(const uint8_t* data, std::size_t size) {
    std::string out;
    out.resize(size * 2);
    for (std::size_t i = 0; i < size; ++i) {
        out[i * 2] = hex_digit(static_cast<uint8_t>(data[i] >> 4));
        out[i * 2 + 1] = hex_digit(static_cast<uint8_t>(data[i] & 0x0Fu));
    }
    return out;
}

std::string hex_encode(const std::string& data) {
    return hex_encode(reinterpret_cast<const uint8_t*>(data.data()), data.size());
}

std::string hex_encode(const std::vector<uint8_t>& data) {
    return hex_encode(data.data(), data.size());
}

bool hex_decode(const std::string& hex, std::vector<uint8_t>& out) {
    if (hex.size() % 2 != 0) return false;
    out.clear();
    out.reserve(hex.size() / 2);
    for (std::size_t i = 0; i < hex.size(); i += 2) {
        const int hi = from_hex(hex[i]);
        const int lo = from_hex(hex[i + 1]);
        if (hi < 0 || lo < 0) return false;
        out.push_back(static_cast<uint8_t>((hi << 4) | lo));
    }
    return true;
}

bool hex_decode_string(const std::string& hex, std::string* out) {
    std::vector<uint8_t> bytes;
    if (!hex_decode(hex, bytes)) return false;
    if (out) out->assign(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    return true;
}

std::string encode_token(const std::string& value) {
    if (value.empty()) return "-";
    return hex_encode(value);
}

bool decode_token(const std::string& token, std::string* out) {
    if (token == "-") {
        if (out) out->clear();
        return true;
    }
    return hex_decode_string(token, out);
}

std::string encode_bytes_token(const std::vector<uint8_t>& bytes) {
    if (bytes.empty()) return "-";
    return hex_encode(bytes);
}

bool decode_bytes_token(const std::string& token, std::vector<uint8_t>* out) {
    if (token == "-") {
        if (out) out->clear();
        return true;
    }
    return hex_decode(token, *out);
}

std::string json_escape(const std::string& text) {
    std::string out;
    out.reserve(text.size() + 8);
    for (unsigned char c : text) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    out += "\\u00";
                    out.push_back(hex_digit(static_cast<uint8_t>(c >> 4)));
                    out.push_back(hex_digit(static_cast<uint8_t>(c & 0x0Fu)));
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

std::string json_string(const std::string& text) {
    return "\"" + json_escape(text) + "\"";
}

std::string json_number(double value) {
    if (!std::isfinite(value)) return "null";
    return format_double(value);
}

std::string format_double(double value) {
    if (std::isnan(value)) return "nan";
    if (std::isinf(value)) return value > 0 ? "inf" : "-inf";
    if (value == 0.0) return "0";
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss.precision(17);
    oss << value;
    return oss.str();
}

bool parse_double_token(const std::string& token, double* out) {
    if (token == "nan") {
        if (out) *out = std::numeric_limits<double>::quiet_NaN();
        return true;
    }
    if (token == "inf") {
        if (out) *out = std::numeric_limits<double>::infinity();
        return true;
    }
    if (token == "-inf") {
        if (out) *out = -std::numeric_limits<double>::infinity();
        return true;
    }
    if (token.empty()) return false;
    std::istringstream iss(token);
    iss.imbue(std::locale::classic());
    double v = 0.0;
    if (!(iss >> v)) return false;
    std::string rest;
    if (iss >> rest) return false;
    if (out) *out = v;
    return true;
}

std::string format_bool(bool value) { return value ? "1" : "0"; }

uint64_t sat_add_u64(uint64_t a, uint64_t b) {
    const uint64_t max = std::numeric_limits<uint64_t>::max();
    return b > max - a ? max : a + b;
}

uint64_t sat_mul_u64(uint64_t a, uint64_t b) {
    const uint64_t max = std::numeric_limits<uint64_t>::max();
    if (a == 0 || b == 0) return 0;
    return a > max / b ? max : a * b;
}

uint64_t sat_sub_u64(uint64_t a, uint64_t b) { return a > b ? a - b : 0; }

double finite_or_zero(double value) { return std::isfinite(value) ? value : 0.0; }

std::vector<std::string> split_tokens_ws(const std::string& text) {
    std::vector<std::string> out;
    std::istringstream iss(text);
    std::string tok;
    while (iss >> tok) out.push_back(tok);
    return out;
}

std::vector<std::string> split_lines_keep_empty(const std::string& text) {
    std::vector<std::string> out;
    std::size_t start = 0;
    while (start <= text.size()) {
        const std::size_t pos = text.find('\n', start);
        if (pos == std::string::npos) {
            out.push_back(text.substr(start));
            break;
        }
        out.push_back(text.substr(start, pos - start));
        start = pos + 1;
    }
    return out;
}

std::string join_path(const std::string& directory, const std::string& name) {
    if (directory.empty()) return name;
    if (name.empty()) return directory;
    const char last = directory.back();
    if (last == '/' || last == '\\') return directory + name;
    return directory + "/" + name;
}

std::string sanitize_filename(const std::string& text) {
    std::string out;
    out.reserve(text.size());
    for (unsigned char c : text) {
        const bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                        (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.';
        out.push_back(ok ? static_cast<char>(c) : '_');
    }
    if (out.empty()) out = "artifact";
    if (out == "." || out == "..") out = "artifact";
    return out;
}

std::string base_name(const std::string& path) {
    const std::size_t pos = path.find_last_of("/\\");
    return pos == std::string::npos ? path : path.substr(pos + 1);
}

bool ensure_directory(const std::string& path, std::string* error) {
    if (path.empty()) return true;
    std::error_code ec;
    std::filesystem::create_directories(path, ec);
    if (ec) {
        if (error) *error = "cannot create directory '" + path + "': " + ec.message();
        return false;
    }
    return true;
}

bool atomic_write_bytes(const std::string& path, const std::vector<uint8_t>& data,
                        std::string* error) {
    try {
        const std::filesystem::path target(path);
        if (target.has_parent_path()) {
            std::error_code ec;
            std::filesystem::create_directories(target.parent_path(), ec);
            if (ec) {
                if (error) *error = "cannot create parent directory for '" + path + "': " + ec.message();
                return false;
            }
        }
        const std::string tmp = path + ".tmp";
        {
            std::ofstream file(tmp, std::ios::binary | std::ios::trunc);
            if (!file) {
                if (error) *error = "cannot open temporary file for '" + path + "'";
                return false;
            }
            if (!data.empty()) {
                file.write(reinterpret_cast<const char*>(data.data()),
                           static_cast<std::streamsize>(data.size()));
            }
            file.flush();
            if (!file) {
                if (error) *error = "write failed for '" + tmp + "'";
                file.close();
                std::remove(tmp.c_str());
                return false;
            }
        }
        std::error_code ec;
        std::filesystem::rename(tmp, target, ec);
        if (ec) {
            // Windows rename over existing files can fail; remove then retry.
            std::error_code ec2;
            std::filesystem::remove(target, ec2);
            ec.clear();
            std::filesystem::rename(tmp, target, ec);
            if (ec) {
                if (error) *error = "cannot rename '" + tmp + "' to '" + path + "': " + ec.message();
                std::remove(tmp.c_str());
                return false;
            }
        }
        if (error) error->clear();
        return true;
    } catch (const std::exception& e) {
        if (error) *error = std::string("write failed: ") + e.what();
        return false;
    }
}

bool atomic_write_file(const std::string& path, const std::string& data,
                       std::string* error) {
    std::vector<uint8_t> bytes(data.begin(), data.end());
    return atomic_write_bytes(path, bytes, error);
}

bool read_file_bytes(const std::string& path, std::vector<uint8_t>& out,
                     std::string* error) {
    std::ifstream file(path, std::ios::binary);
    if (!file) {
        if (error) *error = "cannot open file '" + path + "'";
        return false;
    }
    file.seekg(0, std::ios::end);
    const std::streamoff size = file.tellg();
    if (size < 0) {
        if (error) *error = "cannot determine size of '" + path + "'";
        return false;
    }
    file.seekg(0, std::ios::beg);
    out.resize(static_cast<std::size_t>(size));
    if (size > 0) {
        file.read(reinterpret_cast<char*>(out.data()), static_cast<std::streamsize>(size));
        if (!file) {
            if (error) *error = "read failed for '" + path + "'";
            return false;
        }
    }
    if (error) error->clear();
    return true;
}

bool read_file_text(const std::string& path, std::string& out,
                    std::string* error) {
    std::vector<uint8_t> bytes;
    if (!read_file_bytes(path, bytes, error)) return false;
    out.assign(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    return true;
}

bool path_exists(const std::string& path) {
    std::error_code ec;
    return std::filesystem::exists(path, ec);
}

std::vector<std::string> tokenize_ascii_lower(const std::string& text) {
    std::vector<std::string> tokens;
    std::string current;
    for (unsigned char c : text) {
        const bool ascii_alnum = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                                 (c >= '0' && c <= '9');
        if (ascii_alnum || c >= 0x80) {
            if (c >= 'A' && c <= 'Z') {
                current.push_back(static_cast<char>(c - 'A' + 'a'));
            } else {
                current.push_back(static_cast<char>(c));
            }
        } else if (!current.empty()) {
            tokens.push_back(std::move(current));
            current.clear();
        }
    }
    if (!current.empty()) tokens.push_back(std::move(current));
    return tokens;
}

uint64_t estimate_token_count(const std::string& text) {
    // Approximate subword tokens from whitespace words: ~1.3 tokens per word
    // plus one per punctuation run, bounded below by word count. Deterministic.
    uint64_t words = 0;
    uint64_t punctuation = 0;
    bool in_word = false;
    for (unsigned char c : text) {
        const bool space = c == ' ' || c == '\t' || c == '\n' || c == '\r' ||
                           c == '\f' || c == '\v';
        if (space) {
            in_word = false;
        } else {
            const bool punct = c < 0x80 && !((c >= 'a' && c <= 'z') ||
                                             (c >= 'A' && c <= 'Z') ||
                                             (c >= '0' && c <= '9'));
            if (punct) {
                ++punctuation;
                in_word = false;
            } else if (!in_word) {
                ++words;
                in_word = true;
            }
        }
    }
    return words + (words * 3 + 9) / 10 + punctuation / 2;
}

void append_u32_le(std::string& out, uint32_t value) {
    for (int i = 0; i < 4; ++i) {
        out.push_back(static_cast<char>((value >> (8 * i)) & 0xFFu));
    }
}

void append_u64_le(std::string& out, uint64_t value) {
    for (int i = 0; i < 8; ++i) {
        out.push_back(static_cast<char>((value >> (8 * i)) & 0xFFu));
    }
}

bool read_u32_le(const std::string& in, std::size_t offset, uint32_t* out) {
    if (offset > in.size() || in.size() - offset < 4) return false;
    uint32_t v = 0;
    for (int i = 0; i < 4; ++i) {
        v |= static_cast<uint32_t>(static_cast<unsigned char>(in[offset + i])) << (8 * i);
    }
    if (out) *out = v;
    return true;
}

bool read_u64_le(const std::string& in, std::size_t offset, uint64_t* out) {
    if (offset > in.size() || in.size() - offset < 8) return false;
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(static_cast<unsigned char>(in[offset + i])) << (8 * i);
    }
    if (out) *out = v;
    return true;
}

}  // namespace qwan::train::pipeline
