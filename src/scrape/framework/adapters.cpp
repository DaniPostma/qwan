#include "adapters.hpp"

#include "url.hpp"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <map>
#include <memory>
#include <utility>

namespace qwan::scrape {
namespace {

std::string lower(const std::string& s) {
  std::string out = s;
  for (char& c : out) {
    if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
  }
  return out;
}

std::size_t find_ci(const std::string& hay, const std::string& needle, std::size_t start) {
  if (needle.empty()) return start;
  if (start >= hay.size() || needle.size() > hay.size()) return std::string::npos;
  for (std::size_t i = start; i + needle.size() <= hay.size(); ++i) {
    bool ok = true;
    for (std::size_t j = 0; j < needle.size(); ++j) {
      unsigned char a = static_cast<unsigned char>(hay[i + j]);
      unsigned char b = static_cast<unsigned char>(needle[j]);
      if (a >= 'A' && a <= 'Z') a = static_cast<unsigned char>(a - 'A' + 'a');
      if (b >= 'A' && b <= 'Z') b = static_cast<unsigned char>(b - 'A' + 'a');
      if (a != b) {
        ok = false;
        break;
      }
    }
    if (ok) return i;
  }
  return std::string::npos;
}

void append_utf8_cp(unsigned cp, std::string& out) {
  if (cp <= 0x7F) {
    out.push_back(static_cast<char>(cp));
  } else if (cp <= 0x7FF) {
    out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else if (cp <= 0xFFFF) {
    out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else {
    out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
    out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  }
}

std::string strip_cdata(const std::string& s) {
  std::string out = s;
  std::size_t pos = 0;
  while ((pos = out.find("<![CDATA[", pos)) != std::string::npos) {
    out.erase(pos, 9);
  }
  pos = 0;
  while ((pos = out.find("]]>", pos)) != std::string::npos) {
    out.erase(pos, 3);
  }
  return out;
}

struct XmlTagView {
  std::string name;
  std::map<std::string, std::string> attrs;
  bool self_closing = false;
  std::string text;
};

using XmlTagCallback = std::function<void(const XmlTagView&)>;

void parse_attrs(const std::string& raw, std::map<std::string, std::string>& attrs) {
  std::size_t i = 0;
  while (i < raw.size()) {
    while (i < raw.size() && std::isspace(static_cast<unsigned char>(raw[i]))) ++i;
    if (i >= raw.size()) break;
    if (raw[i] == '/') {
      ++i;
      continue;
    }
    std::size_t ns = i;
    while (i < raw.size() && !std::isspace(static_cast<unsigned char>(raw[i])) &&
           raw[i] != '=' && raw[i] != '/') {
      ++i;
    }
    std::string name = lower(raw.substr(ns, i - ns));
    while (i < raw.size() && std::isspace(static_cast<unsigned char>(raw[i]))) ++i;
    std::string value;
    if (i < raw.size() && raw[i] == '=') {
      ++i;
      while (i < raw.size() && std::isspace(static_cast<unsigned char>(raw[i]))) ++i;
      if (i < raw.size() && (raw[i] == '"' || raw[i] == '\'')) {
        char quote = raw[i++];
        std::size_t vs = i;
        while (i < raw.size() && raw[i] != quote) ++i;
        value = raw.substr(vs, i - vs);
        if (i < raw.size()) ++i;
      } else {
        std::size_t vs = i;
        while (i < raw.size() && !std::isspace(static_cast<unsigned char>(raw[i])) &&
               raw[i] != '/') {
          ++i;
        }
        value = raw.substr(vs, i - vs);
      }
    }
    if (!name.empty()) attrs[name] = xml_decode_entities(value);
  }
}

void scan_xml_tags(const std::string& xml, const XmlTagCallback& callback) {
  std::size_t pos = 0;
  while (true) {
    std::size_t lt = xml.find('<', pos);
    if (lt == std::string::npos) break;
    if (xml.compare(lt, 4, "<!--") == 0) {
      std::size_t end = xml.find("-->", lt + 4);
      if (end == std::string::npos) break;
      pos = end + 3;
      continue;
    }
    if (xml.compare(lt, 9, "<![CDATA[") == 0) {
      std::size_t end = xml.find("]]>", lt + 9);
      if (end == std::string::npos) break;
      pos = end + 3;
      continue;
    }
    if (lt + 1 < xml.size() && (xml[lt + 1] == '?' || xml[lt + 1] == '!')) {
      std::size_t end = xml.find('>', lt + 2);
      if (end == std::string::npos) break;
      pos = end + 1;
      continue;
    }
    std::size_t i = lt + 1;
    char quote = 0;
    bool closed = false;
    while (i < xml.size()) {
      char c = xml[i];
      if (quote != 0) {
        if (c == quote) quote = 0;
      } else if (c == '"' || c == '\'') {
        quote = c;
      } else if (c == '>') {
        closed = true;
        break;
      }
      ++i;
    }
    if (!closed) break;
    std::string raw = xml.substr(lt + 1, i - (lt + 1));
    pos = i + 1;
    raw = trim_copy(raw);
    if (raw.empty() || raw[0] == '/' || raw[0] == '?') continue;
    bool self_closing = false;
    if (raw.back() == '/') {
      self_closing = true;
      raw.pop_back();
      raw = trim_copy(raw);
      if (raw.empty()) continue;
    }
    std::size_t name_end = 0;
    while (name_end < raw.size() &&
           !std::isspace(static_cast<unsigned char>(raw[name_end])) && raw[name_end] != '/') {
      ++name_end;
    }
    std::string name = lower(raw.substr(0, name_end));
    if (name.empty()) continue;
    XmlTagView tag;
    tag.name = name;
    tag.self_closing = self_closing;
    parse_attrs(raw.substr(name_end), tag.attrs);
    if (!self_closing) {
      std::string needle = "</" + name;
      std::size_t search = pos;
      while (true) {
        std::size_t p = find_ci(xml, needle, search);
        if (p == std::string::npos) break;
        std::size_t after = p + needle.size();
        if (after < xml.size() && (xml[after] == '>' ||
                                   std::isspace(static_cast<unsigned char>(xml[after])))) {
          std::string raw_text = xml.substr(pos, p - pos);
          tag.text = trim_copy(xml_decode_entities(strip_cdata(raw_text)));
          std::size_t gt = xml.find('>', after);
          pos = (gt == std::string::npos) ? xml.size() : gt + 1;
          break;
        }
        search = p + 1;
      }
    }
    callback(tag);
  }
}

std::vector<std::string> string_array(const json::Value& config,
                                      const std::vector<std::string>& keys) {
  std::vector<std::string> out;
  for (const auto& key : keys) {
    const json::Value* v = config.find(key);
    if (!v) continue;
    if (v->is_array()) {
      for (const auto& item : v->items()) {
        if (item.is_string() && !trim_copy(item.as_string()).empty()) {
          out.push_back(trim_copy(item.as_string()));
        }
      }
    } else if (v->is_string() && !trim_copy(v->as_string()).empty()) {
      out.push_back(trim_copy(v->as_string()));
    }
  }
  return out;
}

bool read_bool_field(const json::Value& cfg, const char* key, bool default_value,
                     bool* out, std::string* error) {
  const json::Value* v = cfg.find(key);
  if (!v) {
    *out = default_value;
    return true;
  }
  if (!v->is_bool()) {
    if (error) *error = std::string("adapter config '") + key + "' must be a boolean";
    return false;
  }
  *out = v->as_bool();
  return true;
}

}  // namespace

std::string xml_decode_entities(const std::string& text) {
  std::string out;
  out.reserve(text.size());
  std::size_t i = 0;
  while (i < text.size()) {
    if (text[i] != '&') {
      out.push_back(text[i++]);
      continue;
    }
    std::size_t semi = text.find(';', i + 1);
    if (semi == std::string::npos || semi - i > 12) {
      out.push_back(text[i++]);
      continue;
    }
    std::string ent = text.substr(i + 1, semi - (i + 1));
    if (ent == "amp") {
      out.push_back('&');
    } else if (ent == "lt") {
      out.push_back('<');
    } else if (ent == "gt") {
      out.push_back('>');
    } else if (ent == "quot") {
      out.push_back('"');
    } else if (ent == "apos") {
      out.push_back('\'');
    } else if (!ent.empty() && ent[0] == '#') {
      unsigned cp = 0;
      bool ok = false;
      if (ent.size() > 2 && (ent[1] == 'x' || ent[1] == 'X')) {
        ok = true;
        for (std::size_t k = 2; k < ent.size(); ++k) {
          char c = ent[k];
          unsigned v = 0;
          if (c >= '0' && c <= '9') v = static_cast<unsigned>(c - '0');
          else if (c >= 'a' && c <= 'f') v = static_cast<unsigned>(c - 'a' + 10);
          else if (c >= 'A' && c <= 'F') v = static_cast<unsigned>(c - 'A' + 10);
          else { ok = false; break; }
          cp = cp * 16 + v;
          if (cp > 0x10FFFF) { ok = false; break; }
        }
      } else if (ent.size() > 1) {
        ok = true;
        for (std::size_t k = 1; k < ent.size(); ++k) {
          char c = ent[k];
          if (c < '0' || c > '9') { ok = false; break; }
          cp = cp * 10 + static_cast<unsigned>(c - '0');
          if (cp > 0x10FFFF) { ok = false; break; }
        }
      }
      if (ok) {
        append_utf8_cp(cp, out);
      } else {
        out.append(text, i, semi - i + 1);
      }
    } else {
      out.append(text, i, semi - i + 1);
    }
    i = semi + 1;
  }
  return out;
}

std::string html_to_text_snippet(const std::string& html) {
  std::string out;
  bool in_tag = false;
  for (char c : html) {
    if (c == '<') {
      in_tag = true;
      continue;
    }
    if (c == '>') {
      in_tag = false;
      continue;
    }
    if (!in_tag) {
      out.push_back(c);
      if (out.size() >= 200) break;
    }
  }
  return trim_copy(xml_decode_entities(out));
}

// ---------------------------------------------------------------------------
// SitemapAdapter
// ---------------------------------------------------------------------------

bool SitemapAdapter::configure(const json::Value& config, std::string* error) {
  if (!config.is_object()) {
    if (error) *error = "sitemap adapter config must be an object";
    return false;
  }
  sitemaps_ = string_array(config, {"sitemaps", "urls"});
  if (sitemaps_.empty()) {
    if (error) *error = "sitemap adapter requires 'sitemaps' (or 'urls')";
    return false;
  }
  if (!read_bool_field(config, "follow_sitemap_index", true, &follow_index_, error)) return false;
  if (!read_bool_field(config, "plain_text", true, &plain_text_fallback_, error)) return false;
  if (const json::Value* v = config.find("max_child_sitemaps")) {
    if (!v->is_number()) {
      if (error) *error = "sitemap config 'max_child_sitemaps' must be a number";
      return false;
    }
    max_child_sitemaps_ = static_cast<int>(v->as_int(0));
  }
  return true;
}

std::vector<AdapterSeed> SitemapAdapter::seeds() const {
  std::vector<AdapterSeed> out;
  for (const auto& url : sitemaps_) {
    AdapterSeed seed;
    seed.url = url;
    seed.kind = TaskKind::Sitemap;
    seed.priority = 10;
    out.push_back(std::move(seed));
  }
  return out;
}

void SitemapAdapter::on_response(const FetchResponse& response, const CrawlTask& task,
                                 AdapterOutput* out, std::string* error) {
  if (!out) return;
  if (task.kind != TaskKind::Sitemap) return;
  ++sitemaps_processed_;
  last_sitemap_url_ = task.url;
  const std::string& body = response.body;
  bool is_index = find_ci(body, "<sitemapindex", 0) != std::string::npos ||
                  find_ci(body, ":sitemapindex", 0) != std::string::npos;
  std::vector<std::string> locs;
  scan_xml_tags(body, [&](const XmlTagView& tag) {
    if (tag.name == "loc" || ends_with(tag.name, ":loc")) {
      std::string value = trim_copy(tag.text);
      if (!value.empty()) locs.push_back(value);
    }
  });
  if (locs.empty() && plain_text_fallback_ && body.find('<') == std::string::npos) {
    std::size_t start = 0;
    while (start <= body.size()) {
      std::size_t end = body.find('\n', start);
      if (end == std::string::npos) end = body.size();
      std::string line = trim_copy(body.substr(start, end - start));
      if (!line.empty() && line[0] != '#') locs.push_back(line);
      if (end == body.size()) break;
      start = end + 1;
    }
  }
  if (locs.empty()) {
    if (error) *error = "sitemap contained no <loc> entries";
    return;
  }
  for (const auto& loc : locs) {
    AdapterLink link;
    link.url = loc;
    if (is_index) {
      if (!follow_index_) continue;
      if (max_child_sitemaps_ > 0 &&
          child_sitemaps_emitted_ >= static_cast<std::uint64_t>(max_child_sitemaps_)) {
        continue;
      }
      link.kind = TaskKind::Sitemap;
      link.priority = 10;
      ++child_sitemaps_emitted_;
    } else {
      link.kind = TaskKind::Page;
      link.priority = 0;
    }
    out->links.push_back(std::move(link));
  }
}

json::Value SitemapAdapter::save_cursor() const {
  json::Value obj = json::Value::object();
  obj["kind"] = json::Value("sitemap");
  obj["sitemaps_processed"] = json::Value(sitemaps_processed_);
  obj["child_sitemaps_emitted"] = json::Value(child_sitemaps_emitted_);
  obj["last_sitemap_url"] = json::Value(last_sitemap_url_);
  return obj;
}

bool SitemapAdapter::load_cursor(const json::Value& cursor, std::string* error) {
  if (!cursor.is_object()) {
    if (error) *error = "sitemap cursor must be an object";
    return false;
  }
  if (const json::Value* v = cursor.find("sitemaps_processed")) {
    sitemaps_processed_ = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  }
  if (const json::Value* v = cursor.find("child_sitemaps_emitted")) {
    child_sitemaps_emitted_ = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  }
  if (const json::Value* v = cursor.find("last_sitemap_url")) last_sitemap_url_ = v->string_or("");
  return true;
}

// ---------------------------------------------------------------------------
// FeedAdapter
// ---------------------------------------------------------------------------

bool FeedAdapter::configure(const json::Value& config, std::string* error) {
  if (!config.is_object()) {
    if (error) *error = "feed adapter config must be an object";
    return false;
  }
  feeds_ = string_array(config, {"feeds", "urls"});
  if (feeds_.empty()) {
    if (error) *error = "feed adapter requires 'feeds' (or 'urls')";
    return false;
  }
  if (!read_bool_field(config, "follow_pagination", true, &follow_pagination_, error)) return false;
  return true;
}

std::vector<AdapterSeed> FeedAdapter::seeds() const {
  std::vector<AdapterSeed> out;
  for (const auto& url : feeds_) {
    AdapterSeed seed;
    seed.url = url;
    seed.kind = TaskKind::Feed;
    seed.priority = 10;
    out.push_back(std::move(seed));
  }
  return out;
}

void FeedAdapter::on_response(const FetchResponse& response, const CrawlTask& task,
                              AdapterOutput* out, std::string* error) {
  (void)error;
  if (!out) return;
  if (task.kind != TaskKind::Feed) return;
  ++feeds_processed_;
  last_feed_url_ = task.url;
  scan_xml_tags(response.body, [&](const XmlTagView& tag) {
    if (tag.name != "link" && !ends_with(tag.name, ":link")) return;
    auto href_it = tag.attrs.find("href");
    if (href_it != tag.attrs.end() && !href_it->second.empty()) {
      std::string rel;
      auto rel_it = tag.attrs.find("rel");
      if (rel_it != tag.attrs.end()) rel = lower(trim_copy(rel_it->second));
      if (rel == "next") {
        if (follow_pagination_) {
          AdapterLink link;
          link.url = href_it->second;
          link.kind = TaskKind::Feed;
          link.priority = 5;
          next_feed_url_ = link.url;
          out->links.push_back(std::move(link));
        }
        return;
      }
      if (rel.empty() || rel == "alternate") {
        AdapterLink link;
        link.url = href_it->second;
        link.kind = TaskKind::Page;
        out->links.push_back(std::move(link));
      }
      return;
    }
    std::string text = trim_copy(tag.text);
    if (!text.empty()) {
      AdapterLink link;
      link.url = text;
      link.kind = TaskKind::Page;
      out->links.push_back(std::move(link));
    }
  });
}

json::Value FeedAdapter::save_cursor() const {
  json::Value obj = json::Value::object();
  obj["kind"] = json::Value("feed");
  obj["feeds_processed"] = json::Value(feeds_processed_);
  obj["last_feed_url"] = json::Value(last_feed_url_);
  obj["next_feed_url"] = json::Value(next_feed_url_);
  return obj;
}

bool FeedAdapter::load_cursor(const json::Value& cursor, std::string* error) {
  if (!cursor.is_object()) {
    if (error) *error = "feed cursor must be an object";
    return false;
  }
  if (const json::Value* v = cursor.find("feeds_processed")) {
    feeds_processed_ = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  }
  if (const json::Value* v = cursor.find("last_feed_url")) last_feed_url_ = v->string_or("");
  if (const json::Value* v = cursor.find("next_feed_url")) next_feed_url_ = v->string_or("");
  return true;
}

// ---------------------------------------------------------------------------
// LinkListAdapter
// ---------------------------------------------------------------------------

bool LinkListAdapter::configure(const json::Value& config, std::string* error) {
  if (!config.is_object()) {
    if (error) *error = "link_list adapter config must be an object";
    return false;
  }
  urls_ = string_array(config, {"urls", "links"});
  if (const json::Value* file = config.find("file")) {
    if (!file->is_string()) {
      if (error) *error = "link_list config 'file' must be a string";
      return false;
    }
    std::ifstream in(file->as_string(), std::ios::binary);
    if (!in) {
      if (error) *error = "link_list adapter cannot open file: " + file->as_string();
      return false;
    }
    std::string line;
    while (std::getline(in, line)) {
      std::string t = trim_copy(line);
      if (t.empty() || t[0] == '#') continue;
      urls_.push_back(t);
    }
  }
  if (urls_.empty()) {
    if (error) *error = "link_list adapter requires 'urls'/'links' or 'file'";
    return false;
  }
  return true;
}

std::vector<AdapterSeed> LinkListAdapter::seeds() const {
  std::vector<AdapterSeed> out;
  for (const auto& url : urls_) {
    AdapterSeed seed;
    seed.url = url;
    seed.kind = TaskKind::Page;
    seed.priority = 0;
    out.push_back(std::move(seed));
  }
  return out;
}

void LinkListAdapter::on_response(const FetchResponse& response, const CrawlTask& task,
                                  AdapterOutput* out, std::string* error) {
  (void)response;
  (void)out;
  (void)error;
  ++emitted_;
  last_url_ = task.url;
}

json::Value LinkListAdapter::save_cursor() const {
  json::Value obj = json::Value::object();
  obj["kind"] = json::Value("link_list");
  obj["total"] = json::Value(urls_.size());
  obj["processed"] = json::Value(emitted_);
  obj["last_url"] = json::Value(last_url_);
  return obj;
}

bool LinkListAdapter::load_cursor(const json::Value& cursor, std::string* error) {
  if (!cursor.is_object()) {
    if (error) *error = "link_list cursor must be an object";
    return false;
  }
  if (const json::Value* v = cursor.find("processed")) {
    emitted_ = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  }
  if (const json::Value* v = cursor.find("last_url")) last_url_ = v->string_or("");
  return true;
}

// ---------------------------------------------------------------------------
// HtmlCrawlAdapter
// ---------------------------------------------------------------------------

bool HtmlCrawlAdapter::configure(const json::Value& config, std::string* error) {
  if (!config.is_object()) {
    if (error) *error = "html adapter config must be an object";
    return false;
  }
  seeds_ = string_array(config, {"seeds", "start_urls", "urls"});
  if (seeds_.empty()) {
    if (error) *error = "html adapter requires 'seeds' (or 'start_urls'/'urls')";
    return false;
  }
  return true;
}

std::vector<AdapterSeed> HtmlCrawlAdapter::seeds() const {
  std::vector<AdapterSeed> out;
  for (const auto& url : seeds_) {
    AdapterSeed seed;
    seed.url = url;
    seed.kind = TaskKind::Page;
    seed.priority = 0;
    out.push_back(std::move(seed));
  }
  return out;
}

void HtmlCrawlAdapter::on_response(const FetchResponse& response, const CrawlTask& task,
                                   AdapterOutput* out, std::string* error) {
  if (!out) return;
  ++pages_processed_;
  const std::string base = response.final_url.empty() ? task.url : response.final_url;
  std::vector<std::string> raw_links;
  if (html_parser_) {
    try {
      html_parser_->extract_links(response.body, response.content_type(), base, raw_links);
    } catch (const std::exception& e) {
      if (error) *error = std::string("html link parser failed: ") + e.what();
      return;
    } catch (...) {
      if (error) *error = "html link parser failed";
      return;
    }
  } else {
    scan_xml_tags(response.body, [&](const XmlTagView& tag) {
      if (tag.name != "a" && tag.name != "area" && tag.name != "link") return;
      auto it = tag.attrs.find("href");
      if (it == tag.attrs.end() || it->second.empty()) return;
      if (tag.name == "link") {
        auto rel = tag.attrs.find("rel");
        if (rel != tag.attrs.end()) {
          std::string r = lower(trim_copy(rel->second));
          if (r.find("canonical") == std::string::npos && r.find("alternate") == std::string::npos) {
            return;
          }
        }
      }
      raw_links.push_back(it->second);
    });
  }
  for (const auto& raw : raw_links) {
    std::string t = trim_copy(raw);
    if (t.empty()) continue;
    if (starts_with(t, "#") || starts_with(lower(t), "javascript:") ||
        starts_with(lower(t), "mailto:")) {
      continue;
    }
    AdapterLink link;
    link.url = t;
    link.kind = TaskKind::Page;
    out->links.push_back(std::move(link));
    ++links_emitted_;
  }
}

json::Value HtmlCrawlAdapter::save_cursor() const {
  json::Value obj = json::Value::object();
  obj["kind"] = json::Value("html");
  obj["pages_processed"] = json::Value(pages_processed_);
  obj["links_emitted"] = json::Value(links_emitted_);
  return obj;
}

bool HtmlCrawlAdapter::load_cursor(const json::Value& cursor, std::string* error) {
  if (!cursor.is_object()) {
    if (error) *error = "html cursor must be an object";
    return false;
  }
  if (const json::Value* v = cursor.find("pages_processed")) {
    pages_processed_ = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  }
  if (const json::Value* v = cursor.find("links_emitted")) {
    links_emitted_ = static_cast<std::uint64_t>(std::max<std::int64_t>(0, v->as_int(0)));
  }
  return true;
}

// ---------------------------------------------------------------------------
// AdapterRegistry
// ---------------------------------------------------------------------------

void register_builtin_adapters(AdapterRegistry& registry) {
  registry.register_adapter(
      "sitemap",
      [](const json::Value& cfg, AdapterServices, std::string* err)
          -> std::unique_ptr<SourceAdapter> {
        auto adapter = std::make_unique<SitemapAdapter>();
        if (!adapter->configure(cfg, err)) return nullptr;
        return adapter;
      });
  registry.register_adapter(
      "feed",
      [](const json::Value& cfg, AdapterServices, std::string* err)
          -> std::unique_ptr<SourceAdapter> {
        auto adapter = std::make_unique<FeedAdapter>();
        if (!adapter->configure(cfg, err)) return nullptr;
        return adapter;
      });
  registry.register_adapter(
      "link_list",
      [](const json::Value& cfg, AdapterServices, std::string* err)
          -> std::unique_ptr<SourceAdapter> {
        auto adapter = std::make_unique<LinkListAdapter>();
        if (!adapter->configure(cfg, err)) return nullptr;
        return adapter;
      });
  registry.register_adapter(
      "html",
      [](const json::Value& cfg, AdapterServices services, std::string* err)
          -> std::unique_ptr<SourceAdapter> {
        auto adapter = std::make_unique<HtmlCrawlAdapter>();
        if (!adapter->configure(cfg, err)) return nullptr;
        adapter->bind_services(services);
        return adapter;
      });
}

void AdapterRegistry::register_adapter(const std::string& kind, Factory factory) {
  factories_[kind] = std::move(factory);
}

bool AdapterRegistry::has(const std::string& kind) const {
  return factories_.find(kind) != factories_.end();
}

std::vector<std::string> AdapterRegistry::kinds() const {
  std::vector<std::string> out;
  for (const auto& kv : factories_) out.push_back(kv.first);
  return out;
}

std::unique_ptr<SourceAdapter> AdapterRegistry::create(const std::string& kind,
                                                       const json::Value& config,
                                                       AdapterServices services,
                                                       std::string* error) const {
  auto it = factories_.find(kind);
  if (it == factories_.end()) {
    if (error) *error = "unknown source adapter kind '" + kind + "'";
    return nullptr;
  }
  if (!it->second) {
    if (error) *error = "source adapter factory for '" + kind + "' is empty";
    return nullptr;
  }
  return it->second(config, services, error);
}

AdapterRegistry& AdapterRegistry::builtins() {
  static AdapterRegistry registry;
  static const bool initialized = []() {
    register_builtin_adapters(registry);
    return true;
  }();
  (void)initialized;
  return registry;
}

}  // namespace qwan::scrape
