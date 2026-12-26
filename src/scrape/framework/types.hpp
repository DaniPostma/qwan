#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

using TimeMs = std::int64_t;

enum class TaskKind {
  Robots,   // robots.txt retrieval for a host
  Page,     // ordinary document to fetch (and emit to the pipeline)
  Sitemap,  // sitemap XML (urlset or sitemapindex)
  Feed,     // RSS/Atom feed XML
  Index,    // generic discovery document handled by a custom adapter
};

inline const char* task_kind_name(TaskKind kind) {
  switch (kind) {
    case TaskKind::Robots: return "robots";
    case TaskKind::Page: return "page";
    case TaskKind::Sitemap: return "sitemap";
    case TaskKind::Feed: return "feed";
    case TaskKind::Index: return "index";
  }
  return "unknown";
}

struct HttpHeader {
  std::string name;
  std::string value;
};

struct FetchRequest {
  std::string url;
  std::string method = "GET";
  std::vector<HttpHeader> headers;
  int max_redirects = 5;
  int timeout_ms = 15000;
  std::string user_agent;
  bool is_robots = false;
  std::string source_id;
  std::uint64_t task_id = 0;
  TaskKind kind = TaskKind::Page;
  int depth = 0;
};

struct FetchResponse {
  bool ok = false;             // true when an HTTP response was obtained
  bool cancelled = false;      // true when cancellation interrupted the fetch
  int status_code = 0;
  std::string final_url;       // empty falls back to the request URL
  std::vector<HttpHeader> headers;
  std::string body;
  std::int64_t retry_after_ms = -1;
  int redirect_count = 0;
  std::string error;           // transport/parser error description

  std::string header(const std::string& name) const {
    for (const auto& h : headers) {
      if (h.name.size() != name.size()) continue;
      bool same = true;
      for (std::size_t i = 0; i < name.size(); ++i) {
        char a = h.name[i];
        char b = name[i];
        if (a >= 'A' && a <= 'Z') a = static_cast<char>(a - 'A' + 'a');
        if (b >= 'A' && b <= 'Z') b = static_cast<char>(b - 'A' + 'a');
        if (a != b) {
          same = false;
          break;
        }
      }
      if (same) return h.value;
    }
    return std::string();
  }

  std::string content_type() const {
    std::string ct = header("content-type");
    auto semi = ct.find(';');
    if (semi != std::string::npos) ct.resize(semi);
    while (!ct.empty() && (ct.back() == ' ' || ct.back() == '\t')) ct.pop_back();
    return ct;
  }
};

// A scheduled fetch task. Tasks are value types so they can be snapshotted
// into a checkpoint without owning engine state.
struct CrawlTask {
  std::uint64_t id = 0;
  std::uint64_t sequence = 0;
  std::string url;          // canonical URL
  std::string source_id;
  TaskKind kind = TaskKind::Page;
  int depth = 0;
  int priority = 0;         // higher runs first among equal ready times
  int attempt = 0;          // number of attempts already scheduled
  int redirects = 0;
  TimeMs earliest_ms = 0;   // earliest dispatch time (backoff / rate limit)
  std::string parent_url;
};

// A successfully fetched document handed to the A31 ingestion pipeline.
struct FetchedDocument {
  std::uint64_t task_id = 0;
  std::string source_id;
  std::string requested_url;
  std::string url;           // final URL after redirects
  std::string content_type;
  int status_code = 200;
  int depth = 0;
  TimeMs fetched_at_ms = 0;
  std::vector<HttpHeader> headers;
  std::string body;
  std::string content_hash;  // stable 64-bit hash rendered as hex
};

inline std::string trim_copy(const std::string& s) {
  std::size_t a = 0;
  while (a < s.size() && (s[a] == ' ' || s[a] == '\t' || s[a] == '\r' || s[a] == '\n')) ++a;
  std::size_t b = s.size();
  while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\r' || s[b - 1] == '\n')) --b;
  return s.substr(a, b - a);
}

inline std::string to_lower_ascii(std::string s) {
  for (char& c : s) {
    if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
  }
  return s;
}

inline bool starts_with(const std::string& s, const std::string& prefix) {
  return s.size() >= prefix.size() && s.compare(0, prefix.size(), prefix) == 0;
}

inline bool ends_with(const std::string& s, const std::string& suffix) {
  return s.size() >= suffix.size() &&
         s.compare(s.size() - suffix.size(), suffix.size(), suffix) == 0;
}

}  // namespace qwan::scrape
