#pragma once

// Crawler configuration knobs (user-configured, source-agnostic) with JSON
// load/save and validation. No source-specific defaults live here.

#include "clock.hpp"
#include "json.hpp"
#include "types.hpp"

#include <string>
#include <vector>

namespace qwan::scrape {

enum class RobotsFailureMode {
  Allow,     // proceed without rules when robots.txt is unreachable/5xx/invalid
  Disallow,  // assume disallow-all when robots.txt is unreachable/5xx/invalid
};

struct RetryPolicy {
  int max_attempts = 3;               // total attempts including the first
  TimeMs base_delay_ms = 500;
  TimeMs max_delay_ms = 30000;
  double multiplier = 2.0;
  double jitter = 0.2;                // +/- fraction of computed delay
  bool honor_retry_after = true;
  bool retry_transport_errors = true;
  std::vector<int> retry_statuses = {429, 500, 502, 503, 504};

  bool is_retryable_status(int status) const;
  // attempt = number of failed attempts so far (>= 1). Returns a delay >= 0.
  TimeMs delay_ms(int attempt, TimeMs retry_after_ms, Rng& rng) const;
};

struct RateLimitConfig {
  int max_concurrency = 4;
  int max_host_concurrency = 1;
  TimeMs default_host_delay_ms = 0;
  TimeMs max_host_delay_ms = 60000;
  bool respect_crawl_delay = true;
  bool robots_enabled = true;
  std::string user_agent = "qwan-crawler/1.0";
  TimeMs robots_ttl_ms = 3600000;
  RobotsFailureMode robots_failure_mode = RobotsFailureMode::Disallow;
};

struct CrawlLimits {
  std::uint64_t max_requests = 0;         // 0 = unlimited (includes robots)
  std::uint64_t max_documents = 0;        // 0 = unlimited
  std::uint64_t max_queue = 0;            // 0 = unlimited
  std::uint64_t max_requests_per_host = 0;  // 0 = unlimited
  int max_depth = -1;                     // -1 = unlimited; seeds are 0
};

struct CheckpointConfig {
  bool enabled = true;
  std::string path;                 // empty disables file persistence
  TimeMs interval_ms = 30000;       // periodic save interval; 0 = only on events
  std::uint64_t every_results = 0;  // save every N completed results; 0 = off
  bool save_on_cancel = true;
  bool save_on_complete = true;
};

struct CrawlerConfig {
  RateLimitConfig rate;
  RetryPolicy retry;
  CrawlLimits limits;
  CheckpointConfig checkpoint;
  bool follow_redirects = true;
  int max_redirects = 5;
  int timeout_ms = 15000;
  std::uint64_t rng_seed = 42;

  bool validate(std::string* error = nullptr) const;
};

bool crawler_config_from_json(const json::Value& value, CrawlerConfig* out,
                              std::string* error = nullptr);
json::Value crawler_config_to_json(const CrawlerConfig& config);

const char* robots_failure_mode_name(RobotsFailureMode mode);
bool parse_robots_failure_mode(const std::string& text, RobotsFailureMode* out);

}  // namespace qwan::scrape
