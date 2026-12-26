#include "json.hpp"

#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <iomanip>
#include <limits>
#include <sstream>
#include <utility>

namespace qwan::scrape::json {
namespace {

void escape_string(const std::string& s, std::string& out) {
  out.push_back('"');
  for (unsigned char c : s) {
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
          static const char* hex = "0123456789abcdef";
          out += "\\u00";
          out.push_back(hex[(c >> 4) & 0xF]);
          out.push_back(hex[c & 0xF]);
        } else {
          out.push_back(static_cast<char>(c));
        }
        break;
    }
  }
  out.push_back('"');
}

void dump_impl(const Value& v, int indent, int depth, std::string& out) {
  auto newline_indent = [&](int d) {
    if (indent > 0) {
      out.push_back('\n');
      out.append(static_cast<std::size_t>(indent * d), ' ');
    }
  };
  switch (v.type()) {
    case Value::Type::Null:
      out += "null";
      break;
    case Value::Type::Bool:
      out += v.as_bool() ? "true" : "false";
      break;
    case Value::Type::Int:
      out += std::to_string(v.as_int());
      break;
    case Value::Type::Double: {
      double d = v.as_double();
      if (!std::isfinite(d)) {
        out += "null";
      } else {
        std::ostringstream os;
        os << std::setprecision(15) << d;
        out += os.str();
      }
      break;
    }
    case Value::Type::String:
      escape_string(v.as_string(), out);
      break;
    case Value::Type::Array: {
      const auto& arr = v.items();
      if (arr.empty()) {
        out += "[]";
        break;
      }
      out.push_back('[');
      for (std::size_t i = 0; i < arr.size(); ++i) {
        if (i != 0) out.push_back(',');
        newline_indent(depth + 1);
        dump_impl(arr[i], indent, depth + 1, out);
      }
      newline_indent(depth);
      out.push_back(']');
      break;
    }
    case Value::Type::Object: {
      const auto& obj = v.members();
      if (obj.empty()) {
        out += "{}";
        break;
      }
      out.push_back('{');
      bool first = true;
      for (const auto& kv : obj) {
        if (!first) out.push_back(',');
        first = false;
        newline_indent(depth + 1);
        escape_string(kv.first, out);
        out.push_back(':');
        if (indent > 0) out.push_back(' ');
        dump_impl(kv.second, indent, depth + 1, out);
      }
      newline_indent(depth);
      out.push_back('}');
      break;
    }
  }
}

bool parse_hex4(const std::string& s, std::size_t& pos, unsigned& out) {
  if (pos + 4 > s.size()) return false;
  unsigned value = 0;
  for (int i = 0; i < 4; ++i) {
    char c = s[pos + static_cast<std::size_t>(i)];
    value <<= 4;
    if (c >= '0' && c <= '9') {
      value |= static_cast<unsigned>(c - '0');
    } else if (c >= 'a' && c <= 'f') {
      value |= static_cast<unsigned>(c - 'a' + 10);
    } else if (c >= 'A' && c <= 'F') {
      value |= static_cast<unsigned>(c - 'A' + 10);
    } else {
      return false;
    }
  }
  pos += 4;
  out = value;
  return true;
}

void append_utf8(unsigned cp, std::string& out) {
  if (cp <= 0x7F) {
    out.push_back(static_cast<char>(cp));
  } else if (cp <= 0x7FF) {
    out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else if (cp <= 0xFFFF) {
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

class Parser {
 public:
  Parser(const std::string& s, std::string* err) : s_(s), err_(err) {}

  bool parse_document(Value* out) {
    skip_ws();
    if (!parse_value(out, 0)) return false;
    skip_ws();
    if (pos_ != s_.size()) {
      fail("unexpected trailing characters");
      return false;
    }
    return true;
  }

 private:
  const std::string& s_;
  std::string* err_;
  std::size_t pos_ = 0;

  void fail(const std::string& message) {
    if (err_) *err_ = "JSON parse error at byte " + std::to_string(pos_) + ": " + message;
  }

  void skip_ws() {
    while (pos_ < s_.size()) {
      char c = s_[pos_];
      if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
        ++pos_;
      } else {
        break;
      }
    }
  }

  bool parse_value(Value* out, int depth) {
    if (depth > 128) {
      fail("nesting too deep");
      return false;
    }
    skip_ws();
    if (pos_ >= s_.size()) {
      fail("unexpected end of input");
      return false;
    }
    char c = s_[pos_];
    if (c == 'n') return parse_literal("null", Value(nullptr), out);
    if (c == 't') return parse_literal("true", Value(true), out);
    if (c == 'f') return parse_literal("false", Value(false), out);
    if (c == '"') {
      std::string str;
      if (!parse_string(&str)) return false;
      *out = Value(std::move(str));
      return true;
    }
    if (c == '[') return parse_array(out, depth);
    if (c == '{') return parse_object(out, depth);
    if (c == '-' || (c >= '0' && c <= '9')) return parse_number(out);
    fail("unexpected character");
    return false;
  }

  bool parse_literal(const char* text, Value value, Value* out) {
    std::size_t len = 0;
    while (text[len] != '\0') ++len;
    if (s_.compare(pos_, len, text) != 0) {
      fail("invalid literal");
      return false;
    }
    pos_ += len;
    *out = std::move(value);
    return true;
  }

  bool parse_string(std::string* out) {
    if (pos_ >= s_.size() || s_[pos_] != '"') {
      fail("expected string");
      return false;
    }
    ++pos_;
    out->clear();
    while (pos_ < s_.size()) {
      char c = s_[pos_++];
      if (c == '"') return true;
      if (static_cast<unsigned char>(c) < 0x20) {
        fail("control character in string");
        return false;
      }
      if (c != '\\') {
        out->push_back(c);
        continue;
      }
      if (pos_ >= s_.size()) {
        fail("unterminated escape");
        return false;
      }
      char e = s_[pos_++];
      switch (e) {
        case '"': out->push_back('"'); break;
        case '\\': out->push_back('\\'); break;
        case '/': out->push_back('/'); break;
        case 'b': out->push_back('\b'); break;
        case 'f': out->push_back('\f'); break;
        case 'n': out->push_back('\n'); break;
        case 'r': out->push_back('\r'); break;
        case 't': out->push_back('\t'); break;
        case 'u': {
          unsigned cp = 0;
          if (!parse_hex4(s_, pos_, cp)) {
            fail("invalid unicode escape");
            return false;
          }
          if (cp >= 0xD800 && cp <= 0xDBFF) {
            if (pos_ + 2 <= s_.size() && s_[pos_] == '\\' && s_[pos_ + 1] == 'u') {
              pos_ += 2;
              unsigned low = 0;
              if (!parse_hex4(s_, pos_, low)) {
                fail("invalid unicode surrogate");
                return false;
              }
              if (low >= 0xDC00 && low <= 0xDFFF) {
                cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00);
              }
            }
          }
          append_utf8(cp, *out);
          break;
        }
        default:
          fail("unknown escape sequence");
          return false;
      }
    }
    fail("unterminated string");
    return false;
  }

  bool parse_number(Value* out) {
    std::size_t start = pos_;
    if (s_[pos_] == '-') ++pos_;
    if (pos_ >= s_.size()) {
      fail("invalid number");
      return false;
    }
    if (s_[pos_] == '0') {
      ++pos_;
    } else if (s_[pos_] >= '1' && s_[pos_] <= '9') {
      while (pos_ < s_.size() && s_[pos_] >= '0' && s_[pos_] <= '9') ++pos_;
    } else {
      fail("invalid number");
      return false;
    }
    bool is_float = false;
    if (pos_ < s_.size() && s_[pos_] == '.') {
      is_float = true;
      ++pos_;
      if (pos_ >= s_.size() || s_[pos_] < '0' || s_[pos_] > '9') {
        fail("invalid fraction");
        return false;
      }
      while (pos_ < s_.size() && s_[pos_] >= '0' && s_[pos_] <= '9') ++pos_;
    }
    if (pos_ < s_.size() && (s_[pos_] == 'e' || s_[pos_] == 'E')) {
      is_float = true;
      ++pos_;
      if (pos_ < s_.size() && (s_[pos_] == '+' || s_[pos_] == '-')) ++pos_;
      if (pos_ >= s_.size() || s_[pos_] < '0' || s_[pos_] > '9') {
        fail("invalid exponent");
        return false;
      }
      while (pos_ < s_.size() && s_[pos_] >= '0' && s_[pos_] <= '9') ++pos_;
    }
    std::string token = s_.substr(start, pos_ - start);
    if (!is_float) {
      char* end = nullptr;
      errno = 0;
      long long v = std::strtoll(token.c_str(), &end, 10);
      if (errno == 0 && end && *end == '\0') {
        *out = Value(static_cast<std::int64_t>(v));
        return true;
      }
    }
    char* end = nullptr;
    double d = std::strtod(token.c_str(), &end);
    if (!end || *end != '\0' || !std::isfinite(d)) {
      fail("invalid number");
      return false;
    }
    *out = Value(d);
    return true;
  }

  bool parse_array(Value* out, int depth) {
    ++pos_;  // '['
    Value arr = Value::array();
    skip_ws();
    if (pos_ < s_.size() && s_[pos_] == ']') {
      ++pos_;
      *out = std::move(arr);
      return true;
    }
    while (true) {
      Value item;
      if (!parse_value(&item, depth + 1)) return false;
      arr.push(std::move(item));
      skip_ws();
      if (pos_ >= s_.size()) {
        fail("unterminated array");
        return false;
      }
      if (s_[pos_] == ',') {
        ++pos_;
        continue;
      }
      if (s_[pos_] == ']') {
        ++pos_;
        *out = std::move(arr);
        return true;
      }
      fail("expected ',' or ']'");
      return false;
    }
  }

  bool parse_object(Value* out, int depth) {
    ++pos_;  // '{'
    Value obj = Value::object();
    skip_ws();
    if (pos_ < s_.size() && s_[pos_] == '}') {
      ++pos_;
      *out = std::move(obj);
      return true;
    }
    while (true) {
      skip_ws();
      std::string key;
      if (!parse_string(&key)) return false;
      skip_ws();
      if (pos_ >= s_.size() || s_[pos_] != ':') {
        fail("expected ':'");
        return false;
      }
      ++pos_;
      Value val;
      if (!parse_value(&val, depth + 1)) return false;
      obj[key] = std::move(val);
      skip_ws();
      if (pos_ >= s_.size()) {
        fail("unterminated object");
        return false;
      }
      if (s_[pos_] == ',') {
        ++pos_;
        continue;
      }
      if (s_[pos_] == '}') {
        ++pos_;
        *out = std::move(obj);
        return true;
      }
      fail("expected ',' or '}'");
      return false;
    }
  }
};

}  // namespace

std::string dump(const Value& value, int indent) {
  std::string out;
  dump_impl(value, indent, 0, out);
  return out;
}

bool parse(const std::string& text, Value* out, std::string* error) {
  if (!out) return false;
  Parser parser(text, error);
  return parser.parse_document(out);
}

}  // namespace qwan::scrape::json
