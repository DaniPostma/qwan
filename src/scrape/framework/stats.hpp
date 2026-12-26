#pragma once

// Observability: structured crawl events, pluggable observer hooks, and a
// JSON-serializable stats snapshot.

#include "json.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

struct CrawlEvent {
  std::string type;
  TimeMs time_ms = 0;
  std::string source_id;
  std::string url;
  std::uint64_t task_id = 0;
  int status_code = 0;
  int attempt = 0;
  std::string message;
};

struct SourceStats {
  std::uint64_t requests = 0;
  std::uint64_t responses = 0;
  std::uint64_t documents = 0;
  std::uint64_t errors = 0;
  std::uint64_t filtered = 0;
  std::uint64_t deduped = 0;
};

struct CrawlStats {
  std::uint64_t sources = 0;
  std::uint64_t urls_seen = 0;
  std::uint64_t urls_queued = 0;
  std::uint64_t urls_filtered = 0;
  std::uint64_t urls_deduped = 0;
  std::uint64_t robots_requests = 0;
  std::uint64_t robots_disallowed = 0;
  std::uint64_t tasks_dispatched = 0;
  std::uint64_t requests = 0;
  std::uint64_t responses = 0;
  std::uint64_t transport_errors = 0;
  std::uint64_t http_errors = 0;
  std::uint64_t retries = 0;
  std::uint64_t redirects = 0;
  std::uint64_t documents_emitted = 0;
  std::uint64_t bytes_received = 0;
  std::uint64_t tasks_failed = 0;
  std::uint64_t tasks_skipped = 0;
  std::uint64_t queue_dropped = 0;
  std::uint64_t checkpoints_saved = 0;
  std::uint64_t checkpoint_failures = 0;
  std::uint64_t cancellations = 0;
  std::uint64_t sink_errors = 0;
  TimeMs started_at_ms = 0;
  TimeMs finished_at_ms = 0;
  bool finished = false;
  std::map<int, std::uint64_t> status_counts;
  std::map<std::string, SourceStats> per_source;

  json::Value to_json() const;
  json::Value to_json(bool include_sources) const;
};

class CrawlObserver {
 public:
  virtual ~CrawlObserver() = default;
  virtual void on_event(const CrawlEvent& event) { (void)event; }
  virtual void on_stats(const CrawlStats& stats) { (void)stats; }
};

class EventBus {
 public:
  void add_observer(CrawlObserver* observer);
  void remove_observer(CrawlObserver* observer);
  void clear_observers() { observers_.clear(); }
  void emit(const CrawlEvent& event);
  void notify_stats(const CrawlStats& stats);
  std::size_t observer_count() const { return observers_.size(); }

 private:
  std::vector<CrawlObserver*> observers_;
};

// Observer that records the latest stats snapshot and per-event-type counts.
// Useful as a default hook for logging/UI clients that only need summaries.
class StatsCollector : public CrawlObserver {
 public:
  void on_event(const CrawlEvent& event) override {
    ++event_counts[event.type];
  }
  void on_stats(const CrawlStats& stats) override { latest_ = stats; }
  const CrawlStats& latest() const { return latest_; }
  std::uint64_t count(const std::string& type) const {
    auto it = event_counts.find(type);
    return it == event_counts.end() ? 0 : it->second;
  }
  const std::map<std::string, std::uint64_t>& event_counts() const {
    return event_counts;
  }

 private:
  CrawlStats latest_;
  std::map<std::string, std::uint64_t> event_counts;
};

}  // namespace qwan::scrape
