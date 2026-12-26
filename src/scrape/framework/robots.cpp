#include "robots.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>

namespace qwan::scrape {
namespace {

std::string product_token(const std::string& user_agent) {
  std::string ua = to_lower_ascii(trim_copy(user_agent));
  auto slash = ua.find('/');
  if (slash != std::string::npos) ua.resize(slash);
  auto space = ua.find_first_of(" \t");
  if (space != std::string::npos) ua.resize(space);
  return ua;
}

int match_agent_length(const std::string& agent_pattern, const std::string& user_agent) {
  std::string pat = to_lower_ascii(trim_copy(agent_pattern));
  if (pat.empty()) return 0;
  if (pat == "*") return 0;  // wildcard handled separately
  std::string ua = to_lower_ascii(trim_copy(user_agent));
  std::string token = product_token(user_agent);
  // Match against the full user-agent and its product token prefix.
  if (starts_with(ua, pat) || starts_with(token, pat)) {
    return static_cast<int>(pat.size());
  }
  return -1;
}

bool glob_match(const std::string& pattern, std::size_t pi, const std::string& text,
                std::size_t ti, bool anchored_end) {
  while (pi < pattern.size()) {
    char p = pattern[pi];
    if (p == '*') {
      while (pi < pattern.size() && pattern[pi] == '*') ++pi;
      if (pi == pattern.size()) {
        // Trailing '*' matches the rest, anchored or not.
        return true;
      }
      for (std::size_t k = ti; k <= text.size(); ++k) {
        if (glob_match(pattern, pi, text, k, anchored_end)) return true;
      }
      return false;
    }
    if (p == '$' && pi + 1 == pattern.size()) {
      return ti == text.size();
    }
    if (ti >= text.size()) return false;
    if (p != text[ti]) return false;
    ++pi;
    ++ti;
  }
  if (anchored_end) return ti == text.size();
  return true;  // prefix match
}

}  // namespace

bool robots_pattern_matches(const std::string& pattern, const std::string& path_query) {
  if (pattern.empty()) return false;
  bool anchored = false;
  std::string pat = pattern;
  if (!pat.empty() && pat.back() == '$') {
    anchored = true;
    pat.pop_back();
  }
  // Wildcards anywhere; non-anchored patterns are prefix matches.
  return glob_match(pat, 0, path_query, 0, anchored);
}

RobotsTxt parse_robots_txt(const std::string& content) {
  RobotsTxt out;
  RobotsGroup* current = nullptr;
  bool current_has_directives = false;

  std::size_t start = 0;
  // Strip UTF-8 BOM if present.
  if (content.size() >= 3 && static_cast<unsigned char>(content[0]) == 0xEF &&
      static_cast<unsigned char>(content[1]) == 0xBB &&
      static_cast<unsigned char>(content[2]) == 0xBF) {
    start = 3;
  }
  while (start <= content.size()) {
    std::size_t end = content.find('\n', start);
    if (end == std::string::npos) end = content.size();
    std::string line = content.substr(start, end - start);
    start = end + 1;
    auto hash = line.find('#');
    if (hash != std::string::npos) line.resize(hash);
    line = trim_copy(line);
    if (line.empty()) {
      if (end == content.size()) break;
      continue;
    }
    auto colon = line.find(':');
    if (colon == std::string::npos) {
      if (end == content.size()) break;
      continue;
    }
    std::string key = to_lower_ascii(trim_copy(line.substr(0, colon)));
    std::string value = trim_copy(line.substr(colon + 1));
    if (key == "sitemap") {
      if (!value.empty()) out.sitemaps.push_back(value);
    } else if (key == "user-agent") {
      if (value.empty()) {
        // ignore empty agent
      } else if (current != nullptr && !current_has_directives) {
        current->user_agents.push_back(value);
      } else {
        out.groups.emplace_back();
        current = &out.groups.back();
        current->user_agents.push_back(value);
        current_has_directives = false;
      }
    } else if (key == "allow" || key == "disallow") {
      if (current == nullptr) {
        // Rules before any user-agent: ignore rather than apply globally.
      } else if (value.empty()) {
        // Empty Allow/Disallow has no effect.
      } else {
        RobotsRule rule;
        rule.allow = (key == "allow");
        rule.pattern = value;
        rule.specificity = static_cast<int>(value.size());
        current->rules.push_back(rule);
        current_has_directives = true;
      }
    } else if (key == "crawl-delay") {
      if (current != nullptr) {
        char* endptr = nullptr;
        double seconds = std::strtod(value.c_str(), &endptr);
        if (endptr && *endptr == '\0' && std::isfinite(seconds) && seconds >= 0.0) {
          TimeMs ms = static_cast<TimeMs>(std::llround(seconds * 1000.0));
          current->crawl_delay_ms = ms;
          current->has_crawl_delay = true;
          current_has_directives = true;
        }
      }
    }
    // Unknown directives are ignored by design.
    if (end == content.size()) break;
  }
  return out;
}

bool RobotsTxt::has_matching_group(const std::string& user_agent) const {
  int best = -1;
  bool wildcard = false;
  for (const auto& group : groups) {
    for (const auto& agent : group.user_agents) {
      std::string a = to_lower_ascii(trim_copy(agent));
      if (a == "*") {
        wildcard = true;
      } else {
        int len = match_agent_length(agent, user_agent);
        if (len > best) best = len;
      }
    }
  }
  return best >= 0 || wildcard;
}

bool RobotsTxt::can_fetch(const std::string& user_agent, const std::string& path_query) const {
  int best_agent_len = -1;
  bool wildcard_present = false;
  for (const auto& group : groups) {
    for (const auto& agent : group.user_agents) {
      std::string a = to_lower_ascii(trim_copy(agent));
      if (a == "*") {
        wildcard_present = true;
      } else {
        int len = match_agent_length(agent, user_agent);
        if (len > best_agent_len) best_agent_len = len;
      }
    }
  }
  std::vector<const RobotsGroup*> selected;
  if (best_agent_len >= 0) {
    for (const auto& group : groups) {
      for (const auto& agent : group.user_agents) {
        if (to_lower_ascii(trim_copy(agent)) == "*") continue;
        if (match_agent_length(agent, user_agent) == best_agent_len) {
          selected.push_back(&group);
          break;
        }
      }
    }
  } else if (wildcard_present) {
    for (const auto& group : groups) {
      for (const auto& agent : group.user_agents) {
        if (to_lower_ascii(trim_copy(agent)) == "*") {
          selected.push_back(&group);
          break;
        }
      }
    }
  }
  bool matched_any = false;
  int best_specificity = -1;
  bool best_allow = true;
  for (const RobotsGroup* group : selected) {
    for (const auto& rule : group->rules) {
      if (!robots_pattern_matches(rule.pattern, path_query)) continue;
      if (!matched_any || rule.specificity > best_specificity ||
          (rule.specificity == best_specificity && rule.allow && !best_allow)) {
        matched_any = true;
        best_specificity = rule.specificity;
        best_allow = rule.allow;
      }
    }
  }
  if (!matched_any) return true;
  return best_allow;
}

TimeMs RobotsTxt::crawl_delay_for(const std::string& user_agent) const {
  int best_agent_len = -1;
  bool wildcard_present = false;
  for (const auto& group : groups) {
    for (const auto& agent : group.user_agents) {
      std::string a = to_lower_ascii(trim_copy(agent));
      if (a == "*") {
        wildcard_present = true;
      } else {
        int len = match_agent_length(agent, user_agent);
        if (len > best_agent_len) best_agent_len = len;
      }
    }
  }
  TimeMs delay = 0;
  for (const auto& group : groups) {
    if (!group.has_crawl_delay || group.crawl_delay_ms <= 0) continue;
    bool use = false;
    if (best_agent_len >= 0) {
      for (const auto& agent : group.user_agents) {
        if (to_lower_ascii(trim_copy(agent)) != "*" &&
            match_agent_length(agent, user_agent) == best_agent_len) {
          use = true;
          break;
        }
      }
    } else if (wildcard_present) {
      for (const auto& agent : group.user_agents) {
        if (to_lower_ascii(trim_copy(agent)) == "*") {
          use = true;
          break;
        }
      }
    }
    if (use && group.crawl_delay_ms > delay) delay = group.crawl_delay_ms;
  }
  return delay;
}

bool robots_allows(const RobotsTxt& robots, const std::string& user_agent,
                   const std::string& path_query, std::string* matched_rule) {
  for (const auto& group : robots.groups) {
    for (const auto& rule : group.rules) {
      if (robots_pattern_matches(rule.pattern, path_query)) {
        if (matched_rule) *matched_rule = (rule.allow ? "allow " : "disallow ") + rule.pattern;
      }
    }
  }
  return robots.can_fetch(user_agent, path_query);
}

void RobotsCache::put(const std::string& origin, const RobotsTxt& robots,
                      TimeMs fetched_at_ms) {
  RobotsCacheEntry entry;
  entry.robots = robots;
  entry.fetched_at_ms = fetched_at_ms;
  entry.present = true;
  entries_[origin] = std::move(entry);
}

const RobotsCacheEntry* RobotsCache::get(const std::string& origin, TimeMs now_ms,
                                         TimeMs ttl_ms) const {
  auto it = entries_.find(origin);
  if (it == entries_.end() || !it->second.present) return nullptr;
  if (ttl_ms > 0 && now_ms >= it->second.fetched_at_ms &&
      now_ms - it->second.fetched_at_ms > ttl_ms) {
    return nullptr;
  }
  return &it->second;
}

bool RobotsCache::has_fresh(const std::string& origin, TimeMs now_ms, TimeMs ttl_ms) const {
  return get(origin, now_ms, ttl_ms) != nullptr;
}

bool RobotsCache::has_any(const std::string& origin) const {
  auto it = entries_.find(origin);
  return it != entries_.end() && it->second.present;
}

void RobotsCache::erase(const std::string& origin) { entries_.erase(origin); }

void RobotsCache::clear() { entries_.clear(); }

}  // namespace qwan::scrape
