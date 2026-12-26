#include "url.hpp"

#include "types.hpp"

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <map>
#include <utility>

namespace qwan::scrape {
namespace {

bool is_alpha(char c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}
bool is_digit(char c) { return c >= '0' && c <= '9'; }
bool is_hex(char c) {
  return is_digit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
}
int hex_value(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}
bool is_unreserved(unsigned char c) {
  return is_alpha(static_cast<char>(c)) || is_digit(static_cast<char>(c)) ||
         c == '-' || c == '.' || c == '_' || c == '~';
}

bool valid_scheme(const std::string& s) {
  if (s.empty() || !is_alpha(s[0])) return false;
  for (char c : s) {
    if (!(is_alpha(c) || is_digit(c) || c == '+' || c == '-' || c == '.')) return false;
  }
  return true;
}

std::string normalize_percent(const std::string& in) {
  std::string out;
  out.reserve(in.size());
  for (std::size_t i = 0; i < in.size(); ++i) {
    unsigned char c = static_cast<unsigned char>(in[i]);
    if (c == '%') {
      if (i + 2 < in.size() && is_hex(in[i + 1]) && is_hex(in[i + 2])) {
        int v = (hex_value(in[i + 1]) << 4) | hex_value(in[i + 2]);
        if (is_unreserved(static_cast<unsigned char>(v))) {
          out.push_back(static_cast<char>(v));
        } else {
          static const char* hex = "0123456789ABCDEF";
          out.push_back('%');
          out.push_back(hex[(v >> 4) & 0xF]);
          out.push_back(hex[v & 0xF]);
        }
        i += 2;
      } else {
        out += "%25";
      }
    } else {
      out.push_back(static_cast<char>(c));
    }
  }
  return out;
}

std::string remove_dot_segments(const std::string& path) {
  std::vector<std::string> segs;
  std::size_t i = 0;
  while (i < path.size()) {
    std::size_t j = path.find('/', i);
    if (j == std::string::npos) j = path.size();
    std::string seg = path.substr(i, j - i);
    if (seg == "." || seg.empty()) {
      // skip
    } else if (seg == "..") {
      if (!segs.empty()) segs.pop_back();
    } else {
      segs.push_back(seg);
    }
    if (j == path.size()) break;
    i = j + 1;
    if (i == path.size()) {
      // Preserve trailing slash by adding an empty final segment.
      segs.push_back(std::string());
      break;
    }
  }
  std::string out = "/";
  for (std::size_t k = 0; k < segs.size(); ++k) {
    if (k != 0) out.push_back('/');
    out += segs[k];
  }
  if (out.empty()) out = "/";
  return out;
}

bool default_port_for(const std::string& scheme, int port) {
  if (scheme == "http" && port == 80) return true;
  if (scheme == "https" && port == 443) return true;
  if (scheme == "ws" && port == 80) return true;
  if (scheme == "wss" && port == 443) return true;
  return false;
}

std::string strip_fragment_text(const std::string& s) {
  auto pos = s.find('#');
  return pos == std::string::npos ? s : s.substr(0, pos);
}

std::string rebuild_raw(const ParsedUrl& u) {
  std::string out = u.scheme + "://";
  if (!u.userinfo.empty()) {
    out += u.userinfo;
    out.push_back('@');
  }
  if (u.host_is_ipv6) out.push_back('[');
  out += u.host;
  if (u.host_is_ipv6) out.push_back(']');
  if (u.port >= 0) {
    out.push_back(':');
    out += std::to_string(u.port);
  }
  out += u.path.empty() ? "/" : u.path;
  if (!u.query.empty()) {
    out.push_back('?');
    out += u.query;
  }
  if (!u.fragment.empty()) {
    out.push_back('#');
    out += u.fragment;
  }
  return out;
}

}  // namespace

bool parse_url(const std::string& input, ParsedUrl* out, std::string* error) {
  if (!out) return false;
  auto fail = [&](const std::string& msg) {
    if (error) *error = msg;
    return false;
  };
  if (input.empty()) return fail("empty URL");
  for (unsigned char c : input) {
    if (c < 0x20 || c == 0x7F) return fail("control character in URL");
  }
  auto scheme_pos = input.find("://");
  if (scheme_pos == std::string::npos) return fail("missing scheme://");
  ParsedUrl u;
  std::string scheme = input.substr(0, scheme_pos);
  if (!valid_scheme(scheme)) return fail("invalid scheme");
  u.scheme = to_lower_ascii(scheme);
  std::size_t pos = scheme_pos + 3;
  std::size_t auth_end = input.find_first_of("/?#", pos);
  if (auth_end == std::string::npos) auth_end = input.size();
  std::string authority = input.substr(pos, auth_end - pos);
  if (authority.empty()) return fail("empty authority");
  auto at = authority.rfind('@');
  if (at != std::string::npos) {
    u.userinfo = authority.substr(0, at);
    authority = authority.substr(at + 1);
  }
  if (authority.empty()) return fail("empty host");
  std::string host;
  int port = -1;
  if (authority[0] == '[') {
    auto close = authority.find(']');
    if (close == std::string::npos) return fail("unterminated IPv6 host");
    host = authority.substr(1, close - 1);
    u.host_is_ipv6 = true;
    if (close + 1 < authority.size()) {
      if (authority[close + 1] != ':') return fail("invalid authority suffix");
      std::string port_str = authority.substr(close + 2);
      if (port_str.empty()) return fail("empty port");
      int p = 0;
      for (char c : port_str) {
        if (!is_digit(c)) return fail("invalid port");
        p = p * 10 + (c - '0');
        if (p > 65535) return fail("port out of range");
      }
      port = p;
    }
  } else {
    auto colon = authority.rfind(':');
    if (colon != std::string::npos && authority.find(':') == colon) {
      host = authority.substr(0, colon);
      std::string port_str = authority.substr(colon + 1);
      if (!port_str.empty()) {
        int p = 0;
        for (char c : port_str) {
          if (!is_digit(c)) return fail("invalid port");
          p = p * 10 + (c - '0');
          if (p > 65535) return fail("port out of range");
        }
        port = p;
      }
    } else {
      host = authority;
    }
  }
  if (host.empty()) return fail("empty host");
  for (char c : host) {
    if (c == ' ' || c == '\t' || c == '/' || c == '?' || c == '#') return fail("invalid host");
  }
  u.host = host;
  u.port = port;
  u.fragment.clear();
  std::size_t frag = input.find('#', auth_end);
  std::size_t before_frag = frag == std::string::npos ? input.size() : frag;
  if (frag != std::string::npos) u.fragment = input.substr(frag + 1);
  std::size_t q = input.find('?', auth_end);
  std::size_t path_end = before_frag;
  if (q != std::string::npos && q < before_frag) {
    u.query = input.substr(q + 1, before_frag - (q + 1));
    path_end = q;
  }
  if (auth_end < path_end) {
    u.path = input.substr(auth_end, path_end - auth_end);
  } else {
    u.path = "/";
  }
  if (u.path.empty()) u.path = "/";
  if (u.path[0] != '/') u.path.insert(u.path.begin(), '/');
  *out = std::move(u);
  return true;
}

std::string normalize_url(const std::string& input, const UrlNormalizeOptions& options,
                          std::string* error) {
  ParsedUrl u;
  if (!parse_url(input, &u, error)) return std::string();
  if (options.lowercase_scheme) u.scheme = to_lower_ascii(u.scheme);
  if (options.lowercase_host) u.host = to_lower_ascii(u.host);
  if (options.remove_default_port && default_port_for(u.scheme, u.port)) u.port = -1;
  std::string path = u.path;
  if (options.normalize_percent_encoding) path = normalize_percent(path);
  if (options.remove_dot_segments) path = remove_dot_segments(path);
  if (path.empty()) path = "/";
  if (options.strip_trailing_slash && path.size() > 1 && !path.empty() && path.back() == '/') {
    path.pop_back();
  }
  std::string query;
  if (!u.query.empty()) {
    std::vector<std::pair<std::string, std::string>> pairs;
    std::size_t i = 0;
    while (i <= u.query.size()) {
      std::size_t j = u.query.find('&', i);
      if (j == std::string::npos) j = u.query.size();
      std::string part = u.query.substr(i, j - i);
      if (!(part.empty() && options.drop_empty_query_pairs)) {
        auto eq = part.find('=');
        std::string key = eq == std::string::npos ? part : part.substr(0, eq);
        std::string val = eq == std::string::npos ? std::string() : part.substr(eq + 1);
        if (options.normalize_percent_encoding) {
          key = normalize_percent(key);
          val = normalize_percent(val);
        }
        bool drop = false;
        if (options.strip_tracking_params) {
          std::string lk = to_lower_ascii(key);
          for (const auto& tp : options.tracking_params) {
            if (lk == to_lower_ascii(tp)) {
              drop = true;
              break;
            }
          }
        }
        if (!drop) pairs.emplace_back(std::move(key), std::move(val));
      }
      if (j == u.query.size()) break;
      i = j + 1;
    }
    if (options.sort_query_pairs) {
      std::stable_sort(pairs.begin(), pairs.end(),
                       [](const auto& a, const auto& b) {
                         if (a.first != b.first) return a.first < b.first;
                         return a.second < b.second;
                       });
    }
    // Rebuild preserving '=' only when value non-empty; bare params stay bare.
    for (std::size_t k = 0; k < pairs.size(); ++k) {
      if (k != 0) query.push_back('&');
      query += pairs[k].first;
      if (!pairs[k].second.empty()) {
        query.push_back('=');
        query += pairs[k].second;
      }
    }
  }
  std::string out;
  out += u.scheme;
  out += "://";
  if (!u.userinfo.empty()) {
    out += u.userinfo;
    out.push_back('@');
  }
  if (u.host_is_ipv6) out.push_back('[');
  out += u.host;
  if (u.host_is_ipv6) out.push_back(']');
  if (u.port >= 0) {
    out.push_back(':');
    out += std::to_string(u.port);
  }
  out += path;
  if (!query.empty()) {
    out.push_back('?');
    out += query;
  }
  if (!options.strip_fragment && !u.fragment.empty()) {
    out.push_back('#');
    if (options.normalize_percent_encoding) u.fragment = normalize_percent(u.fragment);
    out += u.fragment;
  }
  return out;
}

std::string normalize_url(const std::string& input, std::string* error) {
  UrlNormalizeOptions opts;
  return normalize_url(input, opts, error);
}

std::string resolve_url(const std::string& base, const std::string& reference,
                        const UrlNormalizeOptions& options, std::string* error) {
  std::string ref = trim_copy(reference);
  if (ref.empty()) {
    std::string b = strip_fragment_text(base);
    return normalize_url(b, options, error);
  }
  // Check for an explicit scheme.
  std::size_t colon = ref.find(':');
  if (colon != std::string::npos) {
    bool before_delim = ref.find_first_of("/?#") == std::string::npos ||
                        colon < ref.find_first_of("/?#");
    if (before_delim && colon > 0) {
      std::string maybe_scheme = ref.substr(0, colon);
      if (valid_scheme(maybe_scheme)) {
        if (ref.compare(colon, 3, "://") != 0) {
          if (error) *error = "unsupported/non-hierarchical URL scheme";
          return std::string();
        }
        return normalize_url(ref, options, error);
      }
    }
  }
  ParsedUrl b;
  if (!parse_url(base, &b, error)) return std::string();
  std::string scheme = b.scheme;
  if (ref.size() >= 2 && ref[0] == '/' && ref[1] == '/') {
    return normalize_url(scheme + ":" + ref, options, error);
  }
  if (ref[0] == '#') {
    std::string combined = strip_fragment_text(base);
    if (!options.strip_fragment) combined += ref;
    return normalize_url(combined, options, error);
  }
  ParsedUrl out = b;
  out.fragment.clear();
  if (ref[0] == '?') {
    out.query = ref.substr(1);
    return normalize_url(rebuild_raw(out), options, error);
  }
  std::string ref_path;
  std::string ref_query;
  bool has_query = false;
  auto qpos = ref.find('?');
  if (qpos != std::string::npos) {
    ref_path = ref.substr(0, qpos);
    std::string rest = ref.substr(qpos + 1);
    auto hpos = rest.find('#');
    if (hpos != std::string::npos) {
      if (!options.strip_fragment) out.fragment = rest.substr(hpos + 1);
      rest.resize(hpos);
    }
    ref_query = rest;
    has_query = true;
  } else {
    auto hpos = ref.find('#');
    if (hpos != std::string::npos) {
      ref_path = ref.substr(0, hpos);
      if (!options.strip_fragment) out.fragment = ref.substr(hpos + 1);
    } else {
      ref_path = ref;
    }
  }
  if (ref_path.empty()) {
    if (has_query) out.query = ref_query;
  } else if (ref_path[0] == '/') {
    out.path = ref_path;
    out.query = has_query ? ref_query : std::string();
  } else {
    std::string merged;
    if (b.path.empty() || b.path == "/") {
      merged = "/" + ref_path;
    } else {
      auto slash = b.path.rfind('/');
      merged = (slash == std::string::npos ? std::string("/") : b.path.substr(0, slash + 1)) + ref_path;
    }
    out.path = merged;
    out.query = has_query ? ref_query : std::string();
  }
  return normalize_url(rebuild_raw(out), options, error);
}

std::string resolve_url(const std::string& base, const std::string& reference, std::string* error) {
  UrlNormalizeOptions opts;
  return resolve_url(base, reference, opts, error);
}

std::string url_origin(const ParsedUrl& url) {
  std::string out = url.scheme + "://";
  if (url.host_is_ipv6) out.push_back('[');
  out += url.host;
  if (url.host_is_ipv6) out.push_back(']');
  if (url.port >= 0 && !default_port_for(url.scheme, url.port)) {
    out.push_back(':');
    out += std::to_string(url.port);
  }
  return out;
}

std::string url_origin(const std::string& normalized_url) {
  ParsedUrl u;
  if (!parse_url(normalized_url, &u, nullptr)) return std::string();
  return url_origin(u);
}

std::string url_host_key(const ParsedUrl& url) {
  if (url.host_is_ipv6) return "[" + to_lower_ascii(url.host) + "]";
  return to_lower_ascii(url.host);
}

std::string url_host_key(const std::string& normalized_url) {
  ParsedUrl u;
  if (!parse_url(normalized_url, &u, nullptr)) return std::string();
  return url_host_key(u);
}

std::string url_path_query(const ParsedUrl& url) {
  std::string path = url.path.empty() ? "/" : url.path;
  if (!url.query.empty()) {
    path.push_back('?');
    path += url.query;
  }
  return path;
}

std::uint64_t stable_hash64(const std::string& data) {
  std::uint64_t h = 1469598103934665603ULL;
  for (unsigned char c : data) {
    h ^= static_cast<std::uint64_t>(c);
    h *= 1099511628211ULL;
  }
  return h;
}

std::string stable_hash_hex(const std::string& data) {
  std::uint64_t h = stable_hash64(data);
  char buf[17];
  std::snprintf(buf, sizeof(buf), "%016llx", static_cast<unsigned long long>(h));
  return std::string(buf);
}

std::string percent_encode_component(const std::string& input) {
  static const char* hex = "0123456789ABCDEF";
  std::string out;
  for (unsigned char c : input) {
    if (is_unreserved(c)) {
      out.push_back(static_cast<char>(c));
    } else {
      out.push_back('%');
      out.push_back(hex[(c >> 4) & 0xF]);
      out.push_back(hex[c & 0xF]);
    }
  }
  return out;
}

}  // namespace qwan::scrape
