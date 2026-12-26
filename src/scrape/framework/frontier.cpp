#include "frontier.hpp"

#include "url.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <utility>

namespace qwan::scrape {

const char* url_state_name(UrlState state) {
  switch (state) {
    case UrlState::Queued: return "queued";
    case UrlState::InFlight: return "inflight";
    case UrlState::Retry: return "retry";
    case UrlState::Done: return "done";
    case UrlState::Failed: return "failed";
    case UrlState::Skipped: return "skipped";
  }
  return "unknown";
}

bool parse_url_state(const std::string& text, UrlState* out) {
  static const struct {
    const char* name;
    UrlState state;
  } table[] = {{"queued", UrlState::Queued},
               {"inflight", UrlState::InFlight},
               {"retry", UrlState::Retry},
               {"done", UrlState::Done},
               {"failed", UrlState::Failed},
               {"skipped", UrlState::Skipped}};
  for (const auto& row : table) {
    if (text == row.name) {
      *out = row.state;
      return true;
    }
  }
  return false;
}

bool SeenStore::insert_new(const std::string& url, UrlState state, int depth,
                           TimeMs now_ms) {
  if (entries_.find(url) != entries_.end()) return false;
  SeenEntry entry;
  entry.state = state;
  entry.depth = depth;
  entry.first_seen_ms = now_ms;
  entry.last_seen_ms = now_ms;
  entries_.emplace(url, entry);
  return true;
}

bool SeenStore::contains(const std::string& url) const {
  return entries_.find(url) != entries_.end();
}

const SeenEntry* SeenStore::find(const std::string& url) const {
  auto it = entries_.find(url);
  return it == entries_.end() ? nullptr : &it->second;
}

SeenEntry* SeenStore::find_mutable(const std::string& url) {
  auto it = entries_.find(url);
  return it == entries_.end() ? nullptr : &it->second;
}

bool SeenStore::set_state(const std::string& url, UrlState state, TimeMs now_ms,
                          int status, const std::string& reason) {
  auto it = entries_.find(url);
  if (it == entries_.end()) return false;
  it->second.state = state;
  it->second.last_seen_ms = now_ms;
  if (status != 0) it->second.last_status = status;
  if (!reason.empty() || state == UrlState::Queued || state == UrlState::Done) {
    it->second.reason = reason;
  }
  return true;
}

void SeenStore::increment_attempts(const std::string& url) {
  auto it = entries_.find(url);
  if (it != entries_.end()) ++it->second.attempts;
}

json::Value SeenStore::to_json() const {
  json::Value out = json::Value::object();
  for (const auto& kv : entries_) {
    const SeenEntry& e = kv.second;
    json::Value obj = json::Value::object();
    obj["state"] = json::Value(url_state_name(e.state));
    obj["depth"] = json::Value(e.depth);
    obj["attempts"] = json::Value(e.attempts);
    obj["last_status"] = json::Value(e.last_status);
    obj["first_seen_ms"] = json::Value(e.first_seen_ms);
    obj["last_seen_ms"] = json::Value(e.last_seen_ms);
    obj["reason"] = json::Value(e.reason);
    out[kv.first] = std::move(obj);
  }
  return out;
}

bool SeenStore::from_json(const json::Value& value, std::string* error) {
  if (!value.is_object()) {
    if (error) *error = "seen store must be a JSON object";
    return false;
  }
  std::map<std::string, SeenEntry> loaded;
  for (const auto& kv : value.members()) {
    if (!kv.second.is_object()) {
      if (error) *error = "seen entry for '" + kv.first + "' must be an object";
      return false;
    }
    const json::Value& obj = kv.second;
    SeenEntry e;
    UrlState st = UrlState::Queued;
    const json::Value* state = obj.find("state");
    if (state && state->is_string() && parse_url_state(state->as_string(), &st)) {
      e.state = st;
    }
    if (const json::Value* v = obj.find("depth")) e.depth = static_cast<int>(v->as_int(0));
    if (const json::Value* v = obj.find("attempts")) e.attempts = static_cast<int>(v->as_int(0));
    if (const json::Value* v = obj.find("last_status")) e.last_status = static_cast<int>(v->as_int(0));
    if (const json::Value* v = obj.find("first_seen_ms")) e.first_seen_ms = v->as_int(0);
    if (const json::Value* v = obj.find("last_seen_ms")) e.last_seen_ms = v->as_int(0);
    if (const json::Value* v = obj.find("reason")) e.reason = v->string_or("");
    if (e.state == UrlState::InFlight) e.state = UrlState::Queued;
    loaded[kv.first] = std::move(e);
  }
  entries_ = std::move(loaded);
  return true;
}

void HostScheduler::configure(RateLimitConfig config) {
  config_ = std::move(config);
}

TimeMs HostScheduler::effective_delay_ms(const HostState& state) const {
  TimeMs delay = config_.default_host_delay_ms > 0 ? config_.default_host_delay_ms : 0;
  if (config_.respect_crawl_delay && state.crawl_delay_ms > delay) {
    delay = state.crawl_delay_ms;
  }
  if (config_.max_host_delay_ms >= 0 && delay > config_.max_host_delay_ms) {
    delay = config_.max_host_delay_ms;
  }
  if (delay < 0) delay = 0;
  return delay;
}

bool HostScheduler::can_dispatch(const std::string& host, TimeMs now_ms) const {
  auto it = states_.find(host);
  if (it == states_.end()) return true;
  const HostState& s = it->second;
  if (s.in_flight >= config_.max_host_concurrency) return false;
  if (now_ms < s.next_allowed_ms) return false;
  return true;
}

TimeMs HostScheduler::next_slot_ms(const std::string& host, TimeMs now_ms) const {
  auto it = states_.find(host);
  if (it == states_.end()) return now_ms;
  if (it->second.in_flight >= config_.max_host_concurrency) return now_ms;
  return it->second.next_allowed_ms > now_ms ? it->second.next_allowed_ms : now_ms;
}

void HostScheduler::on_dispatch(const std::string& host, TimeMs now_ms) {
  HostState& s = state(host);
  ++s.in_flight;
  ++s.requests;
  ++total_in_flight_;
  TimeMs delay = effective_delay_ms(s);
  s.next_allowed_ms = now_ms + delay;
}

void HostScheduler::on_complete(const std::string& host) {
  auto it = states_.find(host);
  if (it == states_.end()) return;
  if (it->second.in_flight > 0) --it->second.in_flight;
  if (total_in_flight_ > 0) --total_in_flight_;
}

void HostScheduler::set_robots(const std::string& host, const std::string& origin,
                               bool disallow_all, TimeMs crawl_delay_ms, TimeMs now_ms) {
  HostState& s = state(host);
  s.robots_loaded = true;
  s.robots_disallow_all = disallow_all;
  s.robots_origin = origin;
  s.crawl_delay_ms = crawl_delay_ms > 0 ? crawl_delay_ms : 0;
  s.robots_loaded_at_ms = now_ms;
}

void HostScheduler::reset_robots(const std::string& host) {
  auto it = states_.find(host);
  if (it == states_.end()) return;
  it->second.robots_loaded = false;
  it->second.robots_disallow_all = false;
  it->second.crawl_delay_ms = 0;
  it->second.robots_loaded_at_ms = 0;
}

int HostScheduler::host_in_flight(const std::string& host) const {
  auto it = states_.find(host);
  return it == states_.end() ? 0 : it->second.in_flight;
}

std::uint64_t HostScheduler::host_requests(const std::string& host) const {
  auto it = states_.find(host);
  return it == states_.end() ? 0 : it->second.requests;
}

HostState& HostScheduler::state(const std::string& host) {
  auto it = states_.find(host);
  if (it != states_.end()) return it->second;
  HostState s;
  s.host = host;
  auto inserted = states_.emplace(host, std::move(s));
  return inserted.first->second;
}

const HostState* HostScheduler::find(const std::string& host) const {
  auto it = states_.find(host);
  return it == states_.end() ? nullptr : &it->second;
}

void HostScheduler::reset_in_flight() {
  for (auto& kv : states_) kv.second.in_flight = 0;
  total_in_flight_ = 0;
}

void HostScheduler::clear() {
  states_.clear();
  total_in_flight_ = 0;
}

void Frontier::push(CrawlTask task) { tasks_.push_back(std::move(task)); }

bool Frontier::pop_ready(TimeMs now_ms,
                         const std::function<bool(const CrawlTask&)>& eligible,
                         CrawlTask* out) {
  std::size_t best = tasks_.size();
  for (std::size_t i = 0; i < tasks_.size(); ++i) {
    const CrawlTask& t = tasks_[i];
    if (t.earliest_ms > now_ms) continue;
    if (eligible && !eligible(t)) continue;
    if (best == tasks_.size() || t.priority > tasks_[best].priority ||
        (t.priority == tasks_[best].priority && t.sequence < tasks_[best].sequence)) {
      best = i;
    }
  }
  if (best == tasks_.size()) return false;
  if (out) *out = tasks_[best];
  tasks_.erase(tasks_.begin() + static_cast<std::ptrdiff_t>(best));
  return true;
}

std::vector<CrawlTask> Frontier::extract_if(
    const std::function<bool(const CrawlTask&)>& predicate) {
  std::vector<CrawlTask> removed;
  std::vector<CrawlTask> kept;
  kept.reserve(tasks_.size());
  for (auto& t : tasks_) {
    if (predicate && predicate(t)) {
      removed.push_back(std::move(t));
    } else {
      kept.push_back(std::move(t));
    }
  }
  tasks_ = std::move(kept);
  return removed;
}

void Frontier::replace_all(std::vector<CrawlTask> tasks) {
  tasks_ = std::move(tasks);
}

TimeMs Frontier::next_ready_ms() const {
  if (tasks_.empty()) return 0;
  TimeMs best = tasks_[0].earliest_ms;
  for (const auto& t : tasks_) {
    if (t.earliest_ms < best) best = t.earliest_ms;
  }
  return best;
}

void Frontier::sort_for_checkpoint() {
  std::sort(tasks_.begin(), tasks_.end(), [](const CrawlTask& a, const CrawlTask& b) {
    if (a.earliest_ms != b.earliest_ms) return a.earliest_ms < b.earliest_ms;
    if (a.priority != b.priority) return a.priority > b.priority;
    if (a.sequence != b.sequence) return a.sequence < b.sequence;
    return a.url < b.url;
  });
}

}  // namespace qwan::scrape
