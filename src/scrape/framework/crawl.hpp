#pragma once

// Source-agnostic crawler engine and async runner.
//
// CrawlerEngine is a deterministic state machine: callers drive it with
// poll_dispatch(now) / complete_task(task, response, now). CrawlerRunner is a
// ready-made event loop over an asynchronous FetchClient that honors global
// concurrency, per-host concurrency/rate limits, retries, robots.txt, limits,
// checkpointing, and cancellation.
//
// The engine never fetches or parses network data itself. A30 supplies the
// FetchClient and optional HtmlLinkParser; A31 supplies a DocumentSink.

#include "adapters.hpp"
#include "checkpoint.hpp"
#include "clock.hpp"
#include "config.hpp"
#include "fetch.hpp"
#include "frontier.hpp"
#include "json.hpp"
#include "scope.hpp"
#include "stats.hpp"
#include "types.hpp"
#include "url.hpp"

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace qwan::scrape {

class CrawlerEngine {
 public:
  CrawlerEngine(CrawlerConfig config, Clock& clock, Rng& rng);
  ~CrawlerEngine();
  CrawlerEngine(const CrawlerEngine&) = delete;
  CrawlerEngine& operator=(const CrawlerEngine&) = delete;

  void set_config(CrawlerConfig config);
  const CrawlerConfig& config() const;
  Clock& clock() const;
  Rng& rng() const;

  void set_global_scope(ScopeRules rules);
  const ScopeRules& global_scope() const;
  void set_url_normalize_options(const UrlNormalizeOptions& options);
  const UrlNormalizeOptions& url_normalize_options() const;

  void set_services(AdapterServices services);
  void set_html_parser(HtmlLinkParser* parser);
  void add_observer(CrawlObserver* observer);
  void remove_observer(CrawlObserver* observer);
  EventBus& events();
  void set_document_sink(DocumentSink* sink);
  DocumentSink* document_sink() const;

  // Source configuration. Sources must be added before start(). Each source
  // gets its own adapter instance, adapter cursor, and scope; the global scope
  // is applied in addition to the source scope.
  bool add_source(const std::string& id, std::unique_ptr<SourceAdapter> adapter,
                  const ScopeRules& scope, std::string* error = nullptr);
  // JSON shape: {"id": "...", "kind": "sitemap", "enabled": true,
  //               "config": {...}, "scope": {...}}
  bool add_source_json(const json::Value& source, const AdapterRegistry& registry,
                       std::string* error = nullptr);
  // JSON shape: [source, ...] or {"sources": [source, ...]}.
  bool add_sources_json(const json::Value& sources, const AdapterRegistry& registry,
                        std::string* error = nullptr);
  std::vector<std::string> source_ids() const;

  // Starts seeding sources. Safe to call once; restored checkpoints should be
  // loaded with load_checkpoint() before start() (or fall back to
  // restore_checkpoint()).
  bool start(std::string* error = nullptr);
  bool started() const;
  // True when there is no queued/in-flight work left or a limit stopped
  // further dispatch.
  bool done() const;
  bool limit_reached() const;
  bool cancelled() const;
  void cancel();
  CancellationToken cancel_token() const;

  // --- deterministic state machine API -------------------------------------
  // Returns tasks ready to fetch now, respecting concurrency, per-host rate
  // limits, robots state, and limits. Tasks are marked in-flight internally.
  std::vector<CrawlTask> poll_dispatch(TimeMs now_ms);
  // Feeds a fetch result back for a previously dispatched task.
  void complete_task(const CrawlTask& task, FetchResponse response, TimeMs now_ms);
  FetchRequest make_fetch_request(const CrawlTask& task) const;
  // Earliest timestamp at which some queued task could become dispatchable
  // (clamped to >= now). Returns now when nothing is queued.
  TimeMs next_wake_ms() const;
  // Finalizes stats/events exactly once after a run ends.
  void finalize(TimeMs now_ms);

  // --- checkpoints ---------------------------------------------------------
  CrawlCheckpoint snapshot(TimeMs now_ms) const;
  bool restore_checkpoint(const CrawlCheckpoint& checkpoint, std::string* error = nullptr);
  bool save_checkpoint(const std::string& path, std::string* error = nullptr);
  bool load_checkpoint(const std::string& path, std::string* error = nullptr);

  // --- observability/state accessors ---------------------------------------
  const CrawlStats& stats() const;
  json::Value stats_json() const;
  const SeenStore& seen() const;
  std::size_t frontier_size() const;
  std::size_t in_flight_count() const;
  const Frontier& frontier() const;

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

struct CrawlerRunOptions {
  TimeMs poll_interval_ms = 5;     // wait slice while futures are pending
  bool checkpoint_on_finish = true;  // save final checkpoint when configured
  bool drain_on_cancel = true;     // wait for in-flight futures after cancel
};

struct CrawlerRunResult {
  bool completed = false;          // finished normally (not cancelled)
  bool cancelled = false;          // external or engine cancellation
  bool limited = false;            // stopped early due to max_requests/max_documents
  std::string error;               // non-empty on fatal setup/checkpoint error
  CrawlStats stats;
};

class CrawlerRunner {
 public:
  CrawlerRunner(CrawlerEngine& engine, FetchClient& fetcher, Clock& clock,
                Sleeper& sleeper);

  // Drives the engine until completion, cancellation, or limit. The external
  // token may be cancelled from another thread (e.g. signal handler/UI).
  CrawlerRunResult run(const CancellationToken& external = CancellationToken(),
                       const CrawlerRunOptions& options = CrawlerRunOptions());

 private:
  CrawlerEngine& engine_;
  FetchClient& fetcher_;
  Clock& clock_;
  Sleeper& sleeper_;
};

}  // namespace qwan::scrape
