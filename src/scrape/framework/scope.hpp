#pragma once

// Scope and filter rules. A ScopeMatcher checks a canonical URL (and its crawl
// depth) against scheme, host, path prefix, wildcard pattern, extension,
// query, length, and depth constraints. Source-specific scopes are combined
// with the global scope by the crawler engine (both must allow).

#include "json.hpp"

#include <set>
#include <string>
#include <vector>

namespace qwan::scrape {

struct ScopeRules {
  // Host allow list. Entries are exact hosts ("example.org") or wildcards
  // ("*.example.org", ".example.org"). Empty means: use seed hosts when
  // restrict_to_seed_hosts is true, otherwise any host.
  std::vector<std::string> allowed_hosts;
  std::vector<std::string> allowed_schemes = {"http", "https"};
  // Hosts matched by seed URLs; populated by the engine when configuring a
  // source matcher.
  std::vector<std::string> seed_hosts;
  bool restrict_to_seed_hosts = true;
  bool allow_subdomains = false;
  // Path constraints (matched against the URL path component).
  std::vector<std::string> allow_path_prefixes;
  std::vector<std::string> deny_path_prefixes;
  // Wildcard patterns (glob '*' and '?') matched against the full canonical
  // URL. An empty allow list allows all; any matching deny rejects.
  std::vector<std::string> allow_patterns;
  std::vector<std::string> deny_patterns;
  // Lower-case extensions including dot, e.g. ".png".
  std::vector<std::string> deny_extensions;
  std::vector<std::string> deny_query_params;
  bool allow_query = true;
  int max_depth = -1;  // -1 = unlimited; seeds are depth 0
  int max_url_length = 4096;
  bool allow_offsite_redirects = false;
  // URL canonicalization applied to discovered links and seeds.
  int strip_trailing_slash = 0;
};

struct ScopeDecision {
  bool allowed = true;
  std::string reason;  // empty when allowed
};

// Glob matcher where '*' matches any run of characters and '?' matches one.
bool scope_glob_match(const std::string& pattern, const std::string& text);

class ScopeMatcher {
 public:
  ScopeMatcher() = default;
  explicit ScopeMatcher(ScopeRules rules);

  void configure(ScopeRules rules);
  const ScopeRules& rules() const { return rules_; }

  // Checks a canonical HTTP(S) URL. depth is the seed-relative depth.
  ScopeDecision check(const std::string& normalized_url, int depth) const;
  // Checks raw host against the host rules only (useful for redirects).
  bool host_allowed(const std::string& host) const;

 private:
  ScopeRules rules_;
  std::set<std::string> seed_host_set_;
};

ScopeRules scope_rules_from_json(const json::Value& value);
json::Value scope_rules_to_json(const ScopeRules& rules);

}  // namespace qwan::scrape
