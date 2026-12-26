#pragma once

// Pluggable source adapter interface and generic source-agnostic adapters.
// A source adapter declares seed URLs (entry kind), can parse discovery
// responses to emit follow-up links, and can persist an adapter-specific
// cursor. No site/source names are hardcoded anywhere in the framework.

#include "fetch.hpp"
#include "frontier.hpp"
#include "json.hpp"
#include "types.hpp"

#include <functional>
#include <map>
#include <memory>
#include <string>
#include <vector>

namespace qwan::scrape {

struct AdapterServices {
  HtmlLinkParser* html_parser = nullptr;  // optional A30 parser
};

struct AdapterSeed {
  std::string url;
  TaskKind kind = TaskKind::Page;
  int priority = 0;
  int depth = 0;
};

struct AdapterLink {
  std::string url;  // may be relative to the response URL; engine resolves it
  TaskKind kind = TaskKind::Page;
  int priority = 0;
};

struct AdapterOutput {
  std::vector<AdapterLink> links;
  // Optional delay hint is deliberately not included: rate limiting is owned
  // by the engine/host scheduler.
};

class SourceAdapter {
 public:
  virtual ~SourceAdapter() = default;
  // Stable kind name used as the registry key ("sitemap", "feed", ...).
  virtual std::string kind() const = 0;
  // Validates and loads adapter-specific configuration.
  virtual bool configure(const json::Value& config, std::string* error) = 0;
  // Initial URLs emitted when the crawl starts (or resumes).
  virtual std::vector<AdapterSeed> seeds() const = 0;
  // The task kind assigned to seeds() by this adapter.
  virtual TaskKind entry_kind() const = 0;
  // Called for every successful response belonging to this source. Discovery
  // adapters parse sitemap/feed/index responses and emit links; for Page
  // responses the engine also delivers the document to the DocumentSink.
  virtual void on_response(const FetchResponse& response, const CrawlTask& task,
                           AdapterOutput* out, std::string* error) = 0;
  // Persist adapter cursor state in checkpoints (default: empty object).
  virtual json::Value save_cursor() const { return json::Value::object(); }
  virtual bool load_cursor(const json::Value& cursor, std::string* error) {
    (void)cursor;
    (void)error;
    return true;
  }
  virtual bool is_document_kind(TaskKind kind) const { return kind == TaskKind::Page; }
  virtual void bind_services(AdapterServices /*services*/) {}
  // Optional end-of-run hook for adapters that buffer state.
  virtual void flush() {}
};

// Generic XML sitemap adapter: handles <urlset><url><loc>, <sitemapindex>
// nested sitemaps, and plain-text one-URL-per-line sitemaps.
// Config:
//   sitemaps: [url, ...]       (alias: urls)
//   follow_sitemap_index: bool (default true)
//   max_child_sitemaps: int    (default 0 = unlimited)
//   plain_text: bool           (default true; fall back when no XML tags)
class SitemapAdapter final : public SourceAdapter {
 public:
  std::string kind() const override { return "sitemap"; }
  bool configure(const json::Value& config, std::string* error) override;
  std::vector<AdapterSeed> seeds() const override;
  TaskKind entry_kind() const override { return TaskKind::Sitemap; }
  void on_response(const FetchResponse& response, const CrawlTask& task,
                   AdapterOutput* out, std::string* error) override;
  json::Value save_cursor() const override;
  bool load_cursor(const json::Value& cursor, std::string* error) override;
  bool is_document_kind(TaskKind kind) const override { return kind == TaskKind::Page; }

 private:
  std::vector<std::string> sitemaps_;
  bool follow_index_ = true;
  int max_child_sitemaps_ = 0;
  bool plain_text_fallback_ = true;
  std::uint64_t sitemaps_processed_ = 0;
  std::uint64_t child_sitemaps_emitted_ = 0;
  std::string last_sitemap_url_;
};

// Generic RSS 2.0 / Atom feed adapter. Extracts entry links and follows
// rel="next" pagination links when enabled.
// Config:
//   feeds: [url, ...]          (alias: urls)
//   follow_pagination: bool    (default true)
class FeedAdapter final : public SourceAdapter {
 public:
  std::string kind() const override { return "feed"; }
  bool configure(const json::Value& config, std::string* error) override;
  std::vector<AdapterSeed> seeds() const override;
  TaskKind entry_kind() const override { return TaskKind::Feed; }
  void on_response(const FetchResponse& response, const CrawlTask& task,
                   AdapterOutput* out, std::string* error) override;
  json::Value save_cursor() const override;
  bool load_cursor(const json::Value& cursor, std::string* error) override;
  bool is_document_kind(TaskKind kind) const override { return kind == TaskKind::Page; }

 private:
  std::vector<std::string> feeds_;
  bool follow_pagination_ = true;
  std::uint64_t feeds_processed_ = 0;
  std::string last_feed_url_;
  std::string next_feed_url_;
};

// Generic link-list adapter. Seeds are a user-provided list of URLs supplied
// inline or from a text file (one URL per line, blank/# lines ignored).
// Config:
//   urls: [url, ...]           (alias: links)
//   file: "path/to/urls.txt"   (relative paths resolved by the caller)
class LinkListAdapter final : public SourceAdapter {
 public:
  std::string kind() const override { return "link_list"; }
  bool configure(const json::Value& config, std::string* error) override;
  std::vector<AdapterSeed> seeds() const override;
  TaskKind entry_kind() const override { return TaskKind::Page; }
  void on_response(const FetchResponse& response, const CrawlTask& task,
                   AdapterOutput* out, std::string* error) override;
  json::Value save_cursor() const override;
  bool load_cursor(const json::Value& cursor, std::string* error) override;

 private:
  std::vector<std::string> urls_;
  std::uint64_t emitted_ = 0;
  std::string last_url_;
};

// Link-following HTML adapter. Page responses are parsed with the injected
// A30 HtmlLinkParser when available, otherwise with a small built-in <a href>
// / <link href> scanner.
// Config:
//   seeds: [url, ...]          (aliases: start_urls, urls)
class HtmlCrawlAdapter final : public SourceAdapter {
 public:
  std::string kind() const override { return "html"; }
  bool configure(const json::Value& config, std::string* error) override;
  std::vector<AdapterSeed> seeds() const override;
  TaskKind entry_kind() const override { return TaskKind::Page; }
  void on_response(const FetchResponse& response, const CrawlTask& task,
                   AdapterOutput* out, std::string* error) override;
  json::Value save_cursor() const override;
  bool load_cursor(const json::Value& cursor, std::string* error) override;
  void bind_services(AdapterServices services) override { html_parser_ = services.html_parser; }

 private:
  std::vector<std::string> seeds_;
  HtmlLinkParser* html_parser_ = nullptr;
  std::uint64_t pages_processed_ = 0;
  std::uint64_t links_emitted_ = 0;
};

class AdapterRegistry {
 public:
  using Factory = std::function<std::unique_ptr<SourceAdapter>(
      const json::Value& config, AdapterServices services, std::string* error)>;

  void register_adapter(const std::string& kind, Factory factory);
  bool has(const std::string& kind) const;
  std::vector<std::string> kinds() const;
  std::unique_ptr<SourceAdapter> create(const std::string& kind,
                                        const json::Value& config,
                                        AdapterServices services,
                                        std::string* error) const;

  // Process-wide registry preloaded with sitemap, feed, link_list, html.
  static AdapterRegistry& builtins();

 private:
  std::map<std::string, Factory> factories_;
};

void register_builtin_adapters(AdapterRegistry& registry);

// XML/text parsing helpers (also exposed for custom adapters/tests).
std::string xml_decode_entities(const std::string& text);
std::string html_to_text_snippet(const std::string& html);  // title/first text

}  // namespace qwan::scrape
