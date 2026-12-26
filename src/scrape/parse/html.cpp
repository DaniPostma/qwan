#include "html.hpp"

#include "../fetch/url.hpp"
#include "encoding.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <cstdlib>
#include <map>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace qwan::scrape {
namespace {

char lower_ascii(char c) {
    return (c >= 'A' && c <= 'Z') ? static_cast<char>(c - 'A' + 'a') : c;
}
std::string lower_str(const std::string& s) {
    std::string out = s;
    for (char& c : out) c = lower_ascii(c);
    return out;
}
std::string trim_str(const std::string& s) {
    std::size_t a = 0;
    std::size_t b = s.size();
    while (a < b && (s[a] == ' ' || s[a] == '\t' || s[a] == '\r' || s[a] == '\n')) ++a;
    while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\r' ||
                     s[b - 1] == '\n')) {
        --b;
    }
    return s.substr(a, b - a);
}
bool starts_with_ci(const std::string& s, std::size_t pos, const char* lit) {
    std::size_t i = 0;
    while (lit[i] != '\0') {
        if (pos + i >= s.size()) return false;
        if (lower_ascii(s[pos + i]) != lower_ascii(lit[i])) return false;
        ++i;
    }
    return true;
}

const std::unordered_map<std::string, std::string>& named_entities() {
    static const std::unordered_map<std::string, std::string> kMap = {
        {"amp", "&"}, {"lt", "<"}, {"gt", ">"}, {"quot", "\""},
        {"apos", "'"}, {"nbsp", "\xC2\xA0"}, {"iexcl", "\xC2\xA1"},
        {"cent", "\xC2\xA2"}, {"pound", "\xC2\xA3"}, {"curren", "\xC2\xA4"},
        {"yen", "\xC2\xA5"}, {"brvbar", "\xC2\xA6"}, {"sect", "\xC2\xA7"},
        {"uml", "\xC2\xA8"}, {"copy", "\xC2\xA9"}, {"ordf", "\xC2\xAA"},
        {"laquo", "\xC2\xAB"}, {"not", "\xC2\xAC"}, {"shy", "\xC2\xAD"},
        {"reg", "\xC2\xAE"}, {"macr", "\xC2\xAF"}, {"deg", "\xC2\xB0"},
        {"plusmn", "\xC2\xB1"}, {"sup2", "\xC2\xB2"}, {"sup3", "\xC2\xB3"},
        {"acute", "\xC2\xB4"}, {"micro", "\xC2\xB5"}, {"para", "\xC2\xB6"},
        {"middot", "\xC2\xB7"}, {"cedil", "\xC2\xB8"}, {"sup1", "\xC2\xB9"},
        {"ordm", "\xC2\xBA"}, {"raquo", "\xC2\xBB"}, {"frac14", "\xC2\xBC"},
        {"frac12", "\xC2\xBD"}, {"frac34", "\xC2\xBE"}, {"iquest", "\xC2\xBF"},
        {"Agrave", "\xC3\x80"}, {"Aacute", "\xC3\x81"}, {"Acirc", "\xC3\x82"},
        {"Atilde", "\xC3\x83"}, {"Auml", "\xC3\x84"}, {"Aring", "\xC3\x85"},
        {"AElig", "\xC3\x86"}, {"Ccedil", "\xC3\x87"}, {"Egrave", "\xC3\x88"},
        {"Eacute", "\xC3\x89"}, {"Ecirc", "\xC3\x8A"}, {"Euml", "\xC3\x8B"},
        {"Igrave", "\xC3\x8C"}, {"Iacute", "\xC3\x8D"}, {"Icirc", "\xC3\x8E"},
        {"Iuml", "\xC3\x8F"}, {"Ntilde", "\xC3\x91"}, {"Ograve", "\xC3\x92"},
        {"Oacute", "\xC3\x93"}, {"Ocirc", "\xC3\x94"}, {"Otilde", "\xC3\x95"},
        {"Ouml", "\xC3\x96"}, {"times", "\xC3\x97"}, {"Oslash", "\xC3\x98"},
        {"Ugrave", "\xC3\x99"}, {"Uacute", "\xC3\x9A"}, {"Ucirc", "\xC3\x9B"},
        {"Uuml", "\xC3\x9C"}, {"Yacute", "\xC3\x9D"}, {"szlig", "\xC3\x9F"},
        {"agrave", "\xC3\xA0"}, {"aacute", "\xC3\xA1"}, {"acirc", "\xC3\xA2"},
        {"atilde", "\xC3\xA3"}, {"auml", "\xC3\xA4"}, {"aring", "\xC3\xA5"},
        {"aelig", "\xC3\xA6"}, {"ccedil", "\xC3\xA7"}, {"egrave", "\xC3\xA8"},
        {"eacute", "\xC3\xA9"}, {"ecirc", "\xC3\xAA"}, {"euml", "\xC3\xAB"},
        {"igrave", "\xC3\xAC"}, {"iacute", "\xC3\xAD"}, {"icirc", "\xC3\xAE"},
        {"iuml", "\xC3\xAF"}, {"ntilde", "\xC3\xB1"}, {"ograve", "\xC3\xB2"},
        {"oacute", "\xC3\xB3"}, {"ocirc", "\xC3\xB4"}, {"otilde", "\xC3\xB5"},
        {"ouml", "\xC3\xB6"}, {"divide", "\xC3\xB7"}, {"oslash", "\xC3\xB8"},
        {"ugrave", "\xC3\xB9"}, {"uacute", "\xC3\xBA"}, {"ucirc", "\xC3\xBB"},
        {"uuml", "\xC3\xBC"}, {"yacute", "\xC3\xBD"}, {"yuml", "\xC3\xBF"},
        {"OElig", "\xC5\x92"}, {"oelig", "\xC5\x93"}, {"Scaron", "\xC5\xA0"},
        {"scaron", "\xC5\xA1"}, {"Yuml", "\xC5\xB8"}, {"fnof", "\xC6\x92"},
        {"circ", "\xCB\x86"}, {"tilde", "\xCB\x9C"},
        {"Alpha", "\xCE\x91"}, {"Beta", "\xCE\x92"}, {"Gamma", "\xCE\x93"},
        {"Delta", "\xCE\x94"}, {"Epsilon", "\xCE\x95"}, {"Zeta", "\xCE\x96"},
        {"Eta", "\xCE\x97"}, {"Theta", "\xCE\x98"}, {"Iota", "\xCE\x99"},
        {"Kappa", "\xCE\x9A"}, {"Lambda", "\xCE\x9B"}, {"Mu", "\xCE\x9C"},
        {"Nu", "\xCE\x9D"}, {"Xi", "\xCE\x9E"}, {"Omicron", "\xCE\x9F"},
        {"Pi", "\xCE\xA0"}, {"Rho", "\xCE\xA1"}, {"Sigma", "\xCE\xA3"},
        {"Tau", "\xCE\xA4"}, {"Upsilon", "\xCE\xA5"}, {"Phi", "\xCE\xA6"},
        {"Chi", "\xCE\xA7"}, {"Psi", "\xCE\xA8"}, {"Omega", "\xCE\xA9"},
        {"alpha", "\xCE\xB1"}, {"beta", "\xCE\xB2"}, {"gamma", "\xCE\xB3"},
        {"delta", "\xCE\xB4"}, {"epsilon", "\xCE\xB5"}, {"zeta", "\xCE\xB6"},
        {"eta", "\xCE\xB7"}, {"theta", "\xCE\xB8"}, {"iota", "\xCE\xB9"},
        {"kappa", "\xCE\xBA"}, {"lambda", "\xCE\xBB"}, {"mu", "\xCE\xBC"},
        {"nu", "\xCE\xBD"}, {"xi", "\xCE\xBE"}, {"omicron", "\xCE\xBF"},
        {"pi", "\xCF\x80"}, {"rho", "\xCF\x81"}, {"sigmaf", "\xCF\x82"},
        {"sigma", "\xCF\x83"}, {"tau", "\xCF\x84"}, {"upsilon", "\xCF\x85"},
        {"phi", "\xCF\x86"}, {"chi", "\xCF\x87"}, {"psi", "\xCF\x88"},
        {"omega", "\xCF\x89"}, {"thetasym", "\xCF\x91"}, {"upsih", "\xCF\x92"},
        {"piv", "\xCF\x96"},
        {"ensp", "\xE2\x80\x82"}, {"emsp", "\xE2\x80\x83"},
        {"thinsp", "\xE2\x80\x89"}, {"zwnj", "\xE2\x80\x8C"},
        {"zwj", "\xE2\x80\x8D"}, {"lrm", "\xE2\x80\x8E"},
        {"rlm", "\xE2\x80\x8F"}, {"ndash", "\xE2\x80\x93"},
        {"mdash", "\xE2\x80\x94"}, {"lsquo", "\xE2\x80\x98"},
        {"rsquo", "\xE2\x80\x99"}, {"sbquo", "\xE2\x80\x9A"},
        {"ldquo", "\xE2\x80\x9C"}, {"rdquo", "\xE2\x80\x9D"},
        {"bdquo", "\xE2\x80\x9E"}, {"dagger", "\xE2\x80\xA0"},
        {"Dagger", "\xE2\x80\xA1"}, {"bull", "\xE2\x80\xA2"},
        {"hellip", "\xE2\x80\xA6"}, {"permil", "\xE2\x80\xB0"},
        {"prime", "\xE2\x80\xB2"}, {"Prime", "\xE2\x80\xB3"},
        {"lsaquo", "\xE2\x80\xB9"}, {"rsaquo", "\xE2\x80\xBA"},
        {"oline", "\xE2\x80\xBE"}, {"frasl", "\xE2\x81\x84"},
        {"euro", "\xE2\x82\xAC"}, {"image", "\xE2\x84\x91"},
        {"weierp", "\xE2\x84\x98"}, {"real", "\xE2\x84\x9C"},
        {"trade", "\xE2\x84\xA2"}, {"alefsym", "\xE2\x84\xB5"},
        {"larr", "\xE2\x86\x90"}, {"uarr", "\xE2\x86\x91"},
        {"rarr", "\xE2\x86\x92"}, {"darr", "\xE2\x86\x93"},
        {"harr", "\xE2\x86\x94"}, {"crarr", "\xE2\x86\xB5"},
        {"lArr", "\xE2\x87\x90"}, {"uArr", "\xE2\x87\x91"},
        {"rArr", "\xE2\x87\x92"}, {"dArr", "\xE2\x87\x93"},
        {"hArr", "\xE2\x87\x94"}, {"forall", "\xE2\x88\x80"},
        {"part", "\xE2\x88\x82"}, {"exist", "\xE2\x88\x83"},
        {"empty", "\xE2\x88\x85"}, {"nabla", "\xE2\x88\x87"},
        {"isin", "\xE2\x88\x88"}, {"notin", "\xE2\x88\x89"},
        {"ni", "\xE2\x88\x8B"}, {"prod", "\xE2\x88\x8F"},
        {"sum", "\xE2\x88\x91"}, {"minus", "\xE2\x88\x92"},
        {"lowast", "\xE2\x88\x97"}, {"radic", "\xE2\x88\x9A"},
        {"prop", "\xE2\x88\x9D"}, {"infin", "\xE2\x88\x9E"},
        {"ang", "\xE2\x88\xA0"}, {"and", "\xE2\x88\xA7"},
        {"or", "\xE2\x88\xA8"}, {"cap", "\xE2\x88\xA9"},
        {"cup", "\xE2\x88\xAA"}, {"int", "\xE2\x88\xAB"},
        {"there4", "\xE2\x88\xB4"}, {"sim", "\xE2\x88\xBC"},
        {"cong", "\xE2\x89\x85"}, {"asymp", "\xE2\x89\x88"},
        {"ne", "\xE2\x89\xA0"}, {"equiv", "\xE2\x89\xA1"},
        {"le", "\xE2\x89\xA4"}, {"ge", "\xE2\x89\xA5"},
        {"sub", "\xE2\x8A\x82"}, {"sup", "\xE2\x8A\x83"},
        {"nsub", "\xE2\x8A\x84"}, {"sube", "\xE2\x8A\x86"},
        {"supe", "\xE2\x8A\x87"}, {"oplus", "\xE2\x8A\x95"},
        {"otimes", "\xE2\x8A\x97"}, {"perp", "\xE2\x8A\xA5"},
        {"sdot", "\xE2\x8B\x85"}, {"lceil", "\xE2\x8C\x88"},
        {"rceil", "\xE2\x8C\x89"}, {"lfloor", "\xE2\x8C\x8A"},
        {"rfloor", "\xE2\x8C\x8B"}, {"lang", "\xE2\x8C\xA9"},
        {"rang", "\xE2\x8C\xAA"}, {"loz", "\xE2\x97\x8A"},
        {"spades", "\xE2\x99\xA0"}, {"clubs", "\xE2\x99\xA3"},
        {"hearts", "\xE2\x99\xA5"}, {"diams", "\xE2\x99\xA6"},
    };
    return kMap;
}

bool is_alpha_char(char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}
bool is_digit_char(char c) { return c >= '0' && c <= '9'; }
bool is_ws_char(char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v';
}

bool is_void_tag(const std::string& tag) {
    static const std::unordered_set<std::string> k = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr"};
    return k.count(tag) != 0;
}
bool is_raw_text_tag(const std::string& tag) {
    return tag == "script" || tag == "style" || tag == "title" ||
           tag == "textarea" || tag == "xmp" || tag == "iframe" ||
           tag == "noembed" || tag == "noframes";
}
bool is_block_tag(const std::string& tag) {
    static const std::unordered_set<std::string> k = {
        "address", "article", "aside", "blockquote", "body", "caption", "dd",
        "details", "dialog", "div", "dl", "dt", "fieldset", "figcaption",
        "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
        "head", "header", "hgroup", "hr", "html", "li", "main", "nav", "ol",
        "p", "pre", "section", "summary", "table", "tbody", "td", "tfoot",
        "th", "thead", "tr", "ul"};
    return k.count(tag) != 0;
}
bool is_heading_tag(const std::string& tag) {
    return tag == "h1" || tag == "h2" || tag == "h3" || tag == "h4" ||
           tag == "h5" || tag == "h6";
}
bool is_positive_token(const std::string& t) {
    static const std::unordered_set<std::string> k = {
        "article", "main", "content", "post", "entry", "story", "body",
        "text", "markdown", "prose", "document", "page", "blog", "wiki",
        "mw-parser-output", "articlebody", "post-content", "entry-content",
        "main-content", "content-body"};
    return k.count(t) != 0;
}
bool is_negative_token(const std::string& t) {
    static const std::unordered_set<std::string> k = {
        "nav", "navigation", "navbar", "menu", "menubar", "footer",
        "sidebar", "aside", "comment", "comments", "share", "sharing",
        "social", "related", "recommend", "recommended", "recommendations",
        "promo", "promotion", "ad", "ads", "advert", "advertisement",
        "advertising", "sponsor", "sponsored", "cookie", "cookies", "consent",
        "banner", "breadcrumb", "breadcrumbs", "toolbar", "modal", "popup",
        "newsletter", "subscribe", "subscription", "pagination", "pager",
        "widget", "widgets", "login", "signin", "signup", "search",
        "disclaimer", "copyright", "masthead", "skip-link", "menu-content",
        "site-header", "site-footer", "global-header", "global-footer"};
    return k.count(t) != 0;
}

}  // namespace

std::string decode_html_entities(const std::string& input, bool in_attribute) {
    std::string out;
    out.reserve(input.size());
    const auto& named = named_entities();
    std::size_t i = 0;
    while (i < input.size()) {
        char c = input[i];
        if (c != '&') {
            out.push_back(c);
            ++i;
            continue;
        }
        std::size_t semi = input.find(';', i + 1);
        std::size_t max_look = std::min(input.size(), i + 12);
        if (semi == std::string::npos || semi >= max_look) {
            // Legacy entities without semicolons: only decode common ones when
            // followed by a non-alphanumeric character.
            std::size_t j = i + 1;
            while (j < max_look && std::isalnum(static_cast<unsigned char>(input[j]))) ++j;
            std::string word = input.substr(i + 1, j - (i + 1));
            if ((word == "amp" || word == "lt" || word == "gt" || word == "quot" ||
                 word == "nbsp") &&
                (j >= input.size() ||
                 !std::isalnum(static_cast<unsigned char>(input[j])))) {
                out += named.at(word);
                i = j;
                continue;
            }
            out.push_back('&');
            ++i;
            continue;
        }
        std::string body = input.substr(i + 1, semi - i - 1);
        if (!body.empty() && body[0] == '#') {
            uint32_t cp = 0;
            bool valid = false;
            if (body.size() >= 2 && (body[1] == 'x' || body[1] == 'X')) {
                if (body.size() > 2 && body.size() <= 10) {
                    valid = true;
                    for (std::size_t k = 2; k < body.size(); ++k) {
                        char h = body[k];
                        int v = -1;
                        if (h >= '0' && h <= '9') v = h - '0';
                        else if (h >= 'a' && h <= 'f') v = h - 'a' + 10;
                        else if (h >= 'A' && h <= 'F') v = h - 'A' + 10;
                        else { valid = false; break; }
                        cp = cp * 16 + static_cast<uint32_t>(v);
                        if (cp > 0x10FFFF) { valid = false; break; }
                    }
                }
            } else if (!body.empty() && body.size() <= 8) {
                valid = true;
                for (std::size_t k = 1; k < body.size(); ++k) {
                    if (!is_digit_char(body[k])) { valid = false; break; }
                    cp = cp * 10 + static_cast<uint32_t>(body[k] - '0');
                    if (cp > 0x10FFFF) { valid = false; break; }
                }
            }
            if (valid) {
                if (cp == 0 || (cp >= 0xD800 && cp <= 0xDFFF) || cp > 0x10FFFF) {
                    out += "\xEF\xBF\xBD";
                } else {
                    out += encode_utf8(cp);
                }
                i = semi + 1;
                continue;
            }
            out.push_back('&');
            ++i;
            continue;
        }
        auto it = named.find(body);
        if (it != named.end()) {
            out += it->second;
            i = semi + 1;
            continue;
        }
        // Case-insensitive match for a few mixed-case entities.
        bool matched = false;
        for (const auto& kv : named) {
            if (lower_str(kv.first) == lower_str(body)) {
                out += kv.second;
                matched = true;
                break;
            }
        }
        if (matched) {
            i = semi + 1;
            continue;
        }
        if (in_attribute && body.empty()) {
            out.push_back('&');
            ++i;
            continue;
        }
        out.push_back('&');
        ++i;
    }
    return out;
}

std::string normalize_html_text(const std::string& input) {
    std::string out;
    std::string line;
    bool pending_blank = false;
    auto flush_line = [&]() {
        std::string norm;
        bool space = false;
        for (char c : line) {
            if (c == ' ' || c == '\t' || c == '\r' || c == '\f' || c == '\v') {
                space = true;
            } else {
                if (space && !norm.empty()) norm.push_back(' ');
                space = false;
                norm.push_back(c);
            }
        }
        // trim trailing
        while (!norm.empty() && norm.back() == ' ') norm.pop_back();
        if (!norm.empty()) {
            if (pending_blank && !out.empty()) out.push_back('\n');
            if (!out.empty()) out.push_back('\n');
            out += norm;
            pending_blank = false;
        } else if (!out.empty()) {
            pending_blank = true;
        }
        line.clear();
    };
    for (char c : input) {
        if (c == '\n') flush_line();
        else line.push_back(c);
    }
    flush_line();
    return out;
}

namespace {

struct HtmlAttr {
    std::string name;
    std::string value;
};

struct Node {
    bool is_text = false;
    std::string tag;
    std::string text;
    std::vector<HtmlAttr> attrs;
    std::vector<int> children;
    int parent = -1;
};

const std::string& attr_value(const Node& node, const std::string& name) {
    static const std::string kEmpty;
    for (const HtmlAttr& a : node.attrs) {
        if (a.name == name) return a.value;
    }
    return kEmpty;
}
bool has_attr(const Node& node, const std::string& name) {
    for (const HtmlAttr& a : node.attrs) {
        if (a.name == name) return true;
    }
    return false;
}

std::vector<std::string> tokenize_class_id(const std::string& s) {
    std::vector<std::string> tokens;
    std::string cur;
    auto flush = [&]() {
        if (!cur.empty()) {
            tokens.push_back(cur);
            cur.clear();
        }
    };
    for (unsigned char c : s) {
        if (std::isalnum(c) || c == '_') {
            cur.push_back(static_cast<char>(std::tolower(c)));
        } else if (c == '-') {
            // Split on '-' too, but also keep hyphenated compound tokens by
            // checking below in class_tokens.
            flush();
        } else {
            flush();
        }
    }
    flush();
    return tokens;
}

std::vector<std::string> class_tokens(const Node& node) {
    std::vector<std::string> out;
    for (const HtmlAttr& a : node.attrs) {
        if (a.name != "class" && a.name != "id") continue;
        std::string lower = lower_str(trim_str(a.value));
        if (lower.empty()) continue;
        // Whitespace separated full tokens plus hyphen/underscore parts.
        std::size_t pos = 0;
        while (pos < lower.size()) {
            while (pos < lower.size() && is_ws_char(lower[pos])) ++pos;
            std::size_t start = pos;
            while (pos < lower.size() && !is_ws_char(lower[pos])) ++pos;
            if (pos > start) {
                std::string tok = lower.substr(start, pos - start);
                out.push_back(tok);
                for (const std::string& part : tokenize_class_id(tok)) {
                    if (part != tok) out.push_back(part);
                }
            }
        }
    }
    return out;
}

bool is_hidden_node(const Node& node) {
    if (node.is_text) return false;
    for (const HtmlAttr& a : node.attrs) {
        if (a.name == "hidden") return true;
        if (a.name == "aria-hidden" && lower_str(trim_str(a.value)) == "true") {
            return true;
        }
        if (a.name == "style") {
            std::string style = lower_str(a.value);
            style.erase(std::remove_if(style.begin(), style.end(),
                                       [](unsigned char c) {
                                           return std::isspace(c) != 0;
                                       }),
                        style.end());
            if (style.find("display:none") != std::string::npos ||
                style.find("visibility:hidden") != std::string::npos) {
                return true;
            }
        }
    }
    return false;
}

bool has_negative_class(const Node& node) {
    for (const std::string& tok : class_tokens(node)) {
        if (is_negative_token(tok)) return true;
    }
    return false;
}
bool has_positive_class(const Node& node) {
    for (const std::string& tok : class_tokens(node)) {
        if (is_positive_token(tok)) return true;
    }
    return false;
}

bool is_base_skipped_tag(const std::string& tag) {
    static const std::unordered_set<std::string> k = {
        "script", "style", "noscript", "template", "svg", "canvas", "iframe",
        "object", "embed", "form", "button", "select", "textarea", "option",
        "optgroup", "input", "math", "audio", "video", "source", "track",
        "map", "area", "dialog"};
    return k.count(tag) != 0;
}
bool is_boilerplate_tag(const std::string& tag) {
    static const std::unordered_set<std::string> k = {"nav", "footer", "aside"};
    return k.count(tag) != 0;
}
bool is_role_boilerplate(const Node& node) {
    std::string role = lower_str(trim_str(attr_value(node, "role")));
    return role == "navigation" || role == "banner" || role == "contentinfo" ||
           role == "complementary" || role == "search" || role == "dialog" ||
           role == "alertdialog";
}

bool should_skip_structural(const Node& node, bool skip_negative) {
    if (node.is_text) return false;
    if (is_base_skipped_tag(node.tag)) return true;
    if (is_hidden_node(node)) return true;
    if (is_boilerplate_tag(node.tag)) return true;
    if (is_role_boilerplate(node)) return true;
    if (skip_negative && has_negative_class(node)) return true;
    return false;
}

class HtmlTreeParser {
 public:
    HtmlTreeParser(const std::string& html, const HtmlParseOptions& opts)
        : html_(html), opts_(opts) {}

    bool parse(int& root_out, std::string& error_out, bool& truncated_out) {
        nodes_.reserve(std::min<std::size_t>(opts_.max_nodes, html_.size() / 8 + 16));
        int root = add_element("#root", -1);
        nodes_[0].parent = -1;
        nodes_[0].tag = "#root";
        stack_.push_back(0);
        std::size_t i = 0;
        while (i < html_.size()) {
            if (truncated_) break;
            if (html_[i] == '<') {
                if (i + 1 >= html_.size()) {
                    add_text_escaped(html_.substr(i), false);
                    i = html_.size();
                    break;
                }
                char next = html_[i + 1];
                if (next == '!') {
                    if (starts_with_ci(html_, i, "<!--")) {
                        std::size_t end = html_.find("-->", i + 4);
                        i = end == std::string::npos ? html_.size() : end + 3;
                    } else if (starts_with_ci(html_, i, "<![CDATA[")) {
                        std::size_t end = html_.find("]]>", i + 9);
                        std::size_t stop = end == std::string::npos ? html_.size() : end;
                        add_text(html_.substr(i + 9, stop - (i + 9)), false);
                        i = end == std::string::npos ? html_.size() : end + 3;
                    } else {
                        std::size_t end = html_.find('>', i + 2);
                        i = end == std::string::npos ? html_.size() : end + 1;
                    }
                    continue;
                }
                if (next == '?') {
                    std::size_t end = html_.find('>', i + 2);
                    i = end == std::string::npos ? html_.size() : end + 1;
                    continue;
                }
                if (next == '/') {
                    std::size_t p = i + 2;
                    std::size_t start = p;
                    while (p < html_.size() &&
                           (std::isalnum(static_cast<unsigned char>(html_[p])) ||
                            html_[p] == '-' || html_[p] == ':' || html_[p] == '_')) {
                        ++p;
                    }
                    std::string tag = lower_str(html_.substr(start, p - start));
                    std::size_t end = html_.find('>', p);
                    i = end == std::string::npos ? html_.size() : end + 1;
                    handle_end_tag(tag);
                    continue;
                }
                if (is_alpha_char(next)) {
                    std::size_t start = i + 1;
                    std::size_t p = start;
                    while (p < html_.size() &&
                           (std::isalnum(static_cast<unsigned char>(html_[p])) ||
                            html_[p] == '-' || html_[p] == ':' || html_[p] == '_')) {
                        ++p;
                    }
                    std::string tag = lower_str(html_.substr(start, p - start));
                    std::vector<HtmlAttr> attrs;
                    bool self_closing = false;
                    parse_attributes(p, attrs, self_closing);
                    i = p;
                    if (truncated_) break;
                    auto_close_for_start(tag);
                    int node = add_element(tag, stack_.back());
                    if (node < 0) {
                        truncated_ = true;
                        break;
                    }
                    for (HtmlAttr& a : attrs) {
                        nodes_[static_cast<std::size_t>(node)].attrs.push_back(std::move(a));
                    }
                    bool void_or_self = self_closing || is_void_tag(tag);
                    if (is_raw_text_tag(tag)) {
                        std::size_t content_start = i;
                        std::string close = "</" + tag;
                        std::size_t search = i;
                        std::size_t end_pos = std::string::npos;
                        while (search < html_.size()) {
                            std::size_t found = html_.find("</", search);
                            if (found == std::string::npos) break;
                            if (starts_with_ci(html_, found, close.c_str())) {
                                end_pos = found;
                                break;
                            }
                            search = found + 2;
                        }
                        std::string content = end_pos == std::string::npos
                                                  ? html_.substr(content_start)
                                                  : html_.substr(content_start,
                                                                 end_pos - content_start);
                        if (tag == "title" || tag == "textarea") {
                            if (!content.empty()) {
                                std::string decoded =
                                    opts_.decode_entities
                                        ? decode_html_entities(content, false)
                                        : content;
                                add_text_raw_to(node, decoded);
                            }
                        }
                        if (end_pos == std::string::npos) {
                            i = html_.size();
                        } else {
                            std::size_t after = html_.find('>', end_pos);
                            i = after == std::string::npos ? html_.size() : after + 1;
                        }
                    } else if (!void_or_self) {
                        if (static_cast<int>(stack_.size()) <
                            static_cast<int>(opts_.max_depth)) {
                            stack_.push_back(node);
                        } else {
                            truncated_ = true;
                        }
                    }
                    continue;
                }
                // Stray '<': treat as text.
                add_text_escaped("<", false);
                ++i;
                continue;
            }
            std::size_t next_lt = html_.find('<', i);
            std::size_t end = next_lt == std::string::npos ? html_.size() : next_lt;
            add_text_escaped(html_.substr(i, end - i), false);
            i = end;
        }
        root_out = root;
        error_out = error_;
        truncated_out = truncated_;
        return true;
    }

    std::vector<Node>& nodes() { return nodes_; }

 private:
    int add_element(const std::string& tag, int parent) {
        if (nodes_.size() >= opts_.max_nodes) return -1;
        int idx = static_cast<int>(nodes_.size());
        Node n;
        n.tag = tag;
        n.parent = parent;
        nodes_.push_back(std::move(n));
        if (parent >= 0) nodes_[static_cast<std::size_t>(parent)].children.push_back(idx);
        return idx;
    }
    void add_text_raw_to(int parent, const std::string& text) {
        if (text.empty()) return;
        if (nodes_.size() >= opts_.max_nodes) {
            truncated_ = true;
            return;
        }
        Node n;
        n.is_text = true;
        n.text = text;
        n.parent = parent;
        int idx = static_cast<int>(nodes_.size());
        nodes_.push_back(std::move(n));
        nodes_[static_cast<std::size_t>(parent)].children.push_back(idx);
    }
    void add_text(const std::string& text, bool escaped_already) {
        if (escaped_already || text.empty()) return;
        add_text_raw_to(stack_.back(), text);
    }
    void add_text_escaped(const std::string& raw, bool /*unused*/) {
        if (raw.empty()) return;
        std::string text = opts_.decode_entities ? decode_html_entities(raw, false) : raw;
        int parent = stack_.back();
        // Merge adjacent text nodes to keep the tree compact.
        if (!nodes_[static_cast<std::size_t>(parent)].children.empty()) {
            int last = nodes_[static_cast<std::size_t>(parent)].children.back();
            if (nodes_[static_cast<std::size_t>(last)].is_text) {
                nodes_[static_cast<std::size_t>(last)].text += text;
                return;
            }
        }
        add_text_raw_to(parent, text);
    }
    void handle_end_tag(const std::string& tag) {
        if (tag.empty()) return;
        for (int i = static_cast<int>(stack_.size()) - 1; i >= 1; --i) {
            if (nodes_[static_cast<std::size_t>(stack_[static_cast<std::size_t>(i)])].tag ==
                tag) {
                stack_.resize(static_cast<std::size_t>(i));
                return;
            }
        }
    }
    void pop_if_top(const std::string& tag) {
        while (stack_.size() > 1 &&
               nodes_[static_cast<std::size_t>(stack_.back())].tag == tag) {
            stack_.pop_back();
        }
    }
    void pop_until_tag(const std::string& tag,
                       const std::vector<std::string>& barriers) {
        for (int i = static_cast<int>(stack_.size()) - 1; i >= 1; --i) {
            const std::string& t =
                nodes_[static_cast<std::size_t>(stack_[static_cast<std::size_t>(i)])].tag;
            if (t == tag) {
                stack_.resize(static_cast<std::size_t>(i));
                return;
            }
            if (std::find(barriers.begin(), barriers.end(), t) != barriers.end()) return;
        }
    }
    void auto_close_for_start(const std::string& tag) {
        if (tag == "li") {
            pop_until_tag("li", {"ul", "ol", "menu", "body"});
        } else if (tag == "dt" || tag == "dd") {
            pop_until_tag("dt", {"dl", "body"});
            pop_until_tag("dd", {"dl", "body"});
        } else if (tag == "p" || tag == "address" || tag == "article" ||
                   tag == "aside" || tag == "blockquote" || tag == "div" ||
                   tag == "dl" || tag == "fieldset" || tag == "footer" ||
                   tag == "form" || tag == "h1" || tag == "h2" || tag == "h3" ||
                   tag == "h4" || tag == "h5" || tag == "h6" || tag == "header" ||
                   tag == "hr" || tag == "main" || tag == "nav" || tag == "ol" ||
                   tag == "p" || tag == "pre" || tag == "section" ||
                   tag == "table" || tag == "ul") {
            pop_if_top("p");
        } else if (tag == "tr") {
            pop_until_tag("tr", {"table", "tbody", "thead", "tfoot", "body"});
            pop_until_tag("td", {"tr", "table", "body"});
            pop_until_tag("th", {"tr", "table", "body"});
        } else if (tag == "td" || tag == "th") {
            pop_until_tag("td", {"tr", "table", "body"});
            pop_until_tag("th", {"tr", "table", "body"});
        } else if (tag == "thead" || tag == "tbody" || tag == "tfoot") {
            pop_until_tag("tr", {"table", "body"});
            pop_until_tag("td", {"table", "body"});
            pop_until_tag("th", {"table", "body"});
        } else if (tag == "option") {
            pop_if_top("option");
        } else if (tag == "optgroup") {
            pop_if_top("option");
            pop_if_top("optgroup");
        }
    }
    void parse_attributes(std::size_t& p, std::vector<HtmlAttr>& attrs,
                          bool& self_closing) {
        auto skip_ws = [&]() {
            while (p < html_.size() && is_ws_char(html_[p])) ++p;
        };
        while (p < html_.size()) {
            skip_ws();
            if (p >= html_.size()) break;
            char c = html_[p];
            if (c == '>') {
                ++p;
                break;
            }
            if (c == '/') {
                if (p + 1 < html_.size() && html_[p + 1] == '>') {
                    self_closing = true;
                    p += 2;
                    break;
                }
                ++p;
                continue;
            }
            if (c == '<') {
                // Unterminated tag: leave '<' for next token.
                break;
            }
            if (!(std::isalnum(static_cast<unsigned char>(c)) || c == '-' ||
                  c == '_' || c == ':')) {
                ++p;
                continue;
            }
            std::size_t name_start = p;
            while (p < html_.size() &&
                   (std::isalnum(static_cast<unsigned char>(html_[p])) ||
                    html_[p] == '-' || html_[p] == '_' || html_[p] == ':' ||
                    html_[p] == '.')) {
                ++p;
            }
            std::string name = lower_str(html_.substr(name_start, p - name_start));
            skip_ws();
            std::string value;
            if (p < html_.size() && html_[p] == '=') {
                ++p;
                skip_ws();
                if (p < html_.size() && (html_[p] == '"' || html_[p] == '\'')) {
                    char quote = html_[p++];
                    std::size_t start = p;
                    while (p < html_.size() && html_[p] != quote) ++p;
                    value = html_.substr(start, p - start);
                    if (p < html_.size()) ++p;
                } else {
                    std::size_t start = p;
                    while (p < html_.size() && !is_ws_char(html_[p]) &&
                           html_[p] != '>') {
                        ++p;
                    }
                    value = html_.substr(start, p - start);
                }
                if (opts_.decode_entities) {
                    value = decode_html_entities(value, true);
                }
            }
            if (!name.empty()) attrs.push_back(HtmlAttr{name, value});
        }
    }

    const std::string& html_;
    HtmlParseOptions opts_;
    std::vector<Node> nodes_;
    std::vector<int> stack_;
    std::string error_;
    bool truncated_ = false;
};

struct TextStats {
    std::size_t text_len = 0;
    std::size_t link_len = 0;
    std::size_t punctuation = 0;
    std::size_t paragraphs = 0;
    bool has_text = false;
};

void append_block_break(std::string& out, int newlines) {
    if (out.empty()) return;
    int existing = 0;
    for (std::size_t i = out.size(); i > 0 && out[i - 1] == '\n'; --i) ++existing;
    while (existing < newlines) {
        out.push_back('\n');
        ++existing;
    }
}

void append_inline_space(std::string& out) {
    if (out.empty()) return;
    char last = out.back();
    if (last != ' ' && last != '\n' && last != '\t') out.push_back(' ');
}

class HtmlExtractor {
 public:
    HtmlExtractor(const std::vector<Node>& nodes, const HtmlParseOptions& opts)
        : nodes_(nodes), opts_(opts) {}

    // Computes content statistics bottom-up, skipping base/boilerplate and
    // (when skip_negative) class/id boilerplate.
    TextStats compute_stats(int idx, bool skip_negative,
                            std::vector<TextStats>& memo,
                            std::vector<char>& done) {
        if (done[static_cast<std::size_t>(idx)]) {
            return memo[static_cast<std::size_t>(idx)];
        }
        done[static_cast<std::size_t>(idx)] = 1;
        const Node& node = nodes_[static_cast<std::size_t>(idx)];
        TextStats stats;
        if (node.is_text) {
            stats.text_len = node.text.size();
            stats.punctuation = count_punctuation(node.text);
            stats.has_text = stats.text_len > 0;
            memo[static_cast<std::size_t>(idx)] = stats;
            return stats;
        }
        if (idx != 0 && should_skip_structural(node, skip_negative)) {
            memo[static_cast<std::size_t>(idx)] = stats;
            return stats;
        }
        if (idx != 0 && has_negative_class(node) && skip_negative) {
            memo[static_cast<std::size_t>(idx)] = stats;
            return stats;
        }
        for (int child : node.children) {
            TextStats cs = compute_stats(child, skip_negative, memo, done);
            stats.text_len += cs.text_len;
            stats.link_len += cs.link_len;
            stats.punctuation += cs.punctuation;
            stats.paragraphs += cs.paragraphs;
            stats.has_text = stats.has_text || cs.has_text;
        }
        if (node.tag == "a") {
            stats.link_len = stats.text_len;
        } else if (node.tag == "p") {
            ++stats.paragraphs;
        }
        memo[static_cast<std::size_t>(idx)] = stats;
        return stats;
    }

    std::string extract_text(int root, bool boilerplate_negative) const {
        std::string out;
        extract_recursive(root, out, boilerplate_negative, true);
        return normalize_html_text(out);
    }

    std::string collect_raw_text(int idx) const {
        std::string out;
        collect_raw_recursive(idx, out);
        return normalize_html_text(out);
    }

    int find_body(int root) const {
        for (std::size_t i = 0; i < nodes_.size(); ++i) {
            if (!nodes_[i].is_text && nodes_[i].tag == "body") {
                return static_cast<int>(i);
            }
        }
        return root;
    }

    int find_first_tag(int idx, const std::string& tag) const {
        // Nodes are stored in document pre-order, so linear scan finds the
        // first occurrence.
        for (std::size_t i = 0; i < nodes_.size(); ++i) {
            if (!nodes_[i].is_text && nodes_[i].tag == tag) {
                // Ensure it belongs to the parsed tree (all nodes do).
                return static_cast<int>(i);
            }
        }
        return -1;
    }

    void collect_links(int idx, const std::string& base_url,
                       const HtmlParseOptions& opts,
                       std::vector<HtmlLink>& links,
                       std::size_t& link_text_chars,
                       std::unordered_set<std::string>& seen) const {
        if (links.size() >= opts.max_links) return;
        const Node& node = nodes_[static_cast<std::size_t>(idx)];
        if (node.is_text) return;
        if (is_base_skipped_tag(node.tag) || is_hidden_node(node)) return;
        if (node.tag == "a") {
            std::string href = attr_value(node, "href");
            href = trim_str(href);
            if (!href.empty() && href[0] != '#') {
                std::string lower_href = lower_str(href);
                bool skip_scheme =
                    lower_href.compare(0, 11, "javascript:") == 0 ||
                    lower_href.compare(0, 7, "mailto:") == 0 ||
                    lower_href.compare(0, 5, "tel:") == 0 ||
                    lower_href.compare(0, 5, "data:") == 0 ||
                    lower_href.compare(0, 5, "about:") == 0;
                if (!skip_scheme) {
                    std::string resolved;
                    if (base_url.empty()) {
                        // Only accept already-absolute URLs.
                        resolved = fetch::resolve_url_string(
                            "http://invalid.invalid/", href);
                        if (resolved.compare(0, 20, "http://invalid.invalid") == 0) {
                            resolved.clear();
                        }
                    } else {
                        resolved = fetch::resolve_url_string(base_url, href);
                    }
                    if (!resolved.empty() && seen.insert(resolved).second) {
                        HtmlLink link;
                        link.url = resolved;
                        link.text = collect_raw_text(idx);
                        link.rel = lower_str(trim_str(attr_value(node, "rel")));
                        link.title = trim_str(attr_value(node, "title"));
                        std::string rel = " " + link.rel + " ";
                        link.nofollow = rel.find(" nofollow ") != std::string::npos;
                        link.ugc = rel.find(" ugc ") != std::string::npos;
                        link.sponsored = rel.find(" sponsored ") != std::string::npos;
                        link_text_chars += link.text.size();
                        links.push_back(std::move(link));
                    }
                }
            }
        }
        for (int child : node.children) {
            if (links.size() >= opts.max_links) return;
            collect_links(child, base_url, opts, links, link_text_chars, seen);
        }
    }

 private:
    static std::size_t count_punctuation(const std::string& s) {
        std::size_t n = 0;
        for (char c : s) {
            if (c == '.' || c == ',' || c == ';' || c == ':' || c == '!' ||
                c == '?' || c == ')' || c == '(') {
                ++n;
            }
        }
        return n;
    }

    void collect_raw_recursive(int idx, std::string& out) const {
        const Node& node = nodes_[static_cast<std::size_t>(idx)];
        if (node.is_text) {
            out += node.text;
            return;
        }
        if (is_base_skipped_tag(node.tag) || is_hidden_node(node)) return;
        bool block = is_block_tag(node.tag);
        if (block) append_block_break(out, out.empty() ? 0 : 1);
        for (int child : node.children) collect_raw_recursive(child, out);
        if (block) append_block_break(out, 1);
    }

    void extract_recursive(int idx, std::string& out, bool skip_negative,
                           bool is_root) const {
        const Node& node = nodes_[static_cast<std::size_t>(idx)];
        if (node.is_text) {
            out += node.text;
            return;
        }
        if (!is_root) {
            if (should_skip_structural(node, skip_negative)) return;
            if (skip_negative && has_negative_class(node)) return;
        } else if (is_base_skipped_tag(node.tag) || is_hidden_node(node)) {
            return;
        }
        const std::string& tag = node.tag;
        if (tag == "br") {
            out.push_back('\n');
            return;
        }
        bool block = is_block_tag(tag);
        bool cell = tag == "td" || tag == "th";
        bool row = tag == "tr";
        if (block && !row) {
            if (tag != "td" && tag != "th") append_block_break(out, 1);
        }
        if (tag == "li") append_inline_space(out);
        for (int child : node.children) {
            extract_recursive(child, out, skip_negative, false);
        }
        if (row) {
            append_block_break(out, 1);
        } else if (cell) {
            append_inline_space(out);
        } else if (block) {
            append_block_break(out, 1);
        }
        if (is_heading_tag(tag)) append_block_break(out, 1);
        if (tag == "pre") append_block_break(out, 1);
    }

    const std::vector<Node>& nodes_;
    const HtmlParseOptions& opts_;
};

}  // namespace

std::string html_fragment_to_text(const std::string& html_fragment) {
    HtmlParseOptions opts;
    opts.extract_links = false;
    opts.main_content = false;
    opts.max_nodes = std::min<std::size_t>(50000, html_fragment.size() + 16);
    HtmlParseResult r = parse_html(html_fragment, opts, "");
    if (!r.text.empty()) return r.text;
    return normalize_html_text(decode_html_entities(html_fragment, false));
}

HtmlParseResult parse_html(const std::string& html, const HtmlParseOptions& options,
                           const std::string& base_url) {
    HtmlParseResult result;
    if (html.empty()) {
        result.ok = true;
        return result;
    }
    HtmlParseOptions opts = options;
    if (opts.max_nodes < 32) opts.max_nodes = 32;
    if (opts.max_depth < 8) opts.max_depth = 8;

    int root = -1;
    bool truncated = false;
    HtmlTreeParser parser(html, opts);
    parser.parse(root, result.error, truncated);
    result.truncated = truncated;
    result.ok = true;
    std::vector<Node>& nodes = parser.nodes();
    if (root < 0 || nodes.empty()) return result;

    HtmlExtractor ex(nodes, opts);

    // Effective base URL: <base href> resolved against base_url, if present.
    std::string effective_base = base_url;
    for (const Node& n : nodes) {
        if (n.is_text || n.tag != "base") continue;
        std::string href = trim_str(attr_value(n, "href"));
        if (href.empty()) continue;
        if (!base_url.empty()) {
            std::string resolved = fetch::resolve_url_string(base_url, href);
            if (!resolved.empty()) effective_base = resolved;
        } else if (lower_str(href).compare(0, 7, "http://") == 0 ||
                   lower_str(href).compare(0, 8, "https://") == 0) {
            effective_base = href;
        }
        break;
    }

    int body = ex.find_body(root);

    // Scan metadata elements in document order.
    for (const Node& n : nodes) {
        if (n.is_text) continue;
        if (n.tag == "html" && result.lang.empty()) {
            result.lang = trim_str(attr_value(n, "lang"));
        } else if (n.tag == "title" && result.title.empty()) {
            // Collect title text through the extractor by finding its node
            // index; use the node children directly here.
            std::string title_text;
            std::vector<int> stack;
            for (int child : n.children) stack.push_back(child);
            while (!stack.empty()) {
                int ci = stack.back();
                stack.pop_back();
                const Node& cn = nodes[static_cast<std::size_t>(ci)];
                if (cn.is_text) title_text += cn.text + " ";
                else {
                    for (int ch : cn.children) stack.push_back(ch);
                }
            }
            for (char& c : title_text) {
                if (c == '\n' || c == '\r' || c == '\t') c = ' ';
            }
            result.title = trim_str(title_text);
            // Collapse internal spaces.
            std::string collapsed;
            bool sp = false;
            for (char c : result.title) {
                if (c == ' ') sp = true;
                else {
                    if (sp && !collapsed.empty()) collapsed.push_back(' ');
                    sp = false;
                    collapsed.push_back(c);
                }
            }
            result.title = collapsed;
        } else if (n.tag == "meta") {
            std::string content = attr_value(n, "content");
            std::string charset = attr_value(n, "charset");
            if (!charset.empty() && result.charset_declared.empty()) {
                result.charset_declared = trim_str(charset);
                result.meta.emplace("charset", result.charset_declared);
            }
            std::string name = lower_str(trim_str(attr_value(n, "name")));
            std::string property = lower_str(trim_str(attr_value(n, "property")));
            std::string http_equiv = lower_str(trim_str(attr_value(n, "http-equiv")));
            if (!name.empty()) {
                if (name == "charset" && !content.empty() &&
                    result.charset_declared.empty()) {
                    result.charset_declared = trim_str(content);
                }
                if (result.meta.find(name) == result.meta.end()) {
                    result.meta[name] = content;
                }
            }
            if (!property.empty() &&
                result.meta.find(property) == result.meta.end()) {
                result.meta[property] = content;
            }
            if (!http_equiv.empty()) {
                std::string value = lower_str(content);
                result.meta.emplace("http-equiv:" + http_equiv, content);
                if (http_equiv == "content-type" &&
                    result.charset_declared.empty()) {
                    std::size_t pos = value.find("charset=");
                    if (pos != std::string::npos) {
                        std::string cs = trim_str(
                            content.substr(pos + 8));
                        std::size_t semi = cs.find(';');
                        if (semi != std::string::npos) cs = cs.substr(0, semi);
                        if (!cs.empty() && (cs.front() == '"' || cs.front() == '\'')) {
                            cs = cs.substr(1, cs.size() >= 2 ? cs.size() - 2 : 0);
                        }
                        result.charset_declared = trim_str(cs);
                    }
                }
            }
        } else if (n.tag == "link" && result.canonical_url.empty()) {
            std::string rel = lower_str(trim_str(attr_value(n, "rel")));
            if (rel == "canonical" || rel.find(" canonical ") != std::string::npos) {
                std::string href = trim_str(attr_value(n, "href"));
                if (!href.empty()) {
                    if (!effective_base.empty()) {
                        result.canonical_url =
                            fetch::resolve_url_string(effective_base, href);
                    } else if (lower_str(href).compare(0, 7, "http://") == 0 ||
                               lower_str(href).compare(0, 8, "https://") == 0) {
                        result.canonical_url = href;
                    }
                }
            }
        }
    }

    auto meta_get = [&](const std::string& key) -> std::string {
        auto it = result.meta.find(key);
        return it == result.meta.end() ? std::string() : it->second;
    };
    result.description = trim_str(meta_get("description"));
    if (result.description.empty()) result.description = trim_str(meta_get("og:description"));
    result.site_name = trim_str(meta_get("og:site_name"));
    if (result.site_name.empty()) result.site_name = trim_str(meta_get("application-name"));
    if (result.title.empty()) {
        result.title = trim_str(meta_get("og:title"));
        if (result.title.empty()) result.title = trim_str(meta_get("twitter:title"));
    }
    if (result.canonical_url.empty()) {
        std::string og_url = trim_str(meta_get("og:url"));
        if (!og_url.empty()) {
            if (!effective_base.empty()) {
                result.canonical_url = fetch::resolve_url_string(effective_base, og_url);
            } else {
                result.canonical_url = og_url;
            }
        }
    }

    // Headings.
    for (std::size_t i = 0; i < nodes.size(); ++i) {
        const Node& n = nodes[i];
        if (n.is_text || !is_heading_tag(n.tag)) continue;
        if (is_hidden_node(n)) continue;
        std::string h = ex.collect_raw_text(static_cast<int>(i));
        // Headings can contain line breaks from nested block markup; flatten.
        std::string flat;
        for (char c : h) {
            if (c == '\n') flat.push_back(' ');
            else flat.push_back(c);
        }
        flat = trim_str(flat);
        if (!flat.empty()) {
            result.headings.push_back(flat);
            if (result.headings.size() >= 100) break;
        }
    }
    if (result.title.empty() && !result.headings.empty()) {
        result.title = result.headings.front();
    }

    // Links.
    if (opts.extract_links) {
        std::unordered_set<std::string> seen;
        ex.collect_links(root, effective_base, opts, result.links,
                         result.link_text_chars, seen);
    }

    // Full boilerplate-stripped text.
    result.text = ex.extract_text(body, true);
    if (result.text.empty()) result.text = ex.extract_text(root, false);

    // Main content selection.
    if (opts.main_content) {
        std::vector<TextStats> memo(nodes.size());
        std::vector<char> done(nodes.size(), 0);
        for (std::size_t i = 0; i < nodes.size(); ++i) {
            if (!done[i]) ex.compute_stats(0, true, memo, done);
        }
        double best_score = -1.0;
        int best_node = -1;
        for (std::size_t i = 0; i < nodes.size(); ++i) {
            const Node& n = nodes[i];
            if (n.is_text) continue;
            const std::string& tag = n.tag;
            bool candidate = tag == "article" || tag == "main" || tag == "div" ||
                             tag == "section" || tag == "td" || tag == "body";
            std::string role = lower_str(trim_str(attr_value(n, "role")));
            if (role == "main" || role == "article") candidate = true;
            if (!candidate) continue;
            if (has_negative_class(n)) continue;
            if (is_hidden_node(n) || is_base_skipped_tag(tag)) continue;
            const TextStats& st = memo[i];
            if (st.text_len < 40 || !st.has_text) continue;
            double link_density = static_cast<double>(st.link_len) /
                                  static_cast<double>(st.text_len);
            if (link_density > 0.98) continue;
            double tag_weight = 0.85;
            double bonus = 0.0;
            if (tag == "article" || tag == "main") {
                tag_weight = 1.25;
                bonus += 350.0;
            } else if (role == "main" || role == "article") {
                tag_weight = 1.25;
                bonus += 350.0;
            } else if (tag == "body") {
                tag_weight = 0.55;
            } else if (tag == "td") {
                tag_weight = 0.5;
            }
            if (has_positive_class(n)) bonus += 180.0;
            double punct = static_cast<double>(st.punctuation);
            double para = static_cast<double>(st.paragraphs);
            double base = static_cast<double>(st.text_len) * tag_weight;
            base += std::min(punct * 18.0, 400.0);
            base += std::min(para * 60.0, 600.0);
            double density_factor = 1.0 - std::min(0.95, link_density);
            double score = (base + bonus) * density_factor;
            if (link_density > 0.5 && st.text_len < 600) score *= 0.35;
            if (st.text_len < 120) score *= 0.3;
            if (score > best_score) {
                best_score = score;
                best_node = static_cast<int>(i);
            }
        }
        if (best_node >= 0) {
            result.main_text = ex.extract_text(best_node, true);
        }
    }
    if (result.main_text.empty()) result.main_text = result.text;
    if (result.text.empty()) result.text = result.main_text;
    return result;
}

}  // namespace qwan::scrape
