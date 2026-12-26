#pragma once

// Tolerant HTML tokenizer + tree-lite, entity decoder, metadata/link
// extraction, boilerplate stripping and main-content heuristics.
// C++17 standard library only.

#include <cstddef>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

struct HtmlLink {
    std::string url;    // absolute http(s) URL, resolved against <base>/base_url
    std::string text;   // normalized anchor text
    std::string rel;
    std::string title;
    bool nofollow = false;
    bool ugc = false;
    bool sponsored = false;
};

struct HtmlParseOptions {
    std::size_t max_nodes = 200000;
    std::size_t max_depth = 256;
    std::size_t max_links = 2000;
    bool extract_links = true;
    bool main_content = true;
    bool decode_entities = true;
};

struct HtmlParseResult {
    bool ok = true;
    std::string error;
    bool truncated = false;

    std::string title;
    std::string description;
    std::string canonical_url;
    std::string lang;
    std::string charset_declared;
    std::string site_name;
    std::map<std::string, std::string> meta;
    std::vector<std::string> headings;
    std::vector<HtmlLink> links;
    std::size_t link_text_chars = 0;

    // Boilerplate-stripped readable text from the body.
    std::string text;
    // Heuristically selected main-content text (falls back to text).
    std::string main_text;
};

// Decodes HTML character references (numeric decimal/hex and common named
// entities). Unknown named references are preserved verbatim.
std::string decode_html_entities(const std::string& input,
                                 bool in_attribute = false);

// Collapses runs of spaces/tabs, trims each line, drops empty lines, and joins
// paragraphs with single newlines (at most one blank line retained).
std::string normalize_html_text(const std::string& input);

// Parses an already UTF-8-decoded HTML document. base_url is used to resolve
// <base href>, canonical links and anchor hrefs.
HtmlParseResult parse_html(const std::string& html,
                           const HtmlParseOptions& options = HtmlParseOptions(),
                           const std::string& base_url = "");

// Convenience: decode entities + strip markup into normalized text.
std::string html_fragment_to_text(const std::string& html_fragment);

}  // namespace qwan::scrape
