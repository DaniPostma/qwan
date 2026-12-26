#pragma once

// robots.txt parser and evaluator (RFC 9309-style groups, Allow/Disallow with
// '*' and '$' wildcards, Crawl-delay, Sitemap) plus a small origin-keyed cache.
// Fetching robots.txt is done by the crawler engine through the injected
// FetchClient so network policy and tests stay fully pluggable.

#include "types.hpp"

#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

struct RobotsRule {
  bool allow = false;
  std::string pattern;
  int specificity = 0;
};

struct RobotsGroup {
  std::vector<std::string> user_agents;
  std::vector<RobotsRule> rules;
  bool has_crawl_delay = false;
  TimeMs crawl_delay_ms = 0;
};

struct RobotsTxt {
  bool parsed_ok = true;
  std::vector<RobotsGroup> groups;
  std::vector<std::string> sitemaps;

  // Evaluates path_query (path plus optional '?query') for the given user-agent
  // string. Empty rule set / no matching group => allowed.
  bool can_fetch(const std::string& user_agent, const std::string& path_query) const;
  // Returns the longest matching Crawl-delay in milliseconds, or 0 when absent.
  TimeMs crawl_delay_for(const std::string& user_agent) const;
  // Returns true if any group matches the user-agent.
  bool has_matching_group(const std::string& user_agent) const;
};

// Parses robots.txt content. Never throws; malformed lines are ignored and
// `parsed_ok` is left true for syntactically usable content.
RobotsTxt parse_robots_txt(const std::string& content);

// Convenience wrappers for matching a single pattern/path pair.
bool robots_pattern_matches(const std::string& pattern, const std::string& path_query);
bool robots_allows(const RobotsTxt& robots, const std::string& user_agent,
                   const std::string& path_query, std::string* matched_rule = nullptr);

struct RobotsCacheEntry {
  RobotsTxt robots;
  TimeMs fetched_at_ms = 0;
  bool present = false;
};

class RobotsCache {
 public:
  void put(const std::string& origin, const RobotsTxt& robots, TimeMs fetched_at_ms);
  // Returns pointer to entry when present and not older than ttl_ms (ttl <= 0
  // means never expire). Returns nullptr otherwise.
  const RobotsCacheEntry* get(const std::string& origin, TimeMs now_ms, TimeMs ttl_ms) const;
  bool has_fresh(const std::string& origin, TimeMs now_ms, TimeMs ttl_ms) const;
  bool has_any(const std::string& origin) const;
  void erase(const std::string& origin);
  void clear();
  std::size_t size() const { return entries_.size(); }
  const std::map<std::string, RobotsCacheEntry>& entries() const { return entries_; }

 private:
  std::map<std::string, RobotsCacheEntry> entries_;
};

}  // namespace qwan::scrape
