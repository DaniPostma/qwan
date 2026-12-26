#include "pdf.hpp"

#include "deflate.hpp"
#include "encoding.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <map>
#include <set>
#include <string>
#include <utility>
#include <vector>

namespace qwan::scrape {
namespace {

bool is_pdf_ws(uint8_t c) {
    return c == 0 || c == 9 || c == 10 || c == 12 || c == 13 || c == 32;
}
bool is_pdf_delim(uint8_t c) {
    switch (c) {
        case '(': case ')': case '<': case '>': case '[': case ']':
        case '{': case '}': case '/': case '%':
            return true;
        default:
            return false;
    }
}
bool is_pdf_regular(uint8_t c) { return !is_pdf_ws(c) && !is_pdf_delim(c); }
bool is_digit(uint8_t c) { return c >= '0' && c <= '9'; }
int hex_digit(uint8_t c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

struct PdfValue {
    enum class Type { Null, Bool, Number, Name, String, Array, Dict, Ref };
    Type type = Type::Null;
    bool boolean = false;
    double number = 0.0;
    std::string str;  // name or string bytes
    std::vector<PdfValue> array;
    std::map<std::string, PdfValue> dict;
    int ref_num = 0;
    int ref_gen = 0;

    bool is_null() const { return type == Type::Null; }
    bool is_dict() const { return type == Type::Dict; }
    bool is_ref() const { return type == Type::Ref; }
    bool is_name() const { return type == Type::Name; }
    bool is_string() const { return type == Type::String; }
    bool is_array() const { return type == Type::Array; }
    bool is_number() const { return type == Type::Number; }

    bool name_is(const char* value) const {
        return type == Type::Name && str == value;
    }
    const PdfValue* get(const std::string& key) const {
        if (type != Type::Dict) return nullptr;
        auto it = dict.find(key);
        return it == dict.end() ? nullptr : &it->second;
    }
};

struct PdfParser {
    const uint8_t* data = nullptr;
    std::size_t size = 0;
    std::size_t pos = 0;

    PdfParser() = default;
    PdfParser(const uint8_t* d, std::size_t s, std::size_t p = 0)
        : data(d), size(s), pos(p) {}

    void skip_ws() {
        while (pos < size) {
            uint8_t c = data[pos];
            if (is_pdf_ws(c)) {
                ++pos;
            } else if (c == '%') {
                while (pos < size && data[pos] != '\n' && data[pos] != '\r') ++pos;
            } else {
                break;
            }
        }
    }

    bool match_literal(const char* lit) {
        std::size_t n = std::strlen(lit);
        if (pos + n > size) return false;
        if (std::memcmp(data + pos, lit, n) != 0) return false;
        pos += n;
        return true;
    }

    bool parse_name(std::string& out) {
        if (pos >= size || data[pos] != '/') return false;
        ++pos;
        out.clear();
        while (pos < size) {
            uint8_t c = data[pos];
            if (is_pdf_ws(c) || is_pdf_delim(c)) break;
            if (c == '#') {
                if (pos + 2 < size) {
                    int hi = hex_digit(data[pos + 1]);
                    int lo = hex_digit(data[pos + 2]);
                    if (hi >= 0 && lo >= 0) {
                        out.push_back(static_cast<char>((hi << 4) | lo));
                        pos += 3;
                        continue;
                    }
                }
                out.push_back('#');
                ++pos;
                continue;
            }
            out.push_back(static_cast<char>(c));
            ++pos;
        }
        return true;
    }

    bool parse_literal_string(std::string& out) {
        if (pos >= size || data[pos] != '(') return false;
        ++pos;
        out.clear();
        int depth = 1;
        while (pos < size) {
            uint8_t c = data[pos++];
            if (c == '(') {
                ++depth;
                out.push_back('(');
            } else if (c == ')') {
                --depth;
                if (depth == 0) return true;
                out.push_back(')');
            } else if (c == '\\') {
                if (pos >= size) return false;
                uint8_t e = data[pos++];
                switch (e) {
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case '(': out.push_back('('); break;
                    case ')': out.push_back(')'); break;
                    case '\\': out.push_back('\\'); break;
                    case '\r':
                        if (pos < size && data[pos] == '\n') ++pos;
                        break;
                    case '\n':
                        break;
                    default:
                        if (e >= '0' && e <= '7') {
                            int val = e - '0';
                            int count = 1;
                            while (count < 3 && pos < size && data[pos] >= '0' &&
                                   data[pos] <= '7') {
                                val = val * 8 + (data[pos] - '0');
                                ++pos;
                                ++count;
                            }
                            out.push_back(static_cast<char>(val & 0xFF));
                        } else {
                            out.push_back(static_cast<char>(e));
                        }
                        break;
                }
            } else if (c == '\r') {
                if (pos < size && data[pos] == '\n') ++pos;
                out.push_back('\n');
            } else {
                out.push_back(static_cast<char>(c));
            }
        }
        return false;
    }

    bool parse_hex_string(std::string& out) {
        if (pos >= size || data[pos] != '<') return false;
        ++pos;
        out.clear();
        int high = -1;
        while (pos < size) {
            uint8_t c = data[pos++];
            if (c == '>') {
                if (high >= 0) out.push_back(static_cast<char>(high << 4));
                return true;
            }
            if (is_pdf_ws(c)) continue;
            int h = hex_digit(c);
            if (h < 0) return false;
            if (high < 0) {
                high = h;
            } else {
                out.push_back(static_cast<char>((high << 4) | h));
                high = -1;
            }
        }
        return false;
    }

    bool parse_array(PdfValue& out, int depth) {
        if (depth > 64) return false;
        ++pos;  // '['
        out = PdfValue();
        out.type = PdfValue::Type::Array;
        for (;;) {
            skip_ws();
            if (pos >= size) return false;
            if (data[pos] == ']') {
                ++pos;
                return true;
            }
            if (out.array.size() >= 100000) return false;
            PdfValue item;
            if (!parse_value(item, depth + 1)) return false;
            out.array.push_back(std::move(item));
        }
    }

    bool parse_dict(PdfValue& out, int depth) {
        if (depth > 64) return false;
        pos += 2;  // '<<'
        out = PdfValue();
        out.type = PdfValue::Type::Dict;
        for (;;) {
            skip_ws();
            if (pos + 1 < size && data[pos] == '>' && data[pos + 1] == '>') {
                pos += 2;
                return true;
            }
            if (pos >= size) return false;
            if (data[pos] != '/') return false;
            std::string key;
            if (!parse_name(key)) return false;
            PdfValue value;
            if (!parse_value(value, depth + 1)) return false;
            if (out.dict.size() >= 20000) return false;
            out.dict[key] = std::move(value);
        }
    }

    bool parse_number_token(double& value, bool& is_int, long long& int_value) {
        std::size_t start = pos;
        if (pos < size && (data[pos] == '+' || data[pos] == '-')) ++pos;
        bool digits = false;
        bool dot = false;
        while (pos < size) {
            uint8_t c = data[pos];
            if (is_digit(c)) {
                digits = true;
                ++pos;
            } else if (c == '.' && !dot) {
                dot = true;
                ++pos;
            } else {
                break;
            }
        }
        if (!digits) {
            pos = start;
            return false;
        }
        std::string tok(reinterpret_cast<const char*>(data + start), pos - start);
        value = std::strtod(tok.c_str(), nullptr);
        is_int = !dot;
        if (is_int) {
            int_value = std::strtoll(tok.c_str(), nullptr, 10);
        } else {
            int_value = 0;
        }
        return true;
    }

    bool parse_value(PdfValue& out, int depth = 0) {
        if (depth > 64) return false;
        skip_ws();
        if (pos >= size) return false;
        uint8_t c = data[pos];
        if (c == '/') {
            out = PdfValue();
            out.type = PdfValue::Type::Name;
            return parse_name(out.str);
        }
        if (c == '(') {
            out = PdfValue();
            out.type = PdfValue::Type::String;
            return parse_literal_string(out.str);
        }
        if (c == '<') {
            if (pos + 1 < size && data[pos + 1] == '<') {
                return parse_dict(out, depth);
            }
            out = PdfValue();
            out.type = PdfValue::Type::String;
            return parse_hex_string(out.str);
        }
        if (c == '[') {
            return parse_array(out, depth);
        }
        if (c == 't' && pos + 4 <= size &&
            std::memcmp(data + pos, "true", 4) == 0) {
            pos += 4;
            out = PdfValue();
            out.type = PdfValue::Type::Bool;
            out.boolean = true;
            return true;
        }
        if (c == 'f' && pos + 5 <= size &&
            std::memcmp(data + pos, "false", 5) == 0) {
            pos += 5;
            out = PdfValue();
            out.type = PdfValue::Type::Bool;
            out.boolean = false;
            return true;
        }
        if (c == 'n' && pos + 4 <= size &&
            std::memcmp(data + pos, "null", 4) == 0) {
            pos += 4;
            out = PdfValue();
            out.type = PdfValue::Type::Null;
            return true;
        }
        if (c == '+' || c == '-' || c == '.' || is_digit(c)) {
            double value = 0.0;
            bool is_int = false;
            long long int_value = 0;
            std::size_t start = pos;
            if (!parse_number_token(value, is_int, int_value)) return false;
            if (is_int && int_value >= 0) {
                std::size_t after_first = pos;
                skip_ws();
                if (pos < size && is_digit(data[pos])) {
                    bool is_int2 = false;
                    double v2 = 0.0;
                    long long gen = 0;
                    if (parse_number_token(v2, is_int2, gen) && is_int2 && gen >= 0) {
                        skip_ws();
                        if (pos < size && data[pos] == 'R' &&
                            (pos + 1 >= size || is_pdf_ws(data[pos + 1]) ||
                             is_pdf_delim(data[pos + 1]))) {
                            ++pos;
                            out = PdfValue();
                            out.type = PdfValue::Type::Ref;
                            out.ref_num = static_cast<int>(int_value);
                            out.ref_gen = static_cast<int>(gen);
                            return true;
                        }
                    }
                }
                pos = after_first;
            }
            out = PdfValue();
            out.type = PdfValue::Type::Number;
            out.number = value;
            (void)start;
            return true;
        }
        return false;
    }
};

struct PdfObject {
    PdfValue value;
    bool has_stream = false;
    std::string stream;
};

bool decode_ascii_hex(const std::string& in, std::string& out) {
    out.clear();
    int high = -1;
    for (uint8_t c : in) {
        if (is_pdf_ws(c)) continue;
        if (c == '>') break;
        int h = hex_digit(c);
        if (h < 0) return false;
        if (high < 0) high = h;
        else {
            out.push_back(static_cast<char>((high << 4) | h));
            high = -1;
        }
    }
    if (high >= 0) out.push_back(static_cast<char>(high << 4));
    return true;
}

bool decode_ascii85(const std::string& in, std::string& out) {
    out.clear();
    uint32_t tuple = 0;
    int count = 0;
    std::size_t i = 0;
    if (in.size() >= 2 && in[0] == '<' && in[1] == '~') i = 2;
    for (; i < in.size(); ++i) {
        uint8_t c = static_cast<uint8_t>(in[i]);
        if (is_pdf_ws(c)) continue;
        if (c == '~') break;
        if (c == 'z') {
            if (count != 0) return false;
            out.append(4, '\0');
            continue;
        }
        if (c < '!' || c > 'u') return false;
        tuple = tuple * 85 + static_cast<uint32_t>(c - '!');
        ++count;
        if (count == 5) {
            out.push_back(static_cast<char>((tuple >> 24) & 0xFF));
            out.push_back(static_cast<char>((tuple >> 16) & 0xFF));
            out.push_back(static_cast<char>((tuple >> 8) & 0xFF));
            out.push_back(static_cast<char>(tuple & 0xFF));
            tuple = 0;
            count = 0;
        }
    }
    if (count == 1) return false;
    if (count > 1) {
        int original = count;
        while (count < 5) {
            tuple = tuple * 85 + 84;
            ++count;
        }
        uint8_t bytes[4] = {
            static_cast<uint8_t>((tuple >> 24) & 0xFF),
            static_cast<uint8_t>((tuple >> 16) & 0xFF),
            static_cast<uint8_t>((tuple >> 8) & 0xFF),
            static_cast<uint8_t>(tuple & 0xFF)};
        for (int k = 0; k < original - 1; ++k) out.push_back(static_cast<char>(bytes[k]));
    }
    return true;
}

bool decode_run_length(const std::string& in, std::string& out) {
    out.clear();
    std::size_t i = 0;
    while (i < in.size()) {
        uint8_t len = static_cast<uint8_t>(in[i++]);
        if (len == 128) break;
        if (len <= 127) {
            std::size_t n = static_cast<std::size_t>(len) + 1;
            if (i + n > in.size()) return false;
            out.append(in, i, n);
            i += n;
        } else {
            if (i >= in.size()) return false;
            char b = in[i++];
            out.append(static_cast<std::size_t>(257 - len), b);
        }
    }
    return true;
}

bool apply_png_predictor(const std::string& in, const PdfValue* parms,
                         std::string& out, std::size_t max_out) {
    int predictor = 1;
    int colors = 1;
    int bits = 8;
    int columns = 1;
    if (parms && parms->is_dict()) {
        if (const PdfValue* v = parms->get("Predictor"); v && v->is_number())
            predictor = static_cast<int>(v->number);
        if (const PdfValue* v = parms->get("Colors"); v && v->is_number())
            colors = std::max(1, static_cast<int>(v->number));
        if (const PdfValue* v = parms->get("BitsPerComponent"); v && v->is_number())
            bits = std::max(1, static_cast<int>(v->number));
        if (const PdfValue* v = parms->get("Columns"); v && v->is_number())
            columns = std::max(1, static_cast<int>(v->number));
    }
    if (predictor <= 1) {
        out = in;
        return out.size() <= max_out;
    }
    if (predictor == 2) {
        // TIFF predictor: support the common 8-bit case.
        if (bits != 8) return false;
        std::size_t row_bytes = static_cast<std::size_t>(columns) * colors;
        if (row_bytes == 0 || in.size() % row_bytes != 0) return false;
        out = in;
        if (out.size() > max_out) return false;
        for (std::size_t row = 0; row < out.size(); row += row_bytes) {
            for (std::size_t i = static_cast<std::size_t>(colors); i < row_bytes; ++i) {
                out[row + i] = static_cast<char>(
                    static_cast<uint8_t>(out[row + i]) +
                    static_cast<uint8_t>(out[row + i - static_cast<std::size_t>(colors)]));
            }
        }
        return true;
    }
    if (predictor < 10 || predictor > 15) return false;
    std::size_t row_bytes =
        (static_cast<std::size_t>(columns) * colors * bits + 7) / 8;
    if (row_bytes == 0) return false;
    std::size_t bpp =
        (static_cast<std::size_t>(colors) * bits + 7) / 8;
    if (bpp < 1) bpp = 1;
    std::size_t stride = row_bytes + 1;
    if (in.empty() || in.size() % stride != 0) return false;
    std::size_t rows = in.size() / stride;
    if (rows * row_bytes > max_out) return false;
    out.assign(rows * row_bytes, '\0');
    std::vector<uint8_t> prev(row_bytes, 0);
    for (std::size_t r = 0; r < rows; ++r) {
        uint8_t filter = static_cast<uint8_t>(in[r * stride]);
        const uint8_t* src = reinterpret_cast<const uint8_t*>(in.data() + r * stride + 1);
        uint8_t* dst = reinterpret_cast<uint8_t*>(&out[r * row_bytes]);
        for (std::size_t i = 0; i < row_bytes; ++i) {
            int left = i >= bpp ? dst[i - bpp] : 0;
            int up = prev[i];
            int up_left = i >= bpp ? prev[i - bpp] : 0;
            int val = src[i];
            switch (filter) {
                case 0: break;
                case 1: val = (val + left) & 0xFF; break;
                case 2: val = (val + up) & 0xFF; break;
                case 3: val = (val + ((left + up) >> 1)) & 0xFF; break;
                case 4: {
                    int p = left + up - up_left;
                    int pa = std::abs(p - left);
                    int pb = std::abs(p - up);
                    int pc = std::abs(p - up_left);
                    int pred = (pa <= pb && pa <= pc) ? left
                             : (pb <= pc ? up : up_left);
                    val = (val + pred) & 0xFF;
                    break;
                }
                default:
                    return false;
            }
            dst[i] = static_cast<uint8_t>(val);
        }
        std::memcpy(prev.data(), dst, row_bytes);
    }
    return true;
}

std::vector<std::string> filter_names(const PdfValue* filter) {
    std::vector<std::string> out;
    if (!filter) return out;
    if (filter->is_name()) {
        out.push_back(filter->str);
    } else if (filter->is_array()) {
        for (const PdfValue& v : filter->array) {
            if (v.is_name()) out.push_back(v.str);
        }
    }
    return out;
}

const PdfValue* decode_parms_for(const PdfValue* parms, std::size_t index) {
    if (!parms) return nullptr;
    if (parms->is_array()) {
        if (index < parms->array.size()) return &parms->array[index];
        return nullptr;
    }
    if (parms->is_dict()) return parms;
    return nullptr;
}

bool decode_stream_data(const PdfObject& obj, const PdfExtractOptions& opts,
                        std::size_t& total_decompressed, std::string& out,
                        std::vector<std::string>& warnings) {
    out.clear();
    if (!obj.has_stream) return false;
    std::string data = obj.stream;
    const PdfValue* filter = obj.value.get("Filter");
    const PdfValue* parms = obj.value.get("DecodeParms");
    std::vector<std::string> filters = filter_names(filter);
    if (filters.empty()) {
        if (data.size() > opts.max_stream_bytes) {
            warnings.push_back("stream exceeds max_stream_bytes");
            return false;
        }
        out = std::move(data);
        if (total_decompressed + out.size() > opts.max_decompressed_total) {
            warnings.push_back("decompressed stream budget exceeded");
            return false;
        }
        total_decompressed += out.size();
        return true;
    }
    for (std::size_t idx = 0; idx < filters.size(); ++idx) {
        const std::string& f = filters[idx];
        std::string next;
        if (f == "FlateDecode" || f == "Fl") {
            std::size_t limit = std::min(opts.max_stream_bytes,
                                         opts.max_decompressed_total > total_decompressed
                                             ? opts.max_decompressed_total - total_decompressed
                                             : 0);
            std::string derr;
            bool dtrunc = false;
            bool ok = zlib_inflate(data, next, limit, &derr, &dtrunc);
            if (!ok && !dtrunc) {
                next.clear();
                ok = raw_inflate(data, next, limit, &derr, &dtrunc);
            }
            if (!ok) {
                warnings.push_back("FlateDecode failed: " + derr);
                return false;
            }
            if (dtrunc) {
                warnings.push_back("FlateDecode stream truncated at size limit");
            }
            const PdfValue* pf = decode_parms_for(parms, idx);
            if (pf && pf->is_dict()) {
                const PdfValue* pred = pf->get("Predictor");
                int predictor = pred && pred->is_number() ? static_cast<int>(pred->number) : 1;
                if (predictor > 1) {
                    std::string predicted;
                    if (!apply_png_predictor(next, pf, predicted, opts.max_stream_bytes)) {
                        warnings.push_back("unsupported or invalid stream predictor");
                        return false;
                    }
                    next.swap(predicted);
                }
            }
        } else if (f == "ASCIIHexDecode" || f == "AHx") {
            if (!decode_ascii_hex(data, next)) {
                warnings.push_back("ASCIIHexDecode failed");
                return false;
            }
        } else if (f == "ASCII85Decode" || f == "A85") {
            if (!decode_ascii85(data, next)) {
                warnings.push_back("ASCII85Decode failed");
                return false;
            }
        } else if (f == "RunLengthDecode" || f == "RL") {
            if (!decode_run_length(data, next)) {
                warnings.push_back("RunLengthDecode failed");
                return false;
            }
        } else {
            warnings.push_back("unsupported PDF stream filter: " + f);
            return false;
        }
        if (next.size() > opts.max_stream_bytes) {
            warnings.push_back("decoded stream exceeds max_stream_bytes");
            return false;
        }
        data.swap(next);
    }
    if (total_decompressed + data.size() > opts.max_decompressed_total) {
        warnings.push_back("decompressed stream budget exceeded");
        return false;
    }
    total_decompressed += data.size();
    out = std::move(data);
    return true;
}

struct FindObjectResult {
    bool found = false;
    int obj_num = 0;
    std::size_t after_obj = 0;
    std::size_t obj_start = 0;
};

FindObjectResult find_next_object(const uint8_t* data, std::size_t size,
                                  std::size_t scan_from) {
    FindObjectResult res;
    std::size_t p = scan_from;
    while (p + 3 <= size) {
        // Locate next 'o' 'b' 'j'.
        if (!(data[p] == 'o' && p + 2 < size && data[p + 1] == 'b' &&
              data[p + 2] == 'j')) {
            ++p;
            continue;
        }
        std::size_t obj_end = p + 3;
        if (obj_end < size && !is_pdf_ws(data[obj_end]) && !is_pdf_delim(data[obj_end])) {
            p += 3;
            continue;
        }
        // Walk backwards over whitespace, generation digits, whitespace,
        // object-number digits.
        std::size_t q = p;
        while (q > 0 && is_pdf_ws(data[q - 1])) --q;
        std::size_t gen_end = q;
        while (q > 0 && is_digit(data[q - 1])) --q;
        if (q == gen_end) {
            p += 3;
            continue;
        }
        std::size_t q2 = q;
        while (q2 > 0 && is_pdf_ws(data[q2 - 1])) --q2;
        if (q2 == q) {
            p += 3;
            continue;
        }
        std::size_t num_end = q2;
        while (q2 > 0 && is_digit(data[q2 - 1])) --q2;
        if (q2 == num_end) {
            p += 3;
            continue;
        }
        if (q2 > 0 && !is_pdf_ws(data[q2 - 1]) && !is_pdf_delim(data[q2 - 1])) {
            p += 3;
            continue;
        }
        if (num_end - q2 > 10 || gen_end - q > 10) {
            p += 3;
            continue;
        }
        long long num = std::strtoll(
            std::string(reinterpret_cast<const char*>(data + q2), num_end - q2).c_str(),
            nullptr, 10);
        if (num <= 0 || num > 100000000LL) {
            p += 3;
            continue;
        }
        res.found = true;
        res.obj_num = static_cast<int>(num);
        res.after_obj = obj_end;
        res.obj_start = q2;
        return res;
    }
    return res;
}

struct PdfDocument {
    std::map<int, PdfObject> objects;
    std::size_t total_decompressed = 0;
};

bool expand_object_streams(PdfDocument& doc, const PdfExtractOptions& opts,
                           std::vector<std::string>& warnings) {
    std::vector<std::pair<int, PdfObject>> additions;
    for (const auto& kv : doc.objects) {
        const PdfObject& obj = kv.second;
        if (!obj.has_stream || !obj.value.is_dict()) continue;
        const PdfValue* type = obj.value.get("Type");
        if (!type || !type->name_is("ObjStm")) continue;
        const PdfValue* n_val = obj.value.get("N");
        const PdfValue* first_val = obj.value.get("First");
        if (!n_val || !n_val->is_number() || !first_val || !first_val->is_number()) {
            warnings.push_back("invalid ObjStm header");
            continue;
        }
        int n = static_cast<int>(n_val->number);
        int first = static_cast<int>(first_val->number);
        if (n < 0 || n > 100000 || first < 0) continue;
        std::string decoded;
        if (!decode_stream_data(obj, opts, doc.total_decompressed, decoded, warnings)) {
            continue;
        }
        PdfParser header(reinterpret_cast<const uint8_t*>(decoded.data()),
                         decoded.size(), 0);
        std::vector<std::pair<int, int>> entries;
        bool hdr_ok = true;
        for (int i = 0; i < n; ++i) {
            PdfValue objnum;
            PdfValue offset;
            if (!header.parse_value(objnum) || !header.parse_value(offset) ||
                !objnum.is_number() || !offset.is_number()) {
                hdr_ok = false;
                break;
            }
            entries.emplace_back(static_cast<int>(objnum.number),
                                 static_cast<int>(offset.number));
        }
        if (!hdr_ok) {
            warnings.push_back("malformed ObjStm index");
            continue;
        }
        for (const auto& entry : entries) {
            std::size_t at = static_cast<std::size_t>(first) +
                             static_cast<std::size_t>(entry.second);
            if (at >= decoded.size()) continue;
            PdfParser p(reinterpret_cast<const uint8_t*>(decoded.data()),
                        decoded.size(), at);
            PdfValue val;
            if (!p.parse_value(val)) continue;
            PdfObject o;
            o.value = std::move(val);
            additions.emplace_back(entry.first, std::move(o));
        }
    }
    for (auto& add : additions) {
        if (add.first <= 0) continue;
        if (doc.objects.size() >= opts.max_objects) {
            warnings.push_back("object limit reached while expanding object streams");
            break;
        }
        if (doc.objects.find(add.first) == doc.objects.end()) {
            doc.objects.emplace(add.first, std::move(add.second));
        }
    }
    return true;
}

const PdfValue* resolve_value(const PdfDocument& doc, const PdfValue* v,
                             int depth = 0) {
    if (!v || depth > 16) return nullptr;
    if (!v->is_ref()) return v;
    auto it = doc.objects.find(v->ref_num);
    if (it == doc.objects.end()) return nullptr;
    return resolve_value(doc, &it->second.value, depth + 1);
}

const PdfObject* resolve_stream_object(const PdfDocument& doc, const PdfValue& v) {
    if (!v.is_ref()) return nullptr;
    auto it = doc.objects.find(v.ref_num);
    if (it == doc.objects.end() || !it->second.has_stream) return nullptr;
    return &it->second;
}

uint32_t hex_bytes_to_u32(const std::string& bytes) {
    uint32_t v = 0;
    std::size_t n = std::min<std::size_t>(bytes.size(), 4);
    for (std::size_t i = 0; i < n; ++i) {
        v = (v << 8) | static_cast<uint8_t>(bytes[i]);
    }
    return v;
}

std::string utf16be_to_utf8(const std::string& bytes) {
    std::string out;
    std::size_t i = 0;
    if (bytes.size() >= 2 && static_cast<uint8_t>(bytes[0]) == 0xFE &&
        static_cast<uint8_t>(bytes[1]) == 0xFF) {
        i = 2;
    }
    auto unit = [&](std::size_t at) -> uint32_t {
        return (static_cast<uint32_t>(static_cast<uint8_t>(bytes[at])) << 8) |
               static_cast<uint8_t>(bytes[at + 1]);
    };
    while (i + 1 < bytes.size()) {
        uint32_t u = unit(i);
        i += 2;
        if (u >= 0xD800 && u <= 0xDBFF && i + 1 < bytes.size()) {
            uint32_t lo = unit(i);
            if (lo >= 0xDC00 && lo <= 0xDFFF) {
                uint32_t cp = 0x10000 + ((u - 0xD800) << 10) + (lo - 0xDC00);
                out += encode_utf8(cp);
                i += 2;
                continue;
            }
        }
        if (u >= 0xD800 && u <= 0xDFFF) {
            out += "\xEF\xBF\xBD";
        } else if (u != 0) {
            out += encode_utf8(u);
        }
    }
    if (i < bytes.size()) out += "\xEF\xBF\xBD";
    return out;
}

void increment_hex_be(std::string& dst) {
    if (dst.size() % 2 != 0) dst.insert(dst.begin(), '\0');
    if (dst.size() < 2) {
        dst.clear();
        return;
    }
    std::size_t i = dst.size() - 1;
    for (;;) {
        uint16_t v = static_cast<uint16_t>(
            (static_cast<uint8_t>(dst[i - 1]) << 8) |
            static_cast<uint8_t>(dst[i]));
        ++v;
        dst[i - 1] = static_cast<char>(v >> 8);
        dst[i] = static_cast<char>(v & 0xFF);
        if (v != 0 || i < 2) break;
        i -= 2;
    }
}

struct CMapToken {
    enum class Kind { Hex, Word, LBracket, RBracket };
    Kind kind = Kind::Word;
    std::string text;       // word text or decoded hex bytes
    std::size_t nibbles = 0;
};

std::vector<CMapToken> tokenize_cmap(const std::string& cmap) {
    std::vector<CMapToken> tokens;
    std::size_t p = 0;
    while (p < cmap.size()) {
        char c = cmap[p];
        if (is_pdf_ws(static_cast<uint8_t>(c))) {
            ++p;
            continue;
        }
        if (c == '%') {
            while (p < cmap.size() && cmap[p] != '\n' && cmap[p] != '\r') ++p;
            continue;
        }
        if (c == '<') {
            if (p + 1 < cmap.size() && cmap[p + 1] == '<') {
                p += 2;
                continue;
            }
            ++p;
            std::string bytes;
            int high = -1;
            std::size_t nibbles = 0;
            while (p < cmap.size() && cmap[p] != '>') {
                int h = hex_digit(static_cast<uint8_t>(cmap[p++]));
                if (h < 0) continue;
                ++nibbles;
                if (high < 0) high = h;
                else {
                    bytes.push_back(static_cast<char>((high << 4) | h));
                    high = -1;
                }
            }
            if (p < cmap.size() && cmap[p] == '>') ++p;
            if (high >= 0) bytes.push_back(static_cast<char>(high << 4));
            CMapToken tok;
            tok.kind = CMapToken::Kind::Hex;
            tok.text = std::move(bytes);
            tok.nibbles = nibbles;
            tokens.push_back(std::move(tok));
            continue;
        }
        if (c == '>' || c == ')') {
            ++p;
            continue;
        }
        if (c == '[' || c == ']') {
            CMapToken tok;
            tok.kind = c == '[' ? CMapToken::Kind::LBracket : CMapToken::Kind::RBracket;
            tok.text = std::string(1, c);
            tokens.push_back(std::move(tok));
            ++p;
            continue;
        }
        if (c == '(') {
            int depth = 0;
            do {
                if (cmap[p] == '(') ++depth;
                else if (cmap[p] == ')') --depth;
                ++p;
            } while (p < cmap.size() && depth > 0);
            continue;
        }
        if (c == '/' || c == '.' || c == '-' || c == '\'' || c == '"') {
            // Skip names/numbers not needed for CMap mappings, but keep bare
            // keywords readable when they start with a letter.
            ++p;
            continue;
        }
        std::size_t start = p;
        while (p < cmap.size() &&
               !is_pdf_ws(static_cast<uint8_t>(cmap[p])) && cmap[p] != '<' &&
               cmap[p] != '>' && cmap[p] != '[' && cmap[p] != ']' &&
               cmap[p] != '(' && cmap[p] != ')' && cmap[p] != '%') {
            ++p;
        }
        if (p > start) {
            CMapToken tok;
            tok.kind = CMapToken::Kind::Word;
            tok.text = cmap.substr(start, p - start);
            tokens.push_back(std::move(tok));
        } else {
            ++p;
        }
    }
    return tokens;
}

struct FontMap {
    std::map<uint32_t, std::string> unicode;
    int code_bytes = 1;
    bool composite = false;
    bool has_tounicode = false;
};

void parse_tounicode_cmap(const std::string& cmap, FontMap& font) {
    std::vector<CMapToken> tokens = tokenize_cmap(cmap);
    bool any = false;
    std::size_t i = 0;
    while (i < tokens.size()) {
        if (tokens[i].kind != CMapToken::Kind::Word) {
            ++i;
            continue;
        }
        const std::string& word = tokens[i].text;
        if (word == "beginbfchar") {
            ++i;
            while (i < tokens.size()) {
                if (tokens[i].kind == CMapToken::Kind::Word &&
                    tokens[i].text == "endbfchar") {
                    ++i;
                    break;
                }
                if (tokens[i].kind != CMapToken::Kind::Hex) {
                    ++i;
                    continue;
                }
                CMapToken src = tokens[i++];
                if (i >= tokens.size() || tokens[i].kind != CMapToken::Kind::Hex) break;
                std::string dst = tokens[i++].text;
                if (src.text.size() > static_cast<std::size_t>(font.code_bytes) &&
                    src.text.size() <= 4) {
                    font.code_bytes = static_cast<int>(src.text.size());
                }
                font.unicode[hex_bytes_to_u32(src.text)] = utf16be_to_utf8(dst);
                any = true;
            }
        } else if (word == "beginbfrange") {
            ++i;
            while (i < tokens.size()) {
                if (tokens[i].kind == CMapToken::Kind::Word &&
                    tokens[i].text == "endbfrange") {
                    ++i;
                    break;
                }
                if (tokens[i].kind != CMapToken::Kind::Hex) {
                    ++i;
                    continue;
                }
                CMapToken lo = tokens[i++];
                if (i >= tokens.size() || tokens[i].kind != CMapToken::Kind::Hex) break;
                CMapToken hi = tokens[i++];
                if (i >= tokens.size()) break;
                if (lo.text.size() > static_cast<std::size_t>(font.code_bytes) &&
                    lo.text.size() <= 4) {
                    font.code_bytes = static_cast<int>(lo.text.size());
                }
                uint32_t lo_v = hex_bytes_to_u32(lo.text);
                uint32_t hi_v = hex_bytes_to_u32(hi.text);
                if (hi_v < lo_v) {
                    ++i;
                    continue;
                }
                if (tokens[i].kind == CMapToken::Kind::Hex) {
                    std::string dst = tokens[i].text;
                    ++i;
                    uint64_t count = static_cast<uint64_t>(hi_v) - lo_v + 1;
                    if (count > 65536) count = 65536;
                    std::string cur = dst;
                    for (uint64_t k = 0; k < count; ++k) {
                        font.unicode[lo_v + static_cast<uint32_t>(k)] =
                            utf16be_to_utf8(cur);
                        increment_hex_be(cur);
                    }
                } else if (tokens[i].kind == CMapToken::Kind::LBracket) {
                    ++i;
                    uint32_t code = lo_v;
                    while (i < tokens.size() &&
                           tokens[i].kind != CMapToken::Kind::RBracket) {
                        if (tokens[i].kind == CMapToken::Kind::Hex) {
                            font.unicode[code] = utf16be_to_utf8(tokens[i].text);
                            any = true;
                            ++code;
                        }
                        ++i;
                    }
                    if (i < tokens.size()) ++i;
                } else {
                    ++i;
                }
                any = true;
            }
        } else {
            ++i;
        }
    }
    font.has_tounicode = any && !font.unicode.empty();
}

void build_font_map(const PdfValue* font_dict, PdfDocument& doc,
                    const PdfExtractOptions& opts, FontMap& out,
                    std::map<int, FontMap>& cache,
                    const PdfValue* font_ref_value,
                    std::vector<std::string>& warnings) {
    out = FontMap();
    if (!font_dict || !font_dict->is_dict()) return;
    if (font_ref_value && font_ref_value->is_ref()) {
        auto it = cache.find(font_ref_value->ref_num);
        if (it != cache.end()) {
            out = it->second;
            return;
        }
    }
    const PdfValue* subtype = font_dict->get("Subtype");
    if (subtype && subtype->is_name() &&
        (subtype->str == "Type0" || subtype->str == "Type1" ||
         subtype->str == "TrueType" || subtype->str == "Type3" ||
         subtype->str == "CIDFontType0" || subtype->str == "CIDFontType2")) {
        out.composite = subtype->str == "Type0";
    }
    out.code_bytes = out.composite ? 2 : 1;
    const PdfValue* tounicode = font_dict->get("ToUnicode");
    if (tounicode) {
        const PdfValue* resolved = resolve_value(doc, tounicode);
        const PdfObject* stream_obj = nullptr;
        if (tounicode->is_ref()) {
            auto it = doc.objects.find(tounicode->ref_num);
            if (it != doc.objects.end() && it->second.has_stream) {
                stream_obj = &it->second;
            }
        }
        (void)resolved;
        if (stream_obj) {
            std::string cmap;
            if (decode_stream_data(*stream_obj, opts, doc.total_decompressed, cmap,
                                   warnings)) {
                parse_tounicode_cmap(cmap, out);
            }
        }
    }
    if (font_ref_value && font_ref_value->is_ref()) {
        cache[font_ref_value->ref_num] = out;
    }
}

// windows-1252 fallback for simple PDF fonts without ToUnicode.
std::string cp1252_to_utf8_byte(uint8_t b) {
    static const uint32_t kHigh[32] = {
        0x20AC, 0x0081, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021,
        0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008D, 0x017D, 0x008F,
        0x0090, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014,
        0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0x009D, 0x017E, 0x0178};
    if (b < 0x80) {
        if (b < 0x20 && b != '\t' && b != '\n' && b != '\r') return std::string();
        return std::string(1, static_cast<char>(b));
    }
    if (b < 0xA0) return encode_utf8(kHigh[b - 0x80]);
    return encode_utf8(b);
}

std::string decode_pdf_text_bytes(const std::string& bytes, const FontMap* font) {
    std::string out;
    if (font && font->has_tounicode) {
        int cb = font->code_bytes;
        if (cb <= 0) cb = 1;
        std::size_t i = 0;
        while (i < bytes.size()) {
            if (cb == 1) {
                uint32_t code = static_cast<uint8_t>(bytes[i++]);
                auto it = font->unicode.find(code);
                if (it != font->unicode.end()) {
                    out += it->second;
                } else {
                    out += cp1252_to_utf8_byte(static_cast<uint8_t>(code));
                }
            } else {
                if (i + static_cast<std::size_t>(cb) > bytes.size()) break;
                uint32_t code = 0;
                for (int k = 0; k < cb; ++k) {
                    code = (code << 8) | static_cast<uint8_t>(bytes[i + k]);
                }
                i += static_cast<std::size_t>(cb);
                auto it = font->unicode.find(code);
                if (it != font->unicode.end()) {
                    out += it->second;
                } else if (code >= 0x20 && code < 0x7f && cb > 1) {
                    // Identity-style unmapped ASCII range is often literal.
                    out.push_back(static_cast<char>(code));
                }
            }
        }
        return out;
    }
    if (font && font->composite) {
        // Composite font without a usable ToUnicode map: avoid emitting
        // random CIDs as text.
        return out;
    }
    for (uint8_t b : bytes) out += cp1252_to_utf8_byte(b);
    return out;
}

std::string decode_pdf_meta_string(const std::string& bytes) {
    if (bytes.size() >= 2 && static_cast<uint8_t>(bytes[0]) == 0xFE &&
        static_cast<uint8_t>(bytes[1]) == 0xFF) {
        return utf16be_to_utf8(bytes);
    }
    if (bytes.size() >= 2 && static_cast<uint8_t>(bytes[0]) == 0xFF &&
        static_cast<uint8_t>(bytes[1]) == 0xFE) {
        // Rare little-endian UTF-16 metadata.
        std::string swapped;
        for (std::size_t i = 2; i + 1 < bytes.size(); i += 2) {
            swapped.push_back(bytes[i + 1]);
            swapped.push_back(bytes[i]);
        }
        return utf16be_to_utf8(swapped);
    }
    std::string out;
    for (uint8_t b : bytes) out += cp1252_to_utf8_byte(b);
    return out;
}

struct PageTask {
    std::vector<PdfValue> contents;  // refs (or direct values) in order
    const PdfValue* resources = nullptr;
};

bool collect_pages_recursive(PdfDocument& doc, const PdfValue* node_val,
                             const PdfValue* inherited_resources,
                             const PdfExtractOptions& opts,
                             std::vector<PageTask>& pages,
                             std::set<int>& visited, int depth) {
    if (depth > 64 || pages.size() >= opts.max_pages) return false;
    if (!node_val || !node_val->is_dict()) return true;
    const PdfValue* type = node_val->get("Type");
    const PdfValue* resources = inherited_resources;
    if (const PdfValue* res = node_val->get("Resources")) {
        const PdfValue* resolved = resolve_value(doc, res);
        if (resolved) resources = resolved;
    }
    if (type && type->is_name() && type->str == "Pages") {
        const PdfValue* kids = node_val->get("Kids");
        if (!kids || !kids->is_array()) return true;
        for (const PdfValue& kid : kids->array) {
            if (pages.size() >= opts.max_pages) {
                return false;
            }
            if (kid.is_ref()) {
                if (visited.count(kid.ref_num)) continue;
                visited.insert(kid.ref_num);
                auto it = doc.objects.find(kid.ref_num);
                if (it == doc.objects.end()) continue;
                collect_pages_recursive(doc, &it->second.value, resources, opts,
                                        pages, visited, depth + 1);
            } else {
                collect_pages_recursive(doc, &kid, resources, opts, pages, visited,
                                        depth + 1);
            }
        }
        return true;
    }
    if (type && type->is_name() && type->str == "Page") {
        PageTask task;
        task.resources = resources;
        const PdfValue* contents = node_val->get("Contents");
        if (contents) {
            if (contents->is_array()) {
                for (const PdfValue& c : contents->array) task.contents.push_back(c);
            } else {
                task.contents.push_back(*contents);
            }
        }
        pages.push_back(std::move(task));
        return true;
    }
    // Some malformed documents omit /Type; detect by /Contents + /MediaBox.
    if (!type && node_val->get("Contents")) {
        PageTask task;
        task.resources = resources;
        const PdfValue* contents = node_val->get("Contents");
        if (contents->is_array()) {
            for (const PdfValue& c : contents->array) task.contents.push_back(c);
        } else {
            task.contents.push_back(*contents);
        }
        pages.push_back(std::move(task));
    }
    return true;
}

void ensure_newline(std::string& out, int max_newlines = 2) {
    if (out.empty()) return;
    int count = 0;
    for (std::size_t i = out.size(); i > 0 && out[i - 1] == '\n'; --i) ++count;
    while (count < max_newlines) {
        out.push_back('\n');
        ++count;
    }
}

void ensure_space(std::string& out) {
    if (out.empty()) return;
    char last = out.back();
    if (last != ' ' && last != '\n' && last != '\t') out.push_back(' ');
}

std::string clean_extracted_text(const std::string& input,
                                 std::size_t max_chars, bool& truncated) {
    std::string out;
    out.reserve(std::min(max_chars + 16, input.size()));
    int newlines = 0;
    bool space_pending = false;
    for (std::size_t i = 0; i < input.size(); ++i) {
        unsigned char c = static_cast<unsigned char>(input[i]);
        if (c == '\r') continue;
        if (c == '\n') {
            while (!out.empty() && out.back() == ' ') out.pop_back();
            if (!out.empty()) {
                if (newlines < 2) {
                    out.push_back('\n');
                    ++newlines;
                }
            }
            space_pending = false;
            continue;
        }
        if (c == ' ' || c == '\t' || c == '\f' || c == '\v') {
            space_pending = true;
            continue;
        }
        if (c < 0x20) continue;
        if (space_pending && !out.empty() && out.back() != '\n' && out.back() != ' ') {
            out.push_back(' ');
        }
        space_pending = false;
        if (c == 0xE2 && i + 2 < input.size() &&
            static_cast<unsigned char>(input[i + 1]) == 0x80) {
            // Keep UTF-8 punctuation as-is.
        }
        out.push_back(static_cast<char>(c));
        newlines = 0;
        if (out.size() >= max_chars) {
            truncated = true;
            break;
        }
    }
    while (!out.empty() && (out.back() == ' ' || out.back() == '\n')) out.pop_back();
    // Avoid splitting a UTF-8 sequence when truncating.
    while (truncated && !out.empty() &&
           (static_cast<unsigned char>(out.back()) & 0xC0) == 0x80) {
        out.pop_back();
    }
    return out;
}

struct PageTextState {
    const std::map<std::string, FontMap>* fonts = nullptr;
    const FontMap* current_font = nullptr;
    std::string text;
    bool in_text = false;
    bool emitted = false;
    double tx = 0.0;
    double ty = 0.0;
    double cur_y = 0.0;
    double leading = 0.0;
    std::size_t max_chars = 0;
    bool truncated = false;

    void append_decoded(const std::string& bytes) {
        if (text.size() >= max_chars) {
            truncated = true;
            return;
        }
        std::string decoded = decode_pdf_text_bytes(bytes, current_font);
        std::size_t room = max_chars - text.size();
        if (decoded.size() > room) {
            decoded.resize(room);
            truncated = true;
        }
        text += decoded;
        if (!decoded.empty()) emitted = true;
    }
};

void handle_pdf_operator(const std::string& op, const std::vector<PdfValue>& operands,
                         PageTextState& st, std::size_t& content_pos,
                         const std::string& content) {
    auto number_at = [&](std::size_t idx, double& v) -> bool {
        if (idx >= operands.size() || !operands[idx].is_number()) return false;
        v = operands[idx].number;
        return true;
    };
    if (op == "BT") {
        st.in_text = true;
        st.tx = 0.0;
        st.ty = 0.0;
        if (st.emitted) ensure_newline(st.text, 1);
    } else if (op == "ET") {
        st.in_text = false;
    } else if (op == "Tf") {
        if (operands.size() >= 2 && operands[operands.size() - 2].is_name()) {
            const std::string& fname = operands[operands.size() - 2].str;
            st.current_font = nullptr;
            if (st.fonts) {
                auto it = st.fonts->find(fname);
                if (it != st.fonts->end()) st.current_font = &it->second;
            }
        }
    } else if (op == "Td" || op == "TD") {
        double dx = 0.0, dy = 0.0;
        if (operands.size() >= 2 &&
            number_at(operands.size() - 2, dx) && number_at(operands.size() - 1, dy)) {
            st.tx += dx;
            st.ty += dy;
            st.cur_y += dy;
            if (std::fabs(dy) > 0.01) {
                ensure_newline(st.text, 2);
            } else if (dx > 0.01) {
                ensure_space(st.text);
            }
            if (op == "TD") st.leading = -dy;
        }
    } else if (op == "Tm") {
        if (operands.size() >= 6) {
            double x = 0.0, y = 0.0;
            if (number_at(operands.size() - 2, x) && number_at(operands.size() - 1, y)) {
                double old_y = st.cur_y;
                st.tx = x;
                st.ty = y;
                st.cur_y = y;
                if (st.emitted) {
                    if (std::fabs(y - old_y) > 0.01) ensure_newline(st.text, 2);
                    else ensure_space(st.text);
                }
            }
        }
    } else if (op == "T*") {
        st.cur_y -= st.leading;
        ensure_newline(st.text, 2);
    } else if (op == "TL") {
        double v = 0.0;
        if (number_at(operands.size() - 1, v)) st.leading = v;
    } else if (op == "Tj") {
        if (!operands.empty() && operands.back().is_string()) {
            st.append_decoded(operands.back().str);
        }
    } else if (op == "'") {
        ensure_newline(st.text, 2);
        if (!operands.empty() && operands.back().is_string()) {
            st.append_decoded(operands.back().str);
        }
    } else if (op == "\"") {
        ensure_newline(st.text, 2);
        if (!operands.empty() && operands.back().is_string()) {
            st.append_decoded(operands.back().str);
        }
    } else if (op == "TJ") {
        if (!operands.empty() && operands.back().is_array()) {
            for (const PdfValue& item : operands.back().array) {
                if (item.is_string()) {
                    st.append_decoded(item.str);
                } else if (item.is_number()) {
                    if (item.number < -180.0) ensure_space(st.text);
                }
            }
        }
    } else if (op == "BI") {
        // Skip inline image data: find whitespace "EI" followed by whitespace.
        std::size_t p = content_pos;
        while (p + 1 < content.size()) {
            if (content[p] == 'E' && content[p + 1] == 'I' &&
                (p == 0 || is_pdf_ws(static_cast<uint8_t>(content[p - 1]))) &&
                (p + 2 >= content.size() ||
                 is_pdf_ws(static_cast<uint8_t>(content[p + 2])) ||
                 is_pdf_delim(static_cast<uint8_t>(content[p + 2])))) {
                content_pos = p + 2;
                return;
            }
            ++p;
        }
        content_pos = content.size();
    }
}

const FontMap* lookup_font(const std::map<std::string, FontMap>& fonts,
                           const std::string& name) {
    auto it = fonts.find(name);
    return it == fonts.end() ? nullptr : &it->second;
}

void extract_page_text(const std::string& content,
                       const std::map<std::string, FontMap>& fonts,
                       std::size_t max_chars, std::string& out, bool& truncated) {
    PageTextState st;
    st.fonts = &fonts;
    st.max_chars = max_chars;
    std::size_t p = 0;
    std::vector<PdfValue> operands;
    PdfParser parser(reinterpret_cast<const uint8_t*>(content.data()), content.size(), 0);
    while (p < content.size()) {
        parser.pos = p;
        parser.skip_ws();
        p = parser.pos;
        if (p >= content.size()) break;
        uint8_t c = static_cast<uint8_t>(content[p]);
        if (c == ']' || c == '>') {
            ++p;
            continue;
        }
        bool could_be_value =
            c == '/' || c == '(' || c == '<' || c == '[' || c == '+' ||
            c == '-' || c == '.' || is_digit(c);
        if (could_be_value) {
            PdfValue val;
            parser.pos = p;
            if (parser.parse_value(val)) {
                p = parser.pos;
                if (operands.size() < 4096) operands.push_back(std::move(val));
                continue;
            }
            // Fall through: treat as an operator token.
            parser.pos = p;
        }
        // Operator token: read until whitespace or delimiter.
        std::size_t start = p;
        while (p < content.size()) {
            uint8_t ch = static_cast<uint8_t>(content[p]);
            if (is_pdf_ws(ch) || is_pdf_delim(ch)) break;
            ++p;
        }
        if (p == start) {
            ++p;
            continue;
        }
        std::string op = content.substr(start, p - start);
        handle_pdf_operator(op, operands, st, p, content);
        operands.clear();
        if (st.truncated) break;
    }
    if (st.truncated) truncated = true;
    out = std::move(st.text);
}

}  // namespace

PdfExtractResult extract_pdf_text(const uint8_t* data, std::size_t size,
                                  const PdfExtractOptions& options) {
    PdfExtractResult result;
    if (data == nullptr || size == 0) {
        result.error = "empty PDF input";
        return result;
    }
    if (size > options.max_input_bytes) {
        result.error = "PDF exceeds max_input_bytes";
        return result;
    }
    if (size < 5 || std::memcmp(data, "%PDF-", 5) != 0) {
        // Tolerate leading junk before the header (common in concatenated
        // streams) but require the magic in the first 1024 bytes.
        std::size_t limit = std::min<std::size_t>(size, 1024);
        bool found = false;
        for (std::size_t i = 0; i + 5 <= limit; ++i) {
            if (std::memcmp(data + i, "%PDF-", 5) == 0) {
                found = true;
                break;
            }
        }
        if (!found) {
            result.error = "not a PDF (missing %PDF- header)";
            return result;
        }
    }

    PdfDocument doc;
    std::vector<std::string> warnings;
    std::size_t scan = 0;
    std::size_t object_count = 0;
    while (scan < size) {
        FindObjectResult found = find_next_object(data, size, scan);
        if (!found.found) break;
        if (object_count >= options.max_objects) {
            warnings.push_back("PDF object limit reached");
            break;
        }
        PdfParser parser(data, size, found.after_obj);
        PdfValue value;
        if (!parser.parse_value(value)) {
            scan = std::max(found.after_obj, scan + 1);
            continue;
        }
        PdfObject obj;
        obj.value = std::move(value);
        std::size_t cursor = parser.pos;
        // Check for a stream following the dictionary.
        PdfParser sp(data, size, cursor);
        sp.skip_ws();
        bool is_stream = false;
        if (obj.value.is_dict() && sp.pos + 6 <= size &&
            std::memcmp(data + sp.pos, "stream", 6) == 0) {
            std::size_t after_stream = sp.pos + 6;
            // PDF requires EOL after "stream" (CRLF or LF, tolerate spaces).
            while (after_stream < size &&
                   (data[after_stream] == ' ' || data[after_stream] == '\t')) {
                ++after_stream;
            }
            if (after_stream < size && data[after_stream] == '\r') {
                ++after_stream;
                if (after_stream < size && data[after_stream] == '\n') ++after_stream;
            } else if (after_stream < size && data[after_stream] == '\n') {
                ++after_stream;
            }
            std::size_t stream_start = after_stream;
            std::size_t stream_len = 0;
            bool have_len = false;
            const PdfValue* len_val = obj.value.get("Length");
            if (len_val && len_val->is_number() && len_val->number >= 0) {
                double lv = len_val->number;
                if (lv <= static_cast<double>(size) &&
                    stream_start + static_cast<std::size_t>(lv) <= size) {
                    stream_len = static_cast<std::size_t>(lv);
                    have_len = true;
                }
            }
            std::size_t stream_end = stream_start;
            if (have_len) {
                std::size_t check = stream_start + stream_len;
                PdfParser endp(data, size, check);
                endp.skip_ws();
                if (endp.pos + 9 <= size &&
                    std::memcmp(data + endp.pos, "endstream", 9) == 0) {
                    stream_end = check;
                } else {
                    have_len = false;
                }
            }
            if (!have_len) {
                // Search for the endstream marker. Cap stream size.
                std::size_t search_limit =
                    std::min(size, stream_start + options.max_stream_bytes + 16);
                std::size_t found_end = std::string::npos;
                for (std::size_t i = stream_start; i + 9 <= search_limit; ++i) {
                    if (data[i] == 'e' && std::memcmp(data + i, "endstream", 9) == 0) {
                        found_end = i;
                        break;
                    }
                }
                if (found_end == std::string::npos) {
                    stream_end = std::min(size, stream_start + options.max_stream_bytes);
                    warnings.push_back("unterminated PDF stream");
                } else {
                    stream_end = found_end;
                }
                while (stream_end > stream_start &&
                       (data[stream_end - 1] == '\n' || data[stream_end - 1] == '\r')) {
                    --stream_end;
                }
            }
            obj.has_stream = true;
            obj.stream.assign(reinterpret_cast<const char*>(data + stream_start),
                              stream_end - stream_start);
            is_stream = true;
            // Advance scan past endstream if present.
            std::size_t after = stream_end;
            std::size_t search_after = stream_end;
            std::size_t limit = std::min(size, stream_end + 64);
            while (search_after + 9 <= limit) {
                if (data[search_after] == 'e' &&
                    std::memcmp(data + search_after, "endstream", 9) == 0) {
                    after = search_after + 9;
                    break;
                }
                ++search_after;
            }
            scan = after > found.after_obj ? after : found.after_obj;
        } else {
            // Non-stream object: skip to endobj.
            std::size_t endobj = std::string::npos;
            for (std::size_t i = cursor; i + 6 <= size; ++i) {
                if (data[i] == 'e' && std::memcmp(data + i, "endobj", 6) == 0) {
                    endobj = i;
                    break;
                }
            }
            if (endobj != std::string::npos) {
                scan = endobj + 6;
            } else {
                scan = std::max(cursor, found.after_obj);
            }
        }
        (void)is_stream;
        // Keep the first definition unless the same object appears later.
        doc.objects[found.obj_num] = std::move(obj);
        ++object_count;
    }

    if (doc.objects.empty()) {
        result.error = "no PDF objects found";
        return result;
    }

    // Encryption detection from object dictionaries and trailer dictionaries.
    auto detect_encrypt = [&]() -> bool {
        for (const auto& kv : doc.objects) {
            if (kv.second.value.is_dict() && kv.second.value.get("Encrypt")) {
                return true;
            }
        }
        // Scan raw trailer dictionaries.
        for (std::size_t i = 0; i + 7 <= size; ++i) {
            if (std::memcmp(data + i, "trailer", 7) == 0 &&
                (i == 0 || !is_pdf_regular(data[i - 1])) &&
                (i + 7 >= size || !is_pdf_regular(data[i + 7]))) {
                PdfParser p(data, size, i + 7);
                PdfValue v;
                if (p.parse_value(v) && v.is_dict() && v.get("Encrypt")) {
                    return true;
                }
            }
        }
        return false;
    };
    if (detect_encrypt()) {
        result.encrypted = true;
        result.error = "encrypted PDF is not supported";
        return result;
    }

    expand_object_streams(doc, options, warnings);

    // Locate catalog and collect pages.
    std::vector<PageTask> pages;
    for (const auto& kv : doc.objects) {
        const PdfValue& v = kv.second.value;
        if (!v.is_dict()) continue;
        const PdfValue* type = v.get("Type");
        if (!type || !type->name_is("Catalog")) continue;
        const PdfValue* pages_val = v.get("Pages");
        if (!pages_val) continue;
        std::set<int> visited;
        if (pages_val->is_ref()) {
            visited.insert(pages_val->ref_num);
            auto it = doc.objects.find(pages_val->ref_num);
            if (it != doc.objects.end()) {
                collect_pages_recursive(doc, &it->second.value, nullptr, options,
                                        pages, visited, 0);
            }
        } else {
            collect_pages_recursive(doc, pages_val, nullptr, options, pages, visited, 0);
        }
        break;
    }

    // Metadata: find Info dictionary from trailers or xref stream dictionaries.
    const PdfValue* info_dict = nullptr;
    auto scan_info_from_trailers = [&]() {
        for (std::size_t i = 0; i + 7 <= size && !info_dict; ++i) {
            if (std::memcmp(data + i, "trailer", 7) == 0 &&
                (i == 0 || !is_pdf_regular(data[i - 1])) &&
                (i + 7 >= size || !is_pdf_regular(data[i + 7]))) {
                PdfParser p(data, size, i + 7);
                PdfValue v;
                if (p.parse_value(v) && v.is_dict()) {
                    const PdfValue* info = v.get("Info");
                    if (info) {
                        const PdfValue* resolved = resolve_value(doc, info);
                        if (resolved && resolved->is_dict()) info_dict = resolved;
                    }
                }
            }
        }
        if (!info_dict) {
            for (const auto& kv : doc.objects) {
                const PdfValue& v = kv.second.value;
                if (!v.is_dict()) continue;
                const PdfValue* info = v.get("Info");
                if (info) {
                    const PdfValue* resolved = resolve_value(doc, info);
                    if (resolved && resolved->is_dict()) {
                        info_dict = resolved;
                        break;
                    }
                }
            }
        }
        if (!info_dict) {
            for (const auto& kv : doc.objects) {
                const PdfValue& v = kv.second.value;
                if (!v.is_dict()) continue;
                if (v.get("Title") && v.get("Producer")) {
                    info_dict = &v;
                    break;
                }
            }
        }
    };
    scan_info_from_trailers();
    if (info_dict) {
        if (const PdfValue* t = info_dict->get("Title");
            t && t->is_string()) {
            result.title = decode_pdf_meta_string(t->str);
        }
        if (const PdfValue* a = info_dict->get("Author");
            a && a->is_string()) {
            result.author = decode_pdf_meta_string(a->str);
        }
        if (const PdfValue* s = info_dict->get("Subject");
            s && s->is_string()) {
            result.subject = decode_pdf_meta_string(s->str);
        }
    }

    bool truncated = false;
    std::string full_text;
    auto append_page = [&](const std::string& page_text) {
        if (page_text.empty()) return;
        if (!full_text.empty()) ensure_newline(full_text, 2);
        if (full_text.size() + page_text.size() + 8 > options.max_output_chars * 2) {
            std::size_t room = options.max_output_chars > full_text.size()
                                   ? options.max_output_chars - full_text.size()
                                   : 0;
            full_text.append(page_text, 0, std::min(room, page_text.size()));
            truncated = true;
            return;
        }
        full_text += page_text;
    };

    bool saw_page_with_text = false;
    if (!pages.empty()) {
        std::map<int, FontMap> font_cache;
        for (const PageTask& page : pages) {
            result.page_count++;
            std::string content;
            for (const PdfValue& c : page.contents) {
                const PdfValue* resolved = resolve_value(doc, &c);
                if (!resolved) continue;
                const PdfObject* stream_obj = nullptr;
                if (c.is_ref()) {
                    auto it = doc.objects.find(c.ref_num);
                    if (it != doc.objects.end() && it->second.has_stream) {
                        stream_obj = &it->second;
                    }
                } else {
                    // Direct stream values are not represented in objects.
                }
                if (!stream_obj) continue;
                std::string decoded;
                if (decode_stream_data(*stream_obj, options, doc.total_decompressed,
                                       decoded, warnings)) {
                    if (!content.empty()) content.push_back('\n');
                    content += decoded;
                }
            }
            if (content.empty()) continue;
            std::map<std::string, FontMap> fonts;
            if (page.resources && page.resources->is_dict()) {
                const PdfValue* font_res = page.resources->get("Font");
                const PdfValue* font_dict = resolve_value(doc, font_res);
                if (font_dict && font_dict->is_dict()) {
                    for (const auto& fkv : font_dict->dict) {
                        const PdfValue* fval = resolve_value(doc, &fkv.second);
                        if (!fval || !fval->is_dict()) continue;
                        FontMap fm;
                        build_font_map(fval, doc, options, fm, font_cache, &fkv.second,
                                       warnings);
                        fonts[fkv.first] = std::move(fm);
                    }
                }
            }
            std::string page_text;
            bool page_truncated = false;
            extract_page_text(content, fonts, options.max_output_chars, page_text,
                              page_truncated);
            if (page_truncated) truncated = true;
            std::string cleaned = clean_extracted_text(page_text, options.max_output_chars,
                                                       truncated);
            if (!cleaned.empty()) {
                saw_page_with_text = true;
                result.pages_with_text++;
            }
            append_page(cleaned);
            if (truncated && full_text.size() >= options.max_output_chars) break;
        }
    }

    // Fallback: no page tree or no page content found. Scan streams that look
    // like content streams.
    if (result.pages_with_text == 0) {
        std::size_t tried = 0;
        for (const auto& kv : doc.objects) {
            const PdfObject& obj = kv.second;
            if (!obj.has_stream || tried >= 5000) break;
            const PdfValue* type = obj.value.get("Type");
            const PdfValue* subtype = obj.value.get("Subtype");
            if (type) continue;  // skip XObject/metadata/etc when typed
            if (subtype) continue;
            std::string decoded;
            if (!decode_stream_data(obj, options, doc.total_decompressed, decoded,
                                    warnings)) {
                continue;
            }
            if (decoded.find("BT") == std::string::npos &&
                decoded.find("Tj") == std::string::npos &&
                decoded.find("TJ") == std::string::npos) {
                continue;
            }
            ++tried;
            std::map<std::string, FontMap> fonts;
            // Build global font map by resource name from any font dicts.
            for (const auto& okv : doc.objects) {
                const PdfValue& v = okv.second.value;
                if (!v.is_dict()) continue;
                const PdfValue* ft = v.get("Type");
                const PdfValue* fs = v.get("Subtype");
                if (!ft || !ft->name_is("Font")) continue;
                if (!fs) continue;
                std::string name = "F" + std::to_string(okv.first);
                (void)name;
            }
            std::string page_text;
            bool page_truncated = false;
            extract_page_text(decoded, fonts, options.max_output_chars, page_text,
                              page_truncated);
            if (page_truncated) truncated = true;
            std::string cleaned = clean_extracted_text(page_text, options.max_output_chars,
                                                       truncated);
            if (!cleaned.empty()) {
                result.page_count++;
                result.pages_with_text++;
                append_page(cleaned);
            }
        }
    }

    bool clean_truncated = false;
    result.text = clean_extracted_text(full_text, options.max_output_chars,
                                       clean_truncated);
    result.truncated = truncated || clean_truncated;
    result.warnings = std::move(warnings);
    result.ok = true;
    if (result.text.empty()) {
        result.ok = true;  // valid PDF with no extractable text
    }
    return result;
}

PdfExtractResult extract_pdf_text(const std::string& bytes,
                                  const PdfExtractOptions& options) {
    return extract_pdf_text(reinterpret_cast<const uint8_t*>(bytes.data()), bytes.size(),
                            options);
}

}  // namespace qwan::scrape
