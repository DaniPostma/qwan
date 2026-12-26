#include "crawl.hpp"

#include "robots.hpp"

#include <algorithm>
#include <chrono>
#include <exception>
#include <future>
#include <map>
#include <set>
#include <utility>

namespace qwan::scrape {
namespace {

void sort_pending(std::vector<CrawlTask>& pending) {
  std::sort(pending.begin(), pending.end(), [](const CrawlTask& a, const CrawlTask& b) {
    if (a.earliest_ms != b.earliest_ms) return a.earliest_ms < b.earliest_ms;
    if (a.priority != b.priority) return a.priority > b.priority;
    if (a.sequence != b.sequence) return a.sequence < b.sequence;
    return a.url < b.url;
  });
}

TimeMs parse_retry_after_header(const std::string& value) {
  std::string t = trim_copy(value);
  if (t.empty()) return -1;
  // delta-seconds form; HTTP-date form is not interpreted by the framework.
  for (char c : t) {
    if (c < '0' || c > '9') return -1;
  }
  try {
    long long seconds = std::stoll(t);
    if (seconds < 0) return -1;
    if (seconds > 86400) seconds = 86400;
    return static_cast<TimeMs>(seconds * 1000);
  } catch (...) {
    return -1;
  }
}

}  // namespace

struct CrawlerEngine::Impl {
  struct SourceEntry {
    std::string id;
    std::string kind;
    std::unique_ptr<SourceAdapter> adapter;
    ScopeRules scope;
    ScopeMatcher matcher;
  };

  Impl(CrawlerConfig cfg, Clock& clk, Rng& rng_ref)
      : config_(std::move(cfg)), clock_(clk), rng_(rng_ref) {
    global_scope_.restrict_to_seed_hosts = false;
    global_matcher_.configure(global_scope_);
    scheduler_.configure(config_.rate);
  }

  CrawlerConfig config_;
  Clock& clock_;
  Rng& rng_;
  EventBus bus_;
  DocumentSink* sink_ = nullptr;
  AdapterServices services_;
  ScopeRules global_scope_;
  ScopeMatcher global_matcher_;
  UrlNormalizeOptions url_options_;
  std::map<std::string, SourceEntry> sources_;
  Frontier frontier_;
  SeenStore seen_;
  HostScheduler scheduler_;
  RobotsCache robots_cache_;
  std::map<std::uint64_t, CrawlTask> in_flight_;
  std::set<std::string> robots_in_flight_hosts_;
  std::set<std::string> global_seed_hosts_;
  CrawlStats stats_;
  std::uint64_t next_task_id_ = 1;
  std::uint64_t next_sequence_ = 1;
  bool started_ = false;
  bool finished_ = false;
  bool stop_dispatch_ = false;
  CancellationSource cancellation_;

  SourceEntry* find_source(const std::string& id) {
    auto it = sources_.find(id);
    return it == sources_.end() ? nullptr : &it->second;
  }
  const SourceEntry* find_source(const std::string& id) const {
    auto it = sources_.find(id);
    return it == sources_.end() ? nullptr : &it->second;
  }

  void emit(const std::string& type, TimeMs now, const std::string& source_id,
            const std::string& url, std::uint64_t task_id = 0, int status = 0,
            int attempt = 0, const std::string& message = std::string()) {
    CrawlEvent ev;
    ev.type = type;
    ev.time_ms = now;
    ev.source_id = source_id;
    ev.url = url;
    ev.task_id = task_id;
    ev.status_code = status;
    ev.attempt = attempt;
    ev.message = message;
    bus_.emit(ev);
  }

  void configure_global_matcher() {
    ScopeRules effective = global_scope_;
    if (effective.restrict_to_seed_hosts && effective.seed_hosts.empty()) {
      effective.seed_hosts.assign(global_seed_hosts_.begin(), global_seed_hosts_.end());
    }
    global_matcher_.configure(std::move(effective));
  }

  // Resets stale robots state based on TTL. Never creates a host entry.
  void ensure_robots_fresh(const std::string& host, TimeMs now) {
    if (!config_.rate.robots_enabled || host.empty()) return;
    auto it = scheduler_.states().find(host);
    if (it == scheduler_.states().end()) return;
    HostState& hs = it->second;
    if (!hs.robots_loaded) return;
    if (config_.rate.robots_ttl_ms > 0 && now >= hs.robots_loaded_at_ms &&
        now - hs.robots_loaded_at_ms > config_.rate.robots_ttl_ms) {
      if (!hs.robots_origin.empty()) robots_cache_.erase(hs.robots_origin);
      scheduler_.reset_robots(host);
    }
  }

  void refresh_all_robots(TimeMs now) {
    if (!config_.rate.robots_enabled) return;
    for (auto& kv : scheduler_.states()) {
      HostState& hs = kv.second;
      if (!hs.robots_loaded) continue;
      if (config_.rate.robots_ttl_ms > 0 && now >= hs.robots_loaded_at_ms &&
          now - hs.robots_loaded_at_ms > config_.rate.robots_ttl_ms) {
        if (!hs.robots_origin.empty()) robots_cache_.erase(hs.robots_origin);
        scheduler_.reset_robots(kv.first);
      }
    }
  }

  bool host_robots_ready(const std::string& host) const {
    if (!config_.rate.robots_enabled) return true;
    const HostState* hs = scheduler_.find(host);
    return hs != nullptr && hs->robots_loaded;
  }

  bool robots_allow(const std::string& host, const std::string& url, std::string* reason) const {
    if (!config_.rate.robots_enabled) return true;
    const HostState* hs = scheduler_.find(host);
    if (!hs || !hs->robots_loaded) return false;
    if (hs->robots_disallow_all) {
      if (reason) *reason = "robots-failure-disallow";
      return false;
    }
    ParsedUrl parsed;
    if (!parse_url(url, &parsed, nullptr)) return false;
    const RobotsCacheEntry* entry =
        robots_cache_.get(hs->robots_origin, clock_.now_ms(), 0);
    if (!entry) return true;
    std::string matched;
    bool allowed = entry->robots.can_fetch(config_.rate.user_agent,
                                           url_path_query(parsed));
    if (!allowed && reason) {
      // Find the most specific disallow rule for diagnostics.
      for (const auto& group : entry->robots.groups) {
        for (const auto& rule : group.rules) {
          if (!rule.allow && robots_pattern_matches(rule.pattern, url_path_query(parsed))) {
            *reason = "robots-disallow:" + rule.pattern;
            return false;
          }
        }
      }
      *reason = "robots-disallow";
    }
    (void)matched;
    return allowed;
  }

  void mark_filtered(const std::string& url, const std::string& source_id, int depth,
                     const std::string& reason, TimeMs now) {
    if (seen_.insert_new(url, UrlState::Skipped, depth, now)) {
      ++stats_.urls_seen;
    } else {
      seen_.set_state(url, UrlState::Skipped, now, 0, reason);
    }
    if (SeenEntry* e = seen_.find_mutable(url)) e->reason = reason;
    ++stats_.urls_filtered;
    if (!source_id.empty()) ++stats_.per_source[source_id].filtered;
    emit("url_filtered", now, source_id, url, 0, 0, 0, reason);
  }

  ScopeDecision check_scope(const std::string& source_id, const std::string& url,
                            int depth, bool is_redirect) const {
    ScopeDecision g = global_matcher_.check(url, depth);
    if (!g.allowed) {
      bool allow_offsite = is_redirect && (global_scope_.allow_offsite_redirects ||
                                           (find_source(source_id) &&
                                            find_source(source_id)->scope.allow_offsite_redirects));
      if (!(allow_offsite && g.reason == "host-disallowed")) return g;
    }
    const SourceEntry* src = find_source(source_id);
    if (src) {
      ScopeDecision s = src->matcher.check(url, depth);
      if (!s.allowed) {
        bool allow_offsite = is_redirect && (src->scope.allow_offsite_redirects ||
                                             global_scope_.allow_offsite_redirects);
        if (!(allow_offsite && s.reason == "host-disallowed")) return s;
      }
    }
    return ScopeDecision{};
  }

  // Enqueues a canonical URL after dedup/scope/robots/queue-limit checks.
  bool enqueue_url(const std::string& source_id, const std::string& canonical,
                   TaskKind kind, int depth, int priority, const std::string& parent,
                   TimeMs now, bool is_redirect, int redirects, int attempt) {
    if (canonical.empty()) return false;
    if (seen_.contains(canonical)) {
      ++stats_.urls_deduped;
      if (!source_id.empty()) ++stats_.per_source[source_id].deduped;
      return false;
    }
    if (config_.limits.max_depth >= 0 && depth > config_.limits.max_depth) {
      mark_filtered(canonical, source_id, depth, "max-depth", now);
      return false;
    }
    if (!find_source(source_id)) {
      mark_filtered(canonical, source_id, depth, "unknown-source", now);
      return false;
    }
    ScopeDecision decision = check_scope(source_id, canonical, depth, is_redirect);
    if (!decision.allowed) {
      mark_filtered(canonical, source_id, depth, decision.reason, now);
      return false;
    }
    std::string host = url_host_key(canonical);
    if (host.empty()) {
      mark_filtered(canonical, source_id, depth, "invalid-url", now);
      return false;
    }
    ensure_robots_fresh(host, now);
    if (config_.rate.robots_enabled) {
      const HostState* hs = scheduler_.find(host);
      if (hs && hs->robots_loaded) {
        std::string reason;
        if (!robots_allow(host, canonical, &reason)) {
          if (seen_.insert_new(canonical, UrlState::Skipped, depth, now)) {
            ++stats_.urls_seen;
          }
          if (SeenEntry* e = seen_.find_mutable(canonical)) e->reason = reason;
          ++stats_.robots_disallowed;
          ++stats_.tasks_skipped;
          emit("robots_disallowed", now, source_id, canonical, 0, 0, 0, reason);
          return false;
        }
      }
    }
    if (config_.limits.max_queue > 0 && frontier_.size() >= config_.limits.max_queue) {
      ++stats_.queue_dropped;
      emit("queue_dropped", now, source_id, canonical, 0, 0, 0, "max-queue");
      return false;
    }
    if (!seen_.insert_new(canonical, UrlState::Queued, depth, now)) {
      ++stats_.urls_deduped;
      if (!source_id.empty()) ++stats_.per_source[source_id].deduped;
      return false;
    }
    ++stats_.urls_seen;
    CrawlTask task;
    task.id = next_task_id_++;
    task.sequence = next_sequence_++;
    task.url = canonical;
    task.source_id = source_id;
    task.kind = kind;
    task.depth = depth;
    task.priority = priority;
    task.attempt = attempt;
    task.redirects = redirects;
    task.earliest_ms = now;
    task.parent_url = parent;
    frontier_.push(task);
    ++stats_.urls_queued;
    emit("task_enqueued", now, source_id, canonical, task.id, 0, attempt,
         is_redirect ? "redirect" : "");
    return true;
  }

  void seed_sources(TimeMs now) {
    for (auto& kv : sources_) {
      SourceEntry& src = kv.second;
      if (!src.adapter) continue;
      std::vector<AdapterSeed> seeds;
      try {
        seeds = src.adapter->seeds();
      } catch (const std::exception& e) {
        emit("adapter_error", now, src.id, "", 0, 0, 0,
             std::string("seeds() failed: ") + e.what());
        continue;
      } catch (...) {
        emit("adapter_error", now, src.id, "", 0, 0, 0, "seeds() failed");
        continue;
      }
      for (const auto& seed : seeds) {
        std::string err;
        std::string canonical = normalize_url(seed.url, url_options_, &err);
        if (canonical.empty()) {
          ++stats_.urls_filtered;
          ++stats_.per_source[src.id].filtered;
          emit("url_filtered", now, src.id, seed.url, 0, 0, 0,
               "invalid-seed:" + err);
          continue;
        }
        TaskKind kind = seed.kind;
        enqueue_url(src.id, canonical, kind, seed.depth, seed.priority, std::string(),
                    now, false, 0, 0);
      }
    }
  }

  void skip_task(const CrawlTask& task, TimeMs now, const std::string& reason,
                 int status = 0) {
    seen_.set_state(task.url, UrlState::Skipped, now, status, reason);
    ++stats_.tasks_skipped;
    emit("task_skipped", now, task.source_id, task.url, task.id, status,
         task.attempt, reason);
  }

  void fail_task(const CrawlTask& task, TimeMs now, int status,
                 const std::string& reason) {
    seen_.set_state(task.url, UrlState::Failed, now, status, reason);
    ++stats_.tasks_failed;
    if (!task.source_id.empty()) ++stats_.per_source[task.source_id].errors;
    emit("task_failed", now, task.source_id, task.url, task.id, status,
         task.attempt, reason);
  }

  bool schedule_retry(const CrawlTask& task, TimeMs delay_ms, TimeMs now,
                      const std::string& reason) {
    CrawlTask retry = task;
    retry.attempt = task.attempt + 1;
    retry.earliest_ms = now + (delay_ms > 0 ? delay_ms : 0);
    frontier_.push(retry);
    seen_.set_state(task.url, UrlState::Retry, now, 0, reason);
    ++stats_.retries;
    emit("task_retry", now, task.source_id, task.url, task.id, 0, retry.attempt,
         reason);
    return true;
  }

  TimeMs retry_delay(const CrawlTask& task, const FetchResponse& response) {
    TimeMs retry_after = response.retry_after_ms;
    if (retry_after < 0) {
      std::string header = response.header("retry-after");
      if (!header.empty()) retry_after = parse_retry_after_header(header);
    }
    int attempt_made = task.attempt + 1;
    return config_.retry.delay_ms(attempt_made, retry_after, rng_);
  }

  void install_empty_robots(const std::string& host, const std::string& origin,
                            TimeMs now) {
    RobotsTxt empty;
    robots_cache_.put(origin, empty, now);
    scheduler_.set_robots(host, origin, false, 0, now);
  }

  void handle_robots_result(const CrawlTask& task, FetchResponse& response, TimeMs now) {
    std::string host = url_host_key(task.url);
    ParsedUrl parsed;
    std::string origin = parse_url(task.url, &parsed, nullptr) ? url_origin(parsed)
                                                               : std::string();
    if (origin.empty()) origin = task.url;
    robots_in_flight_hosts_.erase(host);

    if (response.cancelled) {
      scheduler_.reset_robots(host);
      return;
    }
    if (response.ok) {
      ++stats_.responses;
      ++stats_.status_counts[response.status_code];
      stats_.bytes_received += response.body.size();
    } else {
      ++stats_.transport_errors;
    }
    int status = response.status_code;
    bool success = response.ok && status >= 200 && status < 300;
    bool allow_all_4xx = response.ok && status >= 400 && status < 500 && status != 429;
    if (success) {
      RobotsTxt robots = parse_robots_txt(response.body);
      robots_cache_.put(origin, robots, now);
      TimeMs delay = config_.rate.respect_crawl_delay
                         ? robots.crawl_delay_for(config_.rate.user_agent)
                         : 0;
      scheduler_.set_robots(host, origin, false, delay, now);
      emit("robots_fetched", now, task.source_id, task.url, task.id, status, 0,
           "parsed sitemaps=" + std::to_string(robots.sitemaps.size()));
      return;
    }
    if (allow_all_4xx) {
      install_empty_robots(host, origin, now);
      emit("robots_fetched", now, task.source_id, task.url, task.id, status, 0,
           "unavailable-allow-all");
      return;
    }
    if (config_.rate.robots_failure_mode == RobotsFailureMode::Allow) {
      install_empty_robots(host, origin, now);
      emit("robots_fetched", now, task.source_id, task.url, task.id, status, 0,
           "failure-mode-allow");
    } else {
      robots_cache_.erase(origin);
      scheduler_.set_robots(host, origin, true, 0, now);
      emit("robots_fetched", now, task.source_id, task.url, task.id, status, 0,
           "failure-mode-disallow");
    }
  }

  void emit_document(const CrawlTask& task, FetchResponse& response, TimeMs now) {
    if (!sink_) return;
    if (config_.limits.max_documents > 0 &&
        stats_.documents_emitted >= config_.limits.max_documents) {
      stop_dispatch_ = true;
      seen_.set_state(task.url, UrlState::Skipped, now, response.status_code,
                      "max-documents");
      ++stats_.tasks_skipped;
      emit("task_skipped", now, task.source_id, task.url, task.id,
           response.status_code, task.attempt, "max-documents");
      return;
    }
    FetchedDocument doc;
    doc.task_id = task.id;
    doc.source_id = task.source_id;
    doc.requested_url = task.url;
    doc.url = response.final_url.empty() ? task.url : response.final_url;
    doc.content_type = response.content_type();
    doc.status_code = response.status_code;
    doc.depth = task.depth;
    doc.fetched_at_ms = now;
    doc.headers = response.headers;
    doc.content_hash = stable_hash_hex(response.body);
    doc.body = std::move(response.body);
    try {
      sink_->on_document(std::move(doc));
      ++stats_.documents_emitted;
      ++stats_.per_source[task.source_id].documents;
      emit("document_emitted", now, task.source_id, task.url, task.id,
           response.status_code, 0, "");
      if (config_.limits.max_documents > 0 &&
          stats_.documents_emitted >= config_.limits.max_documents) {
        stop_dispatch_ = true;
      }
    } catch (const std::exception& e) {
      ++stats_.sink_errors;
      ++stats_.per_source[task.source_id].errors;
      emit("sink_error", now, task.source_id, task.url, task.id,
           response.status_code, 0, e.what());
      try {
        sink_->on_error(e.what(), task.source_id, task.url);
      } catch (...) {
      }
    } catch (...) {
      ++stats_.sink_errors;
      ++stats_.per_source[task.source_id].errors;
      emit("sink_error", now, task.source_id, task.url, task.id,
           response.status_code, 0, "sink exception");
      try {
        sink_->on_error("sink exception", task.source_id, task.url);
      } catch (...) {
      }
    }
  }

  bool finish_redirect(const CrawlTask& task, FetchResponse& response, TimeMs now) {
    std::string location = trim_copy(response.header("location"));
    if (location.empty()) {
      fail_task(task, now, response.status_code, "redirect-without-location");
      return true;
    }
    ++stats_.redirects;
    if (task.redirects >= config_.max_redirects) {
      fail_task(task, now, response.status_code, "too-many-redirects");
      return true;
    }
    std::string base = response.final_url.empty() ? task.url : response.final_url;
    std::string err;
    std::string target = resolve_url(base, location, url_options_, &err);
    if (target.empty()) {
      fail_task(task, now, response.status_code, "redirect-resolve-failed:" + err);
      return true;
    }
    if (target == task.url) {
      fail_task(task, now, response.status_code, "redirect-loop");
      return true;
    }
    bool added = enqueue_url(task.source_id, target, task.kind, task.depth,
                             task.priority, task.url, now, true,
                             task.redirects + 1, 0);
    seen_.set_state(task.url, UrlState::Done, now, response.status_code, "redirect");
    emit("task_completed", now, task.source_id, task.url, task.id,
         response.status_code, task.attempt,
         added ? ("redirect->" + target) : "redirect-not-queued");
    return true;
  }

  void handle_page_result(const CrawlTask& task, FetchResponse& response, TimeMs now) {
    ++stats_.responses;
    ++stats_.status_counts[response.status_code];
    stats_.bytes_received += response.body.size();
    if (response.redirect_count > 0) {
      stats_.redirects += static_cast<std::uint64_t>(response.redirect_count);
    }
    SourceStats& source_stats = stats_.per_source[task.source_id];
    ++source_stats.responses;

    int status = response.status_code;
    if (status >= 300 && status < 400 && config_.follow_redirects) {
      finish_redirect(task, response, now);
      return;
    }
    if (status >= 300 && status < 400) {
      if (status == 304) {
        fail_task(task, now, status, "http-304");
      } else {
        fail_task(task, now, status, "redirect-not-followed");
      }
      ++stats_.http_errors;
      return;
    }
    if (status < 200 || status >= 300) {
      bool retryable = config_.retry.is_retryable_status(status);
      if (retryable && (task.attempt + 1) < config_.retry.max_attempts) {
        TimeMs delay = retry_delay(task, response);
        schedule_retry(task, delay, now, "http-" + std::to_string(status));
        return;
      }
      ++stats_.http_errors;
      fail_task(task, now, status, "http-" + std::to_string(status));
      return;
    }

    // Validate final URL scope when the fetch client followed redirects.
    std::string final_url = response.final_url;
    if (!final_url.empty()) {
      std::string nerr;
      std::string canonical_final = normalize_url(final_url, url_options_, &nerr);
      if (!canonical_final.empty()) {
        response.final_url = canonical_final;
        if (canonical_final != task.url) {
          ScopeDecision d = check_scope(task.source_id, canonical_final, task.depth, true);
          if (!d.allowed) {
            seen_.set_state(task.url, UrlState::Skipped, now, status,
                            "final-url-filtered:" + d.reason);
            ++stats_.tasks_skipped;
            ++stats_.urls_filtered;
            ++source_stats.filtered;
            emit("url_filtered", now, task.source_id, canonical_final, task.id,
                 status, 0, d.reason);
            return;
          }
        }
      }
    }

    SourceEntry* source = find_source(task.source_id);
    AdapterOutput output;
    std::string adapter_error;
    if (source && source->adapter) {
      try {
        source->adapter->on_response(response, task, &output, &adapter_error);
      } catch (const std::exception& e) {
        adapter_error = std::string("adapter exception: ") + e.what();
      } catch (...) {
        adapter_error = "adapter exception";
      }
    } else {
      adapter_error = "unknown source";
    }
    if (!adapter_error.empty()) {
      emit("adapter_error", now, task.source_id, task.url, task.id, status,
           task.attempt, adapter_error);
      if (!source || !source->adapter || !source->adapter->is_document_kind(task.kind)) {
        ++source_stats.errors;
        fail_task(task, now, status, adapter_error);
        return;
      }
    }

    bool is_document = source && source->adapter &&
                       source->adapter->is_document_kind(task.kind);
    bool document_limit_stopped = false;
    if (is_document && sink_) {
      emit_document(task, response, now);
      const SeenEntry* current = seen_.find(task.url);
      if (current && current->state == UrlState::Skipped &&
          current->reason == "max-documents") {
        return;
      }
      if (stop_dispatch_) document_limit_stopped = true;
    }

    if (!document_limit_stopped) {
      const std::string base = response.final_url.empty() ? task.url : response.final_url;
      for (const auto& link : output.links) {
        if (link.url.empty()) continue;
        std::string err;
        std::string resolved = resolve_url(base, link.url, url_options_, &err);
        if (resolved.empty()) {
          ++stats_.urls_filtered;
          ++source_stats.filtered;
          emit("url_filtered", now, task.source_id, link.url, task.id, status, 0,
               "invalid-link:" + err);
          continue;
        }
        enqueue_url(task.source_id, resolved, link.kind, task.depth + 1,
                    link.priority, task.url, now, false, 0, 0);
      }
    }

    seen_.set_state(task.url, UrlState::Done, now, status, std::string());
    emit("task_completed", now, task.source_id, task.url, task.id, status,
         task.attempt, "");
  }
};

CrawlerEngine::CrawlerEngine(CrawlerConfig config, Clock& clock, Rng& rng)
    : impl_(new Impl(std::move(config), clock, rng)) {}

CrawlerEngine::~CrawlerEngine() = default;

void CrawlerEngine::set_config(CrawlerConfig config) {
  impl_->config_ = std::move(config);
  impl_->scheduler_.configure(impl_->config_.rate);
}

const CrawlerConfig& CrawlerEngine::config() const { return impl_->config_; }
Clock& CrawlerEngine::clock() const { return impl_->clock_; }
Rng& CrawlerEngine::rng() const { return impl_->rng_; }

void CrawlerEngine::set_global_scope(ScopeRules rules) {
  impl_->global_scope_ = std::move(rules);
  impl_->url_options_.strip_trailing_slash = impl_->global_scope_.strip_trailing_slash != 0;
  impl_->configure_global_matcher();
}

const ScopeRules& CrawlerEngine::global_scope() const { return impl_->global_scope_; }

void CrawlerEngine::set_url_normalize_options(const UrlNormalizeOptions& options) {
  impl_->url_options_ = options;
}

const UrlNormalizeOptions& CrawlerEngine::url_normalize_options() const {
  return impl_->url_options_;
}

void CrawlerEngine::set_services(AdapterServices services) {
  impl_->services_ = services;
  for (auto& kv : impl_->sources_) {
    if (kv.second.adapter) kv.second.adapter->bind_services(services);
  }
}

void CrawlerEngine::set_html_parser(HtmlLinkParser* parser) {
  impl_->services_.html_parser = parser;
  for (auto& kv : impl_->sources_) {
    if (kv.second.adapter) kv.second.adapter->bind_services(impl_->services_);
  }
}

void CrawlerEngine::add_observer(CrawlObserver* observer) {
  impl_->bus_.add_observer(observer);
}

void CrawlerEngine::remove_observer(CrawlObserver* observer) {
  impl_->bus_.remove_observer(observer);
}

EventBus& CrawlerEngine::events() { return impl_->bus_; }

void CrawlerEngine::set_document_sink(DocumentSink* sink) { impl_->sink_ = sink; }
DocumentSink* CrawlerEngine::document_sink() const { return impl_->sink_; }

bool CrawlerEngine::add_source(const std::string& id, std::unique_ptr<SourceAdapter> adapter,
                               const ScopeRules& scope, std::string* error) {
  if (impl_->started_) {
    if (error) *error = "cannot add sources after start";
    return false;
  }
  if (id.empty()) {
    if (error) *error = "source id must not be empty";
    return false;
  }
  if (impl_->sources_.find(id) != impl_->sources_.end()) {
    if (error) *error = "duplicate source id: " + id;
    return false;
  }
  if (!adapter) {
    if (error) *error = "source adapter is null for '" + id + "'";
    return false;
  }
  adapter->bind_services(impl_->services_);
  std::vector<AdapterSeed> seeds;
  try {
    seeds = adapter->seeds();
  } catch (const std::exception& e) {
    if (error) *error = std::string("adapter seeds() failed: ") + e.what();
    return false;
  } catch (...) {
    if (error) *error = "adapter seeds() failed";
    return false;
  }
  std::set<std::string> seed_hosts;
  for (const auto& seed : seeds) {
    std::string nerr;
    std::string canonical = normalize_url(seed.url, impl_->url_options_, &nerr);
    if (canonical.empty()) continue;
    ParsedUrl parsed;
    if (parse_url(canonical, &parsed, nullptr)) {
      std::string host = url_host_key(parsed);
      if (!host.empty()) seed_hosts.insert(host);
    }
  }
  if (seed_hosts.empty()) {
    if (error) *error = "source '" + id + "' has no valid seed URLs";
    return false;
  }
  Impl::SourceEntry entry;
  entry.id = id;
  entry.kind = adapter->kind();
  entry.adapter = std::move(adapter);
  entry.scope = scope;
  for (const auto& host : seed_hosts) {
    if (std::find(entry.scope.seed_hosts.begin(), entry.scope.seed_hosts.end(), host) ==
        entry.scope.seed_hosts.end()) {
      entry.scope.seed_hosts.push_back(host);
    }
    impl_->global_seed_hosts_.insert(host);
  }
  entry.matcher.configure(entry.scope);
  impl_->sources_.emplace(id, std::move(entry));
  impl_->configure_global_matcher();
  return true;
}

bool CrawlerEngine::add_source_json(const json::Value& source,
                                    const AdapterRegistry& registry,
                                    std::string* error) {
  if (!source.is_object()) {
    if (error) *error = "source entry must be a JSON object";
    return false;
  }
  const json::Value* idv = source.find("id");
  const json::Value* kindv = source.find("kind");
  if (!idv || !idv->is_string() || idv->as_string().empty()) {
    if (error) *error = "source entry requires a non-empty string 'id'";
    return false;
  }
  if (!kindv || !kindv->is_string() || kindv->as_string().empty()) {
    if (error) *error = "source entry requires a non-empty string 'kind'";
    return false;
  }
  if (const json::Value* enabled = source.find("enabled")) {
    if (!enabled->is_bool()) {
      if (error) *error = "source 'enabled' must be a boolean";
      return false;
    }
    if (!enabled->as_bool()) return true;  // disabled source is skipped
  }
  json::Value config = json::Value::object();
  if (const json::Value* cv = source.find("config")) {
    if (!cv->is_object()) {
      if (error) *error = "source 'config' must be an object";
      return false;
    }
    config = *cv;
  }
  ScopeRules scope;
  scope.restrict_to_seed_hosts = true;
  if (const json::Value* sv = source.find("scope")) {
    if (!sv->is_object()) {
      if (error) *error = "source 'scope' must be an object";
      return false;
    }
    scope = scope_rules_from_json(*sv);
  }
  std::string err;
  std::unique_ptr<SourceAdapter> adapter =
      registry.create(kindv->as_string(), config, impl_->services_, &err);
  if (!adapter) {
    if (error) *error = err.empty() ? "failed to create source adapter" : err;
    return false;
  }
  return add_source(idv->as_string(), std::move(adapter), scope, error);
}

bool CrawlerEngine::add_sources_json(const json::Value& sources,
                                     const AdapterRegistry& registry,
                                     std::string* error) {
  const json::Value* arr = nullptr;
  if (sources.is_array()) {
    arr = &sources;
  } else if (sources.is_object()) {
    arr = sources.find("sources");
    if (!arr || !arr->is_array()) {
      if (error) *error = "config must contain a 'sources' array";
      return false;
    }
  } else {
    if (error) *error = "sources config must be an array or object";
    return false;
  }
  if (arr->items().empty()) {
    if (error) *error = "'sources' array must not be empty";
    return false;
  }
  for (const auto& item : arr->items()) {
    if (!add_source_json(item, registry, error)) return false;
  }
  return true;
}

std::vector<std::string> CrawlerEngine::source_ids() const {
  std::vector<std::string> ids;
  for (const auto& kv : impl_->sources_) ids.push_back(kv.first);
  return ids;
}

bool CrawlerEngine::start(std::string* error) {
  if (impl_->started_) return true;
  if (impl_->sources_.empty()) {
    if (error) *error = "no sources configured";
    return false;
  }
  std::string cfg_err;
  if (!impl_->config_.validate(&cfg_err)) {
    if (error) *error = cfg_err;
    return false;
  }
  TimeMs now = impl_->clock_.now_ms();
  impl_->stats_.sources = impl_->sources_.size();
  if (impl_->stats_.started_at_ms == 0) impl_->stats_.started_at_ms = now;
  impl_->stats_.finished = false;
  impl_->finished_ = false;
  impl_->seed_sources(now);
  impl_->started_ = true;
  impl_->emit("run_started", now, "", "", 0, 0, 0,
              "sources=" + std::to_string(impl_->sources_.size()));
  impl_->bus_.notify_stats(impl_->stats_);
  return true;
}

bool CrawlerEngine::started() const { return impl_->started_; }

bool CrawlerEngine::done() const {
  if (!impl_->started_) return false;
  if (!impl_->in_flight_.empty()) return false;
  if (impl_->stop_dispatch_) return true;
  if (!impl_->frontier_.empty()) return false;
  return true;
}

bool CrawlerEngine::limit_reached() const { return impl_->stop_dispatch_; }
bool CrawlerEngine::cancelled() const { return impl_->cancellation_.cancelled(); }

void CrawlerEngine::cancel() {
  if (impl_->cancellation_.cancelled()) return;
  impl_->cancellation_.cancel();
  ++impl_->stats_.cancellations;
  impl_->emit("cancel_requested", impl_->clock_.now_ms(), "", "", 0, 0, 0, "");
  impl_->bus_.notify_stats(impl_->stats_);
}

CancellationToken CrawlerEngine::cancel_token() const {
  return impl_->cancellation_.token();
}

std::vector<CrawlTask> CrawlerEngine::poll_dispatch(TimeMs now_ms) {
  std::vector<CrawlTask> out;
  Impl& s = *impl_;
  if (!s.started_ || s.cancellation_.cancelled() || s.stop_dispatch_) return out;
  if (s.config_.limits.max_requests > 0 &&
      s.stats_.requests >= s.config_.limits.max_requests) {
    s.stop_dispatch_ = true;
    return out;
  }
  if (s.config_.limits.max_documents > 0 &&
      s.stats_.documents_emitted >= s.config_.limits.max_documents) {
    s.stop_dispatch_ = true;
    return out;
  }

  s.refresh_all_robots(now_ms);

  // Prune tasks for hosts whose robots rules disallow them.
  if (s.config_.rate.robots_enabled) {
    std::vector<CrawlTask> blocked = s.frontier_.extract_if([&](const CrawlTask& t) {
      std::string host = url_host_key(t.url);
      const HostState* hs = s.scheduler_.find(host);
      if (!hs || !hs->robots_loaded) return false;
      std::string reason;
      return !s.robots_allow(host, t.url, &reason);
    });
    for (const auto& t : blocked) {
      std::string reason;
      s.robots_allow(url_host_key(t.url), t.url, &reason);
      s.seen_.set_state(t.url, UrlState::Skipped, now_ms, 0,
                        reason.empty() ? "robots-disallow" : reason);
      ++s.stats_.robots_disallowed;
      ++s.stats_.tasks_skipped;
      if (!t.source_id.empty()) ++s.stats_.per_source[t.source_id].filtered;
      s.emit("robots_disallowed", now_ms, t.source_id, t.url, t.id, 0, t.attempt,
             reason);
    }
  }

  // Prune tasks exceeding the per-host request cap.
  if (s.config_.limits.max_requests_per_host > 0) {
    std::uint64_t cap = s.config_.limits.max_requests_per_host;
    std::vector<CrawlTask> over = s.frontier_.extract_if([&](const CrawlTask& t) {
      std::string host = url_host_key(t.url);
      return s.scheduler_.host_requests(host) >= cap;
    });
    for (const auto& t : over) {
      s.skip_task(t, now_ms, "max-requests-per-host");
    }
  }

  while (true) {
    if (s.scheduler_.total_in_flight() >= s.config_.rate.max_concurrency) break;
    if (s.config_.limits.max_requests > 0 &&
        s.stats_.requests >= s.config_.limits.max_requests) {
      s.stop_dispatch_ = true;
      break;
    }

    // Dispatch robots.txt fetches first for hosts with ready tasks.
    if (s.config_.rate.robots_enabled) {
      const CrawlTask* best = nullptr;
      for (const auto& t : s.frontier_.tasks()) {
        if (t.earliest_ms > now_ms) continue;
        std::string host = url_host_key(t.url);
        if (s.robots_in_flight_hosts_.count(host)) continue;
        s.ensure_robots_fresh(host, now_ms);
        const HostState* hs = s.scheduler_.find(host);
        if (hs && hs->robots_loaded) continue;
        if (!s.scheduler_.can_dispatch(host, now_ms)) continue;
        if (!best || t.priority > best->priority ||
            (t.priority == best->priority && t.sequence < best->sequence)) {
          best = &t;
        }
      }
      if (best) {
        std::string host = url_host_key(best->url);
        ParsedUrl parsed;
        std::string origin = parse_url(best->url, &parsed, nullptr)
                                 ? url_origin(parsed)
                                 : std::string();
        if (!origin.empty()) {
          CrawlTask rt;
          rt.id = s.next_task_id_++;
          rt.sequence = s.next_sequence_++;
          rt.url = origin + "/robots.txt";
          rt.source_id = best->source_id;
          rt.kind = TaskKind::Robots;
          rt.depth = 0;
          rt.priority = 1000000;
          rt.attempt = 0;
          rt.earliest_ms = now_ms;
          s.scheduler_.on_dispatch(host, now_ms);
          s.robots_in_flight_hosts_.insert(host);
          s.in_flight_[rt.id] = rt;
          ++s.stats_.tasks_dispatched;
          ++s.stats_.requests;
          ++s.stats_.robots_requests;
          s.emit("task_dispatched", now_ms, rt.source_id, rt.url, rt.id, 0, 0,
                 "robots");
          out.push_back(rt);
          continue;
        }
      }
    }

    auto eligible = [&](const CrawlTask& t) {
      std::string host = url_host_key(t.url);
      if (!s.scheduler_.can_dispatch(host, now_ms)) return false;
      if (s.robots_in_flight_hosts_.count(host)) return false;
      if (s.config_.rate.robots_enabled) {
        s.ensure_robots_fresh(host, now_ms);
        const HostState* hs = s.scheduler_.find(host);
        if (!hs || !hs->robots_loaded) return false;
        std::string reason;
        if (!s.robots_allow(host, t.url, &reason)) return false;
      }
      return true;
    };
    CrawlTask task;
    if (!s.frontier_.pop_ready(now_ms, eligible, &task)) break;
    std::string host = url_host_key(task.url);
    s.seen_.set_state(task.url, UrlState::InFlight, now_ms);
    s.seen_.increment_attempts(task.url);
    s.scheduler_.on_dispatch(host, now_ms);
    s.in_flight_[task.id] = task;
    ++s.stats_.tasks_dispatched;
    ++s.stats_.requests;
    ++s.stats_.per_source[task.source_id].requests;
    s.emit("task_dispatched", now_ms, task.source_id, task.url, task.id, 0,
           task.attempt, "");
    out.push_back(task);
  }

  if (s.config_.limits.max_requests > 0 &&
      s.stats_.requests >= s.config_.limits.max_requests) {
    s.stop_dispatch_ = true;
  }
  return out;
}

void CrawlerEngine::complete_task(const CrawlTask& task, FetchResponse response,
                                  TimeMs now_ms) {
  Impl& s = *impl_;
  auto inflight_it = s.in_flight_.find(task.id);
  if (inflight_it == s.in_flight_.end()) return;
  CrawlTask original = inflight_it->second;
  s.in_flight_.erase(inflight_it);
  std::string host = url_host_key(original.url);
  s.scheduler_.on_complete(host);

  if (original.kind == TaskKind::Robots) {
    s.handle_robots_result(original, response, now_ms);
    s.bus_.notify_stats(s.stats_);
    return;
  }

  if (response.cancelled) {
    ++s.stats_.cancellations;
    CrawlTask requeue = original;
    requeue.earliest_ms = now_ms;
    s.frontier_.push(requeue);
    s.seen_.set_state(original.url, UrlState::Queued, now_ms, 0, "cancelled");
    s.emit("task_cancelled", now_ms, original.source_id, original.url, original.id,
           0, original.attempt, "");
    s.bus_.notify_stats(s.stats_);
    return;
  }

  if (!response.ok) {
    ++s.stats_.transport_errors;
    bool retryable = s.config_.retry.retry_transport_errors;
    if (retryable && (original.attempt + 1) < s.config_.retry.max_attempts) {
      TimeMs delay = s.retry_delay(original, response);
      s.schedule_retry(original, delay, now_ms,
                       response.error.empty() ? "transport-error" : response.error);
    } else {
      s.fail_task(original, now_ms, response.status_code,
                  response.error.empty() ? "transport-error" : response.error);
    }
    s.bus_.notify_stats(s.stats_);
    return;
  }

  s.handle_page_result(original, response, now_ms);
  if (s.config_.limits.max_requests > 0 &&
      s.stats_.requests >= s.config_.limits.max_requests) {
    s.stop_dispatch_ = true;
  }
  if (s.config_.limits.max_documents > 0 &&
      s.stats_.documents_emitted >= s.config_.limits.max_documents) {
    s.stop_dispatch_ = true;
  }
  s.bus_.notify_stats(s.stats_);
}

FetchRequest CrawlerEngine::make_fetch_request(const CrawlTask& task) const {
  FetchRequest req;
  req.url = task.url;
  req.method = "GET";
  req.max_redirects = task.kind == TaskKind::Robots
                          ? std::min(impl_->config_.max_redirects, 5)
                          : impl_->config_.max_redirects;
  req.timeout_ms = impl_->config_.timeout_ms;
  req.user_agent = impl_->config_.rate.user_agent;
  req.is_robots = task.kind == TaskKind::Robots;
  req.source_id = task.source_id;
  req.task_id = task.id;
  req.kind = task.kind;
  req.depth = task.depth;
  req.headers.push_back({"User-Agent", req.user_agent});
  req.headers.push_back({"Accept", req.is_robots ? "text/plain, */*" : "*/*"});
  req.headers.push_back({"Accept-Encoding", "identity"});
  return req;
}

TimeMs CrawlerEngine::next_wake_ms() const {
  const Impl& s = *impl_;
  TimeMs now = s.clock_.now_ms();
  if (s.frontier_.empty()) return now;
  TimeMs best = -1;
  for (const auto& t : s.frontier_.tasks()) {
    TimeMs candidate = t.earliest_ms > now ? t.earliest_ms : now;
    std::string host = url_host_key(t.url);
    const HostState* hs = s.scheduler_.find(host);
    if (hs && hs->next_allowed_ms > candidate) candidate = hs->next_allowed_ms;
    if (best < 0 || candidate < best) best = candidate;
  }
  if (best < 0 || best < now) return now;
  return best;
}

void CrawlerEngine::finalize(TimeMs now_ms) {
  Impl& s = *impl_;
  if (s.finished_) return;
  s.finished_ = true;
  s.stats_.finished = true;
  s.stats_.finished_at_ms = now_ms;
  const char* reason = s.cancellation_.cancelled() ? "cancelled"
                       : (s.stop_dispatch_ ? "limited" : "completed");
  s.emit("run_finished", now_ms, "", "", 0, 0, 0, reason);
  s.bus_.notify_stats(s.stats_);
}

CrawlCheckpoint CrawlerEngine::snapshot(TimeMs now_ms) const {
  const Impl& s = *impl_;
  CrawlCheckpoint cp;
  cp.version = kCheckpointVersion;
  cp.saved_at_ms = now_ms;
  cp.next_task_id = s.next_task_id_;
  cp.next_sequence = s.next_sequence_;
  std::uint64_t rng_state = 0;
  if (s.rng_.save_state(&rng_state)) cp.rng_state = rng_state;
  cp.pending = s.frontier_.tasks();
  for (const auto& kv : s.in_flight_) {
    if (kv.second.kind == TaskKind::Robots) continue;
    cp.pending.push_back(kv.second);
  }
  sort_pending(cp.pending);
  cp.seen = s.seen_;
  for (const auto& kv : s.sources_) {
    if (kv.second.adapter) {
      cp.adapter_cursors[kv.first] = kv.second.adapter->save_cursor();
    }
  }
  cp.host_states = s.scheduler_.states();
  for (auto& kv : cp.host_states) kv.second.in_flight = 0;
  cp.stats = s.stats_;
  for (const auto& kv : s.sources_) cp.source_ids.push_back(kv.first);
  return cp;
}

bool CrawlerEngine::restore_checkpoint(const CrawlCheckpoint& checkpoint,
                                       std::string* error) {
  Impl& s = *impl_;
  if (s.started_) {
    if (error) *error = "cannot restore checkpoint after start";
    return false;
  }
  if (checkpoint.version != kCheckpointVersion) {
    if (error) {
      *error = "unsupported checkpoint version " + std::to_string(checkpoint.version);
    }
    return false;
  }
  std::map<std::string, json::Value> cursors = checkpoint.adapter_cursors;
  // Validate adapter cursors before mutating state.
  for (const auto& kv : cursors) {
    auto it = s.sources_.find(kv.first);
    if (it == s.sources_.end() || !it->second.adapter) continue;
    // load_cursor is applied below; a failure there leaves engine partly
    // restored, so run it first on the live adapters and bail if it fails.
    std::string cerr;
    if (!it->second.adapter->load_cursor(kv.second, &cerr)) {
      if (error) *error = "adapter cursor error for '" + kv.first + "': " + cerr;
      return false;
    }
  }
  s.frontier_.clear();
  s.seen_ = checkpoint.seen;
  s.scheduler_.clear();
  s.robots_cache_.clear();
  s.in_flight_.clear();
  s.robots_in_flight_hosts_.clear();
  s.stop_dispatch_ = false;
  s.finished_ = false;
  s.next_task_id_ = std::max<std::uint64_t>(1, checkpoint.next_task_id);
  s.next_sequence_ = std::max<std::uint64_t>(1, checkpoint.next_sequence);
  s.stats_ = checkpoint.stats;
  s.stats_.finished = false;
  s.stats_.finished_at_ms = 0;
  if (s.stats_.sources == 0) s.stats_.sources = s.sources_.size();
  s.rng_.load_state(checkpoint.rng_state);
  s.scheduler_.states() = checkpoint.host_states;
  for (auto& kv : s.scheduler_.states()) {
    HostState& hs = kv.second;
    hs.in_flight = 0;
    // Robots content is not persisted; refetch after resume.
    hs.robots_loaded = false;
    hs.robots_disallow_all = false;
    hs.robots_loaded_at_ms = 0;
  }
  TimeMs now = s.clock_.now_ms();
  for (CrawlTask task : checkpoint.pending) {
    if (task.kind == TaskKind::Robots) continue;
    if (!s.seen_.contains(task.url)) {
      s.seen_.insert_new(task.url, UrlState::Queued, task.depth, now);
      ++s.stats_.urls_seen;
    } else {
      s.seen_.set_state(task.url, UrlState::Queued, now, 0, "restored");
    }
    if (task.id >= s.next_task_id_) s.next_task_id_ = task.id + 1;
    if (task.sequence >= s.next_sequence_) s.next_sequence_ = task.sequence + 1;
    s.frontier_.push(task);
  }
  s.emit("checkpoint_restored", now, "", "", 0, 0, 0,
         "pending=" + std::to_string(s.frontier_.size()));
  return true;
}

bool CrawlerEngine::save_checkpoint(const std::string& path, std::string* error) {
  Impl& s = *impl_;
  TimeMs now = s.clock_.now_ms();
  CrawlCheckpoint cp = snapshot(now);
  std::string err;
  if (!save_checkpoint_file(path, cp, &err)) {
    ++s.stats_.checkpoint_failures;
    s.emit("checkpoint_failed", now, "", "", 0, 0, 0, err);
    if (error) *error = err;
    return false;
  }
  ++s.stats_.checkpoints_saved;
  s.emit("checkpoint_saved", now, "", "", 0, 0, 0, path);
  return true;
}

bool CrawlerEngine::load_checkpoint(const std::string& path, std::string* error) {
  CrawlCheckpoint cp;
  if (!load_checkpoint_file(path, &cp, error)) return false;
  return restore_checkpoint(cp, error);
}

const CrawlStats& CrawlerEngine::stats() const { return impl_->stats_; }

json::Value CrawlerEngine::stats_json() const {
  return impl_->stats_.to_json();
}

const SeenStore& CrawlerEngine::seen() const { return impl_->seen_; }
std::size_t CrawlerEngine::frontier_size() const { return impl_->frontier_.size(); }
std::size_t CrawlerEngine::in_flight_count() const { return impl_->in_flight_.size(); }
const Frontier& CrawlerEngine::frontier() const { return impl_->frontier_; }

// ---------------------------------------------------------------------------
// CrawlerRunner
// ---------------------------------------------------------------------------

CrawlerRunner::CrawlerRunner(CrawlerEngine& engine, FetchClient& fetcher,
                             Clock& clock, Sleeper& sleeper)
    : engine_(engine), fetcher_(fetcher), clock_(clock), sleeper_(sleeper) {}

CrawlerRunResult CrawlerRunner::run(const CancellationToken& external,
                                    const CrawlerRunOptions& options) {
  CrawlerRunResult result;
  std::string start_err;
  if (!engine_.started()) {
    if (!engine_.start(&start_err)) {
      result.error = start_err;
      result.stats = engine_.stats();
      return result;
    }
  }

  std::map<std::uint64_t, std::future<FetchResponse>> futures;
  std::map<std::uint64_t, CrawlTask> active;
  TimeMs last_checkpoint_ms = clock_.now_ms();
  std::uint64_t results_since_checkpoint = 0;
  const CrawlerConfig& cfg = engine_.config();

  auto maybe_checkpoint = [&](bool force_event) {
    if (!cfg.checkpoint.enabled || cfg.checkpoint.path.empty()) return;
    bool due = false;
    if (cfg.checkpoint.every_results > 0 &&
        results_since_checkpoint >= cfg.checkpoint.every_results) {
      due = true;
    }
    if (cfg.checkpoint.interval_ms > 0 &&
        clock_.now_ms() - last_checkpoint_ms >= cfg.checkpoint.interval_ms) {
      due = true;
    }
    if (force_event) due = true;
    if (!due) return;
    std::string cerr;
    engine_.save_checkpoint(cfg.checkpoint.path, &cerr);
    last_checkpoint_ms = clock_.now_ms();
    results_since_checkpoint = 0;
  };

  while (true) {
    if (external.cancelled() && !engine_.cancelled()) engine_.cancel();

    // Collect completed futures.
    for (auto it = futures.begin(); it != futures.end();) {
      std::future<FetchResponse>& fut = it->second;
      if (fut.wait_for(std::chrono::milliseconds(0)) != std::future_status::ready) {
        ++it;
        continue;
      }
      FetchResponse response;
      try {
        response = fut.get();
      } catch (const std::exception& e) {
        response = FetchResponse();
        response.ok = false;
        response.error = std::string("fetch exception: ") + e.what();
      } catch (...) {
        response = FetchResponse();
        response.ok = false;
        response.error = "fetch exception";
      }
      CrawlTask task;
      auto ait = active.find(it->first);
      if (ait != active.end()) {
        task = ait->second;
        active.erase(ait);
      }
      it = futures.erase(it);
      if (!task.url.empty()) {
        engine_.complete_task(task, std::move(response), clock_.now_ms());
        ++results_since_checkpoint;
      }
    }

    maybe_checkpoint(false);

    bool dispatched_any = false;
    if (!engine_.cancelled()) {
      std::vector<CrawlTask> tasks = engine_.poll_dispatch(clock_.now_ms());
      for (const auto& task : tasks) {
        FetchRequest request = engine_.make_fetch_request(task);
        try {
          std::future<FetchResponse> fut =
              fetcher_.fetch(request, engine_.cancel_token());
          active[task.id] = task;
          futures.emplace(task.id, std::move(fut));
          dispatched_any = true;
        } catch (const std::exception& e) {
          FetchResponse response;
          response.ok = false;
          response.error = std::string("fetch invocation failed: ") + e.what();
          engine_.complete_task(task, std::move(response), clock_.now_ms());
          ++results_since_checkpoint;
        } catch (...) {
          FetchResponse response;
          response.ok = false;
          response.error = "fetch invocation failed";
          engine_.complete_task(task, std::move(response), clock_.now_ms());
          ++results_since_checkpoint;
        }
      }
    }

    if (dispatched_any) continue;

    bool engine_finished = engine_.done();
    bool cancelled_drained =
        engine_.cancelled() && (futures.empty() || !options.drain_on_cancel);
    if ((engine_finished && futures.empty()) || cancelled_drained) {
      // Drain any completed futures once more for sanity (only if draining).
      break;
    }

    if (!futures.empty()) {
      TimeMs wait = options.poll_interval_ms > 0 ? options.poll_interval_ms : 1;
      sleeper_.sleep_for(wait, engine_.cancel_token());
      continue;
    }

    TimeMs now = clock_.now_ms();
    TimeMs wake = engine_.next_wake_ms();
    if (wake > now) {
      sleeper_.sleep_for(wake - now, engine_.cancel_token());
    } else if (!engine_.done() && !engine_.cancelled()) {
      // Tasks exist but are gated by host in-flight/robots state that should
      // resolve via futures; avoid a tight spin if invariants are violated.
      sleeper_.sleep_for(options.poll_interval_ms > 0 ? options.poll_interval_ms : 1,
                         engine_.cancel_token());
    }
  }

  // If drain_on_cancel was false, futures may still be running; their results
  // are intentionally abandoned. They hold references only to their own copies.
  if (options.checkpoint_on_finish && cfg.checkpoint.enabled &&
      !cfg.checkpoint.path.empty()) {
    bool want = engine_.cancelled() ? cfg.checkpoint.save_on_cancel
                                    : cfg.checkpoint.save_on_complete;
    if (want) {
      std::string cerr;
      if (!engine_.save_checkpoint(cfg.checkpoint.path, &cerr) && result.error.empty()) {
        // Checkpoint failure does not abort the crawl; stats record it.
      }
    }
  }

  engine_.finalize(clock_.now_ms());
  result.cancelled = engine_.cancelled();
  result.limited = engine_.limit_reached();
  result.completed = !result.cancelled;
  result.stats = engine_.stats();
  return result;
}

}  // namespace qwan::scrape
