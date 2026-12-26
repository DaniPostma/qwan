#pragma once

// Cursor/checkpoint persistence: JSON snapshot of frontier tasks, seen URLs,
// adapter cursors, host scheduler state, RNG/id counters, and stats. Written
// atomically (temp file + fsync + rename) so interrupted crawls resume cleanly.

#include "frontier.hpp"
#include "json.hpp"
#include "stats.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

constexpr int kCheckpointVersion = 1;

struct CrawlCheckpoint {
  int version = kCheckpointVersion;
  TimeMs saved_at_ms = 0;
  std::uint64_t next_task_id = 1;
  std::uint64_t next_sequence = 1;
  std::uint64_t rng_state = 0;
  std::vector<CrawlTask> pending;
  SeenStore seen;
  std::map<std::string, json::Value> adapter_cursors;
  std::map<std::string, HostState> host_states;
  CrawlStats stats;
  std::vector<std::string> source_ids;
};

json::Value crawl_task_to_json(const CrawlTask& task);
bool crawl_task_from_json(const json::Value& value, CrawlTask* out, std::string* error);

json::Value checkpoint_to_json(const CrawlCheckpoint& checkpoint);
bool checkpoint_from_json(const json::Value& value, CrawlCheckpoint* out,
                          std::string* error);
std::string serialize_checkpoint(const CrawlCheckpoint& checkpoint, int indent = 0);
bool parse_checkpoint(const std::string& text, CrawlCheckpoint* out, std::string* error);

bool save_checkpoint_file(const std::string& path, const CrawlCheckpoint& checkpoint,
                          std::string* error);
bool load_checkpoint_file(const std::string& path, CrawlCheckpoint* out, std::string* error);
bool checkpoint_file_exists(const std::string& path);

}  // namespace qwan::scrape
