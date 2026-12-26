#include "scope.hpp"

#include "url.hpp"

#include <algorithm>
#include <cstdlib>
#include <utility>

namespace qwan::scrape {
namespace {

bool host_entry_matches(const std::string& entry_in, const std::string& host,
                        bool allow_subdomains) {
  std::string entry = to_lower_ascii(trim_copy(entry_in));
  std::string h = to_lower_ascii(host);
  if (entry.empty()) return false;
  if (entry == "*") return true;
  if (starts_with(entry, "*.")) {
    std::string suffix = entry.substr(1);  // ".example.com"
    return h.size() > suffix.size() && ends_with(h, suffix);
  }
  if (starts_with(entry, ".")) {
    return h == entry.substr(1) || (h.size() > entry.size() && ends_with(h, entry));
  }
  if (h == entry) return true;
  if (allow_subdomains) {
    return h.size() > entry.size() + 1 && ends_with(h, "." + entry);
  }
  return false;
}

std::string path_extension(const std::string& path) {
  auto slash = path.rfind('/');
  std::string leaf = slash == std::string::npos ? path : path.substr(slash + 1);
  auto dot = leaf.rfind('.');
  if (dot == std::string::npos || dot == 0) return std::string();
  return to_lower_ascii(leaf.substr(dot));
}

std::vector<std::string> read_string_list(const json::Value& obj, const std::string& key) {
  std::vector<std::string> out;
  const json::Value* v = obj.find(key);
  if (!v) return out;
  if (v->is_array()) {
    for (const auto& item : v->items()) {
      if (item.is_string()) out.push_back(item.as_string());
    }
  } else if (v->is_string()) {
    out.push_back(v->as_string());
  }
  return out;
}

}  // namespace

bool scope_glob_match(const std::string& pattern, const std::string& text) {
  std::size_t p = 0;
  std::size_t t = 0;
  std::size_t star = std::string::npos;
  std::size_t match = 0;
  while (t < text.size()) {
    if (p < pattern.size() && (pattern[p] == '?' || pattern[p] == text[t])) {
      ++p;
      ++t;
    } else if (p < pattern.size() && pattern[p] == '*') {
      star = p++;
      match = t;
    } else if (star != std::string::npos) {
      p = star + 1;
      t = ++match;
    } else {
      return false;
    }
  }
  while (p < pattern.size() && pattern[p] == '*') ++p;
  return p == pattern.size();
}

ScopeMatcher::ScopeMatcher(ScopeRules rules) { configure(std::move(rules)); }

void ScopeMatcher::configure(ScopeRules rules) {
  rules_ = std::move(rules);
  seed_host_set_.clear();
  for (const auto& h : rules_.seed_hosts) {
    seed_host_set_.insert(to_lower_ascii(trim_copy(h)));
  }
  for (auto& s : rules_.allowed_schemes) s = to_lower_ascii(trim_copy(s));
  for (auto& e : rules_.deny_extensions) {
    e = to_lower_ascii(trim_copy(e));
    if (!e.empty() && e[0] != '.') e.insert(e.begin(), '.');
  }
  for (auto& p : rules_.deny_query_params) p = to_lower_ascii(trim_copy(p));
}

bool ScopeMatcher::host_allowed(const std::string& host) const {
  std::string h = to_lower_ascii(trim_copy(host));
  if (!rules_.allowed_hosts.empty()) {
    for (const auto& entry : rules_.allowed_hosts) {
      if (host_entry_matches(entry, h, rules_.allow_subdomains)) return true;
    }
    return false;
  }
  if (rules_.restrict_to_seed_hosts) {
    for (const auto& seed : seed_host_set_) {
      if (host_entry_matches(seed, h, rules_.allow_subdomains)) return true;
      if (h == seed) return true;
    }
    return false;
  }
  return true;
}

ScopeDecision ScopeMatcher::check(const std::string& normalized_url, int depth) const {
  auto deny = [](const std::string& reason) {
    ScopeDecision d;
    d.allowed = false;
    d.reason = reason;
    return d;
  };
  if (normalized_url.empty()) return deny("empty-url");
  if (rules_.max_url_length > 0 &&
      static_cast<int>(normalized_url.size()) > rules_.max_url_length) {
    return deny("url-too-long");
  }
  if (rules_.max_depth >= 0 && depth > rules_.max_depth) return deny("max-depth");
  ParsedUrl u;
  if (!parse_url(normalized_url, &u, nullptr)) return deny("invalid-url");
  if (!rules_.allowed_schemes.empty()) {
    bool scheme_ok = false;
    for (const auto& s : rules_.allowed_schemes) {
      if (u.scheme == s) {
        scheme_ok = true;
        break;
      }
    }
    if (!scheme_ok) return deny("scheme-disallowed");
  }
  if (!host_allowed(u.host)) return deny("host-disallowed");
  if (!rules_.allow_query && !u.query.empty()) return deny("query-disallowed");
  if (!u.query.empty() && !rules_.deny_query_params.empty()) {
    std::size_t i = 0;
    while (i < u.query.size()) {
      std::size_t j = u.query.find('&', i);
      if (j == std::string::npos) j = u.query.size();
      std::string part = u.query.substr(i, j - i);
      auto eq = part.find('=');
      std::string key = to_lower_ascii(eq == std::string::npos ? part : part.substr(0, eq));
      for (const auto& denied : rules_.deny_query_params) {
        if (!denied.empty() && key == denied) return deny("query-param-denied");
      }
      if (j == u.query.size()) break;
      i = j + 1;
    }
  }
  if (!rules_.allow_path_prefixes.empty()) {
    bool ok = false;
    for (const auto& prefix : rules_.allow_path_prefixes) {
      if (starts_with(u.path, prefix)) {
        ok = true;
        break;
      }
    }
    if (!ok) return deny("path-not-allowed");
  }
  for (const auto& prefix : rules_.deny_path_prefixes) {
    if (starts_with(u.path, prefix)) return deny("path-denied");
  }
  if (!rules_.deny_extensions.empty()) {
    std::string ext = path_extension(u.path);
    if (!ext.empty()) {
      for (const auto& denied : rules_.deny_extensions) {
        if (!denied.empty() && ext == denied) return deny("extension-denied");
      }
    }
  }
  if (!rules_.deny_patterns.empty()) {
    for (const auto& pat : rules_.deny_patterns) {
      if (scope_glob_match(pat, normalized_url)) return deny("pattern-denied");
    }
  }
  if (!rules_.allow_patterns.empty()) {
    bool ok = false;
    for (const auto& pat : rules_.allow_patterns) {
      if (scope_glob_match(pat, normalized_url)) {
        ok = true;
        break;
      }
    }
    if (!ok) return deny("pattern-not-allowed");
  }
  return ScopeDecision{};
}

ScopeRules scope_rules_from_json(const json::Value& value) {
  ScopeRules rules;
  if (!value.is_object()) return rules;
  if (const json::Value* v = value.find("allowed_hosts")) {
    rules.allowed_hosts.clear();
    if (v->is_array()) {
      for (const auto& item : v->items()) {
        if (item.is_string()) rules.allowed_hosts.push_back(item.as_string());
      }
    } else if (v->is_string()) {
      rules.allowed_hosts.push_back(v->as_string());
    }
  }
  if (value.find("allowed_schemes")) {
    auto list = read_string_list(value, "allowed_schemes");
    if (!list.empty()) rules.allowed_schemes = list;
  }
  if (const json::Value* v = value.find("seed_hosts")) {
    auto list = read_string_list(value, "seed_hosts");
    if (!list.empty()) rules.seed_hosts = list;
  }
  if (const json::Value* v = value.find("restrict_to_seed_hosts")) rules.restrict_to_seed_hosts = v->as_bool(true);
  if (const json::Value* v = value.find("allow_subdomains")) rules.allow_subdomains = v->as_bool(false);
  if (const json::Value* v = value.find("allow_path_prefixes")) rules.allow_path_prefixes = read_string_list(value, "allow_path_prefixes");
  if (const json::Value* v = value.find("deny_path_prefixes")) rules.deny_path_prefixes = read_string_list(value, "deny_path_prefixes");
  if (const json::Value* v = value.find("allow_patterns")) rules.allow_patterns = read_string_list(value, "allow_patterns");
  if (const json::Value* v = value.find("deny_patterns")) rules.deny_patterns = read_string_list(value, "deny_patterns");
  if (const json::Value* v = value.find("deny_extensions")) rules.deny_extensions = read_string_list(value, "deny_extensions");
  if (const json::Value* v = value.find("deny_query_params")) rules.deny_query_params = read_string_list(value, "deny_query_params");
  if (const json::Value* v = value.find("allow_query")) rules.allow_query = v->as_bool(true);
  if (const json::Value* v = value.find("max_depth")) rules.max_depth = static_cast<int>(v->as_int(-1));
  if (const json::Value* v = value.find("max_url_length")) rules.max_url_length = static_cast<int>(v->as_int(4096));
  if (const json::Value* v = value.find("allow_offsite_redirects")) rules.allow_offsite_redirects = v->as_bool(false);
  if (const json::Value* v = value.find("strip_trailing_slash")) rules.strip_trailing_slash = static_cast<int>(v->as_int(0));
  return rules;
}

json::Value scope_rules_to_json(const ScopeRules& rules) {
  json::Value out = json::Value::object();
  auto str_array = [](const std::vector<std::string>& list) {
    json::Value arr = json::Value::array();
    for (const auto& s : list) arr.push(json::Value(s));
    return arr;
  };
  out["allowed_hosts"] = str_array(rules.allowed_hosts);
  out["allowed_schemes"] = str_array(rules.allowed_schemes);
  out["seed_hosts"] = str_array(rules.seed_hosts);
  out["restrict_to_seed_hosts"] = json::Value(rules.restrict_to_seed_hosts);
  out["allow_subdomains"] = json::Value(rules.allow_subdomains);
  out["allow_path_prefixes"] = str_array(rules.allow_path_prefixes);
  out["deny_path_prefixes"] = str_array(rules.deny_path_prefixes);
  out["allow_patterns"] = str_array(rules.allow_patterns);
  out["deny_patterns"] = str_array(rules.deny_patterns);
  out["deny_extensions"] = str_array(rules.deny_extensions);
  out["deny_query_params"] = str_array(rules.deny_query_params);
  out["allow_query"] = json::Value(rules.allow_query);
  out["max_depth"] = json::Value(rules.max_depth);
  out["max_url_length"] = json::Value(rules.max_url_length);
  out["allow_offsite_redirects"] = json::Value(rules.allow_offsite_redirects);
  out["strip_trailing_slash"] = json::Value(rules.strip_trailing_slash);
  return out;
}

}  // namespace qwan::scrape
