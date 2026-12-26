#pragma once

// URL parsing, normalization and RFC 3986-style reference resolution for the
// QWAN scraping fetch layer. C++17 standard library only.

#include <cstdint>
#include <string>

namespace qwan::scrape::fetch {

struct Url {
    std::string scheme;    // lower-case: "http", "https"
    std::string username;  // decoded-free userinfo parts (rarely used)
    std::string password;
    std::string host;      // lower-case hostname or IPv6 literal without brackets
    bool ipv6_literal = false;
    uint16_t port = 0;     // 0 means default for the scheme
    std::string path;      // always starts with '/' for http(s)
    std::string query;     // without leading '?'
    std::string fragment;  // without leading '#'

    bool valid() const { return !scheme.empty() && !host.empty(); }
    bool is_http() const { return scheme == "http"; }
    bool is_https() const { return scheme == "https"; }
    bool is_http_scheme() const { return is_http() || is_https(); }

    uint16_t effective_port() const;
    std::string host_header() const;
    std::string origin() const;
    // Serializes the URL. Fragments are omitted unless include_fragment.
    std::string to_string(bool include_fragment = true) const;
};

// Parses an absolute URL. Returns false and fills *error (when non-null) on
// failure. Rejects control characters, whitespace and invalid ports.
bool parse_url(const std::string& input, Url& out, std::string* error = nullptr);

// Parses a URL and normalizes scheme/host case, default ports, dot segments and
// an empty path. Does not resolve relative references.
bool normalize_url(const std::string& input, Url& out, std::string* error = nullptr);

// Resolves reference (absolute, scheme-relative, root-relative, query-only or
// path-relative) against base. Returns false on malformed input.
bool resolve_url(const std::string& base, const std::string& reference,
                 Url& out, std::string* error = nullptr);

// Convenience wrapper returning the serialized absolute URL or "" on failure.
std::string resolve_url_string(const std::string& base,
                               const std::string& reference);

// Removes a trailing fragment (and optionally query) from a URL string.
std::string strip_fragment(const std::string& url);
std::string strip_query_and_fragment(const std::string& url);

// Percent-decoding/encoding helpers. percent_decode leaves malformed escapes
// untouched; plus_as_space is for application/x-www-form-urlencoded data.
std::string percent_decode(const std::string& in, bool plus_as_space = false);
// Encodes bytes outside RFC 3986 unreserved [A-Za-z0-9-._~].
std::string percent_encode(const std::string& in,
                           bool encode_slash = true);

// Removes dot segments from an absolute or absolute-path path per RFC 3986.
std::string remove_dot_segments(const std::string& path);

}  // namespace qwan::scrape::fetch
