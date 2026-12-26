#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::scrape {

struct ParsedUrl {
  std::string scheme;    // lower-case
  std::string userinfo;  // may be empty
  std::string host;      // lower-case; IPv6 kept without brackets
  bool host_is_ipv6 = false;
  int port = -1;         // -1 = unspecified
  std::string path;      // always starts with '/'
  std::string query;     // without leading '?'
  std::string fragment;  // without leading '#'
};

struct UrlNormalizeOptions {
  bool strip_fragment = true;
  bool sort_query_pairs = true;
  bool strip_tracking_params = true;
  bool normalize_percent_encoding = true;
  bool remove_dot_segments = true;
  bool strip_trailing_slash = false;
  bool drop_empty_query_pairs = true;
  bool lowercase_host = true;
  bool lowercase_scheme = true;
  bool remove_default_port = true;
  // Query parameter names removed during canonicalization (case-insensitive).
  std::vector<std::string> tracking_params = {
      "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
      "gclid", "fbclid", "mc_cid", "mc_eid", "igshid", "ref_src", "ref_url"};
};

bool parse_url(const std::string& input, ParsedUrl* out, std::string* error = nullptr);

// Canonicalizes a URL for scheduling/deduplication. Returns empty and fills
// error when the URL is not an absolute hierarchical URL.
std::string normalize_url(const std::string& input, const UrlNormalizeOptions& options,
                          std::string* error = nullptr);
std::string normalize_url(const std::string& input, std::string* error = nullptr);

// Resolves reference against base (RFC 3986 style), then canonicalizes.
std::string resolve_url(const std::string& base, const std::string& reference,
                        const UrlNormalizeOptions& options, std::string* error = nullptr);
std::string resolve_url(const std::string& base, const std::string& reference,
                        std::string* error = nullptr);

// Origin key used for robots.txt / per-host scheduling: scheme://host[:port].
std::string url_origin(const ParsedUrl& url);
std::string url_origin(const std::string& normalized_url);

// Host key used for per-host rate limiting (lower-case host, brackets for IPv6).
std::string url_host_key(const ParsedUrl& url);
std::string url_host_key(const std::string& normalized_url);

// Path plus optional query, the form robots.txt rules match against.
std::string url_path_query(const ParsedUrl& url);

// Stable FNV-1a 64-bit hash rendered as 16 lowercase hex characters. Used for
// URL/content fingerprints in checkpoints and document sinks.
std::uint64_t stable_hash64(const std::string& data);
std::string stable_hash_hex(const std::string& data);

// Percent-encode a path segment (RFC 3986 unreserved set kept).
std::string percent_encode_component(const std::string& input);

}  // namespace qwan::scrape
