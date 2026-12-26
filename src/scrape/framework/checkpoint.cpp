#include "checkpoint.hpp"

#include <algorithm>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <utility>

#if !defined(_WIN32)
#include <fcntl.h>
#include <unistd.h>
#endif

namespace qwan::scrape {
namespace {

bool parse_task_kind_name(const std::string& text, TaskKind* out) {
  if (text == "robots") { *out = TaskKind::Robots; return true; }
  if (text == "page") { *out = TaskKind::Page; return true; }
  if (text == "sitemap") { *out = TaskKind::Sitemap; return true; }
  if (text == "feed") { *out = TaskKind::Feed; return true; }
  if (text == "index") { *out = TaskKind::Index; return true; }
  return false;
}

HostState host_state_from_json(const std::string& key, const json::Value& v) {
  HostState s;
  s.host = key;
  if (!v.is_object()) return s;
  if (const json::Value* x = v.find("host")) s.host = x->string_or(key);
  if (const json::Value* x = v.find("next_allowed_ms")) s.next_allowed_ms = x->as_int(0);
  if (const json::Value* x = v.find("requests")) s.requests = static_cast<std::uint64_t>(std::max<std::int64_t>(0, x->as_int(0)));
  if (const json::Value* x = v.find("crawl_delay_ms")) s.crawl_delay_ms = x->as_int(0);
  if (const json::Value* x = v.find("robots_loaded")) s.robots_loaded = x->as_bool(false);
  if (const json::Value* x = v.find("robots_disallow_all")) s.robots_disallow_all = x->as_bool(false);
  if (const json::Value* x = v.find("robots_origin")) s.robots_origin = x->string_or("");
  if (const json::Value* x = v.find("robots_loaded_at_ms")) s.robots_loaded_at_ms = x->as_int(0);
  s.in_flight = 0;
  return s;
}

json::Value host_state_to_json(const HostState& s) {
  json::Value obj = json::Value::object();
  obj["host"] = json::Value(s.host);
  obj["next_allowed_ms"] = json::Value(s.next_allowed_ms);
  obj["requests"] = json::Value(s.requests);
  obj["crawl_delay_ms"] = json::Value(s.crawl_delay_ms);
  obj["robots_loaded"] = json::Value(s.robots_loaded);
  obj["robots_disallow_all"] = json::Value(s.robots_disallow_all);
  obj["robots_origin"] = json::Value(s.robots_origin);
  obj["robots_loaded_at_ms"] = json::Value(s.robots_loaded_at_ms);
  return obj;
}

CrawlStats stats_from_json(const json::Value& v) {
  CrawlStats s;
  if (!v.is_object()) return s;
  auto u64 = [&](const char* key, std::uint64_t* out) {
    if (const json::Value* x = v.find(key)) *out = static_cast<std::uint64_t>(std::max<std::int64_t>(0, x->as_int(0)));
  };
  auto i64 = [&](const char* key, TimeMs* out) {
    if (const json::Value* x = v.find(key)) *out = x->as_int(0);
  };
  u64("sources", &s.sources);
  u64("urls_seen", &s.urls_seen);
  u64("urls_queued", &s.urls_queued);
  u64("urls_filtered", &s.urls_filtered);
  u64("urls_deduped", &s.urls_deduped);
  u64("robots_requests", &s.robots_requests);
  u64("robots_disallowed", &s.robots_disallowed);
  u64("tasks_dispatched", &s.tasks_dispatched);
  u64("requests", &s.requests);
  u64("responses", &s.responses);
  u64("transport_errors", &s.transport_errors);
  u64("http_errors", &s.http_errors);
  u64("retries", &s.retries);
  u64("redirects", &s.redirects);
  u64("documents_emitted", &s.documents_emitted);
  u64("bytes_received", &s.bytes_received);
  u64("tasks_failed", &s.tasks_failed);
  u64("tasks_skipped", &s.tasks_skipped);
  u64("queue_dropped", &s.queue_dropped);
  u64("checkpoints_saved", &s.checkpoints_saved);
  u64("checkpoint_failures", &s.checkpoint_failures);
  u64("cancellations", &s.cancellations);
  u64("sink_errors", &s.sink_errors);
  i64("started_at_ms", &s.started_at_ms);
  i64("finished_at_ms", &s.finished_at_ms);
  if (const json::Value* x = v.find("finished")) s.finished = x->as_bool(false);
  if (const json::Value* statuses = v.find("status_counts")) {
    if (statuses->is_object()) {
      for (const auto& kv : statuses->members()) {
        try {
          int code = std::stoi(kv.first);
          s.status_counts[code] = static_cast<std::uint64_t>(std::max<std::int64_t>(0, kv.second.as_int(0)));
        } catch (...) {
          // Ignore malformed status keys.
        }
      }
    }
  }
  if (const json::Value* srcs = v.find("per_source")) {
    if (srcs->is_object()) {
      for (const auto& kv : srcs->members()) {
        if (!kv.second.is_object()) continue;
        SourceStats ss;
        auto su = [&](const char* key, std::uint64_t* out) {
          if (const json::Value* x = kv.second.find(key)) {
            *out = static_cast<std::uint64_t>(std::max<std::int64_t>(0, x->as_int(0)));
          }
        };
        su("requests", &ss.requests);
        su("responses", &ss.responses);
        su("documents", &ss.documents);
        su("errors", &ss.errors);
        su("filtered", &ss.filtered);
        su("deduped", &ss.deduped);
        s.per_source[kv.first] = ss;
      }
    }
  }
  return s;
}

}  // namespace

json::Value crawl_task_to_json(const CrawlTask& t) {
  json::Value obj = json::Value::object();
  obj["id"] = json::Value(t.id);
  obj["sequence"] = json::Value(t.sequence);
  obj["url"] = json::Value(t.url);
  obj["source_id"] = json::Value(t.source_id);
  obj["kind"] = json::Value(task_kind_name(t.kind));
  obj["depth"] = json::Value(t.depth);
  obj["priority"] = json::Value(t.priority);
  obj["attempt"] = json::Value(t.attempt);
  obj["redirects"] = json::Value(t.redirects);
  obj["earliest_ms"] = json::Value(t.earliest_ms);
  obj["parent_url"] = json::Value(t.parent_url);
  return obj;
}

bool crawl_task_from_json(const json::Value& value, CrawlTask* out, std::string* error) {
  if (!out) return false;
  if (!value.is_object()) {
    if (error) *error = "crawl task must be an object";
    return false;
  }
  CrawlTask t;
  if (const json::Value* v = value.find("id")) t.id = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  if (const json::Value* v = value.find("sequence")) t.sequence = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  if (const json::Value* v = value.find("url")) t.url = v->string_or("");
  if (t.url.empty()) {
    if (error) *error = "crawl task missing url";
    return false;
  }
  if (const json::Value* v = value.find("source_id")) t.source_id = v->string_or("");
  if (const json::Value* v = value.find("kind")) {
    if (!v->is_string() || !parse_task_kind_name(v->as_string(), &t.kind)) {
      if (error) *error = "crawl task has invalid kind";
      return false;
    }
  }
  if (const json::Value* v = value.find("depth")) t.depth = static_cast<int>(v->as_int(0));
  if (const json::Value* v = value.find("priority")) t.priority = static_cast<int>(v->as_int(0));
  if (const json::Value* v = value.find("attempt")) t.attempt = static_cast<int>(v->as_int(0));
  if (const json::Value* v = value.find("redirects")) t.redirects = static_cast<int>(v->as_int(0));
  if (const json::Value* v = value.find("earliest_ms")) t.earliest_ms = v->as_int(0);
  if (const json::Value* v = value.find("parent_url")) t.parent_url = v->string_or("");
  *out = std::move(t);
  return true;
}

json::Value checkpoint_to_json(const CrawlCheckpoint& c) {
  json::Value out = json::Value::object();
  out["format"] = json::Value("qwan-crawl-checkpoint");
  out["version"] = json::Value(c.version);
  out["saved_at_ms"] = json::Value(c.saved_at_ms);
  out["next_task_id"] = json::Value(c.next_task_id);
  out["next_sequence"] = json::Value(c.next_sequence);
  out["rng_state"] = json::Value(c.rng_state);
  json::Value pending = json::Value::array();
  for (const auto& t : c.pending) pending.push(crawl_task_to_json(t));
  out["pending"] = std::move(pending);
  out["seen"] = c.seen.to_json();
  json::Value cursors = json::Value::object();
  for (const auto& kv : c.adapter_cursors) cursors[kv.first] = kv.second;
  out["adapter_cursors"] = std::move(cursors);
  json::Value hosts = json::Value::object();
  for (const auto& kv : c.host_states) hosts[kv.first] = host_state_to_json(kv.second);
  out["host_states"] = std::move(hosts);
  out["stats"] = c.stats.to_json();
  json::Value ids = json::Value::array();
  for (const auto& id : c.source_ids) ids.push(json::Value(id));
  out["source_ids"] = std::move(ids);
  return out;
}

bool checkpoint_from_json(const json::Value& value, CrawlCheckpoint* out,
                          std::string* error) {
  if (!out) return false;
  if (!value.is_object()) {
    if (error) *error = "checkpoint must be a JSON object";
    return false;
  }
  if (const json::Value* fmt = value.find("format")) {
    if (fmt->is_string() && fmt->as_string() != "qwan-crawl-checkpoint") {
      if (error) *error = "unexpected checkpoint format: " + fmt->as_string();
      return false;
    }
  }
  CrawlCheckpoint c;
  if (const json::Value* v = value.find("version")) {
    c.version = static_cast<int>(v->as_int(0));
  }
  if (c.version != kCheckpointVersion) {
    if (error) {
      *error = "unsupported checkpoint version " + std::to_string(c.version) +
               " (expected " + std::to_string(kCheckpointVersion) + ")";
    }
    return false;
  }
  if (const json::Value* v = value.find("saved_at_ms")) c.saved_at_ms = v->as_int(0);
  if (const json::Value* v = value.find("next_task_id")) c.next_task_id = static_cast<std::uint64_t>(std::max<std::int64_t>(1, v->as_int(1)));
  if (const json::Value* v = value.find("next_sequence")) c.next_sequence = static_cast<std::uint64_t>(std::max<std::int64_t>(1, v->as_int(1)));
  if (const json::Value* v = value.find("rng_state")) c.rng_state = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  if (const json::Value* pending = value.find("pending")) {
    if (!pending->is_array()) {
      if (error) *error = "checkpoint pending must be an array";
      return false;
    }
    for (const auto& item : pending->items()) {
      CrawlTask t;
      if (!crawl_task_from_json(item, &t, error)) return false;
      c.pending.push_back(std::move(t));
    }
  }
  if (const json::Value* seen = value.find("seen")) {
    if (!c.seen.from_json(*seen, error)) return false;
  }
  if (const json::Value* cursors = value.find("adapter_cursors")) {
    if (!cursors->is_object()) {
      if (error) *error = "checkpoint adapter_cursors must be an object";
      return false;
    }
    for (const auto& kv : cursors->members()) {
      c.adapter_cursors[kv.first] = kv.second;
    }
  }
  if (const json::Value* hosts = value.find("host_states")) {
    if (hosts->is_object()) {
      for (const auto& kv : hosts->members()) {
        c.host_states[kv.first] = host_state_from_json(kv.first, kv.second);
      }
    }
  }
  if (const json::Value* stats = value.find("stats")) {
    c.stats = stats_from_json(*stats);
  }
  if (const json::Value* ids = value.find("source_ids")) {
    if (ids->is_array()) {
      for (const auto& item : ids->items()) {
        if (item.is_string()) c.source_ids.push_back(item.as_string());
      }
    }
  }
  *out = std::move(c);
  return true;
}

std::string serialize_checkpoint(const CrawlCheckpoint& checkpoint, int indent) {
  return json::dump(checkpoint_to_json(checkpoint), indent);
}

bool parse_checkpoint(const std::string& text, CrawlCheckpoint* out, std::string* error) {
  json::Value value;
  if (!json::parse(text, &value, error)) return false;
  return checkpoint_from_json(value, out, error);
}

bool checkpoint_file_exists(const std::string& path) {
  if (path.empty()) return false;
  std::error_code ec;
  return std::filesystem::exists(path, ec);
}

bool save_checkpoint_file(const std::string& path, const CrawlCheckpoint& checkpoint,
                          std::string* error) {
  if (path.empty()) {
    if (error) *error = "checkpoint path is empty";
    return false;
  }
  std::error_code ec;
  std::filesystem::path target(path);
  std::filesystem::path parent = target.parent_path();
  if (!parent.empty()) {
    std::filesystem::create_directories(parent, ec);
    if (ec) {
      if (error) *error = "cannot create checkpoint directory: " + ec.message();
      return false;
    }
  }
  std::string text = serialize_checkpoint(checkpoint, 2);
  std::string tmp = path + ".tmp";
  {
    std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
    if (!out) {
      if (error) *error = "cannot open checkpoint temp file: " + tmp;
      return false;
    }
    out.write(text.data(), static_cast<std::streamsize>(text.size()));
    out.flush();
    if (!out) {
      if (error) *error = "failed writing checkpoint temp file: " + tmp;
      return false;
    }
  }
#if !defined(_WIN32)
  {
    int fd = ::open(tmp.c_str(), O_RDONLY);
    if (fd >= 0) {
      ::fsync(fd);
      ::close(fd);
    }
  }
#endif
  std::filesystem::rename(tmp, target, ec);
  if (ec) {
    // Windows rename does not overwrite existing targets; retry after remove.
    std::error_code rm_ec;
    std::filesystem::remove(target, rm_ec);
    ec.clear();
    std::filesystem::rename(tmp, target, ec);
  }
  if (ec) {
    std::error_code rm_ec;
    std::filesystem::remove(tmp, rm_ec);
    if (error) *error = "cannot finalize checkpoint: " + ec.message();
    return false;
  }
  return true;
}

bool load_checkpoint_file(const std::string& path, CrawlCheckpoint* out,
                          std::string* error) {
  std::ifstream in(path, std::ios::binary);
  if (!in) {
    if (error) *error = "cannot open checkpoint: " + path;
    return false;
  }
  std::ostringstream ss;
  ss << in.rdbuf();
  if (in.bad()) {
    if (error) *error = "failed reading checkpoint: " + path;
    return false;
  }
  return parse_checkpoint(ss.str(), out, error);
}

}  // namespace qwan::scrape
