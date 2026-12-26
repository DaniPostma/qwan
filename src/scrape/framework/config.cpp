#include "config.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

namespace qwan::scrape {
namespace {

bool read_int(const json::Value& obj, const char* key, std::int64_t* out,
              std::string* error) {
  const json::Value* v = obj.find(key);
  if (!v) return true;
  if (!v->is_number()) {
    if (error) *error = std::string("config field '") + key + "' must be a number";
    return false;
  }
  *out = v->as_int();
  return true;
}

bool read_bool(const json::Value& obj, const char* key, bool* out, std::string* error) {
  const json::Value* v = obj.find(key);
  if (!v) return true;
  if (!v->is_bool()) {
    if (error) *error = std::string("config field '") + key + "' must be a boolean";
    return false;
  }
  *out = v->as_bool();
  return true;
}

bool read_double(const json::Value& obj, const char* key, double* out, std::string* error) {
  const json::Value* v = obj.find(key);
  if (!v) return true;
  if (!v->is_number()) {
    if (error) *error = std::string("config field '") + key + "' must be a number";
    return false;
  }
  *out = v->as_double();
  return true;
}

bool read_string(const json::Value& obj, const char* key, std::string* out,
                 std::string* error) {
  const json::Value* v = obj.find(key);
  if (!v) return true;
  if (!v->is_string()) {
    if (error) *error = std::string("config field '") + key + "' must be a string";
    return false;
  }
  *out = v->as_string();
  return true;
}

}  // namespace

bool RetryPolicy::is_retryable_status(int status) const {
  for (int s : retry_statuses) {
    if (s == status) return true;
  }
  return false;
}

TimeMs RetryPolicy::delay_ms(int attempt, TimeMs retry_after_ms, Rng& rng) const {
  if (attempt < 1) attempt = 1;
  double delay = static_cast<double>(std::max<TimeMs>(0, base_delay_ms));
  for (int i = 1; i < attempt; ++i) {
    delay *= (multiplier > 0.0 ? multiplier : 1.0);
    if (delay > static_cast<double>(std::max<TimeMs>(max_delay_ms, base_delay_ms))) break;
  }
  TimeMs computed = static_cast<TimeMs>(delay);
  if (max_delay_ms > 0 && computed > max_delay_ms) computed = max_delay_ms;
  if (jitter > 0.0) {
    double span = std::min(1.0, std::max(0.0, jitter));
    double factor = 1.0 + (rng.uniform_double() * 2.0 - 1.0) * span;
    computed = static_cast<TimeMs>(std::llround(static_cast<double>(computed) * factor));
  }
  if (computed < 0) computed = 0;
  if (honor_retry_after && retry_after_ms >= 0) {
    TimeMs ra = retry_after_ms;
    if (max_delay_ms > 0 && ra > max_delay_ms) ra = max_delay_ms;
    if (ra > computed) computed = ra;
  }
  return computed;
}

const char* robots_failure_mode_name(RobotsFailureMode mode) {
  return mode == RobotsFailureMode::Allow ? "allow" : "disallow";
}

bool parse_robots_failure_mode(const std::string& text, RobotsFailureMode* out) {
  std::string t = to_lower_ascii(trim_copy(text));
  if (t == "allow" || t == "open") {
    *out = RobotsFailureMode::Allow;
    return true;
  }
  if (t == "disallow" || t == "closed" || t == "deny") {
    *out = RobotsFailureMode::Disallow;
    return true;
  }
  return false;
}

bool CrawlerConfig::validate(std::string* error) const {
  if (rate.max_concurrency < 1) {
    if (error) *error = "rate.max_concurrency must be >= 1";
    return false;
  }
  if (rate.max_host_concurrency < 1) {
    if (error) *error = "rate.max_host_concurrency must be >= 1";
    return false;
  }
  if (rate.default_host_delay_ms < 0 || rate.max_host_delay_ms < 0) {
    if (error) *error = "host delay values must be >= 0";
    return false;
  }
  if (rate.robots_ttl_ms < 0) {
    if (error) *error = "rate.robots_ttl_ms must be >= 0";
    return false;
  }
  if (rate.user_agent.empty()) {
    if (error) *error = "rate.user_agent must not be empty";
    return false;
  }
  if (retry.max_attempts < 1 || retry.max_attempts > 100) {
    if (error) *error = "retry.max_attempts must be in [1, 100]";
    return false;
  }
  if (retry.base_delay_ms < 0 || retry.max_delay_ms < 0) {
    if (error) *error = "retry delays must be >= 0";
    return false;
  }
  if (retry.multiplier < 1.0 || retry.multiplier > 100.0) {
    if (error) *error = "retry.multiplier must be in [1, 100]";
    return false;
  }
  if (retry.jitter < 0.0 || retry.jitter > 1.0) {
    if (error) *error = "retry.jitter must be in [0, 1]";
    return false;
  }
  for (int s : retry.retry_statuses) {
    if (s < 100 || s > 599) {
      if (error) *error = "retry.retry_statuses entries must be HTTP status codes";
      return false;
    }
  }
  if (limits.max_depth < -1) {
    if (error) *error = "limits.max_depth must be >= -1";
    return false;
  }
  if (max_redirects < 0 || max_redirects > 100) {
    if (error) *error = "max_redirects must be in [0, 100]";
    return false;
  }
  if (timeout_ms < 1) {
    if (error) *error = "timeout_ms must be >= 1";
    return false;
  }
  if (checkpoint.enabled && checkpoint.interval_ms < 0) {
    if (error) *error = "checkpoint.interval_ms must be >= 0";
    return false;
  }
  return true;
}

bool crawler_config_from_json(const json::Value& value, CrawlerConfig* out,
                              std::string* error) {
  if (!out) return false;
  if (!value.is_object()) {
    if (error) *error = "crawler config must be a JSON object";
    return false;
  }
  CrawlerConfig cfg = *out;
  // rate
  if (const json::Value* rate = value.find("rate")) {
    if (!rate->is_object()) {
      if (error) *error = "config.rate must be an object";
      return false;
    }
    std::int64_t i = 0;
    if (!read_int(*rate, "max_concurrency", &i, error)) return false;
    if (rate->find("max_concurrency")) cfg.rate.max_concurrency = static_cast<int>(i);
    if (!read_int(*rate, "max_host_concurrency", &i, error)) return false;
    if (rate->find("max_host_concurrency")) cfg.rate.max_host_concurrency = static_cast<int>(i);
    if (!read_int(*rate, "default_host_delay_ms", &i, error)) return false;
    if (rate->find("default_host_delay_ms")) cfg.rate.default_host_delay_ms = i;
    if (!read_int(*rate, "max_host_delay_ms", &i, error)) return false;
    if (rate->find("max_host_delay_ms")) cfg.rate.max_host_delay_ms = i;
    if (!read_int(*rate, "robots_ttl_ms", &i, error)) return false;
    if (rate->find("robots_ttl_ms")) cfg.rate.robots_ttl_ms = i;
    if (!read_bool(*rate, "respect_crawl_delay", &cfg.rate.respect_crawl_delay, error)) return false;
    if (!read_bool(*rate, "robots_enabled", &cfg.rate.robots_enabled, error)) return false;
    if (!read_string(*rate, "user_agent", &cfg.rate.user_agent, error)) return false;
    if (const json::Value* mode = rate->find("robots_failure_mode")) {
      if (!mode->is_string()) {
        if (error) *error = "config.rate.robots_failure_mode must be a string";
        return false;
      }
      if (!parse_robots_failure_mode(mode->as_string(), &cfg.rate.robots_failure_mode)) {
        if (error) *error = "config.rate.robots_failure_mode must be 'allow' or 'disallow'";
        return false;
      }
    }
  }
  // retry
  if (const json::Value* retry = value.find("retry")) {
    if (!retry->is_object()) {
      if (error) *error = "config.retry must be an object";
      return false;
    }
    std::int64_t i = 0;
    if (!read_int(*retry, "max_attempts", &i, error)) return false;
    if (retry->find("max_attempts")) cfg.retry.max_attempts = static_cast<int>(i);
    if (!read_int(*retry, "base_delay_ms", &i, error)) return false;
    if (retry->find("base_delay_ms")) cfg.retry.base_delay_ms = i;
    if (!read_int(*retry, "max_delay_ms", &i, error)) return false;
    if (retry->find("max_delay_ms")) cfg.retry.max_delay_ms = i;
    if (!read_double(*retry, "multiplier", &cfg.retry.multiplier, error)) return false;
    if (!read_double(*retry, "jitter", &cfg.retry.jitter, error)) return false;
    if (!read_bool(*retry, "honor_retry_after", &cfg.retry.honor_retry_after, error)) return false;
    if (!read_bool(*retry, "retry_transport_errors", &cfg.retry.retry_transport_errors, error)) return false;
    if (const json::Value* statuses = retry->find("retry_statuses")) {
      if (!statuses->is_array()) {
        if (error) *error = "config.retry.retry_statuses must be an array";
        return false;
      }
      cfg.retry.retry_statuses.clear();
      for (const auto& item : statuses->items()) {
        if (!item.is_number()) {
          if (error) *error = "config.retry.retry_statuses entries must be numbers";
          return false;
        }
        cfg.retry.retry_statuses.push_back(static_cast<int>(item.as_int()));
      }
    }
  }
  // limits
  if (const json::Value* limits = value.find("limits")) {
    if (!limits->is_object()) {
      if (error) *error = "config.limits must be an object";
      return false;
    }
    std::int64_t i = 0;
    if (!read_int(*limits, "max_requests", &i, error)) return false;
    if (limits->find("max_requests")) cfg.limits.max_requests = static_cast<std::uint64_t>(std::max<std::int64_t>(0, i));
    if (!read_int(*limits, "max_documents", &i, error)) return false;
    if (limits->find("max_documents")) cfg.limits.max_documents = static_cast<std::uint64_t>(std::max<std::int64_t>(0, i));
    if (!read_int(*limits, "max_queue", &i, error)) return false;
    if (limits->find("max_queue")) cfg.limits.max_queue = static_cast<std::uint64_t>(std::max<std::int64_t>(0, i));
    if (!read_int(*limits, "max_requests_per_host", &i, error)) return false;
    if (limits->find("max_requests_per_host")) cfg.limits.max_requests_per_host = static_cast<std::uint64_t>(std::max<std::int64_t>(0, i));
    if (!read_int(*limits, "max_depth", &i, error)) return false;
    if (limits->find("max_depth")) cfg.limits.max_depth = static_cast<int>(i);
  }
  // checkpoint
  if (const json::Value* cp = value.find("checkpoint")) {
    if (!cp->is_object()) {
      if (error) *error = "config.checkpoint must be an object";
      return false;
    }
    std::int64_t i = 0;
    if (!read_bool(*cp, "enabled", &cfg.checkpoint.enabled, error)) return false;
    if (!read_string(*cp, "path", &cfg.checkpoint.path, error)) return false;
    if (!read_int(*cp, "interval_ms", &i, error)) return false;
    if (cp->find("interval_ms")) cfg.checkpoint.interval_ms = i;
    if (!read_int(*cp, "every_results", &i, error)) return false;
    if (cp->find("every_results")) cfg.checkpoint.every_results = static_cast<std::uint64_t>(std::max<std::int64_t>(0, i));
    if (!read_bool(*cp, "save_on_cancel", &cfg.checkpoint.save_on_cancel, error)) return false;
    if (!read_bool(*cp, "save_on_complete", &cfg.checkpoint.save_on_complete, error)) return false;
  }
  if (!read_bool(value, "follow_redirects", &cfg.follow_redirects, error)) return false;
  if (!read_int(value, "max_redirects", &cfg.max_redirects, error)) return false;
  if (!read_int(value, "timeout_ms", &cfg.timeout_ms, error)) return false;
  if (const json::Value* seed = value.find("rng_seed")) {
    if (!seed->is_number()) {
      if (error) *error = "config.rng_seed must be a number";
      return false;
    }
    cfg.rng_seed = static_cast<std::uint64_t>(std::max<std::int64_t>(0, seed->as_int()));
  }
  if (!cfg.validate(error)) return false;
  *out = std::move(cfg);
  return true;
}

json::Value crawler_config_to_json(const CrawlerConfig& c) {
  json::Value out = json::Value::object();
  json::Value rate = json::Value::object();
  rate["max_concurrency"] = json::Value(c.rate.max_concurrency);
  rate["max_host_concurrency"] = json::Value(c.rate.max_host_concurrency);
  rate["default_host_delay_ms"] = json::Value(c.rate.default_host_delay_ms);
  rate["max_host_delay_ms"] = json::Value(c.rate.max_host_delay_ms);
  rate["respect_crawl_delay"] = json::Value(c.rate.respect_crawl_delay);
  rate["robots_enabled"] = json::Value(c.rate.robots_enabled);
  rate["user_agent"] = json::Value(c.rate.user_agent);
  rate["robots_ttl_ms"] = json::Value(c.rate.robots_ttl_ms);
  rate["robots_failure_mode"] = json::Value(robots_failure_mode_name(c.rate.robots_failure_mode));
  out["rate"] = std::move(rate);

  json::Value retry = json::Value::object();
  retry["max_attempts"] = json::Value(c.retry.max_attempts);
  retry["base_delay_ms"] = json::Value(c.retry.base_delay_ms);
  retry["max_delay_ms"] = json::Value(c.retry.max_delay_ms);
  retry["multiplier"] = json::Value(c.retry.multiplier);
  retry["jitter"] = json::Value(c.retry.jitter);
  retry["honor_retry_after"] = json::Value(c.retry.honor_retry_after);
  retry["retry_transport_errors"] = json::Value(c.retry.retry_transport_errors);
  json::Value statuses = json::Value::array();
  for (int s : c.retry.retry_statuses) statuses.push(json::Value(s));
  retry["retry_statuses"] = std::move(statuses);
  out["retry"] = std::move(retry);

  json::Value limits = json::Value::object();
  limits["max_requests"] = json::Value(c.limits.max_requests);
  limits["max_documents"] = json::Value(c.limits.max_documents);
  limits["max_queue"] = json::Value(c.limits.max_queue);
  limits["max_requests_per_host"] = json::Value(c.limits.max_requests_per_host);
  limits["max_depth"] = json::Value(c.limits.max_depth);
  out["limits"] = std::move(limits);

  json::Value cp = json::Value::object();
  cp["enabled"] = json::Value(c.checkpoint.enabled);
  cp["path"] = json::Value(c.checkpoint.path);
  cp["interval_ms"] = json::Value(c.checkpoint.interval_ms);
  cp["every_results"] = json::Value(c.checkpoint.every_results);
  cp["save_on_cancel"] = json::Value(c.checkpoint.save_on_cancel);
  cp["save_on_complete"] = json::Value(c.checkpoint.save_on_complete);
  out["checkpoint"] = std::move(cp);

  out["follow_redirects"] = json::Value(c.follow_redirects);
  out["max_redirects"] = json::Value(c.max_redirects);
  out["timeout_ms"] = json::Value(c.timeout_ms);
  out["rng_seed"] = json::Value(c.rng_seed);
  return out;
}

}  // namespace qwan::scrape
