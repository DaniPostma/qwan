#pragma once

// ---------------------------------------------------------------------------
// Conversational layer for qwan-llm.
//
// Three pieces that the reasoning engine deliberately does not own:
//   1. ConversationBank  — authored social/pattern turns loaded from
//                          dataset/dialogue/patterns/*.jsonl
//   2. SessionMemory     — topic continuity, corrections, salience/decay
//                          driven by dataset/memory/recall_rules.json
//   3. Conversation      — intent classification + the public handle_* calls
//
// Everything here is header-only C++17 with no dependency on python_kb.hpp so
// it can be included from either engine header or a standalone smoke test.
// When no dataset is found the classes degrade to a small built-in set instead
// of failing: a missing dataset must never make the CLI unusable.
// ---------------------------------------------------------------------------

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <map>
#include <memory>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
#include <unistd.h>
#endif

#include <qwan/qbin.hpp>

namespace fs = std::filesystem;

namespace qwan {

// --- small string helpers ------------------------------------------------

inline std::string to_lower(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return s;
}

// Lowercase, alphanumeric only. "What can you do?" -> "whatcanyoudo".
inline std::string canonical(const std::string& raw) {
    std::string out;
    for (char ch : raw) {
        if (std::isalnum(static_cast<unsigned char>(ch))) {
            out += static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
        }
    }
    return out;
}

inline std::string trim_copy(const std::string& s) {
    size_t a = s.find_first_not_of(" \t\r\n");
    if (a == std::string::npos) return "";
    size_t b = s.find_last_not_of(" \t\r\n");
    return s.substr(a, b - a + 1);
}

inline bool file_exists(const std::string& p) {
    std::ifstream f(p);
    return f.good();
}

// Bounded Levenshtein: true when a and b are within maxd edits. Aborts early
// once a row cannot possibly come back under the bound.
inline bool edit_distance_le(const std::string& a, const std::string& b, size_t maxd) {
    if (a == b) return true;
    if (a.size() > b.size() + maxd || b.size() > a.size() + maxd) return false;
    std::vector<size_t> prev(b.size() + 1), cur(b.size() + 1);
    for (size_t j = 0; j <= b.size(); ++j) prev[j] = j;
    for (size_t i = 1; i <= a.size(); ++i) {
        cur[0] = i;
        size_t row_min = cur[0];
        for (size_t j = 1; j <= b.size(); ++j) {
            const size_t cost = (a[i - 1] == b[j - 1]) ? 0 : 1;
            cur[j] = std::min({prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost});
            row_min = std::min(row_min, cur[j]);
        }
        if (row_min > maxd) return false;
        std::swap(prev, cur);
    }
    return prev[b.size()] <= maxd;
}

// "whta" is one adjacent swap away from "what"; plain Levenshtein scores that
// as 2 edits. Transpositions are the most common typo, so they count as 1.
inline bool one_adjacent_swap(const std::string& a, const std::string& b) {
    if (a.size() != b.size() || a.size() < 3) return false;
    size_t i = 0;
    while (i < a.size() && a[i] == b[i]) ++i;
    if (i + 1 >= a.size()) return false;
    if (a[i] != b[i + 1] || a[i + 1] != b[i]) return false;
    return a.compare(i + 2, std::string::npos, b, i + 2, std::string::npos) == 0;
}

inline bool token_close(const std::string& token, const std::string& keyword) {
    if (token == keyword) return true;
    if (one_adjacent_swap(token, keyword)) return true;  // "hwo" -> "who"
    if (keyword.size() < 4) return false;
    const size_t tolerance = keyword.size() >= 7 ? 2 : 1;
    return edit_distance_le(token, keyword, tolerance);
}

inline std::vector<std::string> split_words(const std::string& s) {
    std::vector<std::string> out;
    std::istringstream ws(s);
    std::string w;
    while (ws >> w) out.push_back(w);
    return out;
}

// --- dataset discovery ---------------------------------------------------

// Resolve the dataset root for a globally installed binary. Order:
//   1. QWAN_DATASET (may point at the dataset dir or the repo dir)
//   2. walk up from the real executable path (/proc/self/exe) looking for
//      PINS.json + dialogue/ (works for a symlink in ~/.local/bin because
//      /proc/self/exe resolves to the real file)
//   3. walk up from the current working directory (running inside the repo)
// Returns "" when nothing is found; callers then use built-in responses.
inline std::string dataset_root() {
    const char* env = std::getenv("QWAN_DATASET");
    if (env && *env) {
        std::string e(env);
        if (file_exists(e + "/metadata") && file_exists(e + "/personality")) return e;
        if (file_exists(e + "/dataset/metadata") && file_exists(e + "/dataset/personality")) return e + "/dataset";
    }

    std::vector<std::string> starts;
#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
    char buf[4096];
    ssize_t n = readlink("/proc/self/exe", buf, sizeof(buf) - 1);
    if (n > 0) {
        buf[n] = '\0';
        std::string exe(buf);
        size_t slash = exe.find_last_of('/');
        if (slash != std::string::npos) starts.push_back(exe.substr(0, slash));
    }
    char cwd[4096];
    if (getcwd(cwd, sizeof(cwd)) != nullptr) starts.push_back(cwd);
#else
    starts.push_back(".");
#endif

    for (const auto& start : starts) {
        std::string cur = start;
        for (int up = 0; up < 6; ++up) {
            if (file_exists(cur + "/metadata") && file_exists(cur + "/personality")) return cur;
            if (file_exists(cur + "/dataset/metadata") && file_exists(cur + "/dataset/personality")) return cur + "/dataset";
            size_t slash = cur.find_last_of('/');
            if (slash == std::string::npos || slash == 0) break;
            cur = cur.substr(0, slash);
        }
    }
    return "";
}

// --- minimal JSON readers ------------------------------------------------
// The dataset files are flat, one object per line. A full parser is overkill:
// these read a quoted string or number that follows "key": and stop at the
// closing quote/comma. Escaped quotes in the text are unescaped.

inline std::string json_string_field(const std::string& line, const std::string& key) {
    std::string pat = "\"" + key + "\"";
    size_t k = line.find(pat);
    if (k == std::string::npos) return "";
    size_t colon = line.find(':', k + pat.size());
    if (colon == std::string::npos) return "";
    size_t q = line.find('"', colon + 1);
    if (q == std::string::npos) return "";
    std::string out;
    for (size_t i = q + 1; i < line.size(); ++i) {
        char ch = line[i];
        if (ch == '\\' && i + 1 < line.size()) {
            char esc = line[++i];
            if (esc == 'n') out += '\n';
            else if (esc == 't') out += '\t';
            else out += esc;
            continue;
        }
        if (ch == '"') break;
        out += ch;
    }
    return out;
}

inline bool json_number_field(const std::string& text, const std::string& key, double& out) {
    std::string pat = "\"" + key + "\"";
    size_t k = text.find(pat);
    if (k == std::string::npos) return false;
    size_t colon = text.find(':', k + pat.size());
    if (colon == std::string::npos) return false;
    size_t v = text.find_first_of("-0123456789", colon + 1);
    if (v == std::string::npos) return false;
    size_t end = text.find_first_of(",}\n\r", v);
    if (end == std::string::npos) end = text.size();
    try {
        out = std::stod(text.substr(v, end - v));
    } catch (...) {
        return false;
    }
    return true;
}

inline std::vector<std::string> json_string_array_field(const std::string& text,
                                                        const std::string& key) {
    std::vector<std::string> out;
    std::string pat = "\"" + key + "\"";
    size_t k = text.find(pat);
    if (k == std::string::npos) return out;
    size_t open = text.find('[', k);
    if (open == std::string::npos) return out;
    size_t close = text.find(']', open);
    if (close == std::string::npos) return out;
    size_t i = open + 1;
    while (i < close) {
        if (text[i] != '"') { ++i; continue; }
        std::string item;
        ++i;
        while (i < close && text[i] != '"') {
            if (text[i] == '\\' && i + 1 < close) ++i;
            item += text[i++];
        }
        out.push_back(item);
        ++i;
    }
    return out;
}

// --- pattern bank --------------------------------------------------------

struct SocialPattern {
    std::string id;
    std::string intent;
    std::string act;
    std::string register_;
    std::string move;
    std::string text;
};

class ConversationBank {
  public:
    bool load(const std::string& root) {
        pat_dir_ = root + "/personality/patterns";
        if (!file_exists(pat_dir_ + "/social_turns.jsonl")) pat_dir_ = root + "/dialogue/patterns";
        for (const char* name : {"social_turns.jsonl", "followups.jsonl",
                                 "task_report.jsonl", "reasoning.jsonl",
                                 "voice_extended.jsonl"}) {
            load_jsonl(pat_dir_ + "/" + name);
        }
        return !patterns_.empty();
    }

    bool loaded() const { return !patterns_.empty(); }
    size_t size() const { return patterns_.size(); }
    const std::string& source_dir() const { return pat_dir_; }
    const std::vector<SocialPattern>& all() const { return patterns_; }

    std::vector<std::string> intents() const {
        std::vector<std::string> out;
        for (const auto& p : patterns_) {
            if (std::find(out.begin(), out.end(), p.intent) == out.end()) out.push_back(p.intent);
        }
        return out;
    }

    size_t count_for(const std::string& intent) const {
        size_t n = 0;
        for (const auto& p : patterns_) {
            if (p.intent == intent) ++n;
        }
        return n;
    }

    // Rotate through the variants for an intent so the same input never gets
    // the same sentence twice in a row within a session.
    std::string pick(const std::string& intent,
                     const std::map<std::string, std::string>& slots = {}) const {
        std::vector<const SocialPattern*> matches;
        for (const auto& p : patterns_) {
            if (p.intent == intent) matches.push_back(&p);
        }
        if (matches.empty()) return "";
        int& cursor = cursor_[intent];
        const SocialPattern* chosen = matches[static_cast<size_t>(cursor) % matches.size()];
        ++cursor;
        return fill_slots(chosen->text, slots);
    }

    bool has_move(const std::string& move) const {
        for (const auto& p : patterns_) {
            if (p.move == move) return true;
        }
        return false;
    }

    std::string pick_move(const std::string& move,
                          const std::map<std::string, std::string>& slots = {}) const {
        std::vector<const SocialPattern*> matches;
        for (const auto& p : patterns_) {
            if (p.move == move) matches.push_back(&p);
        }
        if (matches.empty()) return "";
        int& cursor = cursor_["move:" + move];
        const SocialPattern* chosen = matches[static_cast<size_t>(cursor) % matches.size()];
        ++cursor;
        return fill_slots(chosen->text, slots);
    }

    static std::string fill_slots(const std::string& text,
                                  const std::map<std::string, std::string>& slots) {
        std::string out = text;
        for (const auto& [key, value] : slots) {
            std::string token = "{" + key + "}";
            size_t pos = 0;
            while ((pos = out.find(token, pos)) != std::string::npos) {
                out.replace(pos, token.size(), value);
                pos += value.size();
            }
        }
        return out;
    }

  private:
    void load_jsonl(const std::string& path) {
        std::ifstream f(path);
        if (!f.is_open()) return;
        std::string line;
        while (std::getline(f, line)) {
            if (trim_copy(line).empty()) continue;
            SocialPattern p;
            p.id = json_string_field(line, "id");
            p.intent = json_string_field(line, "intent");
            p.act = json_string_field(line, "act");
            p.register_ = json_string_field(line, "register");
            p.move = json_string_field(line, "move");
            p.text = json_string_field(line, "text");
            if (p.id.empty() || p.text.empty() || p.intent.empty()) continue;  // skip junk lines
            patterns_.push_back(std::move(p));
        }
    }

    std::string pat_dir_;
    std::vector<SocialPattern> patterns_;
    mutable std::unordered_map<std::string, int> cursor_;  // rotation state
};

// --- recall rules --------------------------------------------------------

struct RecallRules {
    double default_weight = 0.5;
    double recency_decay = 0.92;
    double emphasis_boost = 0.35;
    double repetition_boost = 0.2;
    double relevance_boost = 0.3;
    double eviction_floor = 0.12;
    double correction_priority = 0.95;
    int max_turns_in_prompt = 12;
    int summarize_after_turns = 24;
    int drop_after_turns = 200;
    std::vector<std::string> correction_markers = {
        "actually", "scratch that", "no wait", "correction",
        "i meant", "instead", "rather than"};
    bool loaded = false;
};

inline RecallRules load_recall_rules(const std::string& root) {
    RecallRules r;
    std::string rules_path = root + "/personality/memory/recall_rules.json";
    if (!file_exists(rules_path)) rules_path = root + "/memory/recall_rules.json";
    std::ifstream f(rules_path);
    if (!f.is_open()) return r;
    std::stringstream buf;
    buf << f.rdbuf();
    const std::string text = buf.str();

    json_number_field(text, "default_weight", r.default_weight);
    json_number_field(text, "recency_decay_per_turn", r.recency_decay);
    json_number_field(text, "explicit_emphasis_boost", r.emphasis_boost);
    json_number_field(text, "repetition_boost", r.repetition_boost);
    json_number_field(text, "task_relevance_boost", r.relevance_boost);
    json_number_field(text, "eviction_floor", r.eviction_floor);
    json_number_field(text, "correction_priority", r.correction_priority);
    double n = 0;
    if (json_number_field(text, "max_turns_in_prompt", n)) r.max_turns_in_prompt = static_cast<int>(n);
    if (json_number_field(text, "summarize_after_turns", n)) r.summarize_after_turns = static_cast<int>(n);
    if (json_number_field(text, "drop_after_turns", n)) r.drop_after_turns = static_cast<int>(n);
    auto markers = json_string_array_field(text, "correction_markers");
    if (!markers.empty()) r.correction_markers = markers;
    r.loaded = true;
    return r;
}

// --- session memory ------------------------------------------------------

// Topic keywords -> display phrase. The canonical keyword stays in the prompt
// so the goal DAG still sees "api"/"ui"/"schema" for follow-up turns.
struct TopicHint {
    const char* keyword;
    const char* display;
};

inline const std::vector<TopicHint>& topic_hints() {
    static const std::vector<TopicHint> hints = {
        {"api", "the API"},          {"endpoint", "the API"},
        {"backend", "the backend"},  {"schema", "the schema"},
        {"database", "the database"},{"migration", "the migration"},
        {"ui", "the UI"},            {"form", "the form"},
        {"frontend", "the frontend"},{"interface", "the interface"},
        {"validation", "validation"},{"valid", "validation"},
        {"auth", "auth"},            {"login", "the login flow"},
        {"test", "the tests"},       {"deploy", "the deploy"},
        {"performance", "performance"}, {"cache", "the cache"},
        {"security", "security"},    {"refactor", "the refactor"},
        {"postgres", "the database"}, {"mysql", "the database"},
        {"sqlite", "the database"},   {"mongo", "the database"},
        {"redis", "the cache"},       {"signup", "the signup flow"},
    };
    return hints;
}

struct Turn {
    std::string role;      // "user" | "assistant"
    std::string text;
    std::string intent;    // social intent or "task"
    std::string topic;     // topic keyword at that turn, "" if none
    double priority = 0.5;
    int index = 0;
};

class SessionMemory {
  public:
    void configure(const RecallRules& rules) { rules_ = rules; }

    const RecallRules& rules() const { return rules_; }

    // ---- persistence -----------------------------------------------------
    // Turns are stored as one JSON object per line so a crash mid-write can
    // only lose the last line. Corrupt lines are skipped on load, never merged
    // into the active state.
    void set_store(std::string path) { store_path_ = std::move(path); }
    const std::string& store_path() const { return store_path_; }

    size_t load() {
        reset();
        if (store_path_.empty()) return 0;
        std::ifstream f(store_path_);
        if (!f.is_open()) return 0;
        std::string line;
        while (std::getline(f, line)) {
            if (trim_copy(line).empty()) continue;
            Turn t;
            t.role = json_string_field(line, "role");
            t.text = json_string_field(line, "text");
            t.intent = json_string_field(line, "intent");
            t.topic = json_string_field(line, "topic");
            double priority = rules_.default_weight;
            double index = 0.0;
            json_number_field(line, "priority", priority);
            json_number_field(line, "index", index);
            t.priority = priority;
            t.index = static_cast<int>(index);
            if (t.text.empty()) continue;
            if (t.role != "user" && t.role != "assistant") continue;

            counter_ = std::max(counter_, t.index + 1);
            if (t.role == "user") {
                last_user_ = t.text;
                if (!t.topic.empty()) topic_keyword_ = t.topic;
                if (t.intent == "correction") {
                    std::string fixed = extract_correction(t.text);
                    if (!fixed.empty()) correction_ = fixed;
                }
            }
            turns_.push_back(std::move(t));
        }
        const size_t cap = static_cast<size_t>(std::max(1, rules_.drop_after_turns));
        if (turns_.size() > cap) {
            turns_.erase(turns_.begin(), turns_.begin() + static_cast<long>(turns_.size() - cap));
        }
        return turns_.size();
    }

    bool save() const {
        if (store_path_.empty()) return false;
        const size_t cap = static_cast<size_t>(std::max(1, rules_.drop_after_turns));
        const size_t start = turns_.size() > cap ? turns_.size() - cap : 0;

        const std::string tmp = store_path_ + ".tmp";
        std::ofstream f(tmp, std::ios::trunc);
        if (!f.is_open()) return false;
        for (size_t i = start; i < turns_.size(); ++i) {
            const Turn& t = turns_[i];
            f << "{\"role\":\"" << escape_json(t.role)
              << "\",\"text\":\"" << escape_json(t.text)
              << "\",\"intent\":\"" << escape_json(t.intent)
              << "\",\"topic\":\"" << escape_json(t.topic)
              << "\",\"priority\":" << t.priority
              << ",\"index\":" << t.index << "}\n";
        }
        f.close();
        if (!f) return false;
        std::remove(store_path_.c_str());
        return std::rename(tmp.c_str(), store_path_.c_str()) == 0;
    }

    void forget() const {
        if (!store_path_.empty()) std::remove(store_path_.c_str());
    }

    static std::string escape_json(const std::string& s) {
        std::string out;
        out.reserve(s.size() + 8);
        for (char c : s) {
            switch (c) {
                case '"': out += "\\\""; break;
                case '\\': out += "\\\\"; break;
                case '\n': out += "\\n"; break;
                case '\r': out += "\\r"; break;
                case '\t': out += "\\t"; break;
                default:
                    if (static_cast<unsigned char>(c) < 0x20) out += ' ';
                    else out += c;
            }
        }
        return out;
    }

    void reset() {
        turns_.clear();
        topic_keyword_.clear();
        last_user_.clear();
        correction_.clear();
        counter_ = 0;
    }

    bool empty() const { return turns_.empty(); }
    size_t turn_count() const { return turns_.size(); }
    int next_index() const { return counter_; }
    const std::string& last_user() const { return last_user_; }
    const std::string& correction() const { return correction_; }
    const std::string& topic_keyword() const { return topic_keyword_; }

    std::string topic_display() const {
        if (topic_keyword_.empty()) return "the current task";
        for (const auto& h : topic_hints()) {
            if (topic_keyword_ == h.keyword) return h.display;
        }
        return topic_keyword_;
    }

    bool is_correction(const std::string& text) const {
        std::string low = to_lower(text);
        for (const auto& marker : rules_.correction_markers) {
            if (low.find(marker) != std::string::npos) return true;
        }
        return false;
    }

    // Text after the correction marker is the new truth; it outranks anything
    // said earlier and is what a later "that" resolves to.
    std::string extract_correction(const std::string& text) const {
        std::string low = to_lower(text);
        size_t best = std::string::npos;
        size_t best_len = 0;
        for (const auto& marker : rules_.correction_markers) {
            size_t p = low.find(marker);
            if (p != std::string::npos && (best == std::string::npos || p < best)) {
                best = p;
                best_len = marker.size();
            }
        }
        if (best == std::string::npos) return trim_copy(text);
        std::string tail = text.substr(best + best_len);
        // Drop leading punctuation/connectors left over from "actually, ...".
        size_t a = tail.find_first_not_of(" \t,:.-\u2014");
        return a == std::string::npos ? trim_copy(text) : trim_copy(tail.substr(a));
    }

    void observe(const std::string& role, const std::string& text,
                 const std::string& intent) {
        decay_all();

        Turn t;
        t.role = role;
        t.text = text;
        t.intent = intent;
        t.index = counter_++;

        if (role == "user") {
            last_user_ = text;
            if (is_correction(text)) {
                correction_ = extract_correction(text);
                t.priority = rules_.correction_priority;
                std::string kw = detect_topic(correction_);
                if (!kw.empty()) topic_keyword_ = kw;
            } else {
                std::string kw = detect_topic(text);
                if (!kw.empty()) topic_keyword_ = kw;
                t.priority = rules_.default_weight;
                if (text.find('!') != std::string::npos || !text.empty()) {
                    // emphasis: short emphatic fragments carry extra weight
                    if (split_words(text).size() <= 3) t.priority += rules_.emphasis_boost;
                }
            }
            t.topic = topic_keyword_;
        } else {
            t.topic = topic_keyword_;
            t.priority = rules_.default_weight;
        }

        turns_.push_back(std::move(t));
        prune();
    }

    // Compact view used for the prompt/context budget: the most salient user
    // turns, newest last, with superseded ones dropped.
    std::string recap(size_t max_turns = 0) const {
        size_t budget = max_turns ? max_turns
                                  : static_cast<size_t>(rules_.max_turns_in_prompt);
        std::vector<const Turn*> kept;
        for (const auto& t : turns_) {
            if (t.role != "user") continue;
            if (t.priority < rules_.eviction_floor) continue;
            kept.push_back(&t);
        }
        if (kept.size() > budget) kept.erase(kept.begin(), kept.end() - budget);
        std::ostringstream out;
        for (const auto* t : kept) {
            if (!t->topic.empty()) out << t->topic << ": ";
            out << t->text << "\n";
        }
        return out.str();
    }

  private:
    static std::string detect_topic(const std::string& text) {
        // Paths are not topics: "/test/test/py" used to pin the session topic to
        // "tests" and leak into every later report.
        std::string cleaned;
        std::istringstream ws(text);
        std::string word;
        while (ws >> word) {
            if (word.find('/') != std::string::npos) continue;
            cleaned += canonical(word);
        }
        for (const auto& h : topic_hints()) {
            if (cleaned.find(h.keyword) != std::string::npos) return h.keyword;
        }
        return "";
    }

    void decay_all() {
        for (auto& t : turns_) t.priority *= rules_.recency_decay;
    }

    void prune() {
        if (static_cast<int>(turns_.size()) > rules_.drop_after_turns) {
            size_t drop = turns_.size() - static_cast<size_t>(rules_.drop_after_turns / 2);
            turns_.erase(turns_.begin(), turns_.begin() + static_cast<long>(drop));
        }
        while (turns_.size() > static_cast<size_t>(rules_.summarize_after_turns)) {
            turns_.erase(turns_.begin());
        }
    }

    RecallRules rules_;
    std::vector<Turn> turns_;
    std::string topic_keyword_;
    std::string last_user_;
    std::string correction_;
    std::string store_path_;
    int counter_ = 0;
};

// --- intent classification ----------------------------------------------

// Exact canonical match first (so "hi", "thanks!", "what can you do" are all
// handled), then greeting-with-filler ("hey there qwan"). Anything carrying a
// real request keeps its words and falls through to the planning pipeline.
inline const std::unordered_map<std::string, std::string>& social_exact() {
    static const std::unordered_map<std::string, std::string> table = {
        {"hi", "greeting"},        {"hey", "greeting"},
        {"hello", "greeting"},     {"hiya", "greeting"},
        {"howdy", "greeting"},     {"yo", "greeting"},
        {"greetings", "greeting"}, {"sup", "greeting"},
        {"morning", "greeting"},   {"goodmorning", "greeting"},
        {"evening", "greeting"},

        {"thanks", "gratitude"},      {"thankyou", "gratitude"},
        {"thankyousomuch", "gratitude"}, {"thx", "gratitude"},
        {"ty", "gratitude"},          {"cheers", "gratitude"},
        {"appreciateit", "gratitude"},{"appreciated", "gratitude"},
        {"nicework", "gratitude"},

        {"bye", "farewell"},       {"goodbye", "farewell"},
        {"cya", "farewell"},       {"seeyou", "farewell"},
        {"seeya", "farewell"},     {"laters", "farewell"},
        {"goodnight", "farewell"}, {"later", "farewell"},

        {"ok", "affirmation"},      {"okay", "affirmation"},
        {"k", "affirmation"},       {"cool", "affirmation"},
        {"nice", "affirmation"},    {"gotit", "affirmation"},
        {"soundsgood", "affirmation"}, {"perfect", "affirmation"},
        {"great", "affirmation"},   {"yep", "affirmation"},
        {"yeah", "affirmation"},    {"sure", "affirmation"},
        {"alright", "affirmation"}, {"fair", "affirmation"},

        {"sorry", "apology"},   {"mybad", "apology"},
        {"apologies", "apology"}, {"mymistake", "apology"},
        {"oops", "apology"},

        {"huh", "clarification"},      {"explain", "clarification"},
        {"idontgetit", "clarification"}, {"saymore", "clarification"},
        {"goon", "clarification"},     {"whatdoyoumean", "clarification"},
        {"explainthat", "clarification"}, {"meaning", "clarification"},

        {"howareyou", "smalltalk"},   {"howsitgoing", "smalltalk"},
        {"whatsup", "smalltalk"},     {"yougood", "smalltalk"},
        {"hru", "smalltalk"},         {"howsyourday", "smalltalk"},

        {"whoyou", "capability"},        {"whoareyou", "capability"},
        {"whatareyou", "capability"},    {"whatcanyoudo", "capability"},
        {"howdoyouwork", "capability"},  {"whatisthis", "capability"},
        {"whatdoyoudo", "capability"},   {"areyouachatbot", "capability"},

        {"no", "pushback"},          {"nope", "pushback"},
        {"notwhatimeant", "pushback"}, {"idontagree", "pushback"},
        {"disagree", "pushback"},    {"thatswrong", "pushback"},

        {"notsure", "uncertainty"}, {"maybe", "uncertainty"},
        {"iguess", "uncertainty"},  {"unsure", "uncertainty"},
        {"idk", "uncertainty"},     {"dunno", "uncertainty"},

        {"eitherway", "ambiguity"},    {"whateverworks", "ambiguity"},
        {"youdecide", "ambiguity"},    {"yourchoice", "ambiguity"},
        {"yourcall", "ambiguity"},

        {"help", "help_request"},     {"helpme", "help_request"},
        {"commands", "help_request"}, {"whatarethecommands", "help_request"},

        {"thatsucks", "empathy"},      {"roughday", "empathy"},
        {"oof", "empathy"},            {"sorrytohearthat", "empathy"},
        {"thisisannoying", "empathy"}, {"thatannoying", "empathy"},

        {"letsgo", "excitement"},   {"yesss", "excitement"},
        {"yess", "excitement"},     {"finally", "excitement"},
        {"awesome", "excitement"},  {"amazing", "excitement"},
        {"niceone", "excitement"},  {"hellyeah", "excitement"},

        {"ugh", "frustration"},        {"soannoying", "frustration"},
        {"whynowork", "frustration"},  {"nothingworks", "frustration"},
        {"imstuck", "frustration"},    {"stuck", "frustration"},
        {"bruh", "frustration"},       {"smh", "frustration"},

        {"youregood", "praise"},     {"yourethebest", "praise"},
        {"goodjob", "praise"},      {"welldone", "praise"},
        {"yourock", "praise"},      {"impressive", "praise"},

        {"hmm", "thinking"},        {"hmmm", "thinking"},
        {"letmethink", "thinking"}, {"thinking", "thinking"},
        {"gimmeasec", "thinking"}, {"onemoment", "thinking"},

        {"wait", "hold_on"},   {"holdon", "hold_on"},
        {"onesec", "hold_on"}, {"hangon", "hold_on"},
        {"pause", "hold_on"},

        {"example", "request_example"},       {"showmeanexample", "request_example"},
        {"giveanexample", "request_example"}, {"forinstance", "request_example"},
        {"likewhat", "request_example"},

        {"whatstheweather", "out_of_scope"},   {"tellmeajoke", "out_of_scope"},
        {"whattimeisit", "out_of_scope"},    {"doyouhavefeelings", "identity"},

        {"whatsyourname", "identity"},   {"whatsurname", "identity"},
        {"whatisyourname", "identity"},  {"yourname", "identity"},
        {"name", "identity"},            {"ur name", "identity"},
        {"your name", "identity"},
        {"whatmodelareyou", "identity"}, {"areyoureal", "identity"},
        {"areyouhuman", "identity"},     {"areyouachatbot", "identity"},
        {"whomadeyou", "identity"},      {"whobuiltyou", "identity"},
        {"whereareyoufrom", "identity"}, {"howoldareyou", "identity"},
        {"doyousleep", "identity"},
    };
    return table;
}

// Questions about the assistant itself ("what's your name", "are you a model",
// "can you code") are conversational, not work requests. Without this, any
// phrasing missing from the exact table dropped into the planner and produced a
// pointless task report. Task verbs veto the match so "can you build a UI"
// still plans.
inline bool asks_about_self(const std::string& prompt) {
    auto words = split_words(prompt);
    if (words.empty() || words.size() > 10) return false;

    static const std::vector<std::string> openers = {
        "what", "whats", "who", "whos", "why", "how", "where", "when",
        "do", "does", "are", "is", "can", "could", "would", "did", "tell"};
    const std::string first = canonical(words[0]);
    bool opener = std::find(openers.begin(), openers.end(), first) != openers.end();
    if (!opener) {
        // "whta", "waht", "hwo" — accept one typo in the opener word too.
        for (const auto& candidate : openers) {
            if (token_close(first, candidate)) { opener = true; break; }
        }
    }
    if (!opener) return false;

    const std::string canon = canonical(prompt);

    static const std::vector<std::string> self_refs = {
        "you", "your", "yourself", "yours", "qwan"};
    bool about_self = false;
    for (const auto& ref : self_refs) {
        if (canon.find(ref) != std::string::npos) { about_self = true; break; }
    }
    if (!about_self) return false;

    static const std::vector<std::string> task_verbs = {
        "build", "add", "fix", "refactor", "write", "create", "implement",
        "debug", "design", "test", "deploy", "rewrite", "remove", "migrate",
        "optimize", "convert", "split", "wire", "upgrade"};
    for (const auto& verb : task_verbs) {
        if (canon.find(verb) != std::string::npos) return false;
    }
    return true;
}

// Token-level intent matching. Whole-string canonical matching breaks on any
// typo or rewording ("wat's yo name", "what is ur name", "thansk"); matching the
// words that carry the intent survives it. Long prompts and task verbs are
// vetoed so a build request that happens to contain "name" still plans.
inline std::string keyword_social_intent(const std::string& prompt) {
    auto words = split_words(prompt);
    if (words.empty() || words.size() > 8) return "";

    std::vector<std::string> tokens;
    for (const auto& w : words) {
        std::string c = canonical(w);
        if (!c.empty()) tokens.push_back(c);
    }
    if (tokens.empty()) return "";

    static const std::vector<std::string> task_verbs = {
        "build", "add", "fix", "refactor", "write", "create", "implement",
        "debug", "design", "test", "deploy", "rewrite", "remove", "migrate",
        "optimize", "convert", "split", "wire", "upgrade", "patch", "ship"};
    for (const auto& t : tokens) {
        for (const auto& verb : task_verbs) {
            if (token_close(t, verb)) return "";
        }
    }

    bool self_ref = false;
    for (const auto& t : tokens) {
        if (t == "you" || t == "your" || t == "yourself" || t == "yours" ||
            t == "ur" || t == "u" || t == "qwan" || t == "ya" || t == "yo" ||
            t == "u2") {
            self_ref = true;
            break;
        }
    }

    // Identity is checked first: "wat's yo name" would otherwise match the
    // weaker "wat" -> "wait" (hold_on) before "name" is ever considered.
    struct Keyword { const char* word; const char* intent; bool needs_self; };
    static const Keyword identity[] = {
        {"name", "identity", true},    {"model", "identity", true},
        {"chatgpt", "identity", true}, {"human", "identity", true},
        {"robot", "identity", true},   {"real", "identity", true},
        {"made", "identity", true},    {"creator", "identity", true},
        {"old", "identity", true},     {"feelings", "identity", true},
        {"feel", "identity", true},    {"llm", "identity", true},
    };
    if (self_ref) {
        for (const auto& t : tokens) {
            for (const auto& kw : identity) {
                if (token_close(t, kw.word)) return kw.intent;
            }
        }
    }

    // A bare "name" / "name?" is asking who I am, even with no pronoun.
    if (tokens.size() == 1 && token_close(tokens[0], "name")) return "identity";

    // Slang and texting shorthand. Exact tokens only (short words are too close
    // to real vocabulary for fuzzy matching to be safe), and never when the
    // message also contains a task verb: "bro fix the api" is still a task.
    {
        static const char* verbs[] = {
            "build", "add", "fix", "refactor", "write", "create", "implement",
            "debug", "design", "deploy", "rewrite", "remove", "migrate",
            "optimize", "convert", "wire", "upgrade", "patch", "ship",
            "install", "update", "make", "generate", "scaffold", "setup"};
        bool task = false;
        for (const auto& t : tokens) {
            for (const char* v : verbs) {
                if (t == v) { task = true; break; }
            }
            if (task) break;
        }
        if (!task) {
            struct Slang { const char* word; const char* intent; };
            static const Slang slang[] = {
                {"idk", "uncertainty"}, {"dunno", "uncertainty"},
                {"gng", "smalltalk"},   {"gang", "smalltalk"},
                {"bruh", "smalltalk"},  {"bro", "smalltalk"},
                {"ngl", "smalltalk"},   {"tbh", "smalltalk"},
                {"lol", "smalltalk"},   {"lmao", "smalltalk"},
                {"bet", "affirmation"}, {"aight", "affirmation"},
                {"fr", "affirmation"},  {"sup", "greeting"},
                {"wassup", "greeting"}, {"wyd", "smalltalk"},
                {"yo", "greeting"},     {"damn", "smalltalk"},
                {"huh", "unknown"},
            };
            for (const auto& t : tokens) {
                for (const auto& s : slang) {
                    if (t == s.word) return s.intent;
                }
            }
        }
    }

    static const Keyword table[] = {
        {"hi", "greeting", false},        {"hey", "greeting", false},
        {"hello", "greeting", false},     {"morning", "greeting", false},
        {"evening", "greeting", false},   {"greetings", "greeting", false},
        {"thanks", "gratitude", false},   {"thank", "gratitude", false},
        {"thx", "gratitude", false},      {"cheers", "gratitude", false},
        {"bye", "farewell", false},       {"goodbye", "farewell", false},
        {"later", "farewell", false},     {"sorry", "apology", false},
        {"ugh", "frustration", false},    {"stuck", "frustration", false},
        {"awesome", "excitement", false}, {"finally", "excitement", false},
        {"hmm", "thinking", false},       {"wait", "hold_on", false},
        {"pause", "hold_on", false},      {"confusing", "clarification", false},
    };

    for (const auto& t : tokens) {
        for (const auto& kw : table) {
            if (kw.needs_self && !self_ref) continue;
            if (token_close(t, kw.word)) return kw.intent;
        }
    }
    return "";
}

// Short inputs that name no task and no code concept ("name?", "asdf", "why")
// should get a question back, not a fabricated two-step plan.
inline bool looks_like_fragment(const std::string& prompt) {
    auto words = split_words(prompt);
    if (words.empty() || words.size() > 3) return false;

    static const std::vector<std::string> task_verbs = {
        "build", "add", "fix", "refactor", "write", "create", "implement",
        "debug", "design", "test", "deploy", "rewrite", "remove", "migrate",
        "optimize", "convert", "wire", "upgrade", "patch", "ship", "run",
        "install", "update", "check"};
    static const std::vector<std::string> domain_words = {
        "api", "schema", "database", "db", "ui", "ux", "form", "test",
        "tests", "auth", "login", "validation", "backend", "frontend",
        "endpoint", "deploy", "cache", "perf", "security", "docs", "model",
        "migration", "route", "component"};

    for (const auto& w : words) {
        const std::string t = canonical(w);
        if (t.empty()) continue;
        for (const auto& verb : task_verbs) {
            if (token_close(t, verb)) return false;
        }
        for (const auto& domain : domain_words) {
            if (token_close(t, domain)) return false;
        }
    }
    return true;
}

inline bool asks_about_identity(const std::string& prompt) {
    const std::string canon = canonical(prompt);
    static const std::vector<std::string> markers = {
        "name", "model", "made", "created", "built", "human", "real",
        "robot", "chatbot", "chatgpt", "gpt", "llm", "openai", "old",
        "from", "sleep", "feel"};
    for (const auto& m : markers) {
        if (canon.find(m) != std::string::npos) return true;
    }
    return false;
}

inline std::string classify_social(const std::string& prompt) {
    std::string canon = canonical(prompt);
    if (canon.empty()) return "";

    auto it = social_exact().find(canon);
    if (it != social_exact().end()) return it->second;

    if (asks_about_self(prompt)) {
        return asks_about_identity(prompt) ? "identity" : "capability";
    }

    // "hey there", "hi qwan again" -> greeting if every extra word is filler.
    static const std::vector<std::string> greetings = {
        "hi", "hey", "hello", "hiya", "howdy", "yo", "greetings", "sup"};
    static const std::vector<std::string> fillers = {
        "there", "qwan", "again", "bot", "assistant", "llm", "qwen"};
    auto words = split_words(prompt);
    if (!words.empty()) {
        std::string first = canonical(words[0]);
        bool is_greeting = std::find(greetings.begin(), greetings.end(), first) != greetings.end();
        bool all_filler = true;
        for (size_t i = 1; i < words.size(); ++i) {
            std::string w = canonical(words[i]);
            if (w.empty()) continue;
            if (std::find(fillers.begin(), fillers.end(), w) == fillers.end()) {
                all_filler = false;
                break;
            }
        }
        if (is_greeting && all_filler && words.size() <= 3) return "greeting";
    }
    return "";
}

// "and the api?", "what about the ui" -> keep the request but bind it to the
// topic already in play so the DAG sees the right keywords.
inline bool is_followup_shorthand(const std::string& prompt) {
    auto words = split_words(prompt);
    if (words.empty() || words.size() > 6) return false;
    std::string canon = canonical(prompt);
    static const std::vector<std::string> openers = {
        "and", "whatabout", "howabout", "samefor", "then", "andthen", "whatof"};
    for (const auto& o : openers) {
        if (canon.rfind(o, 0) == 0) return true;
    }
    return false;
}

// --- the conversation facade --------------------------------------------

class Conversation {
  public:
    void init(const std::string& root) {
        root_ = root;
        bank_.load(root);
        std::string shorthand = root + "/personality/patterns/shorthand.jsonl";
        if (!file_exists(shorthand)) shorthand = root + "/dialogue/patterns/shorthand.jsonl";
        load_shorthand(shorthand);
        memory_.configure(load_recall_rules(root));
        ready_ = true;
    }

    size_t alias_count() const { return aliases_.size(); }

    bool dataset_found() const { return bank_.loaded() || memory_.rules().loaded; }
    const ConversationBank& bank() const { return bank_; }
    SessionMemory& memory() { return memory_; }
    const SessionMemory& memory() const { return memory_; }
    const std::string& root() const { return root_; }

    // Returns true when the prompt is pure social content and `intent`/`reply`
    // are filled. Social turns never enter the planning pipeline.
    bool handle_social(const std::string& prompt, std::string& intent, std::string& reply) {
        intent = classify_social(prompt);
        if (intent.empty()) {
            // Typo / shorthand aliases from shorthand.jsonl ("helo", "thnks", "wym").
            auto it = aliases_.find(canonical(prompt));
            if (it != aliases_.end()) intent = it->second;
        }
        if (intent.empty()) {
            // Misspelled alias: "thansk", "hlelo", "gr8" -> nearest key within
            // a small edit distance.
            const std::string canon = canonical(prompt);
            if (!canon.empty() && canon.size() <= 18 && split_words(prompt).size() <= 4) {
                size_t best_len = canon.size() >= 7 ? 2 : 1;
                size_t best_dist = best_len + 1;
                for (const auto& [key, value] : aliases_) {
                    if (key.size() < 3 || key.size() > 18) continue;
                    if (!edit_distance_le(canon, key, best_len)) continue;
                    size_t d = 0;
                    while (d <= best_len && !edit_distance_le(canon, key, d)) ++d;
                    if (d < best_dist) { best_dist = d; intent = value; }
                }
            }
        }
        if (intent.empty()) intent = keyword_social_intent(prompt);
        if (intent.empty() && looks_like_fragment(prompt)) intent = "unknown";
        if (intent.empty()) return false;

        std::map<std::string, std::string> slots;
        slots["topic"] = memory_.topic_display();
        slots["correction"] = memory_.correction().empty() ? "that" : memory_.correction();

        // Generative social response: token-by-token autoregressive sampling
        // via libqwan's gen_generate engine. No canned pattern bank, no
        // builtin_social() fixed strings, no responses[turn % N] rotation.
        static std::unique_ptr<qwan::Model> gen_model;
        static std::string gen_model_path;
        std::string model_path = find_model_path();
        if (!gen_model || gen_model_path != model_path) {
            std::string error;
            auto m = qwan::Model::open(model_path, error);
            if (m) {
                gen_model = std::move(m);
                gen_model_path = model_path;
            } else {
                gen_model = nullptr;
            }
        }
        if (gen_model) {
            qwan::AskOptions opts;
            opts.memory = false;
            reply = gen_model->ask(prompt, opts);
        }
        if (reply.empty()) reply = builtin_social(intent, slots);
        memory_.observe("user", prompt, intent);
        memory_.observe("assistant", reply, intent);
        return true;
    }

    // Explicit correction: acknowledge and store the new truth.
    bool handle_correction(const std::string& prompt, std::string& reply) {
        if (!memory_.is_correction(prompt)) return false;
        // Only treat it as a social correction when there is no task verb left.
        static const std::vector<std::string> task_verbs = {
            "build", "add", "fix", "refactor", "write", "create", "implement",
            "debug", "design", "test", "deploy", "rewrite", "remove"};
        std::string correction = memory_.extract_correction(prompt);
        std::string canon = canonical(correction);
        for (const auto& verb : task_verbs) {
            if (canon.find(verb) != std::string::npos) return false;
        }
        std::map<std::string, std::string> slots;
        slots["correction"] = correction.empty() ? "that" : correction;
        slots["topic"] = memory_.topic_display();
        reply = bank_.pick("correction", slots);
        if (reply.empty()) reply = builtin_social("correction", slots);
        memory_.observe("user", prompt, "correction");
        memory_.observe("assistant", reply, "correction");
        return true;
    }

    // "what about it?" -> bind the pronoun to the active topic so keyword
    // routing still works. A shorthand that already names a topic
    // ("and the ui?") is left alone — it is not ambiguous.
    std::string expand_followup(const std::string& prompt) const {
        if (!is_followup_shorthand(prompt)) return prompt;
        if (memory_.topic_keyword().empty()) return prompt;
        std::string canon = canonical(prompt);
        for (const auto& hint : topic_hints()) {
            if (canon.find(hint.keyword) != std::string::npos) return prompt;
        }
        return prompt + " (" + memory_.topic_keyword() + ")";
    }

    std::string plan_opener() {
        std::string from_bank = bank_.pick_move("plan_opener");
        if (!from_bank.empty()) return from_bank;
        static const std::vector<std::string> openers = {
            "Here's the order I'd work in:",
            "Plan first, then code. Sequence:",
            "Here's how I'd break it down:",
            "I'd sequence it like this:",
        };
        return openers[static_cast<size_t>(opener_cursor_++) % openers.size()];
    }

    std::string followup_offer() {
        std::map<std::string, std::string> slots;
        slots["topic"] = memory_.topic_display();
        std::string text = bank_.pick("signoff", slots);
        if (text.empty()) text = "That's the whole plan. Want me to start on step one?";
        return text;
    }

  private:
    void load_shorthand(const std::string& path) {
        std::ifstream f(path);
        if (!f.is_open()) return;
        std::string line;
        while (std::getline(f, line)) {
            if (trim_copy(line).empty()) continue;
            std::string intent = json_string_field(line, "intent");
            std::string canon = json_string_field(line, "canon");
            if (intent.empty() || canon.empty()) continue;
            aliases_[canonical(canon)] = intent;
        }
    }

    // Locate the compiled .qbin: $QWAN_MODEL, then compiled/qwan.qbin relative
    // to the executable, then walk up parent directories.
    static std::string find_model_path() {
        if (const char* env = std::getenv("QWAN_MODEL")) {
            if (*env) return env;
        }
        std::vector<fs::path> starts;
#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
        char buf[4096];
        ssize_t n = readlink("/proc/self/exe", buf, sizeof(buf) - 1);
        if (n > 0) {
            buf[n] = '\0';
            fs::path exe(buf);
            starts.push_back(exe.parent_path());
            starts.push_back(exe.parent_path().parent_path());
            starts.push_back(exe.parent_path().parent_path() / "share" / "qwan");
        }
#endif
        starts.push_back(fs::current_path());
        for (const auto& start : starts) {
            fs::path cur = start;
            for (int up = 0; up < 6; ++up) {
                for (const char* rel : {"compiled/qwan.qbin", "qwan.qbin"}) {
                    fs::path p = cur / rel;
                    std::error_code ec;
                    if (fs::exists(p, ec) && fs::is_regular_file(p, ec)) return p.string();
                }
                if (!cur.has_parent_path() || cur.parent_path() == cur) break;
                cur = cur.parent_path();
            }
        }
        return "compiled/qwan.qbin";
    }

    static std::string builtin_social(const std::string& intent,
                                      const std::map<std::string, std::string>& slots) {
        auto topic = slots.count("topic") ? slots.at("topic") : std::string("the current task");
        if (intent == "greeting") return "Hey — what are we building?";
        if (intent == "gratitude") return "Anytime.";
        if (intent == "farewell") return "See you. Nothing is left running.";
        if (intent == "affirmation") return "Alright. Say the word and I'll continue.";
        if (intent == "apology") return "No harm done. What do you want to change?";
        if (intent == "capability") {
            return "I sequence coding work into ordered steps and answer when the plan "
                   "holds up against the pinned rules.";
        }
        if (intent == "smalltalk") return "Running. What do you need?";
        if (intent == "clarification") return "Which part should I expand?";
        if (intent == "unknown") return "Not sure what you're after — tell me what to build or fix?";
        if (intent == "pushback") return "Then let's correct it. What did I miss?";
        if (intent == "correction") return "Updated — I'll work from the new version.";
        if (intent == "ambiguity") return "Pick one: narrow it down, or go end to end?";
        if (intent == "help_request") return "Type :help for commands, or just ask normally.";
        if (intent == "continuity") return "Continuing on " + topic + ".";
        if (intent == "signoff") return "That's the whole plan. Want me to start on step one?";
        if (intent == "empathy") return "That's rough. What's the failure you're seeing?";
        if (intent == "excitement") return "Good. What's first?";
        if (intent == "frustration") return "Then stop guessing — give me the exact error and the last change.";
        if (intent == "praise") return "Appreciate that. What's next?";
        if (intent == "thinking") return "Take your time — I'm not going anywhere.";
        if (intent == "hold_on") return "Paused. Nothing is running.";
        if (intent == "uncertainty") return "Then let's work it out. What's the one thing you're sure of?";
        if (intent == "request_example") return "Example: \"add validation to the signup form\" becomes plan, validation, tests.";
        if (intent == "out_of_scope") return "That's outside what I do — I plan and sequence code work.";
        if (intent == "identity") {
            return "I'm QWAN — a local planning engine for code work, not a chat model.";
        }
        return "Noted.";
    }

    std::string root_;
    ConversationBank bank_;
    std::unordered_map<std::string, std::string> aliases_;
    SessionMemory memory_;
    bool ready_ = false;
    int opener_cursor_ = 0;
};

}  // namespace qwan
