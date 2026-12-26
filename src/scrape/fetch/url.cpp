#include "url.hpp"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <string>
#include <vector>

namespace qwan::scrape::fetch {
namespace {

bool is_alpha(char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}
bool is_digit(char c) { return c >= '0' && c <= '9'; }
bool is_unreserved(char c) {
    return is_alpha(c) || is_digit(c) || c == '-' || c == '.' || c == '_' || c == '~';
}
char lower_ascii(char c) {
    return (c >= 'A' && c <= 'Z') ? static_cast<char>(c - 'A' + 'a') : c;
}
std::string lower_ascii_str(const std::string& s) {
    std::string out = s;
    for (char& c : out) c = lower_ascii(c);
    return out;
}
int hex_val(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}
bool has_control_or_space(const std::string& s) {
    for (unsigned char c : s) {
        if (c <= 0x20 || c == 0x7f) return true;
    }
    return false;
}

// Splits a URI reference into its components without decoding.
struct RawRef {
    bool has_scheme = false;
    std::string scheme;
    bool has_authority = false;
    std::string authority;
    std::string path;
    bool has_query = false;
    std::string query;
    bool has_fragment = false;
    std::string fragment;
};

RawRef split_ref(const std::string& s) {
    RawRef r;
    size_t pos = 0;
    // scheme = ALPHA *( ALPHA / DIGIT / "+" / "-" / "." ) ":"
    if (!s.empty() && is_alpha(s[0])) {
        size_t i = 1;
        while (i < s.size() && (is_alpha(s[i]) || is_digit(s[i]) ||
                                s[i] == '+' || s[i] == '-' || s[i] == '.')) {
            ++i;
        }
        if (i < s.size() && s[i] == ':') {
            r.has_scheme = true;
            r.scheme = lower_ascii_str(s.substr(0, i));
            pos = i + 1;
        }
    }
    // fragment
    size_t hash = s.find('#', pos);
    size_t end = s.size();
    if (hash != std::string::npos) {
        r.has_fragment = true;
        r.fragment = s.substr(hash + 1);
        end = hash;
    }
    // query
    size_t q = s.find('?', pos);
    if (q != std::string::npos && q < end) {
        r.has_query = true;
        r.query = s.substr(q + 1, end - q - 1);
        end = q;
    }
    if (pos + 1 < end && s.compare(pos, 2, "//") == 0) {
        r.has_authority = true;
        size_t auth_start = pos + 2;
        size_t slash = s.find('/', auth_start);
        if (slash == std::string::npos || slash > end) slash = end;
        r.authority = s.substr(auth_start, slash - auth_start);
        r.path = s.substr(slash, end - slash);
    } else {
        r.path = s.substr(pos, end - pos);
    }
    return r;
}

bool parse_authority(const std::string& authority, Url& out, std::string* error) {
    out.username.clear();
    out.password.clear();
    out.host.clear();
    out.port = 0;
    out.ipv6_literal = false;
    std::string hostport = authority;
    size_t at = authority.rfind('@');
    if (at != std::string::npos) {
        std::string userinfo = authority.substr(0, at);
        hostport = authority.substr(at + 1);
        size_t colon = userinfo.find(':');
        if (colon == std::string::npos) {
            out.username = userinfo;
        } else {
            out.username = userinfo.substr(0, colon);
            out.password = userinfo.substr(colon + 1);
        }
    }
    if (hostport.empty()) {
        if (error) *error = "empty URL host";
        return false;
    }
    std::string port_str;
    if (hostport[0] == '[') {
        size_t close = hostport.find(']');
        if (close == std::string::npos) {
            if (error) *error = "unterminated IPv6 literal";
            return false;
        }
        out.host = lower_ascii_str(hostport.substr(1, close - 1));
        out.ipv6_literal = true;
        if (out.host.empty()) {
            if (error) *error = "empty IPv6 host";
            return false;
        }
        if (close + 1 < hostport.size()) {
            if (hostport[close + 1] != ':') {
                if (error) *error = "unexpected characters after IPv6 literal";
                return false;
            }
            port_str = hostport.substr(close + 2);
        }
    } else {
        size_t colon = hostport.rfind(':');
        if (colon != std::string::npos) {
            // Multiple colons without brackets are ambiguous/invalid.
            if (hostport.find(':') != colon) {
                if (error) *error = "invalid host ':'";
                return false;
            }
            out.host = lower_ascii_str(hostport.substr(0, colon));
            port_str = hostport.substr(colon + 1);
        } else {
            out.host = lower_ascii_str(hostport);
        }
        if (out.host.empty()) {
            if (error) *error = "empty URL host";
            return false;
        }
        for (char c : out.host) {
            unsigned char uc = static_cast<unsigned char>(c);
            if (uc <= 0x20 || uc == 0x7f || c == '/' || c == '\\' || c == '?' || c == '#') {
                if (error) *error = "invalid character in URL host";
                return false;
            }
            if (uc >= 0x80) {
                if (error) *error = "non-ASCII host names require punycode and are not supported";
                return false;
            }
        }
    }
    if (!port_str.empty()) {
        if (port_str.size() > 5) {
            if (error) *error = "URL port out of range";
            return false;
        }
        unsigned long value = 0;
        for (char c : port_str) {
            if (!is_digit(c)) {
                if (error) *error = "invalid URL port";
                return false;
            }
            value = value * 10 + static_cast<unsigned long>(c - '0');
        }
        if (value == 0 || value > 65535) {
            if (error) *error = "URL port out of range";
            return false;
        }
        out.port = static_cast<uint16_t>(value);
    }
    return true;
}

}  // namespace

uint16_t Url::effective_port() const {
    if (port != 0) return port;
    if (scheme == "https") return 443;
    if (scheme == "http") return 80;
    return 0;
}

std::string Url::host_header() const {
    std::string h;
    if (ipv6_literal) {
        h = "[" + host + "]";
    } else {
        h = host;
    }
    uint16_t default_port = (scheme == "https") ? 443 : (scheme == "http" ? 80 : 0);
    if (port != 0 && port != default_port) {
        h += ":" + std::to_string(static_cast<unsigned>(port));
    }
    return h;
}

std::string Url::origin() const {
    return scheme + "://" + host_header();
}

std::string Url::to_string(bool include_fragment) const {
    std::string out;
    out += scheme;
    out += "://";
    if (!username.empty() || !password.empty()) {
        out += username;
        if (!password.empty()) {
            out += ":";
            out += password;
        }
        out += "@";
    }
    if (ipv6_literal) {
        out += "[" + host + "]";
    } else {
        out += host;
    }
    if (port != 0 && port != ((scheme == "https") ? 443 : (scheme == "http" ? 80 : 0))) {
        out += ":" + std::to_string(static_cast<unsigned>(port));
    }
    out += path.empty() ? "/" : path;
    if (!query.empty()) {
        out += "?";
        out += query;
    }
    if (include_fragment && !fragment.empty()) {
        out += "#";
        out += fragment;
    }
    return out;
}

std::string remove_dot_segments(const std::string& input) {
    std::string in = input;
    std::string out;
    while (!in.empty()) {
        if (in.compare(0, 3, "../") == 0) {
            in.erase(0, 3);
        } else if (in.compare(0, 2, "./") == 0) {
            in.erase(0, 2);
        } else if (in.compare(0, 3, "/./") == 0) {
            in.replace(0, 3, "/");
        } else if (in == "/.") {
            in = "/";
        } else if (in.compare(0, 4, "/../") == 0) {
            in.replace(0, 4, "/");
            size_t slash = out.rfind('/');
            if (slash == std::string::npos) {
                out.clear();
            } else {
                out.erase(slash);
            }
        } else if (in == "/..") {
            in = "/";
            size_t slash = out.rfind('/');
            if (slash == std::string::npos) {
                out.clear();
            } else {
                out.erase(slash);
            }
        } else if (in == "." || in == "..") {
            in.clear();
        } else {
            size_t start = 0;
            if (in[0] == '/') start = 1;
            size_t slash = in.find('/', start);
            if (slash == std::string::npos) {
                out += in;
                in.clear();
            } else {
                out += in.substr(0, slash);
                in.erase(0, slash);
            }
        }
    }
    return out;
}

bool parse_url(const std::string& input, Url& out, std::string* error) {
    out = Url();
    if (input.empty()) {
        if (error) *error = "empty URL";
        return false;
    }
    if (has_control_or_space(input)) {
        if (error) *error = "URL contains whitespace or control characters";
        return false;
    }
    RawRef ref = split_ref(input);
    if (!ref.has_scheme) {
        if (error) *error = "URL is missing a scheme";
        return false;
    }
    if (ref.scheme != "http" && ref.scheme != "https") {
        if (error) *error = "unsupported URL scheme: " + ref.scheme;
        return false;
    }
    if (!ref.has_authority) {
        if (error) *error = "URL is missing an authority";
        return false;
    }
    if (ref.path.find('\\') != std::string::npos) {
        if (error) *error = "backslash in URL path is not supported";
        return false;
    }
    out.scheme = ref.scheme;
    if (!parse_authority(ref.authority, out, error)) return false;
    out.path = ref.path.empty() ? "/" : ref.path;
    out.query = ref.has_query ? ref.query : "";
    out.fragment = ref.has_fragment ? ref.fragment : "";
    return true;
}

bool normalize_url(const std::string& input, Url& out, std::string* error) {
    if (!parse_url(input, out, error)) return false;
    out.path = remove_dot_segments(out.path);
    if (out.path.empty()) out.path = "/";
    if (!out.path.empty() && out.path[0] != '/') out.path = "/" + out.path;
    uint16_t def = (out.scheme == "https") ? 443 : 80;
    if (out.port == def) out.port = 0;
    out.fragment.clear();
    return true;
}

bool resolve_url(const std::string& base, const std::string& reference,
                 Url& out, std::string* error) {
    if (reference.find('\r') != std::string::npos ||
        reference.find('\n') != std::string::npos) {
        if (error) *error = "URL reference contains a newline";
        return false;
    }
    std::string ref = reference;
    // Trim surrounding ASCII whitespace as browsers do for href values.
    size_t a = 0;
    while (a < ref.size() && (ref[a] == ' ' || ref[a] == '\t')) ++a;
    size_t b = ref.size();
    while (b > a && (ref[b - 1] == ' ' || ref[b - 1] == '\t')) --b;
    ref = ref.substr(a, b - a);
    // HTML/XML attribute values frequently contain raw spaces in paths; make
    // them safe for request targets rather than rejecting the link.
    {
        std::string fixed;
        fixed.reserve(ref.size() + 8);
        for (char c : ref) {
            if (c == ' ') fixed += "%20";
            else fixed.push_back(c);
        }
        ref.swap(fixed);
    }

    Url base_url;
    if (!normalize_url(base, base_url, error)) return false;

    RawRef r = split_ref(ref);
    if (r.has_scheme) {
        if (r.scheme != "http" && r.scheme != "https") {
            if (error) *error = "unsupported URL scheme: " + r.scheme;
            return false;
        }
        Url tmp;
        if (!parse_url(ref, tmp, error)) return false;
        tmp.path = remove_dot_segments(tmp.path);
        if (tmp.path.empty()) tmp.path = "/";
        out = tmp;
        return true;
    }

    Url result = base_url;
    result.fragment = r.has_fragment ? r.fragment : "";
    if (r.has_authority) {
        result.username.clear();
        result.password.clear();
        if (!parse_authority(r.authority, result, error)) return false;
        result.path = r.path.empty() ? "/" : remove_dot_segments(r.path);
        result.query = r.has_query ? r.query : "";
    } else {
        if (r.path.empty()) {
            result.path = base_url.path;
            result.query = r.has_query ? r.query : base_url.query;
        } else {
            if (r.path[0] == '/') {
                result.path = remove_dot_segments(r.path);
            } else {
                std::string merged;
                if (base_url.path.empty() || base_url.path == "/") {
                    merged = "/" + r.path;
                } else {
                    size_t slash = base_url.path.rfind('/');
                    merged = (slash == std::string::npos)
                                 ? "/" + r.path
                                 : base_url.path.substr(0, slash + 1) + r.path;
                }
                result.path = remove_dot_segments(merged);
            }
            if (result.path.empty()) result.path = "/";
            result.query = r.has_query ? r.query : "";
        }
    }
    if (result.path.empty()) result.path = "/";
    if (result.path[0] != '/') result.path = "/" + result.path;
    uint16_t def = (result.scheme == "https") ? 443 : 80;
    if (result.port == def) result.port = 0;
    out = result;
    return true;
}

std::string resolve_url_string(const std::string& base,
                               const std::string& reference) {
    Url u;
    if (!resolve_url(base, reference, u, nullptr)) return std::string();
    return u.to_string(false);
}

std::string strip_fragment(const std::string& url) {
    size_t pos = url.find('#');
    return pos == std::string::npos ? url : url.substr(0, pos);
}

std::string strip_query_and_fragment(const std::string& url) {
    size_t pos = url.find_first_of("?#");
    return pos == std::string::npos ? url : url.substr(0, pos);
}

std::string percent_decode(const std::string& in, bool plus_as_space) {
    std::string out;
    out.reserve(in.size());
    for (size_t i = 0; i < in.size(); ++i) {
        char c = in[i];
        if (c == '+' && plus_as_space) {
            out.push_back(' ');
        } else if (c == '%' && i + 2 < in.size()) {
            int hi = hex_val(in[i + 1]);
            int lo = hex_val(in[i + 2]);
            if (hi >= 0 && lo >= 0) {
                out.push_back(static_cast<char>((hi << 4) | lo));
                i += 2;
            } else {
                out.push_back(c);
            }
        } else {
            out.push_back(c);
        }
    }
    return out;
}

std::string percent_encode(const std::string& in, bool encode_slash) {
    static const char* kHex = "0123456789ABCDEF";
    std::string out;
    out.reserve(in.size());
    for (unsigned char c : in) {
        if (is_unreserved(static_cast<char>(c)) || (!encode_slash && c == '/')) {
            out.push_back(static_cast<char>(c));
        } else {
            out.push_back('%');
            out.push_back(kHex[(c >> 4) & 0x0f]);
            out.push_back(kHex[c & 0x0f]);
        }
    }
    return out;
}

}  // namespace qwan::scrape::fetch
