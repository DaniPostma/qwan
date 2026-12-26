#pragma once

// Frontier queue, host scheduler (per-host rate limiting + concurrency), and
// URL seen-store used for deduplication and checkpoint persistence.

#include "config.hpp"
#include "json.hpp"
#include "types.hpp"

#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

enum class UrlState { Queued, InFlight, Retry, Done, Failed, Skipped };

const char* url_state_name(UrlState state);
bool parse_url_state(const std::string& text, UrlState* out);

struct SeenEntry {
  UrlState state = UrlState::Queued;
  int depth = 0;
  int attempts = 0;
  int last_status = 0;
  TimeMs first_seen_ms = 0;
  TimeMs last_seen_ms = 0;
  std::string reason;
};

class SeenStore {
 public:
  // Inserts a new URL. Returns false when already present (dedup hit).
  bool insert_new(const std::string& url, UrlState state, int depth, TimeMs now_ms);
  bool contains(const std::string& url) const;
  const SeenEntry* find(const std::string& url) const;
  SeenEntry* find_mutable(const std::string& url);
  bool set_state(const std::string& url, UrlState state, TimeMs now_ms,
                 int status = 0, const std::string& reason = std::string());
  void increment_attempts(const std::string& url);
  std::size_t size() const { return entries_.size(); }
  void clear() { entries_.clear(); }
  const std::map<std::string, SeenEntry>& entries() const { return entries_; }

  json::Value to_json() const;
  bool from_json(const json::Value& value, std::string* error = nullptr);
  void restore(const std::map<std::string, SeenEntry>& entries) { entries_ = entries; }

 private:
  std::map<std::string, SeenEntry> entries_;
};

struct HostState {
  std::string host;
  TimeMs next_allowed_ms = 0;
  int in_flight = 0;
  std::uint64_t requests = 0;
  TimeMs crawl_delay_ms = 0;
  bool robots_loaded = false;
  bool robots_disallow_all = false;
  std::string robots_origin;
  TimeMs robots_loaded_at_ms = 0;
};

class HostScheduler {
 public:
  HostScheduler() = default;
  explicit HostScheduler(RateLimitConfig config) { configure(std::move(config)); }
  void configure(RateLimitConfig config);
  const RateLimitConfig& config() const { return config_; }

  bool can_dispatch(const std::string& host, TimeMs now_ms) const;
  // Earliest timestamp at which host may dispatch again (>= now_ms).
  TimeMs next_slot_ms(const std::string& host, TimeMs now_ms) const;
  void on_dispatch(const std::string& host, TimeMs now_ms);
  void on_complete(const std::string& host);
  void set_robots(const std::string& host, const std::string& origin,
                  bool disallow_all, TimeMs crawl_delay_ms, TimeMs now_ms);
  void reset_robots(const std::string& host);

  int host_in_flight(const std::string& host) const;
  std::uint64_t host_requests(const std::string& host) const;
  int total_in_flight() const { return total_in_flight_; }
  TimeMs effective_delay_ms(const HostState& state) const;

  HostState& state(const std::string& host);
  const HostState* find(const std::string& host) const;
  std::map<std::string, HostState>& states() { return states_; }
  const std::map<std::string, HostState>& states() const { return states_; }
  void reset_in_flight();
  void clear();

 private:
  RateLimitConfig config_;
  std::map<std::string, HostState> states_;
  int total_in_flight_ = 0;
};

class Frontier {
 public:
  void push(CrawlTask task);
  // Pops the best ready task accepted by eligible (priority desc, then sequence
  // asc). Returns false when none is ready/eligible.
  bool pop_ready(TimeMs now_ms, const std::function<bool(const CrawlTask&)>& eligible,
                 CrawlTask* out);
  // Removes all tasks matching predicate and returns them in queue order.
  std::vector<CrawlTask> extract_if(const std::function<bool(const CrawlTask&)>& predicate);
  std::size_t size() const { return tasks_.size(); }
  bool empty() const { return tasks_.empty(); }
  void clear() { tasks_.clear(); }
  const std::vector<CrawlTask>& tasks() const { return tasks_; }
  void replace_all(std::vector<CrawlTask> tasks);
  // Minimum earliest_ms among queued tasks, or 0 when empty.
  TimeMs next_ready_ms() const;
  void sort_for_checkpoint();

 private:
  std::vector<CrawlTask> tasks_;
};

}  // namespace qwan::scrape
