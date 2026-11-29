// ---------------------------------------------------------------------------
// libqwan runtime — loads a single .qbin and answers prompts with:
//   1. authored social/dialogue patterns (instant)
//   2. BM25 retrieval over the compiled knowledge/QA/code bank
//   3. symbolic task decomposition (goal graph) + precompiled code evidence
//
// The model is a compiled retrieval + rule engine, not a transformer. It is
// intentionally fast: mmap + sorted hash vocabulary + flat postings.
// ---------------------------------------------------------------------------

#include "qwan/qbin.hpp"
#include "qwan/qbin_codec.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <map>
#include <sstream>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace qwan {

namespace v11 = v1_1;

// Local compatibility definitions for optional template/answer-type sections.
// The v1.1 header intentionally does not ship these as first-class sections
// (fixed replies live in engine source); the compiler does not emit them, and
// the binds below fall back gracefully (count = 0) when they are absent.
constexpr SectionId kSectionTemplates = static_cast<SectionId>(19);
constexpr SectionId kSectionSlotTemplates = static_cast<SectionId>(23);
constexpr SectionId kSectionIntentTemplates = static_cast<SectionId>(42);
constexpr SectionId kSectionAType = static_cast<SectionId>(43);

struct TemplateRec {
    StrRef intent;
    StrRef frame;
    StrRef tag;
};
struct ATypeRec {
    StrRef intent;
    StrRef expected;
};
static_assert(sizeof(TemplateRec) == 24 && sizeof(ATypeRec) == 16,
              "compat template layout drifted");
}  // namespace qwan
namespace qwan::v1_1 {
struct QbinSlotTemplate {
    StrRef frame;
    uint32_t intent_off;
    uint32_t intent_len;
    uint8_t reserved[4];
};
static_assert(sizeof(QbinSlotTemplate) == 20, "slot template layout drifted");
}  // namespace qwan::v1_1
namespace qwan {

namespace rt = runtime_text;

namespace {

// Safe native-kernel dispatch. The kernel blob is copied out of the read-only
// .qbin mapping into an anonymous RW page, hash-verified, then flipped to RX.
// Any failure (wrong arch, restricted exec, hash mismatch, self-test mismatch)
// leaves the function pointers null and callers use the C++17 fallback.
class NativeKernels {
  public:
    using unpack4_fn = uint32_t (*)(uint64_t, uint32_t);
    using beam_fn = int32_t (*)(int32_t, int32_t);

    NativeKernels() = default;
    ~NativeKernels() { release(); }
    NativeKernels(const NativeKernels&) = delete;
    NativeKernels& operator=(const NativeKernels&) = delete;

    void release() {
#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
        if (base_) { munmap(base_, size_); base_ = nullptr; size_ = 0; }
#endif
        unpack4_ = nullptr;
        beam_score_ = nullptr;
    }

    bool load(const uint8_t* code, size_t code_size,
              const v11::QbinNativeKernelMeta* metas, size_t meta_count) {
        release();
        if (!code || code_size == 0 || !metas || meta_count == 0) return false;
        if (const char* env = std::getenv("QWAN_NO_NATIVE")) {
            if (*env && std::strcmp(env, "0") != 0) return false;
        }
#if defined(__x86_64__) && (defined(__linux__) || defined(__unix__))
        bool need = false;
        for (size_t i = 0; i < meta_count; ++i) {
            const auto& m = metas[i];
            if (m.arch != v11::ARCH_X86_64_SYSV || m.code_size == 0) continue;
            if (static_cast<uint64_t>(m.code_offset) + m.code_size > code_size) return false;
            if (v11::fnv1a64(code + m.code_offset, m.code_size) != m.code_hash64) return false;
            need = true;
        }
        if (!need) return false;

        long page = sysconf(_SC_PAGESIZE);
        if (page <= 0) page = 4096;
        const size_t alloc = (code_size + static_cast<size_t>(page) - 1) &
                             ~(static_cast<size_t>(page) - 1);
        void* mem = mmap(nullptr, alloc, PROT_READ | PROT_WRITE,
                         MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (mem == MAP_FAILED) return false;
        std::memcpy(mem, code, code_size);
        if (mprotect(mem, alloc, PROT_READ | PROT_EXEC) != 0) {
            munmap(mem, alloc);
            return false;
        }
        base_ = static_cast<uint8_t*>(mem);
        size_ = alloc;

        for (size_t i = 0; i < meta_count; ++i) {
            const auto& m = metas[i];
            if (m.arch != v11::ARCH_X86_64_SYSV || m.code_size == 0) continue;
            const uint8_t* entry = base_ + m.code_offset + m.entry_offset;
            if (m.kernel_id == 1) unpack4_ = reinterpret_cast<unpack4_fn>(const_cast<uint8_t*>(entry));
            if (m.kernel_id == 3) beam_score_ = reinterpret_cast<beam_fn>(const_cast<uint8_t*>(entry));
        }

        // Self-test every enabled kernel against the C++ reference. A mismatch
        // disables native dispatch entirely rather than risking bad output.
        for (uint32_t packed : {0x0123456789abcdefull, 0xfedcba9876543210ull, 0ull}) {
            for (uint32_t idx : {0u, 1u, 7u, 15u}) {
                const uint32_t ref = static_cast<uint32_t>((packed >> (idx * 4)) & 0xfu);
                if (unpack4_ && unpack4_(packed, idx) != ref) { release(); return false; }
            }
        }
        for (int32_t s : {-100, 0, 37}) {
            for (int32_t w : {-64, 0, 255}) {
                const int32_t ref = s + (w >> 4);
                if (beam_score_ && beam_score_(s, w) != ref) { release(); return false; }
            }
        }
        return unpack4_ != nullptr || beam_score_ != nullptr;
#else
        (void)code; (void)code_size; (void)metas; (void)meta_count;
        return false;
#endif
    }

    bool native() const { return unpack4_ != nullptr || beam_score_ != nullptr; }
    bool has_unpack4() const { return unpack4_ != nullptr; }
    bool has_beam_score() const { return beam_score_ != nullptr; }

    uint32_t unpack4(uint64_t packed, uint32_t index) const {
        return unpack4_ ? unpack4_(packed, index)
                        : static_cast<uint32_t>((packed >> (index * 4)) & 0xfu);
    }
    int32_t beam_score(int32_t score, int32_t weight) const {
        return beam_score_ ? beam_score_(score, weight) : score + (weight >> 4);
    }

  private:
    uint8_t* base_ = nullptr;
    size_t size_ = 0;
    unpack4_fn unpack4_ = nullptr;
    beam_fn beam_score_ = nullptr;
};

struct Mapping {
    const uint8_t* base = nullptr;
    size_t size = 0;
    int fd = -1;
    std::vector<uint8_t> owned;

    bool open_read(const std::string& path, std::string& err) {
#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
        fd = ::open(path.c_str(), O_RDONLY);
        if (fd >= 0) {
            struct stat st {};
            if (fstat(fd, &st) == 0 && st.st_size > 0) {
                size = static_cast<size_t>(st.st_size);
                void* p = mmap(nullptr, size, PROT_READ, MAP_PRIVATE, fd, 0);
                if (p != MAP_FAILED) {
                    base = static_cast<const uint8_t*>(p);
                    return true;
                }
            }
            ::close(fd);
            fd = -1;
        }
#endif
        std::ifstream f(path, std::ios::binary);
        if (!f) { err = "cannot open " + path; return false; }
        f.seekg(0, std::ios::end);
        std::streamoff n = f.tellg();
        if (n <= 0) { err = "empty file " + path; return false; }
        f.seekg(0, std::ios::beg);
        owned.resize(static_cast<size_t>(n));
        f.read(reinterpret_cast<char*>(owned.data()), n);
        if (!f) { err = "short read " + path; return false; }
        base = owned.data();
        size = owned.size();
        return true;
    }

    ~Mapping() {
#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
        if (base && fd >= 0) munmap(const_cast<uint8_t*>(base), size);
        if (fd >= 0) ::close(fd);
#endif
    }
};

struct Goal {
    std::string id;
    std::string title;
    std::string description;
    std::vector<std::string> deps;
};

bool word_matches(std::string_view w, std::string_view key) {
    if (w == key) return true;
    // plural / simple suffix
    if (w.size() == key.size() + 1 && w.back() == 's' && w.compare(0, key.size(), key) == 0) {
        return true;
    }
    // stem/prefix match for longer keys: validat -> validation, optimiz -> optimize
    if (key.size() >= 5 && w.size() > key.size() && w.compare(0, key.size(), key) == 0) {
        return true;
    }
    return false;
}

// Single-word keys require a word match; multi-word/hyphen keys are phrases.
bool keyword_hit(const std::vector<std::string>& words, const std::string& lower,
                 std::initializer_list<const char*> keys) {
    for (const char* k : keys) {
        std::string_view key(k);
        if (key.find(' ') != std::string_view::npos || key.find('-') != std::string_view::npos) {
            if (lower.find(key) != std::string::npos) return true;
        } else if (std::find_if(words.begin(), words.end(), [&](const std::string& w) {
                       return word_matches(w, key);
                   }) != words.end()) {
            return true;
        }
    }
    return false;
}


bool is_task_prompt(const std::string& prompt) {
    const std::string lower = rt::lower(prompt);
    const auto ws = rt::words(prompt);
    return keyword_hit(ws, lower, {
        "build", "make", "create", "add", "fix", "implement", "write", "refactor",
        "debug", "design", "deploy", "test", "harden", "optimize", "optimise",
        "wire", "update", "remove", "delete", "change", "migrate", "integrate",
        "scaffold", "generate", "rewrite", "improve", "finish", "start", "setup",
        "install", "configure", "connect", "convert", "run", "compile", "patch",
        "help", "explain", "show", "give", "find", "check",
    });
}

std::vector<Goal> build_goal_plan(const std::string& prompt) {
    const auto ws = rt::words(prompt);
    std::vector<Goal> goals;
    auto add = [&](const char* id, const char* title, const char* desc,
                   std::initializer_list<const char*> deps) {
        Goal g;
        g.id = id;
        g.title = title;
        g.description = desc;
        for (const char* d : deps) g.deps.push_back(d);
        goals.push_back(std::move(g));
    };

    add("plan", "Plan the work", "Decompose the request and sequence the work.", {});

    std::string path;
    for (size_t i = 0; i < prompt.size(); ++i) {
        if (prompt[i] != '/') continue;
        size_t a = i;
        while (a > 0 && !std::isspace(static_cast<unsigned char>(prompt[a - 1]))) --a;
        size_t z = i;
        while (z < prompt.size() && !std::isspace(static_cast<unsigned char>(prompt[z]))) ++z;
        path = prompt.substr(a, z - a);
        break;
    }
    if (!path.empty() && path[0] == '/') {
        std::string desc = "Create " + path + " and scaffold the project there.";
        add("scaffold", "Scaffold target", desc.c_str(), {"plan"});
    }

    const std::string l = rt::lower(prompt);
    if (keyword_hit(ws, l, {"database", "schema", "sql", "postgres", "sqlite", "table", "migration"})) {
        add("schema", "Data model", "Design the data model, schema, and migrations.", {"plan"});
    }
    if (keyword_hit(ws, l, {"api", "endpoint", "endpoints", "rest", "graphql", "backend", "server"})) {
        add("api", "API layer", "Implement the API layer, routes, and handlers.", {"plan", "schema"});
    }
    if (keyword_hit(ws, l, {"ui", "frontend", "front-end", "form", "page", "website", "web app",
                       "html", "css", "gui", "tkinter", "dashboard", "component", "react",
                       "vue", "svelte", "desktop", "window", "widget"})) {
        add("ui", "Interface", "Build the interface and forms.", {"plan", "api"});
    }
    if (keyword_hit(ws, l, {"validat", "input check", "error handling", "sanitize"})) {
        add("validation", "Validation", "Add input validation and explicit error handling.",
            {"plan", "ui", "api"});
    }
    if (keyword_hit(ws, l, {"test", "pytest", "unittest", "coverage", "assert"})) {
        add("tests", "Tests", "Write and run tests for the change.",
            {"plan", "validation", "api", "ui"});
    }
    if (keyword_hit(ws, l, {"auth", "login", "jwt", "oauth", "permission", "permissions",
                       "security", "password", "harden", "secret"})) {
        add("security", "Security", "Harden auth, permissions, and secret handling.", {"plan", "api"});
    }
    if (keyword_hit(ws, l, {"performance", "faster", "optimize", "optimise", "latency",
                       "throughput", "cache", "memory"})) {
        add("performance", "Performance", "Optimize the hot path and verify with measurements.",
            {"plan", "api", "ui"});
    }
    if (keyword_hit(ws, l, {"deploy", "docker", "container", "kubernetes", "ci", "cd", "cloud"})) {
        add("deploy", "Deploy", "Prepare the build/deploy path and configuration.", {"plan", "api"});
    }
    if (keyword_hit(ws, l, {"doc", "readme", "guide", "comments"})) {
        add("docs", "Docs", "Document the change and update the README.", {"plan"});
    }
    if (goals.size() == 1) {
        add("general", "General task", "Handle the request directly as a general task.", {"plan"});
    }
    return goals;
}

// Stable Kahn topo-sort: a goal appears only after goals it depends on
// (when those deps are present); ties keep insertion order.
std::vector<Goal> topo_sort_goals(const std::vector<Goal>& in) {
    std::map<std::string, size_t> idx;
    for (size_t i = 0; i < in.size(); ++i) idx[in[i].id] = i;
    std::vector<bool> done(in.size(), false);
    std::vector<Goal> out;
    while (out.size() < in.size()) {
        bool progress = false;
        for (size_t i = 0; i < in.size(); ++i) {
            if (done[i]) continue;
            bool ready = true;
            for (const auto& d : in[i].deps) {
                auto it = idx.find(d);
                if (it != idx.end() && !done[it->second]) { ready = false; break; }
            }
            if (ready) { out.push_back(in[i]); done[i] = true; progress = true; }
        }
        if (!progress) {  // cycle: emit remainder in insertion order
            for (size_t i = 0; i < in.size(); ++i)
                if (!done[i]) out.push_back(in[i]);
            break;
        }
    }
    return out;
}

// ---- think-pipeline helpers (stateless; operate on plain text) ----
std::vector<std::string> key_terms_of(const std::string& text) {
    std::vector<std::string> out;
    for (const auto& w : rt::words(text)) {
        if (w.size() < 2 || detail::stopword(w)) continue;
        if (std::find(out.begin(), out.end(), w) == out.end()) out.push_back(w);
    }
    return out;
}

bool term_in_words(const std::string& term, const std::vector<std::string>& ws) {
    for (const auto& w : ws) if (word_matches(w, term) || word_matches(term, w)) return true;
    return false;
}

// Fraction of terms covered by text (plural/stem tolerant).
double term_overlap(const std::vector<std::string>& terms, const std::string& text) {
    if (terms.empty()) return 0.0;
    auto ws = rt::words(text);
    size_t hit = 0;
    for (const auto& t : terms) if (term_in_words(t, ws)) ++hit;
    return static_cast<double>(hit) / static_cast<double>(terms.size());
}

// Adjacent 2/3-word phrases over the content terms of a query ("binary
// indexed", "binary indexed tree"). Used to reward exact phrase agreement.
std::vector<std::string> query_phrases(const std::string& text) {
    auto ct = key_terms_of(text);
    std::vector<std::string> out;
    if (ct.size() < 2) return out;
    auto add = [&](const std::string& p) {
        if (out.size() < 16 && std::find(out.begin(), out.end(), p) == out.end()) out.push_back(p);
    };
    for (size_t i = 0; i + 1 < ct.size(); ++i) {
        add(ct[i] + " " + ct[i + 1]);
        if (i + 2 < ct.size()) add(ct[i] + " " + ct[i + 1] + " " + ct[i + 2]);
    }
    return out;
}

std::vector<std::string> split_sentences_bounded(const std::string& text, size_t cap = 40) {
    std::vector<std::string> out;
    std::string cur;
    auto flush = [&]() {
        std::string s = rt::trim(cur);
        cur.clear();
        if (s.size() >= 12 && out.size() < cap) out.push_back(s);
    };
    for (char c : text) {
        if (c == '.' || c == '?' || c == '!' || c == '\n' || c == ';') { flush(); }
        else cur.push_back(c);
    }
    flush();
    return out;
}

// Extractive focus: long compiled answers are often multi-paragraph chunks
// whose first sentence is not the most relevant one. Score sentences by query
// term/phrase overlap + definitional cues + early position, then return the
// best sentences in document order within a budget.
std::string focus_answer(const std::string& ans, const std::string& query,
                         const std::vector<std::string>& terms, size_t cap = 4000) {
    if (ans.size() <= 700 || cap == 0) return ans;
    auto sents = split_sentences_bounded(ans, 120);
    if (sents.size() <= 2) return ans.size() > cap ? ans.substr(0, cap) : ans;
    // Strip leading scraped-CSS / template garbage that often precedes the
    // real content sentence (e.g. "...texhtml{...}} A Fenwick tree is ...").
    for (auto& s : sents) {
        const size_t close = s.rfind('}');
        const size_t open = s.find('{');
        if (open != std::string::npos && close != std::string::npos && close + 24 < s.size())
            s = rt::trim(s.substr(close + 1));
        // Also trim table/nav debris before a definitional clause:
        // "O(logn) ... Space complexity ... A Fenwick tree is a ..." -> "A Fenwick tree is a ..."
        if (s.size() > 180) {
            size_t cue = std::string::npos;
            for (const char* d : {" is a ", " is an ", " is the ", " refers to ", " means ", " defined as "}) {
                const size_t p = s.find(d);
                if (p != std::string::npos && (cue == std::string::npos || p < cue)) cue = p;
            }
            if (cue != std::string::npos && cue > 60) {
                size_t start = std::string::npos;
                for (size_t p = cue; p > 0; --p) {
                    if (s[p - 1] == ' ' && p < s.size() &&
                        std::isupper(static_cast<unsigned char>(s[p]))) {
                        start = p;
                        if (p + 2 < s.size() && std::islower(static_cast<unsigned char>(s[p + 1]))) break;
                    }
                }
                if (start != std::string::npos && start > 0) s = rt::trim(s.substr(start));
            }
        }
    }
    const auto phrases = query_phrases(query);
    const auto qlow = rt::lower(query);
    struct Scored { size_t idx; double score; };
    std::vector<Scored> scored;
    for (size_t i = 0; i < sents.size(); ++i) {
        const std::string& sent = sents[i];
        const std::string slow = rt::lower(sent);
        const auto ws = rt::words(sent);
        double ov = 0;
        for (const auto& t : terms) if (term_in_words(t, ws)) ov += 1.0;
        if (!terms.empty()) ov /= static_cast<double>(terms.size());
        double ph = 0;
        for (const auto& p : phrases) {
            if (slow.find(p) == std::string::npos) continue;
            ph += p.find(' ') != std::string::npos && p.find(' ', p.find(' ') + 1) != std::string::npos ? 1.5 : 1.0;
        }
        double def = 0;
        static const char* kDef[] = {" is a ", " is an ", " is the ", " refers to ",
                                     " means ", " defined as ", " is used to ", " are "};
        for (const char* d : kDef) if (slow.find(d) != std::string::npos) { def = 1.0; break; }
        double pos = 1.0 / (1.0 + 0.18 * static_cast<double>(i));
        double score = 3.2 * ov + 2.4 * std::min(ph, 2.0) + 1.4 * def + 0.6 * pos;
        // Exact query phrase in the sentence is the strongest signal.
        if (qlow.size() >= 8 && slow.find(qlow) != std::string::npos) score += 2.0;
        scored.push_back({i, score});
    }
    std::vector<Scored> ranked = scored;
    std::sort(ranked.begin(), ranked.end(), [](const Scored& a, const Scored& b) {
        if (a.score != b.score) return a.score > b.score;
        return a.idx < b.idx;
    });
    const size_t budget = std::min<size_t>(cap, 1400);
    std::vector<size_t> chosen;
    size_t used = 0;
    const double best_score = ranked.empty() ? 0.0 : ranked.front().score;
    for (const Scored& sc : ranked) {
        if (chosen.size() >= 6) break;
        if (!chosen.empty() && sc.score < best_score * 0.32) break;
        const size_t add = sents[sc.idx].size() + 1;
        if (!chosen.empty() && used + add > budget) continue;
        chosen.push_back(sc.idx);
        used += add;
    }
    if (chosen.empty()) return ans.size() > cap ? ans.substr(0, cap) : ans;
    std::sort(chosen.begin(), chosen.end());
    std::string out;
    for (size_t idx : chosen) {
        if (out.size() + sents[idx].size() + 1 > cap) break;
        if (!out.empty()) out += ' ';
        out += sents[idx];
        if (!out.empty() && out.back() != '.' && out.back() != '?' && out.back() != '!') out += '.';
    }
    if (out.empty()) out = ans.substr(0, cap);
    return out;
}

struct NumTok { double v = 0; size_t pos = 0; size_t end = 0; std::string raw; bool dollar = false; };
std::vector<NumTok> scan_numbers(const std::string& text) {
    std::vector<NumTok> out;
    size_t i = 0;
    while (i < text.size()) {
        bool dollar = (text[i] == '$');
        if (!(std::isdigit(static_cast<unsigned char>(text[i])) || (dollar && i + 1 < text.size() &&
              std::isdigit(static_cast<unsigned char>(text[i + 1]))))) { ++i; continue; }
        size_t a = i;
        if (dollar) ++i;
        std::string num;
        while (i < text.size() && (std::isdigit(static_cast<unsigned char>(text[i])) || text[i] == ',' || text[i] == '.')) {
            if (text[i] != ',') num.push_back(text[i]);
            ++i;
        }
        if (num.empty() || num == ".") continue;
        try {
            NumTok t; t.v = std::stod(num); t.pos = a; t.end = i; t.raw = num; t.dollar = dollar;
            out.push_back(t);
        } catch (...) {}
    }
    return out;
}

std::string fmt_num(double v) {
    double r = std::nearbyint(v);
    if (std::fabs(v - r) < 1e-9) return std::to_string(static_cast<long long>(r));
    std::ostringstream o; o << v; return o.str();
}

struct ArithCheck {
    bool applicable = false;
    double computed = 0;
    std::string chain;
};

// Conservative explicit pattern only: "budget of $B ... spent $a, $b, ... "
 // "has $L left ... how much ..." -> B - L - sum(spent).
ArithCheck try_arithmetic(const std::string& prompt) {
    ArithCheck ac;
    std::string l = rt::lower(prompt);
    if (l.find("how much") == std::string::npos || l.find("budget") == std::string::npos ||
        l.find("spent") == std::string::npos || l.find("left") == std::string::npos) return ac;
    auto nums = scan_numbers(l);
    double budget = -1, left = -1;
    size_t spent_pos = l.find("spent");
    for (auto& n : nums) {
        if (budget < 0 && n.pos > l.find("budget") && n.pos < l.find("budget") + 40) budget = n.v;
        size_t p = n.end; while (p < l.size() && std::isspace(static_cast<unsigned char>(l[p]))) ++p;
        if (l.compare(p, 4, "left") == 0) left = n.v;
    }
    std::vector<double> spent;
    size_t sent_end = l.find('.', spent_pos);
    if (sent_end == std::string::npos) sent_end = l.size();
    for (auto& n : nums) if (n.pos > spent_pos && n.pos < sent_end) spent.push_back(n.v);
    if (budget < 0 || left < 0 || spent.size() < 2) return ac;
    double sum = 0; for (double s : spent) sum += s;
    double computed = budget - left - sum;
    if (computed < 0 || std::fabs(computed - std::nearbyint(computed)) > 1e-9) return ac;
    ac.applicable = true; ac.computed = computed;
    std::ostringstream c;
    c << fmt_num(budget) << " - " << fmt_num(left) << " - (";
    for (size_t i = 0; i < spent.size(); ++i) { if (i) c << "+"; c << fmt_num(spent[i]); }
    c << ") = " << fmt_num(computed);
    ac.chain = c.str();
    return ac;
}

bool answers_contain_number(const std::string& text, double value) {
    for (auto& n : scan_numbers(text)) if (std::fabs(n.v - value) < 1e-9) return true;
    return false;
}

// Quoted strings, capitalized sequences, camelCase tokens, paths, $numbers.
std::vector<std::string> salient_features(const std::string& text) {
    std::vector<std::string> out;
    auto push = [&](const std::string& s) {
        std::string t = rt::trim(s);
        if (t.size() >= 2 && t.size() <= 48 && t.find('\n') == std::string::npos &&
            std::find(out.begin(), out.end(), t) == out.end()) out.push_back(t);
    };
    for (size_t i = 0; i < text.size(); ++i) {
        if ((text[i] == '"' || text[i] == '`')) {
            size_t j = text.find(text[i], i + 1);
            if (j != std::string::npos && j > i + 1) push(text.substr(i + 1, j - i - 1));
        }
    }
    // token scan on original casing
    size_t i = 0;
    while (i < text.size()) {
        while (i < text.size() && std::isspace(static_cast<unsigned char>(text[i]))) ++i;
        if (i >= text.size()) break;
        size_t a = i;
        while (i < text.size() && !std::isspace(static_cast<unsigned char>(text[i]))) ++i;
        std::string tok = text.substr(a, i - a);
        std::string clean = tok;
        while (!clean.empty() && !std::isalnum(static_cast<unsigned char>(clean.front()))) clean.erase(clean.begin());
        while (!clean.empty() && !std::isalnum(static_cast<unsigned char>(clean.back())) && clean.back() != '/') clean.pop_back();
        bool camel = false, upper2 = false;
        for (size_t k = 1; k < clean.size(); ++k) {
            if (std::isupper(static_cast<unsigned char>(clean[k])) && std::islower(static_cast<unsigned char>(clean[k - 1]))) camel = true;
            if (std::isupper(static_cast<unsigned char>(clean[k]))) upper2 = true;
        }
        if (camel) push(clean);
        else if (clean.size() >= 2 && std::isupper(static_cast<unsigned char>(clean[0])) && upper2) push(clean);
        if (clean.find('/') != std::string::npos && clean.size() > 2) push(clean);
        if (!clean.empty() && clean[0] == '$') push(clean);
    }
    return out;
}

bool starts_like_question_or_task(const std::string& seg) {
    auto ws = rt::words(seg);
    if (ws.empty()) return false;
    static const std::unordered_set<std::string_view> kQ = {
        "how","what","why","when","where","which","who","can","could","should","do","does","is","are"};
    if (kQ.count(ws[0])) return true;
    return is_task_prompt(seg);
}

std::string strip_lead_and(const std::string& s) {
    std::string t = rt::trim(s);
    auto ws = rt::words(t);
    if (ws.size() >= 2 && ws[0] == "and" && ws[1] == "then") {
        size_t p = t.size();
        // drop first two words
        size_t cnt = 0;
        for (size_t i = 0; i < t.size() && cnt < 2; ++i)
            if ((i == 0 || std::isspace(static_cast<unsigned char>(t[i - 1]))) && !std::isspace(static_cast<unsigned char>(t[i]))) {
                ++cnt; if (cnt == 2) { p = i; break; }
            }
        // p at start of second word; find its end
        while (p < t.size() && !std::isspace(static_cast<unsigned char>(t[p]))) ++p;
        t = rt::trim(t.substr(p));
    } else if (!ws.empty() && ws[0] == "and") {
        size_t p = t.find_first_of(" \t");
        if (p != std::string::npos) t = rt::trim(t.substr(p + 1));
    }
    return t;
}

// Split one clause on " and then " / ", and " / " and " when the right side
// starts like a fresh question/task (merge back if a side is too thin).
std::vector<std::string> split_and_clause(const std::string& seg) {
    std::vector<std::string> out;
    std::string rest = seg;
    for (int iter = 0; iter < 3; ++iter) {
        std::string l = rt::lower(rest);
        size_t best = std::string::npos, blen = 0;
        auto consider = [&](const std::string& needle) {
            size_t p = l.find(needle);
            if (p == std::string::npos) return;
            std::string right = rest.substr(p + needle.size());
            if (key_terms_of(rest.substr(0, p)).size() >= 1 && key_terms_of(right).size() >= 1 &&
                (needle.find("then") != std::string::npos || starts_like_question_or_task(right))) {
                if (best == std::string::npos || p < best) { best = p; blen = needle.size(); }
            }
        };
        consider(" and then ");
        consider(", and ");
        consider(" and ");
        if (best == std::string::npos) break;
        out.push_back(rt::trim(rest.substr(0, best)));
        rest = rt::trim(rest.substr(best + blen));
    }
    if (!rest.empty()) out.push_back(rest);
    std::vector<std::string> clean;
    for (auto& s : out) { std::string t = strip_lead_and(s); if (!t.empty()) clean.push_back(t); }
    return clean.empty() ? std::vector<std::string>{seg} : clean;
}

std::vector<std::string> decompose_prompt(const std::string& prompt) {
    // Sentence-level segments, remembering a trailing '?'/' ;' delimiter.
    struct Seg { std::string text; bool question = false; };
    std::vector<Seg> segs;
    std::string cur;
    for (char c : prompt) {
        if (c == '.' || c == '?' || c == ';' || c == '\n') {
            std::string t = rt::trim(cur); cur.clear();
            if (!t.empty()) segs.push_back({t, c == '?'});
        } else cur.push_back(c);
    }
    { std::string t = rt::trim(cur); if (!t.empty()) segs.push_back({t, false}); }
    if (segs.empty()) return {prompt};
    auto qlike = [&](const Seg& s) { return s.question || starts_like_question_or_task(s.text); };
    size_t qcount = 0; for (auto& s : segs) if (qlike(s)) ++qcount;
    std::vector<std::string> parts;
    if (segs.size() > 1 && qcount <= 1) {
        parts.push_back(prompt);  // premises + one question = one sub-question
    } else {
        std::string pending;  // non-question premises attach to next question
        for (auto& s : segs) {
            if (qlike(s)) {
                std::string p = pending.empty() ? s.text : pending + ". " + s.text;
                pending.clear();
                parts.push_back(strip_lead_and(p));
            } else {
                pending = pending.empty() ? s.text : pending + ". " + s.text;
            }
        }
        if (!pending.empty()) parts.push_back(pending);
        if (parts.empty()) parts.push_back(prompt);
    }
    std::vector<std::string> subs;
    for (auto& p : parts) for (auto& s : split_and_clause(p)) subs.push_back(s);
    std::vector<std::string> kept;
    for (auto& s : subs) if (!key_terms_of(s).empty()) kept.push_back(s);
    if (kept.empty()) kept = {prompt};
    if (kept.size() > 3) {
        std::vector<std::string> capped(kept.begin(), kept.begin() + 2);
        std::string last;
        for (size_t i = 2; i < kept.size(); ++i) { if (!last.empty()) last += " and "; last += kept[i]; }
        capped.push_back(last);
        return capped;
    }
    return kept;
}

std::vector<std::string> symbol_tokens(const std::string& text) {
    std::string spaced;
    spaced.reserve(text.size() + 8);
    char prev = ' ';
    for (unsigned char c : text) {
        if (std::isupper(c) && std::islower(static_cast<unsigned char>(prev))) spaced.push_back(' ');
        spaced.push_back(std::isalnum(c) ? static_cast<char>(std::tolower(c)) : ' ');
        prev = static_cast<char>(c);
    }
    return rt::words(spaced);
}

std::string classify_social(const std::string& prompt, bool& matched) {
    matched = false;
    const std::string canon = rt::canonical(prompt);
    const std::string l = rt::lower(prompt);
    const auto ws = rt::words(prompt);

    auto hit = [&](std::initializer_list<const char*> keys) {
        return keyword_hit(ws, l, keys);
    };

    if (hit({"name", "who made you", "who built you", "what model", "chatgpt", "robot",
             "how old", "made you", "real ai", "are you human", "are you a bot"})) {
        matched = true; return "identity";
    }
    if (hit({"what can you do", "capabilit", "can you help", "what do you do", "help me"})) {
        matched = true; return "capability";
    }
    if (hit({"thanks", "thank", "thx", "tyvm", "appreciate", "grateful"})) {
        matched = true; return "gratitude";
    }
    if (hit({"bye", "goodbye", "g2g", "gtg", "ttyl", "see ya", "see you", "night"})) {
        matched = true; return "farewell";
    }
    if (hit({"sorry", "apolog", "my bad"})) { matched = true; return "apology"; }
    if (hit({"great", "awesome", "amazing", "perfect", "good job", "love it", "nice work"})) {
        matched = true; return "praise";
    }
    if (hit({"frustrat", "annoy", "angry", "hate", "stuck", "broken", "fed up"})) {
        matched = true; return "frustration";
    }
    if (hit({"excited", "lets go", "let's go", "yay", "woo"})) { matched = true; return "excitement"; }
    if (hit({"tired", "sad", "rough day", "overwhelmed", "exhausted"})) {
        matched = true; return "empathy";
    }
    if (hit({"idk", "dunno", "not sure", "confused", "no idea", "maybe"})) {
        matched = true; return "uncertainty";
    }
    if (hit({"lol", "lmao", "bruh", "bro", "ngl", "tbh", "wyd", "damn"})) {
        matched = true; return "smalltalk";
    }
    if (hit({"weather", "news", "sports", "stock", "politics", "joke", "movie"})) {
        matched = true; return "out_of_scope";
    }
    if (hit({"what do you mean", "clarify", "explain that", "which part"})) {
        matched = true; return "clarification";
    }
    if (hit({"where were we", "continue", "keep going", "pick up", "what about it"})) {
        matched = true; return "continuity";
    }
    if (hit({"good night", "goodnight", "sign off", "logging off"})) { matched = true; return "signoff"; }
    if (hit({"hi", "hello", "hey", "yo", "sup", "wassup", "morning", "evening", "gm"})) {
        matched = true; return "greeting";
    }
    if (hit({"yes", "yeah", "yep", "ok", "okay", "sure", "bet", "aight", "cool"})) {
        matched = true; return "affirmation";
    }
    if (canon.size() <= 12 && ws.size() <= 2) { matched = true; return "unknown"; }
    return "";
}

void gen_words(std::string_view text, std::vector<std::string>& out) {
    size_t i = 0;
    while (i < text.size()) {
        unsigned char c = static_cast<unsigned char>(text[i]);
        if (std::isalnum(c) || c == '_' || c == '\'') {
            size_t start = i;
            while (i < text.size()) {
                unsigned char d = static_cast<unsigned char>(text[i]);
                if (!(std::isalnum(d) || d == '_' || d == '\'')) break;
                ++i;
            }
            std::string w(text.substr(start, i - start));
            for (char& ch : w) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
            out.push_back(std::move(w));
        } else if (c >= 128) {
            size_t start = i;
            while (i < text.size() && static_cast<unsigned char>(text[i]) >= 128) ++i;
            out.emplace_back(text.substr(start, i - start));
        } else if (std::isspace(c)) {
            ++i;
        } else {
            out.emplace_back(1, static_cast<char>(c));
            ++i;
        }
    }
}

bool gen_punct_no_space(std::string_view tok) {
    if (tok.empty()) return false;
    if (static_cast<unsigned char>(tok[0]) >= 128) return true;
    if (tok.size() != 1) return false;
    return std::strchr(".,!?;:)]}%'\"", tok[0]) != nullptr;
}


// ---- proof-producing controller helpers -----------------------------------

bool proof_edge_admissible(const std::string& rel, const std::string& src,
                           const std::string& dst) {
    static const char* kTable[][3] = {
        {"goal", "Goal", "Goal"},
        {"seed", "Goal", "Concept"},
        {"operator", "Concept", "Concept"},
        {"mentions", "Concept", "Document"},
        {"supports", "Document", "Hypothesis"},
        {"implies", "Concept", "Hypothesis"},
        {"verify", "Hypothesis", "Proof"},
        {"compose", "Proof", "Claim"},
        {"arith", "Constraint", "Claim"},
        {"plan", "Goal", "Plan"},
        {"social", "Goal", "Claim"},
        {"reject", "Goal", "Abstention"},
        {"rule-implies", "Rule", "Hypothesis"},
        {"rule-verify", "Hypothesis", "Proof"},
    };
    for (const auto& row : kTable) {
        if (rel == row[0] && src == row[1] && dst == row[2]) return true;
    }
    return false;
}

size_t proof_find_node(const ProofCertificate& cert, const std::string& id) {
    for (size_t i = 0; i < cert.nodes.size(); ++i)
        if (cert.nodes[i].id == id) return i;
    return cert.nodes.size();
}

std::string proof_escape_json(const std::string& in) {
    std::string out;
    out.reserve(in.size() + 8);
    for (unsigned char c : in) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else out.push_back(static_cast<char>(c));
        }
    }
    return out;
}

// Semiring provenance (why-provenance polynomial): leaves are atomic tokens;
// an internal node multiplies premise provenances (conjunction) and prefixes
// its own rule/operator token. Addition (" + ") represents alternative
// derivations and is emitted by synthesis callers when composing choices.
std::string proof_compute_prov(const ProofCertificate& cert, size_t idx,
                               std::vector<int>& state) {
    if (idx >= cert.nodes.size()) return "";
    if (state[idx] == 1) return "<cycle>";
    if (state[idx] == 2) return cert.nodes[idx].provenance;
    state[idx] = 1;
    const ProofNode& n = cert.nodes[idx];
    std::string prov;
    if (n.premises.empty()) {
        prov = n.token.empty() ? ("n:" + n.id) : n.token;
    } else {
        std::vector<std::string> parts;
        for (const auto& pid : n.premises) {
            const size_t pi = proof_find_node(cert, pid);
            if (pi >= cert.nodes.size()) parts.push_back("<missing:" + pid + ">");
            else parts.push_back(proof_compute_prov(cert, pi, state));
        }
        std::string joined;
        if (parts.size() == 1) joined = parts[0];
        else {
            joined = "(";
            for (size_t i = 0; i < parts.size(); ++i) {
                if (i) joined += " * ";
                joined += parts[i];
            }
            joined += ")";
        }
        prov = n.token.empty() ? joined : (n.token + " * " + joined);
    }
    state[idx] = 2;
    return prov;
}

std::string proof_node_prov(const ProofCertificate& cert, size_t idx) {
    std::vector<int> state(cert.nodes.size(), 0);
    return proof_compute_prov(cert, idx, state);
}

// Sheaf consistency energy over the proof tree. Each evidence section is a
// vector in R^4: [coverage, answer_overlap, type_ok, consistency_ok]. Restriction
// maps are identity; the weighted squared-difference over every premise edge plus
// the global goal->root edge is the consistency energy.
double proof_section_distance(const std::vector<double>& a, const std::vector<double>& b) {
    static const double w[4] = {0.40, 0.30, 0.20, 0.10};
    double e = 0.0;
    for (size_t i = 0; i < 4; ++i) {
        const double x = i < a.size() ? a[i] : 0.0;
        const double y = i < b.size() ? b[i] : 0.0;
        const double d = x - y;
        e += w[i] * d * d;
    }
    return e;
}

double proof_compute_energy(const ProofCertificate& cert) {
    double e = 0.0;
    for (const auto& n : cert.nodes) {
        if (n.section.empty()) continue;
        for (const auto& pid : n.premises) {
            const size_t pi = proof_find_node(cert, pid);
            if (pi >= cert.nodes.size() || cert.nodes[pi].section.empty()) continue;
            e += proof_section_distance(cert.nodes[pi].section, n.section);
        }
    }
    const size_t root = proof_find_node(cert, cert.root);
    size_t goal = cert.nodes.size();
    for (size_t i = 0; i < cert.nodes.size(); ++i)
        if (cert.nodes[i].kind == "goal") { goal = i; break; }
    if (root < cert.nodes.size() && goal < cert.nodes.size() &&
        !cert.nodes[root].section.empty() && !cert.nodes[goal].section.empty())
        e += proof_section_distance(cert.nodes[goal].section, cert.nodes[root].section);
    return e;
}

// Sheaf Laplacian spectral diagnostic on the derivation subcomplex. Each
// evidence edge couples its endpoint sections with weight equal to agreement
// (1 - distance / threshold), so a near-contradiction shrinks the edge weight
// and collapses the Fiedler gap lambda2 even when scalar energy is still under
// the threshold. Returns the second-smallest eigenvalue of L = delta^T W delta.
double proof_spectral_gap(const ProofCertificate& cert) {
    std::vector<int> vidx(cert.nodes.size(), -1);
    size_t n = 0;
    for (size_t i = 0; i < cert.nodes.size(); ++i)
        if (!cert.nodes[i].section.empty()) vidx[i] = static_cast<int>(n++);
    if (n < 2) return 1.0;

    std::vector<std::vector<double>> L(n, std::vector<double>(n, 0.0));
    const double threshold = std::max(1e-6, cert.consistency_threshold);
    auto add_edge = [&](size_t a, size_t b) {
        if (a >= cert.nodes.size() || b >= cert.nodes.size()) return;
        if (vidx[a] < 0 || vidx[b] < 0 || a == b) return;
        const double dist = proof_section_distance(cert.nodes[a].section, cert.nodes[b].section);
        double agreement = std::max(0.0, 1.0 - dist / threshold);
        if (agreement <= 1e-12) return;
        const int u = vidx[a], v = vidx[b];
        L[u][u] += agreement;
        L[v][v] += agreement;
        L[u][v] -= agreement;
        L[v][u] -= agreement;
    };
    for (size_t i = 0; i < cert.nodes.size(); ++i) {
        if (cert.nodes[i].section.empty()) continue;
        for (const auto& pid : cert.nodes[i].premises) {
            const size_t pi = proof_find_node(cert, pid);
            if (pi < cert.nodes.size()) add_edge(i, pi);
        }
    }
    const size_t root = proof_find_node(cert, cert.root);
    size_t goal = cert.nodes.size();
    for (size_t i = 0; i < cert.nodes.size(); ++i)
        if (cert.nodes[i].kind == "goal") { goal = i; break; }
    if (root < cert.nodes.size() && goal < cert.nodes.size()) add_edge(root, goal);

    // Jacobi eigenvalue iteration for the small symmetric Laplacian.
    auto A = L;
    const int m = static_cast<int>(n);
    for (int sweep = 0; sweep < 64; ++sweep) {
        double off = 0.0;
        for (int p = 0; p < m; ++p)
            for (int q = p + 1; q < m; ++q) off += A[p][q] * A[p][q];
        if (off < 1e-18) break;
        for (int p = 0; p < m; ++p) {
            for (int q = p + 1; q < m; ++q) {
                if (std::fabs(A[p][q]) < 1e-14) continue;
                const double theta = (A[q][q] - A[p][p]) / (2.0 * A[p][q]);
                const double t = (theta >= 0.0 ? 1.0 : -1.0) /
                                 (std::fabs(theta) + std::sqrt(theta * theta + 1.0));
                const double c = 1.0 / std::sqrt(t * t + 1.0);
                const double sn = t * c;
                for (int k = 0; k < m; ++k) {
                    if (k == p || k == q) continue;
                    const double akp = A[k][p], akq = A[k][q];
                    A[k][p] = A[p][k] = c * akp - sn * akq;
                    A[k][q] = A[q][k] = sn * akp + c * akq;
                }
                const double app = A[p][p], aqq = A[q][q], apq = A[p][q];
                A[p][p] = c * c * app - 2.0 * sn * c * apq + sn * sn * aqq;
                A[q][q] = sn * sn * app + 2.0 * sn * c * apq + c * c * aqq;
                A[p][q] = A[q][p] = 0.0;
            }
        }
    }
    std::vector<double> eig(m);
    for (int i = 0; i < m; ++i) eig[i] = A[i][i];
    std::sort(eig.begin(), eig.end());
    double lambda2 = m >= 2 ? eig[1] : 0.0;
    if (lambda2 < 0.0 && lambda2 > -1e-9) lambda2 = 0.0;
    // Algebraic connectivity of a length-n chain decays like 1/n^2; normalize
    // by n/2 so the admission threshold is independent of derivation depth.
    return std::max(0.0, lambda2) * static_cast<double>(n) / 2.0;
}

std::string proof_add_node(ProofCertificate& cert, ProofNode n) {
    n.id = "n" + std::to_string(cert.nodes.size());
    if (n.premises.empty() && n.token.empty()) n.token = "n:" + n.id;
    cert.nodes.push_back(std::move(n));
    const size_t idx = cert.nodes.size() - 1;
    cert.nodes[idx].provenance = proof_node_prov(cert, idx);
    return cert.nodes[idx].id;
}

void proof_finalize(ProofCertificate& cert, bool admitted, bool abstained,
                    const std::string& root, const std::string& rejection) {
    cert.admitted = admitted;
    cert.abstained = abstained;
    cert.root = root;
    cert.rejection = rejection;
    for (size_t i = 0; i < cert.nodes.size(); ++i)
        cert.nodes[i].provenance = proof_node_prov(cert, i);
    cert.consistency_energy = proof_compute_energy(cert);
    cert.spectral_gap_value = proof_spectral_gap(cert);
    if (cert.admitted && cert.consistency_energy > cert.consistency_threshold) {
        cert.admitted = false;
        cert.abstained = true;
        cert.rejection = "sheaf consistency energy " + std::to_string(cert.consistency_energy) +
                         " exceeded threshold " + std::to_string(cert.consistency_threshold);
    } else if (cert.admitted && cert.spectral_gap_value < cert.spectral_gap_threshold) {
        cert.admitted = false;
        cert.abstained = true;
        cert.rejection = "sheaf Laplacian spectral gap " + std::to_string(cert.spectral_gap_value) +
                         " below threshold " + std::to_string(cert.spectral_gap_threshold);
    }
}

}  // namespace

std::string ProofCertificate::summary() const {
    std::ostringstream out;
    out << (admitted ? "ADMITTED" : (abstained ? "ABSTAINED" : "UNPROVEN"));
    out << " goal=\"" << goal << "\"";
    out << " root=" << (root.empty() ? "-" : root);
    out << " nodes=" << nodes.size();
    out << " energy=" << consistency_energy << "/" << consistency_threshold;
    out << " gap=" << spectral_gap_value << "/" << spectral_gap_threshold;
    out << " confidence=" << confidence;
    if (!rejection.empty()) out << " rejection=\"" << rejection << "\"";
    out << "\n";
    for (const auto& n : nodes) {
        out << "  " << n.id << " [" << n.kind << "/" << n.rel << " " << n.src_type
            << "->" << n.dst_type << "] token=" << n.token;
        if (n.doc_id != 0xffffffffu) out << " doc=" << n.doc_id;
        if (n.rule_id != 0xffffffffu) out << " rule=" << n.rule_id;
        if (!n.premises.empty()) {
            out << " premises=";
            for (size_t i = 0; i < n.premises.size(); ++i) out << (i ? "," : "") << n.premises[i];
        }
        out << " prov=" << n.provenance;
        if (!n.label.empty()) {
            std::string lab = n.label;
            if (lab.size() > 120) lab = lab.substr(0, 117) + "...";
            out << "  // " << lab;
        }
        out << "\n";
    }
    return out.str();
}

std::string ProofCertificate::to_json() const {
    std::ostringstream out;
    out << "{\"admitted\":" << (admitted ? "true" : "false")
        << ",\"abstained\":" << (abstained ? "true" : "false")
        << ",\"goal\":\"" << proof_escape_json(goal)
        << "\",\"claim\":\"" << proof_escape_json(claim)
        << "\",\"root\":\"" << proof_escape_json(root)
        << "\",\"rejection\":\"" << proof_escape_json(rejection)
        << "\",\"consistency_energy\":" << consistency_energy
        << ",\"consistency_threshold\":" << consistency_threshold
        << ",\"spectral_gap_value\":" << spectral_gap_value
        << ",\"spectral_gap_threshold\":" << spectral_gap_threshold
        << ",\"confidence\":" << confidence
        << ",\"nodes\":[";
    for (size_t i = 0; i < nodes.size(); ++i) {
        const auto& n = nodes[i];
        if (i) out << ",";
        out << "{\"id\":\"" << proof_escape_json(n.id)
            << "\",\"kind\":\"" << proof_escape_json(n.kind)
            << "\",\"rel\":\"" << proof_escape_json(n.rel)
            << "\",\"src_type\":\"" << proof_escape_json(n.src_type)
            << "\",\"dst_type\":\"" << proof_escape_json(n.dst_type)
            << "\",\"token\":\"" << proof_escape_json(n.token)
            << "\",\"provenance\":\"" << proof_escape_json(n.provenance)
            << "\",\"label\":\"" << proof_escape_json(n.label) << "\"";
        if (n.doc_id != 0xffffffffu) out << ",\"doc_id\":" << n.doc_id;
        if (n.rule_id != 0xffffffffu) out << ",\"rule_id\":" << n.rule_id;
        out << ",\"weight\":" << n.weight << ",\"premises\":[";
        for (size_t j = 0; j < n.premises.size(); ++j) {
            if (j) out << ",";
            out << "\"" << proof_escape_json(n.premises[j]) << "\"";
        }
        out << "],\"section\":[";
        for (size_t j = 0; j < n.section.size(); ++j) {
            if (j) out << ",";
            out << n.section[j];
        }
        out << "]}";
    }
    out << "]}";
    return out.str();
}

struct Model::Impl {
    Mapping map;
    std::string path;
    std::string error;
    QbinHeader header {};
    v11::QbinHeaderV1_1 header11 {};
    bool is_v11 = false;
    std::map<uint32_t, SectionEntry> sections;
    const MetaRec* meta = nullptr;
    size_t meta_count = 0;
    const char* strings = nullptr;
    size_t strings_size = 0;
    const PatternRec* patterns = nullptr;
    size_t pattern_count = 0;
    const AliasRec* aliases = nullptr;
    size_t alias_count = 0;
    const PinRec* pins = nullptr;
    size_t pin_count = 0;
    const DocRec* docs = nullptr;
    size_t doc_count = 0;
    const char* content = nullptr;
    size_t content_size = 0;
    const VocabRec* vocab = nullptr;
    size_t vocab_count = 0;
    const PostingRec* postings = nullptr;
    size_t posting_count = 0;
    const uint32_t* doclen = nullptr;
    size_t doclen_count = 0;
    const SymbolRec* symbols = nullptr;
    size_t symbol_count = 0;

    // Sparse reasoning layer (optional sections).
    const SymRec* syms = nullptr;
    size_t sym_count = 0;
    const SymSpanRec* sym_spans = nullptr;
    size_t sym_span_count = 0;
    const SymPostRec* sym_posts = nullptr;
    size_t sym_post_count = 0;
    const uint32_t* edge_off = nullptr;
    size_t edge_off_count = 0;
    const EdgeRec* edges = nullptr;
    size_t edge_count = 0;
    const RuleRec* rules = nullptr;
    size_t rule_count = 0;
    const uint32_t* rule_cond = nullptr;
    size_t rule_cond_count = 0;
    const TemplateRec* templates = nullptr;
    size_t template_count = 0;
    const v11::QbinStateRuleV1_1* state_rules = nullptr;
    size_t state_rule_count = 0;
    const v11::QbinLogicRuleV1_1* logic_rules = nullptr;
    size_t logic_rule_count = 0;
    const v11::QbinEvidenceLink* evidence_links = nullptr;
    size_t evidence_link_count = 0;
    const v11::QbinSlotTemplate* slot_templates = nullptr;
    size_t slot_template_count = 0;
    // Intent-conditioned controller sections (optional; fallback to legacy).
    const IntentSeedRec* intent_seeds = nullptr;
    size_t intent_seed_count = 0;
    const TemplateRec* intent_templates = nullptr;
    size_t intent_template_count = 0;
    const ATypeRec* intent_atypes = nullptr;
    size_t intent_atype_count = 0;
    const CueRec* cues = nullptr;
    size_t cue_count = 0;
    const v11::QbinChunkMetaV1_1* chunk_meta = nullptr;
    size_t chunk_meta_count = 0;
    const uint8_t* native_code = nullptr;
    size_t native_code_size = 0;
    const v11::QbinNativeKernelMeta* native_meta = nullptr;
    size_t native_meta_count = 0;
    NativeKernels kernels;
    const v11::GenVocabEntry* gen_vocab = nullptr;
    size_t gen_vocab_count = 0;
    const v11::GenCtxBucket* gen_ctx = nullptr;
    size_t gen_ctx_count = 0;
    const uint32_t* gen_trans_off = nullptr;
    size_t gen_trans_off_count = 0;
    const v11::GenTransition* gen_trans = nullptr;
    size_t gen_trans_count = 0;
    const uint32_t* gen_ternary_off = nullptr;
    size_t gen_ternary_off_count = 0;
    const v11::GenTernaryBlock16* gen_ternary = nullptr;
    size_t gen_ternary_count = 0;
    // v1.1 real ternary weight rows (per-node, per-lane) + anti-repetition vector.
    const uint32_t* gen_ternw_off = nullptr;
    size_t gen_ternw_off_count = 0;
    const v11::GenTernWRow* gen_ternw = nullptr;
    size_t gen_ternw_count = 0;
    const v11::GenTernaryBlock16* gen_ternw_blocks = nullptr;
    size_t gen_ternw_blocks_count = 0;
    size_t gen_tern_repeat_start = SIZE_MAX;  // first anti-repeat block in gen_ternw_blocks
    const v11::GenMtpEntry* gen_mtp = nullptr;
    size_t gen_mtp_count = 0;
    // Bipolar VSA layer (optional sections; regenerated deterministically if absent).
    const HvRec* sym_hv = nullptr;
    size_t sym_hv_count = 0;
    const HvRec* rule_rop = nullptr;
    size_t rule_rop_count = 0;
    std::vector<HvRec> generated_hv;
    std::vector<HvRec> generated_rop;
    bool has_vsa = false;
    bool has_gen = false;
    std::unordered_map<std::string, uint16_t> gen_token_ids;
    std::vector<std::string> gen_token_text;
    uint32_t doc_base = 0;  // first document symbol id

    bool has_graph = false;

    std::string trace;
    std::string topic;
    std::vector<std::pair<std::string, std::string>> history;
    std::unordered_map<std::string, size_t> cursors;
    double avg_doc_len = 1.0;

    ProofCertificate proof;
    mutable std::unordered_map<std::string, double> learned;

    // Differentiable rule-selector state sampled during reason_retrieve().
    struct SelectorSample {
        uint32_t rule = 0;
        double feat[5] = {0, 0, 0, 0, 0};
        double prob = 0.0;
    };
    struct SelectorContext {
        std::vector<SelectorSample> samples;
        double last_fast_us = 0.0;
        bool last_fast_path = false;
        bool last_vsa_exact = false;
    };
    mutable SelectorContext sel_ctx;

    std::string_view str(StrRef r) const {
        if (r.len == 0) return {};
        if (static_cast<uint64_t>(r.off) + r.len > strings_size) return {};
        return std::string_view(strings + r.off, r.len);
    }

    std::string s(StrRef r) const { return std::string(str(r)); }

    template <typename T>
    bool bind(const SectionEntry& e, const T*& ptr, size_t& count) {
        if (e.count == 0) { ptr = nullptr; count = 0; return true; }
        if (e.offset > map.size || e.size > map.size - e.offset) return false;
        if (e.count > e.size / sizeof(T)) return false;
        ptr = reinterpret_cast<const T*>(map.base + e.offset);
        count = static_cast<size_t>(e.count);
        return true;
    }

    bool load(const std::string& p) {
        path = p;
        if (!map.open_read(p, error)) return false;
        if (map.size < sizeof(QbinHeader)) { error = "file smaller than header"; return false; }

        uint32_t section_count = 0;
        uint64_t index_off = 0;
        if (std::memcmp(map.base, v11::QBIN_V1_1_MAGIC, 8) == 0) {
            is_v11 = true;
            if (map.size < sizeof(v11::QbinHeaderV1_1)) { error = "v1.1 header truncated"; return false; }
            std::memcpy(&header11, map.base, sizeof(header11));
            if (!v11::validate_header(header11, map.size, error)) return false;
            if (!v11::validate_footer(header11, map.base, map.size, error)) return false;
            index_off = v11::align_up(sizeof(v11::QbinHeaderV1_1), v11::CACHE_ALIGN);
            if (index_off + 8 > map.size) { error = "v1.1 section index out of bounds"; return false; }
            std::memcpy(&section_count, map.base + index_off, sizeof(section_count));
            index_off += 8;
            if (section_count > 4096) { error = "absurd section count"; return false; }
            const uint64_t index_size =
                static_cast<uint64_t>(section_count) * sizeof(v11::QbinSectionEntryV1_1);
            if (index_off + index_size > map.size) { error = "v1.1 section index truncated"; return false; }
            for (uint32_t i = 0; i < section_count; ++i) {
                v11::QbinSectionEntryV1_1 e {};
                std::memcpy(&e, map.base + index_off + i * sizeof(e), sizeof(e));
                if (e.offset > map.size || e.size > map.size - e.offset) {
                    error = "v1.1 section out of bounds";
                    return false;
                }
                SectionEntry legacy {};
                legacy.id = e.id;
                legacy.type = e.id;
                legacy.offset = e.offset;
                legacy.size = e.size;
                legacy.count = e.count;
                sections[e.id] = legacy;
            }
            header.section_count = section_count;
            header.version = 1;
            header.file_size = map.size;
        } else {
            std::memcpy(&header, map.base, sizeof(header));
            if (std::memcmp(header.magic, kQbinMagic, 8) != 0) { error = "bad magic (not a .qbin)"; return false; }
            if (header.version != kQbinVersion) { error = "unsupported qbin version"; return false; }
            if (header.header_size != kQbinHeaderSize) { error = "bad header size"; return false; }
            if (header.section_count > 4096) { error = "absurd section count"; return false; }
            const uint64_t table_off = sizeof(QbinHeader);
            const uint64_t table_size = static_cast<uint64_t>(header.section_count) * sizeof(SectionEntry);
            if (table_off + table_size > map.size) { error = "section table out of bounds"; return false; }
            for (uint32_t i = 0; i < header.section_count; ++i) {
                SectionEntry e {};
                std::memcpy(&e, map.base + table_off + i * sizeof(SectionEntry), sizeof(e));
                if (e.offset > map.size || e.size > map.size - e.offset) {
                    error = "section out of bounds";
                    return false;
                }
                sections[e.id] = e;
            }
        }
        auto need = [&](SectionId id, const char* name) -> bool {
            if (sections.find(id) == sections.end()) {
                error = std::string("missing section: ") + name;
                return false;
            }
            return true;
        };
        for (auto id : {kSectionMeta, kSectionStrings, kSectionPatterns, kSectionAliases,
                        kSectionPins, kSectionDocs, kSectionContent, kSectionVocab,
                        kSectionPostings, kSectionDocLen, kSectionSymbols}) {
            if (!need(id, "required")) return false;
        }

        const SectionEntry& es = sections[kSectionStrings];
        if (es.offset > map.size || es.size > map.size - es.offset) { error = "strings oob"; return false; }
        strings = reinterpret_cast<const char*>(map.base + es.offset);
        strings_size = static_cast<size_t>(es.size);

        if (!bind(sections[kSectionMeta], meta, meta_count)) { error = "meta bind failed"; return false; }
        if (!bind(sections[kSectionPatterns], patterns, pattern_count)) { error = "patterns bind failed"; return false; }
        if (!bind(sections[kSectionAliases], aliases, alias_count)) { error = "aliases bind failed"; return false; }
        if (!bind(sections[kSectionPins], pins, pin_count)) { error = "pins bind failed"; return false; }
        if (!bind(sections[kSectionDocs], docs, doc_count)) { error = "docs bind failed"; return false; }
        if (!bind(sections[kSectionVocab], vocab, vocab_count)) { error = "vocab bind failed"; return false; }
        if (!bind(sections[kSectionPostings], postings, posting_count)) { error = "postings bind failed"; return false; }
        if (!bind(sections[kSectionDocLen], doclen, doclen_count)) { error = "doclen bind failed"; return false; }
        if (!bind(sections[kSectionSymbols], symbols, symbol_count)) { error = "symbols bind failed"; return false; }

        auto bind_optional = [&](SectionId id, const auto*& ptr, size_t& count) {
            auto it = sections.find(id);
            if (it == sections.end() || it->second.count == 0) {
                ptr = nullptr;
                count = 0;
                return true;
            }
            return bind(it->second, ptr, count);
        };
        if (!bind_optional(kSectionSym, syms, sym_count)) { error = "sym bind failed"; return false; }
        if (!bind_optional(kSectionSymSpan, sym_spans, sym_span_count)) { error = "symspan bind failed"; return false; }
        if (!bind_optional(kSectionPost, sym_posts, sym_post_count)) { error = "post bind failed"; return false; }
        if (!bind_optional(kSectionEdgeOff, edge_off, edge_off_count)) { error = "edgeoff bind failed"; return false; }
        if (!bind_optional(kSectionEdge, edges, edge_count)) { error = "edge bind failed"; return false; }
        if (!bind_optional(kSectionRule, rules, rule_count)) { error = "rule bind failed"; return false; }
        if (!bind_optional(kSectionRuleCond, rule_cond, rule_cond_count)) { error = "rulecond bind failed"; return false; }
        if (!bind_optional(kSectionTemplates, templates, template_count)) { error = "templates bind failed"; return false; }
        if (!bind_optional(kSectionStateRules, state_rules, state_rule_count)) { error = "state rules bind failed"; return false; }
        if (!bind_optional(kSectionLogicRules, logic_rules, logic_rule_count)) { error = "logic rules bind failed"; return false; }
        if (!bind_optional(kSectionEvidence, evidence_links, evidence_link_count)) { error = "evidence bind failed"; return false; }
        if (!bind_optional(kSectionSlotTemplates, slot_templates, slot_template_count)) { error = "slot templates bind failed"; return false; }
        if (!bind_optional(kSectionIntent, intent_seeds, intent_seed_count)) { error = "intent seeds bind failed"; return false; }
        if (!bind_optional(kSectionIntentTemplates, intent_templates, intent_template_count)) { error = "intent templates bind failed"; return false; }
        if (!bind_optional(kSectionAType, intent_atypes, intent_atype_count)) { error = "intent atypes bind failed"; return false; }
        if (!bind_optional(kSectionCues, cues, cue_count)) { error = "cues bind failed"; return false; }
        if (!bind_optional(kSectionChunkTable, chunk_meta, chunk_meta_count)) { error = "chunk table bind failed"; return false; }
        if (!bind_optional(kSectionGenVocab, gen_vocab, gen_vocab_count)) { error = "gen vocab bind failed"; return false; }
        if (!bind_optional(kSectionCtxIndex, gen_ctx, gen_ctx_count)) { error = "gen ctx bind failed"; return false; }
        if (!bind_optional(kSectionTransOff, gen_trans_off, gen_trans_off_count)) { error = "gen trans off bind failed"; return false; }
        if (!bind_optional(kSectionTransData, gen_trans, gen_trans_count)) { error = "gen trans bind failed"; return false; }
        if (!bind_optional(kSectionTernaryOff, gen_ternary_off, gen_ternary_off_count)) { error = "gen ternary off bind failed"; return false; }
        if (!bind_optional(kSectionTernary, gen_ternary, gen_ternary_count)) { error = "gen ternary bind failed"; return false; }
        if (!bind_optional(kSectionTernWOff, gen_ternw_off, gen_ternw_off_count)) { error = "gen ternw off bind failed"; return false; }
        if (!bind_optional(kSectionTernW, gen_ternw, gen_ternw_count)) { error = "gen ternw bind failed"; return false; }
        if (!bind_optional(kSectionTernRepeat, gen_ternw_blocks, gen_ternw_blocks_count)) { error = "gen ternw repeat bind failed"; return false; }
        gen_tern_repeat_start = SIZE_MAX;
        if (!gen_ternw_off || gen_ternw_off_count == 0) {
            // CSR offsets are mandatory for interpreting rows; treat as absent.
            gen_ternw = nullptr;
            gen_ternw_count = 0;
        }
        if (gen_ternw && gen_ternw_count > 0 && gen_ternw_blocks && gen_ternw_blocks_count > 0) {
            size_t end = 0;
            for (size_t r = 0; r < gen_ternw_count; ++r) {
                const v11::GenTernWRow& row = gen_ternw[r];
                if (row.block_off > gen_ternw_blocks_count ||
                    row.block_count > gen_ternw_blocks_count - row.block_off) {
                    gen_ternw = nullptr;
                    gen_ternw_count = 0;
                    end = 0;
                    break;
                }
                end = std::max(end, static_cast<size_t>(row.block_off) + row.block_count);
            }
            if (end > 0 && end <= gen_ternw_blocks_count) gen_tern_repeat_start = end;
        }
        if (!bind_optional(kSectionMtp, gen_mtp, gen_mtp_count)) { error = "gen mtp bind failed"; return false; }
        if (!bind_optional(kSectionHv, sym_hv, sym_hv_count)) { error = "hv bind failed"; return false; }
        if (!bind_optional(kSectionRop, rule_rop, rule_rop_count)) { error = "rop bind failed"; return false; }
        if (!bind_optional(kSectionNativeMeta, native_meta, native_meta_count)) { error = "native meta bind failed"; return false; }
        {
            auto it = sections.find(kSectionNativeCode);
            if (it != sections.end() && it->second.size > 0) {
                native_code = reinterpret_cast<const uint8_t*>(map.base + it->second.offset);
                native_code_size = static_cast<size_t>(it->second.size);
            }
        }
        if (native_code && native_meta && native_meta_count > 0) {
            kernels.load(native_code, native_code_size, native_meta, native_meta_count);
        }

        has_graph = syms && sym_spans && sym_count > doc_count + 1 &&
                    sym_span_count == sym_count && edge_off_count == sym_count + 1 &&
                    sym_post_count > 0 && edge_count > 0;
        if (has_graph) {
            doc_base = static_cast<uint32_t>(sym_count - doc_count);
            if (doc_base == 0) has_graph = false;
        }
        if (!edge_off || !edges) { edge_off = nullptr; edge_count = 0; }
        if (!rule_cond) { rule_count = 0; }
        if (!templates) template_count = 0;
        has_vsa = has_graph && sym_hv && rule_rop && sym_hv_count == sym_count &&
                  rule_rop_count == rule_count && rule_count > 0;
        if (has_graph && !has_vsa) {
            // Legacy .qbin without HV/ROP sections: deterministically derive the
            // same bipolar vectors and composite rule operators at load time.
            generated_hv.assign(sym_count, HvRec{});
            for (uint32_t sid = 1; sid < sym_count; ++sid) generated_hv[sid] = hv_make(sid);
            generated_rop.assign(rule_count, HvRec{});
            for (size_t ri = 0; ri < rule_count; ++ri) {
                const RuleRec& r = rules[ri];
                HvRec op = (r.concl < sym_count) ? generated_hv[r.concl] : HvRec{};
                for (uint32_t c = 0; c < r.cond_count; ++c) {
                    if (r.cond_off + c >= rule_cond_count) break;
                    const uint32_t sid = rule_cond[r.cond_off + c] & ~kRuleCondNegated;
                    if (sid > 0 && sid < sym_count) hv_xor_inplace(op, generated_hv[sid]);
                }
                generated_rop[ri] = op;
            }
            sym_hv = generated_hv.empty() ? nullptr : generated_hv.data();
            sym_hv_count = generated_hv.size();
            rule_rop = generated_rop.empty() ? nullptr : generated_rop.data();
            rule_rop_count = generated_rop.size();
            has_vsa = has_graph && sym_hv && rule_rop && rule_rop_count == rule_count;
        }

        has_gen = is_v11 && gen_vocab && gen_ctx && gen_trans_off && gen_trans &&
                  gen_vocab_count > v11::GEN_SPECIAL_COUNT && gen_ctx_count > 0 &&
                  gen_trans_off_count >= gen_ctx_count + 1;
        if (has_gen) {
            gen_token_text.resize(gen_vocab_count);
            gen_token_ids.reserve(gen_vocab_count * 2);
            for (size_t i = 0; i < gen_vocab_count; ++i) {
                const v11::GenVocabEntry& e = gen_vocab[i];
                if (static_cast<uint64_t>(e.str_off) + e.str_len > strings_size) continue;
                gen_token_text[i].assign(strings + e.str_off, e.str_len);
                if (i >= v11::GEN_SPECIAL_COUNT)
                    gen_token_ids.emplace(gen_token_text[i], static_cast<uint16_t>(i));
            }
        }

        const auto& ec = sections[kSectionContent];
        content = reinterpret_cast<const char*>(map.base + ec.offset);
        content_size = static_cast<size_t>(ec.size);

        if (doclen_count != doc_count) { error = "doclen count mismatch"; return false; }
        uint64_t total = 0;
        for (size_t i = 0; i < doclen_count; ++i) total += doclen[i];
        avg_doc_len = doc_count ? static_cast<double>(total) / static_cast<double>(doc_count) : 1.0;
        if (avg_doc_len < 1.0) avg_doc_len = 1.0;
        build_intent_index();
        load_learned();
        return true;
    }

    // Meta is bound in load().

    // Load-time intent-seed index: interns intent names once and precomputes
    // each seed embedding's squared norm, so per-query classification touches
    // no string allocations and no per-seed norm recomputation. Numeric output
    // is bitwise identical to calling detail::embed_cosine per seed.
    struct IntentIdx {
        std::vector<uint32_t> seed;        // seed index in intent_seeds order
        std::vector<uint32_t> intent_id;   // interned intent id per seed
        std::vector<std::string> names;    // interned intent name per id
        std::vector<double> nb;            // precomputed sum(b_i^2) per seed
    } intent_idx;

    // Allocation-free equivalent of detail::embed_text: identical feature
    // bytes ("w:"+word, "t:"+3-gram over "^word$") hashed with fnv1a64, same
    // weights and normalization, so the resulting vector is bitwise equal to
    // the include-level implementation without building any std::string.
    static void embed_text_fast(std::string_view text, float* out) {
        for (uint32_t i = 0; i < kEmbedDim; ++i) out[i] = 0.0f;
        constexpr uint64_t kFnvBasis = 1469598103934665603ull;
        auto hash_bytes = [](uint64_t h, const char* data, size_t n) {
            for (size_t k = 0; k < n; ++k) {
                h ^= static_cast<unsigned char>(data[k]);
                h *= 1099511628211ull;
            }
            return h;
        };
        auto add_feature = [out](uint64_t h, float weight) {
            const uint32_t idx = static_cast<uint32_t>(h % kEmbedDim);
            const float sign = ((h >> 32) & 1ull) ? 1.0f : -1.0f;
            out[idx] += sign * weight;
        };
        size_t i = 0;
        char wbuf[256];
        while (i < text.size()) {
            unsigned char c = static_cast<unsigned char>(text[i]);
            if (!(std::isalnum(c) || c == '_' || c == '\'')) { ++i; continue; }
            size_t start = i;
            while (i < text.size()) {
                unsigned char d = static_cast<unsigned char>(text[i]);
                if (!(std::isalnum(d) || d == '_' || d == '\'')) break;
                ++i;
            }
            const size_t wlen = i - start;
            if (wlen < sizeof(wbuf)) {
                for (size_t k = 0; k < wlen; ++k)
                    wbuf[k] = static_cast<char>(std::tolower(
                        static_cast<unsigned char>(text[start + k])));
                // feature "w:" + word
                uint64_t h = hash_bytes(kFnvBasis, "w:", 2);
                h = hash_bytes(h, wbuf, wlen);
                add_feature(h, 1.0f);
                // features "t:" + each 3-char window of "^" + word + "$"
                h = hash_bytes(kFnvBasis, "t:", 2);
                const size_t total = wlen + 2;  // length of "^word$"
                if (wlen >= 3 && total >= 3) {
                    for (size_t k = 0; k + 3 <= total; ++k) {
                        uint64_t ht = h;
                        for (size_t m = 0; m < 3; ++m) {
                            const size_t pos = k + m;
                            const char ch = pos == 0 ? '^'
                                : pos == total - 1 ? '$' : wbuf[pos - 1];
                            ht ^= static_cast<unsigned char>(ch);
                            ht *= 1099511628211ull;
                        }
                        add_feature(ht, 0.30f);
                    }
                }
            } else {
                // Pathological long token: identical to the reference path.
                std::string w;
                w.reserve(wlen);
                for (size_t k = start; k < i; ++k)
                    w.push_back(static_cast<char>(std::tolower(
                        static_cast<unsigned char>(text[k]))));
                uint64_t h = hash_bytes(kFnvBasis, "w:", 2);
                h = hash_bytes(h, w.data(), w.size());
                add_feature(h, 1.0f);
                if (w.size() >= 3) {
                    const std::string b = "^" + w + "$";
                    for (size_t k = 0; k + 3 <= b.size(); ++k) {
                        uint64_t ht = hash_bytes(kFnvBasis, "t:", 2);
                        ht = hash_bytes(ht, b.data() + k, 3);
                        add_feature(ht, 0.30f);
                    }
                }
            }
        }
        double norm = 0.0;
        for (uint32_t k = 0; k < kEmbedDim; ++k) norm += static_cast<double>(out[k]) * out[k];
        if (norm > 1e-12) {
            const float inv = static_cast<float>(1.0 / std::sqrt(norm));
            for (uint32_t k = 0; k < kEmbedDim; ++k) out[k] *= inv;
        }
    }

    void build_intent_index() {
        intent_idx = IntentIdx{};
        if (!intent_seeds || intent_seed_count == 0) return;
        intent_idx.seed.reserve(intent_seed_count);
        intent_idx.intent_id.reserve(intent_seed_count);
        intent_idx.nb.reserve(intent_seed_count);
        std::unordered_map<std::string, uint32_t> id_of;
        id_of.reserve(intent_seed_count * 2);
        for (size_t i = 0; i < intent_seed_count; ++i) {
            std::string iname(str(intent_seeds[i].intent));
            if (iname.empty()) continue;
            auto it = id_of.find(iname);
            uint32_t id;
            if (it == id_of.end()) {
                id = static_cast<uint32_t>(intent_idx.names.size());
                intent_idx.names.push_back(iname);
                id_of.emplace(std::move(iname), id);
            } else {
                id = it->second;
            }
            intent_idx.seed.push_back(static_cast<uint32_t>(i));
            intent_idx.intent_id.push_back(id);
            double n = 0.0;
            for (uint32_t k = 0; k < kEmbedDim; ++k) {
                const double b = intent_seeds[i].emb.v[k];
                n += b * b;
            }
            intent_idx.nb.push_back(n);
        }
    }

    struct IntentResult {
        std::string intent = "general";
        std::string raw_intent;
        double confidence = 0.0;
        double margin = 0.0;
        double second = 0.0;
        bool accepted = false;
    };

    IntentResult classify_intent_nn(const std::string& prompt) const {
        IntentResult res;
        if (!intent_seeds || intent_seed_count == 0) return res;
        if (intent_idx.seed.empty() || intent_idx.seed.size() != intent_idx.intent_id.size() ||
            intent_idx.nb.size() != intent_idx.seed.size()) {
            // Index not built (should not happen after load); fall back to the
            // direct scan.
            float q[kEmbedDim];
            detail::embed_text(prompt, q);
            std::unordered_map<std::string, double> best;
            for (size_t i = 0; i < intent_seed_count; ++i) {
                const std::string iname(str(intent_seeds[i].intent));
                if (iname.empty()) continue;
                const double sim = detail::embed_cosine(q, intent_seeds[i].emb.v);
                auto it = best.find(iname);
                if (it == best.end() || sim > it->second) best[iname] = sim;
            }
            if (best.empty()) return res;
            std::vector<std::pair<double, std::string>> ranked;
            ranked.reserve(best.size());
            for (const auto& [k, v] : best) ranked.emplace_back(v, k);
            std::sort(ranked.begin(), ranked.end(), [](const auto& a, const auto& b) {
                if (a.first != b.first) return a.first > b.first;
                return a.second < b.second;
            });
            res.raw_intent = ranked[0].second;
            res.confidence = ranked[0].first;
            res.second = ranked.size() > 1 ? ranked[1].first : 0.0;
            res.margin = res.confidence - res.second;
            if (res.confidence >= 0.72 && res.margin >= 0.08) {
                res.intent = res.raw_intent;
                res.accepted = true;
            }
            return res;
        }
        float q[kEmbedDim];
        embed_text_fast(prompt, q);
        // Sum q's squares once; embed_cosine would recompute it per seed and it
        // is the same value every time (same accumulation order per seed).
        double na = 0.0;
        for (uint32_t k = 0; k < kEmbedDim; ++k) {
            const double a = q[k];
            na += a * a;
        }
        std::vector<double> best(intent_idx.names.size(), -1e300);
        for (size_t s = 0; s < intent_idx.seed.size(); ++s) {
            const float* b = intent_seeds[intent_idx.seed[s]].emb.v;
            double dot = 0.0;
            for (uint32_t k = 0; k < kEmbedDim; ++k)
                dot += static_cast<double>(q[k]) * static_cast<double>(b[k]);
            const double nb = intent_idx.nb[s];
            const double sim = (na <= 1e-12 || nb <= 1e-12) ? 0.0
                : dot / std::sqrt(na * nb);
            const uint32_t id = intent_idx.intent_id[s];
            if (sim > best[id]) best[id] = sim;  // first max wins, as before
        }
        std::vector<std::pair<double, std::string>> ranked;
        ranked.reserve(best.size());
        for (size_t id = 0; id < best.size(); ++id) {
            if (best[id] > -1e300) ranked.emplace_back(best[id], intent_idx.names[id]);
        }
        if (ranked.empty()) return res;
        std::sort(ranked.begin(), ranked.end(), [](const auto& a, const auto& b) {
            if (a.first != b.first) return a.first > b.first;
            return a.second < b.second;
        });
        res.raw_intent = ranked[0].second;
        res.confidence = ranked[0].first;
        res.second = ranked.size() > 1 ? ranked[1].first : 0.0;
        res.margin = res.confidence - res.second;
        // Confidence + margin gate: otherwise fall through to general retrieval.
        if (res.confidence >= 0.72 && res.margin >= 0.08) {
            res.intent = res.raw_intent;
            res.accepted = true;
        } else {
            res.intent = "general";
        }
        return res;
    }

    std::string expected_atype(const std::string& intent) const {
        for (size_t i = 0; i < intent_atype_count; ++i) {
            if (str(intent_atypes[i].intent) == intent)
                return std::string(str(intent_atypes[i].expected));
        }
        return "";
    }

    std::vector<std::string> cue_phrases(const std::string& kind) const {
        std::vector<std::string> out;
        for (size_t i = 0; i < cue_count; ++i) {
            if (str(cues[i].kind) == kind) out.emplace_back(str(cues[i].text));
        }
        if (out.empty()) {
            if (kind == "definition") {
                out = {" is a ", " is an ", " is the ", " refers to ", " means ",
                       " defined as ", " is used to ", " are "};
            } else if (kind == "step") {
                out = {"first", "then", "next", "finally", "1.", "2.", "3."};
            } else if (kind == "causal") {
                out = {"because", "due to", "reason", "cause", "since", "results in",
                       "leads to", "reflect", "absorb", "scatter", "allows", "enables",
                       "means", "effect", "therefore"};
            } else if (kind == "imperative") {
                out = {"review", "check", "require", "verify", "run", "install", "open",
                       "create", "add", "use", "make", "set", "configure", "test", "ensure"};
            }
        }
        return out;
    }

    std::string render_intent_template(const std::string& key,
                                       const std::map<std::string, std::string>& slots,
                                       uint64_t hash_seed) const {
        std::vector<size_t> matches;
        for (size_t i = 0; i < intent_template_count; ++i) {
            if (str(intent_templates[i].intent) == key) matches.push_back(i);
        }
        if (matches.empty()) return "";
        const size_t pick = static_cast<size_t>(hash_seed % matches.size());
        std::string out(str(intent_templates[matches[pick]].frame));
        for (const auto& [k, v] : slots) {
            const std::string token = "{" + k + "}";
            size_t pos = 0;
            while ((pos = out.find(token, pos)) != std::string::npos) {
                out.replace(pos, token.size(), v);
                pos += v.size();
            }
        }
        return out;
    }

    std::string alias_intent(const std::string& prompt) const {
        const std::string canon = rt::canonical(prompt);
        if (canon.empty()) return {};
        for (size_t i = 0; i < alias_count; ++i) {
            if (str(aliases[i].alias) == canon) return std::string(str(aliases[i].intent));
        }
        return {};
    }

    std::string pick_move(const std::string& move, const std::map<std::string, std::string>& slots) {
        std::vector<size_t> matches;
        for (size_t i = 0; i < pattern_count; ++i) {
            if (str(patterns[i].move) == move) matches.push_back(i);
        }
        if (matches.empty()) return "";
        size_t& cur = cursors["m:" + move];
        const PatternRec& p = patterns[matches[cur % matches.size()]];
        ++cur;
        std::string out(str(p.text));
        for (const auto& [k, v] : slots) {
            const std::string token = "{" + k + "}";
            size_t pos = 0;
            while ((pos = out.find(token, pos)) != std::string::npos) {
                out.replace(pos, token.size(), v);
                pos += v.size();
            }
        }
        return out;
    }

    const VocabRec* find_term(uint64_t h) const {
        size_t lo = 0, hi = vocab_count;
        while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2;
            if (vocab[mid].hash < h) lo = mid + 1;
            else hi = mid;
        }
        if (lo < vocab_count && vocab[lo].hash == h) return &vocab[lo];
        return nullptr;
    }

    struct Hit {
        uint32_t doc = 0;
        double score = 0.0;
        uint32_t matched = 0;
    };

    std::vector<Hit> retrieve(const std::string& prompt, size_t top_k, size_t& query_terms) {
        std::vector<uint64_t> terms;
        detail::tokenize_hashed(prompt, terms);
        std::sort(terms.begin(), terms.end());
        terms.erase(std::unique(terms.begin(), terms.end()), terms.end());
        query_terms = terms.size();
        if (terms.empty() || vocab_count == 0) return {};

        const double N = static_cast<double>(doc_count);
        constexpr double k1 = 1.2, b = 0.75;
        std::unordered_map<uint32_t, Hit> acc;
        acc.reserve(4096);
        for (uint64_t h : terms) {
            const VocabRec* v = find_term(h);
            if (!v || v->post_count == 0) continue;
            if (v->post_off > posting_count || v->post_count > posting_count - v->post_off) continue;
            const double df = static_cast<double>(v->df);
            const double idf = std::log(1.0 + (N - df + 0.5) / (df + 0.5));
            for (uint32_t i = 0; i < v->post_count; ++i) {
                const PostingRec& p = postings[v->post_off + i];
                if (p.doc >= doc_count) continue;
                const double dl = static_cast<double>(doclen[p.doc]);
                const double tf = static_cast<double>(p.tf);
                const double denom = tf + k1 * (1.0 - b + b * dl / avg_doc_len);
                Hit& hit = acc[p.doc];
                hit.doc = p.doc;
                hit.score += idf * (tf * (k1 + 1.0)) / denom;
                hit.matched += 1;
            }
        }
        std::vector<Hit> hits;
        hits.reserve(acc.size());
        for (auto& [_, h] : acc) hits.push_back(h);
        std::sort(hits.begin(), hits.end(), [](const Hit& a, const Hit& b) {
            if (a.score != b.score) return a.score > b.score;
            return a.matched > b.matched;
        });
        // Field-aware rescoring of the head of the BM25 list: reward exact
        // query phrases and term coverage in the document's question/meta/path
        // and answer. This keeps "binary indexed tree" on the Fenwick document
        // instead of a generic "binary tree" chunk.
        const auto cterms = key_terms_of(prompt);
        const auto phrases = query_phrases(prompt);
        if (!cterms.empty()) {
            const size_t rescore_n = std::min<size_t>(hits.size(), std::max<size_t>(top_k * 4, 32));
            for (size_t hi = 0; hi < rescore_n; ++hi) {
                Hit& h = hits[hi];
                if (h.doc >= doc_count) continue;
                const DocRec& d = docs[h.doc];
                const std::string hq = rt::lower(std::string(str(d.question)) + " " +
                                                 std::string(str(d.meta)) + " " + std::string(str(d.path)));
                const std::string ha = rt::lower(std::string(str(d.answer)));
                double bonus = 0.0;
                for (const auto& p : phrases) {
                    const bool triple = p.find(' ', p.find(' ') + 1) != std::string::npos;
                    const double in_q = triple ? 20.0 : 12.0;
                    const double in_a = triple ? 9.0 : 5.0;
                    if (hq.find(p) != std::string::npos) bonus += in_q;
                    else if (ha.find(p) != std::string::npos) bonus += in_a;
                }
                double cover = 0.0;
                for (const auto& t : cterms) {
                    if (hq.find(t) != std::string::npos || ha.find(t) != std::string::npos) cover += 1.0;
                }
                cover /= static_cast<double>(cterms.size());
                h.score = h.score * (0.85 + 0.45 * cover) + bonus;
            }
            std::sort(hits.begin(), hits.end(), [](const Hit& a, const Hit& b) {
                if (a.score != b.score) return a.score > b.score;
                return a.matched > b.matched;
            });
        }
        if (hits.size() > top_k) hits.resize(top_k);
        return hits;
    }

    // ---- sparse symbolic/graph reasoning ---------------------------------
    // Grounds query terms to integer symbol ids, scores document nodes from the
    // CSR posting lists, fires IF->THEN rules, then expands the top beam over
    // doc->term edges for up to `max_hops`. Only the active slices are touched.
    struct ReasonStats {
        size_t grounded = 0;
        size_t postings = 0;
        size_t hop_docs = 0;
        size_t edges = 0;
        size_t rules_fired = 0;
        size_t rules_tested = 0;
        size_t hops = 0;
        size_t vsa_rules = 0;
        double vsa_us = 0.0;
    };

    std::vector<Hit> reason_retrieve(const std::string& prompt, const AskOptions& opts,
                                     ReasonStats& stats, std::string& trail) const {
        std::vector<Hit> out;
        trail.clear();
        if (!has_graph || sym_count == 0) return out;

        std::vector<uint64_t> terms;
        detail::tokenize_hashed(prompt, terms);
        std::sort(terms.begin(), terms.end());
        terms.erase(std::unique(terms.begin(), terms.end()), terms.end());
        if (terms.empty()) return out;

        const size_t term_count = sym_count - doc_count - 1;
        auto sym_for_hash = [&](uint64_t h) -> uint32_t {
            size_t lo = 0, hi = vocab_count;
            while (lo < hi) {
                size_t mid = lo + (hi - lo) / 2;
                if (vocab[mid].hash < h) lo = mid + 1;
                else hi = mid;
            }
            if (lo < vocab_count && vocab[lo].hash == h) return static_cast<uint32_t>(1 + lo);
            return 0;
        };

        const double N = static_cast<double>(doc_count ? doc_count : 1);
        struct Ground { uint32_t sym; double w; double df; };
        std::vector<Ground> active;
        std::unordered_map<uint32_t, double> active_map;
        active.reserve(terms.size());
        for (uint64_t h : terms) {
            uint32_t sym = sym_for_hash(h);
            if (sym == 0 || sym > term_count) continue;
            if (sym_span_count <= sym) continue;
            const SymSpanRec span = sym_spans[sym];
            if (span.count == 0) continue;
            double df = static_cast<double>(span.count);
            double idf = std::log(1.0 + (N - df + 0.5) / (df + 0.5));
            if (idf < 0.05) idf = 0.05;
            if (active_map.emplace(sym, idf).second) active.push_back({sym, idf, df});
        }
        // Keep the rare, discriminative terms. Very common terms would touch a
        // large fraction of the bank; drop them when at least one rare term is
        // present, which is where the sparsity win comes from.
        if (active.size() > 1) {
            const double common_cut = N * 0.10;
            std::vector<Ground> rare;
            for (const Ground& g : active) if (g.df <= common_cut) rare.push_back(g);
            if (!rare.empty()) active.swap(rare);
        }
        std::sort(active.begin(), active.end(),
                  [](const Ground& a, const Ground& b) {
                      if (a.df != b.df) return a.df < b.df;
                      return a.w > b.w;
                  });
        if (active.size() > opts.max_active_syms) active.resize(opts.max_active_syms);
        for (auto& g : active) active_map[g.sym] = g.w;
        stats.grounded = active.size();
        if (active.empty()) return out;

        struct Acc {
            double score = 0.0;
            uint32_t matched = 0;
            uint32_t rule_hits = 0;
            std::string support;
        };
        std::unordered_map<uint32_t, Acc> acc;
        acc.reserve(2048);

        auto add_doc = [&](uint32_t d, double score, uint32_t matched, bool rule, uint32_t rule_id) {
            if (d >= doc_count) return;
            Acc& a = acc[d];
            a.score += score;
            if (matched) a.matched += matched;
            if (rule) {
                ++a.rule_hits;
                if (a.support.empty()) a.support = "rule#" + std::to_string(rule_id);
            }
        };

        // Hop 1: term symbol -> document postings (only the active slices).
        for (const Ground& g : active) {
            if (g.sym >= sym_span_count) continue;
            const SymSpanRec span = sym_spans[g.sym];
            if (span.off > sym_post_count || span.count > sym_post_count - span.off) continue;
            const double df = static_cast<double>(span.count ? span.count : 1);
            const double idf = std::log(1.0 + (N - df + 0.5) / (df + 0.5));
            for (uint32_t j = 0; j < span.count; ++j) {
                const SymPostRec& p = sym_posts[span.off + j];
                if (p.doc >= doc_count) continue;
                ++stats.postings;
                const double tf = static_cast<double>(p.tf ? p.tf : 1);
                const double w = std::max(0.05, idf) * (1.0 + std::log(tf));
                add_doc(p.doc, g.w * w, 1, false, 0);
                ++stats.hop_docs;
            }
        }

        // Rule pass: condition overlap -> conclusion document. A VSA
        // composite operator (ROP) pre-scores each rule as one XOR + cosine,
        // and a differentiable softmax selector ranks the surviving rules.
        sel_ctx.samples.clear();
        const auto rule_t0 = std::chrono::steady_clock::now();
        struct RuleCand {
            uint32_t ri = 0;
            uint32_t doc = 0;
            uint32_t sat = 0;
            double completeness = 0.0;
            double confidence = 0.0;
            double vsa_cos = 0.0;
            double feat[5] = {0, 0, 0, 0, 0};
            double prob = 0.0;
            double base_score = 0.0;
        };
        std::vector<RuleCand> rcands;
        rcands.reserve(64);
        for (size_t ri = 0; ri < rule_count; ++ri) {
            const RuleRec& r = rules[ri];
            if (r.cond_count == 0) continue;
            if (r.cond_off > rule_cond_count ||
                r.cond_count > rule_cond_count - r.cond_off) continue;
            uint32_t sat = 0;
            bool negated = false;
            bool all_present = true;
            HvRec compound {};
            bool hv_ready = has_vsa && rule_rop && sym_hv && ri < rule_rop_count;
            if (hv_ready) compound = rule_rop[ri];
            for (uint32_t c = 0; c < r.cond_count; ++c) {
                uint32_t raw = rule_cond[r.cond_off + c];
                bool neg = (raw & kRuleCondNegated) != 0;
                uint32_t sym = raw & ~kRuleCondNegated;
                bool present = active_map.find(sym) != active_map.end();
                if (neg && present) { negated = true; break; }
                if (!neg && present) {
                    ++sat;
                    if (hv_ready && sym > 0 && sym < sym_count) hv_xor_inplace(compound, sym_hv[sym]);
                } else if (!neg) {
                    all_present = false;
                }
            }
            if (negated || sat == 0) continue;
            ++stats.rules_tested;
            const double completeness = static_cast<double>(sat) / r.cond_count;
            if (completeness < 0.5 && sat < 2) continue;
            if (r.concl < doc_base || r.concl >= sym_count) continue;
            const uint32_t doc = r.concl - doc_base;
            if (doc >= doc_count) continue;
            double vsa_cos = 0.0;
            if (hv_ready && r.concl < sym_count) {
                vsa_cos = hv_cosine(compound, sym_hv[r.concl]);
            }
            ++stats.vsa_rules;
            RuleCand rc;
            rc.ri = static_cast<uint32_t>(ri);
            rc.doc = doc;
            rc.sat = sat;
            rc.completeness = completeness;
            rc.confidence = std::max(0.0, std::min(1.0, r.weight / 1000.0));
            rc.vsa_cos = vsa_cos;
            rc.feat[0] = completeness;
            rc.feat[1] = rc.confidence;
            rc.feat[2] = std::min(1.0, static_cast<double>(sat) / 4.0);
            rc.feat[3] = std::max(0.0, vsa_cos);
            rc.feat[4] = all_present ? 1.0 : 0.0;
            rc.base_score = rc.confidence * (0.5 + 0.5 * completeness) * 4.0 *
                            op_weight("rule:" + std::to_string(ri));
            rcands.push_back(rc);
        }
        if (!rcands.empty()) {
            double max_logit = -1e300;
            for (auto& rc : rcands) {
                double z = sel_bias(rc.ri);
                for (size_t j = 0; j < kSelFeat; ++j) z += sel_theta(j) * rc.feat[j];
                rc.prob = z;
                if (z > max_logit) max_logit = z;
            }
            double zsum = 0.0;
            for (auto& rc : rcands) { rc.prob = std::exp(rc.prob - max_logit); zsum += rc.prob; }
            if (zsum <= 0.0) zsum = 1.0;
            for (auto& rc : rcands) {
                rc.prob /= zsum;
                // Selector probability reweights the rule firing without ever
                // letting a low-probability rule gain score over a confident one.
                const double sel_mix = 0.5 + 1.0 * rc.prob * static_cast<double>(rcands.size());
                const double score = rc.base_score * std::min(2.5, std::max(0.25, sel_mix));
                add_doc(rc.doc, score, rc.sat, true, rc.ri);
                ++stats.rules_fired;
                Impl::SelectorSample sm;
                sm.rule = rc.ri;
                for (size_t j = 0; j < 5; ++j) sm.feat[j] = rc.feat[j];
                sm.prob = rc.prob;
                sel_ctx.samples.push_back(sm);
            }
        }
        const auto rule_t1 = std::chrono::steady_clock::now();
        stats.vsa_us = std::chrono::duration<double, std::micro>(rule_t1 - rule_t0).count();
        sel_ctx.last_fast_us = stats.vsa_us;
        sel_ctx.last_fast_path = true;
        sel_ctx.last_vsa_exact = true;

        // Later hops: top beam documents -> their term edges -> new documents.
        // Expansion is conditional: a rule hit or a confident posting score
        // already answers the query, so the rest of the graph stays untouched.
        double best_score = 0.0;
        for (const auto& [doc, a] : acc) { (void)doc; best_score = std::max(best_score, a.score); }
        const bool expand = stats.rules_fired == 0 && best_score < 25.0;
        size_t beam = std::max<size_t>(1, opts.beam_width);
        for (size_t hop = 2; expand && hop <= std::max<size_t>(1, opts.max_hops); ++hop) {
            std::vector<std::pair<double, uint32_t>> ranked;
            ranked.reserve(acc.size());
            for (const auto& [doc, a] : acc) ranked.emplace_back(a.score, doc);
            if (ranked.empty()) break;
            std::sort(ranked.begin(), ranked.end(),
                      [](const auto& a, const auto& b) { return a.first > b.first; });
            if (ranked.size() > beam) ranked.resize(beam);
            ++stats.hops;

            const double decay = 0.55 / static_cast<double>(hop - 1);
            for (const auto& [doc_score, doc] : ranked) {
                (void)doc_score;
                const uint32_t dsym = doc_base + doc;
                if (dsym + 1 >= edge_off_count) continue;
                const uint32_t begin = edge_off[dsym];
                const uint32_t end = edge_off[dsym + 1];
                if (begin > edge_count || end > edge_count || begin > end) continue;
                // Keep the strongest outgoing term edges; cap wide rows.
                std::vector<std::pair<int, uint32_t>> row;
                row.reserve(std::min<uint32_t>(end - begin, 1024) + 1);
                const uint32_t cap_end = std::min<uint32_t>(end, begin + 1024);
                for (uint32_t e = begin; e < cap_end; ++e) {
                    const EdgeRec& er = edges[e];
                    row.emplace_back(static_cast<int>(er.weight), er.dst);
                }
                ++stats.edges;
                if (row.size() > beam * 3) {
                    std::partial_sort(row.begin(), row.begin() + beam * 3, row.end(),
                                      [](const auto& a, const auto& b) { return a.first > b.first; });
                    row.resize(beam * 3);
                }
                for (const auto& [w, dst] : row) {
                    if (dst == 0 || dst > term_count || dst >= sym_span_count) continue;
                    const SymSpanRec span = sym_spans[dst];
                    if (span.off > sym_post_count || span.count > sym_post_count - span.off) continue;
                    const double df = static_cast<double>(span.count ? span.count : 1);
                    const double idf = std::max(0.05, std::log(1.0 + (N - df + 0.5) / (df + 0.5)));
                    const double edge_w = static_cast<double>(w) / 32767.0;
                    const uint32_t cap = std::min<uint32_t>(span.count, 32);
                    for (uint32_t j = 0; j < cap; ++j) {
                        const SymPostRec& p = sym_posts[span.off + j];
                        if (p.doc >= doc_count || p.doc == doc) continue;
                        const double tf = static_cast<double>(p.tf ? p.tf : 1);
                        add_doc(p.doc, decay * edge_w * idf * (1.0 + std::log(tf)), 0, false, 0);
                        ++stats.hop_docs;
                    }
                }
            }
        }

        // Symbol-graph scores live on a larger numeric scale than BM25; bring
        // them into the same range so graph hits enrich rather than drown the
        // lexical candidates when both pools are merged.
        constexpr double kGraphScale = 0.28;
        for (const auto& [doc, a] : acc) {
            Hit h;
            h.doc = doc;
            h.score = a.score * kGraphScale;
            h.matched = a.matched;
            out.push_back(h);
        }
        std::sort(out.begin(), out.end(), [](const Hit& a, const Hit& b) {
            if (a.score != b.score) return a.score > b.score;
            return a.matched > b.matched;
        });
        if (out.size() > opts.retrieve_top_k) out.resize(opts.retrieve_top_k);

        size_t scored_docs = acc.size();
        std::ostringstream t;
        t << "reason grounded=" << stats.grounded
          << " postings=" << stats.postings
          << " edges=" << stats.edges
          << " docs_scored=" << scored_docs
          << " rules_fired=" << stats.rules_fired
          << "/" << stats.rules_tested
          << " hops=" << stats.hops
          << " vsa=" << stats.vsa_rules << "(" << stats.vsa_us << "us)"
          << " expand=" << (expand ? 1 : 0);
        if (doc_count > 0 && edge_count > 0) {
            double doc_pct = 100.0 * static_cast<double>(std::min(scored_docs, doc_count)) / doc_count;
            t << " untouched_docs=" << (100.0 - doc_pct) << "%";
        }
        t << "\n";
        if (!out.empty()) {
            t << "reason top:";
            for (size_t i = 0; i < out.size() && i < 3; ++i) {
                auto it = acc.find(out[i].doc);
                t << " doc" << out[i].doc << "(s=" << out[i].score;
                if (it != acc.end() && !it->second.support.empty())
                    t << ",via=" << it->second.support;
                t << ")";
            }
            t << "\n";
        }
        trail = t.str();
        return out;
    }

    std::string snippet(const DocRec& d, const std::vector<std::string>& qwords, size_t max_chars) const {
        if (d.content_off > content_size || d.content_len > content_size - d.content_off) return {};
        std::string_view body(content + d.content_off, static_cast<size_t>(d.content_len));
        if (body.size() <= max_chars) return std::string(body);
        const std::string lower_body = rt::lower(std::string(body));
        size_t best = 0;
        for (const auto& w : qwords) {
            if (w.size() < 3) continue;
            size_t pos = lower_body.find(w);
            if (pos != std::string::npos) { best = pos > 300 ? pos - 300 : 0; break; }
        }
        size_t end = std::min(body.size(), best + max_chars);
        return std::string(body.substr(best, end - best));
    }

    // ---- generative token engine -----------------------------------------
    // Autoregressive word/subword sampling over a sparse n-gram CSR with
    // ternary context bias and MTP lookahead. No float matrix multiplies.

    struct Rng {
        uint64_t s0 = 0x9e3779b97f4a7c15ull;
        uint64_t s1 = 0xbf58476d1ce4e5b9ull;
        static uint64_t splitmix(uint64_t& x) {
            uint64_t z = (x += 0x9e3779b97f4a7c15ull);
            z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ull;
            z = (z ^ (z >> 27)) * 0x94d049bb133111ebull;
            return z ^ (z >> 31);
        }
        void seed_urandom() {
            uint64_t seed = 0;
#if defined(__linux__) || defined(__unix__)
            int fd = ::open("/dev/urandom", O_RDONLY);
            if (fd >= 0) {
                if (::read(fd, &seed, sizeof(seed)) != static_cast<ssize_t>(sizeof(seed))) seed = 0;
                ::close(fd);
            }
#endif
            if (seed == 0) seed = static_cast<uint64_t>(std::chrono::steady_clock::now()
                                                        .time_since_epoch().count());
            s0 = splitmix(seed);
            s1 = splitmix(seed);
            if ((s0 | s1) == 0) s0 = 0x9e3779b97f4a7c15ull;
        }
        uint64_t next() {
            uint64_t x = s0;
            const uint64_t y = s1;
            s0 = y;
            x ^= x << 23;
            s1 = x ^ y ^ (x >> 17) ^ (y >> 26);
            return s1 + y;
        }
        double unit() { return (next() >> 11) * (1.0 / 9007199254740992.0); }
    };

    std::string state_path() const {
        if (const char* env = std::getenv("QWAN_STATE")) {
            if (*env) return env;
        }
        return "session.qstate";
    }

    // Differentiable-logic style learning loop: operator/rule weights live in a
    // small sidecar next to the session state. Each admitted proof reinforces
    // its relations/rules, each abstention slightly demotes them.
    std::string learned_path() const { return state_path() + ".weights"; }

    // Document-level anti-repetition: per-session ring buffer of recently
    // emitted document ids (in-memory only). RANKING-ONLY penalty, never
    // suppression: if a previously-seen document is still the only candidate
    // above the correctness threshold, it is returned — repetition is correct
    // when there is only one valid answer.
    static constexpr size_t kSessionRecentDocs = 16;
    mutable std::unordered_map<uint64_t, std::array<uint32_t, kSessionRecentDocs>> session_recent_docs;
    mutable std::unordered_map<uint64_t, size_t> session_recent_docs_len;

    void session_doc_note(uint64_t session_key, uint32_t doc_id) const {
        auto& buf = session_recent_docs[session_key];
        size_t& len = session_recent_docs_len[session_key];
        if (len < kSessionRecentDocs) {
            buf[len++] = doc_id;
            return;
        }
        std::memmove(buf.data(), buf.data() + 1, (kSessionRecentDocs - 1) * sizeof(uint32_t));
        buf[kSessionRecentDocs - 1] = doc_id;
    }

    // 0.85 once (not compounded) if the doc was recently returned in this session.
    double session_doc_penalty(uint64_t session_key, uint32_t doc_id) const {
        auto it = session_recent_docs_len.find(session_key);
        if (it == session_recent_docs_len.end() || it->second == 0) return 1.0;
        auto bit = session_recent_docs.find(session_key);
        if (bit == session_recent_docs.end()) return 1.0;
        for (size_t i = 0; i < it->second; ++i)
            if (bit->second[i] == doc_id) return 0.85;
        return 1.0;
    }

    void load_learned() const {
        learned.clear();
        std::ifstream f(learned_path());
        std::string k;
        double v = 1.0;
        while (f >> k >> v) {
            if (k.empty() || !std::isfinite(v)) continue;
            if (k.rfind("sel:", 0) == 0) learned[k] = std::max(-4.0, std::min(4.0, v));
            else learned[k] = std::max(0.25, std::min(2.0, v));
        }
    }

    void save_learned() const {
        std::ofstream f(learned_path(), std::ios::trunc);
        if (!f) return;
        for (const auto& [k, v] : learned) f << k << " " << v << "\n";
    }

    double op_weight(const std::string& key) const {
        auto it = learned.find(key);
        return it == learned.end() ? 1.0 : it->second;
    }

    // Differentiable rule-selector parameter helpers. The selector is a
    // one-layer softmax over 5 interpretable features + a per-rule bias.
    static constexpr size_t kSelFeat = 5;
    double sel_theta(size_t j) const {
        static const double def[5] = {0.35, 0.30, 0.15, 0.12, 0.08};
        auto it = learned.find("sel:theta:" + std::to_string(j));
        return it == learned.end() ? (j < 5 ? def[j] : 0.0) : it->second;
    }
    double sel_bias(uint32_t rule) const {
        auto it = learned.find("sel:b:" + std::to_string(rule));
        return it == learned.end() ? 0.0 : it->second;
    }

    void learn_proof(const ProofCertificate& pc, const AskOptions& opts) {
        if (!opts.learn) return;
        bool changed = false;
        const double lr = pc.admitted ? 0.03 : (pc.abstained ? -0.01 : 0.0);
        if (lr == 0.0) return;
        for (const auto& n : pc.nodes) {
            std::string key;
            if (n.kind == "rule" && n.rule_id != 0xffffffffu)
                key = "rule:" + std::to_string(n.rule_id);
            else if (n.kind == "operator" || n.rel == "operator" || n.rel == "supports" ||
                     n.rel == "seed" || n.rel == "mentions")
                key = "op:" + n.rel;
            if (key.empty()) continue;
            double w = op_weight(key);
            w = std::max(0.25, std::min(2.0, w + lr));
            if (std::fabs(w - op_weight(key)) > 1e-9) {
                learned[key] = w;
                changed = true;
            }
        }
        // Softmax rule-selector gradient from the proof admission signal.
        if (!sel_ctx.samples.empty()) {
            std::vector<uint32_t> used;
            for (const auto& n : pc.nodes)
                if (n.rule_id != 0xffffffffu &&
                    std::find(used.begin(), used.end(), n.rule_id) == used.end())
                    used.push_back(n.rule_id);
            const bool train_positive = pc.admitted && !used.empty();
            const bool train_uniform = pc.abstained;
            if (train_positive || train_uniform) {
                const double sel_lr = 0.05;
                const size_t K = sel_ctx.samples.size();
                for (const auto& sm : sel_ctx.samples) {
                    double target = 0.0;
                    if (train_positive) {
                        if (std::find(used.begin(), used.end(), sm.rule) != used.end())
                            target = 1.0 / static_cast<double>(used.size());
                    } else if (train_uniform) {
                        target = 1.0 / static_cast<double>(std::max<size_t>(1, K));
                    }
                    const double g = sm.prob - target;  // dL/dz for softmax CE
                    for (size_t j = 0; j < kSelFeat; ++j) {
                        const std::string k = "sel:theta:" + std::to_string(j);
                        auto it = learned.find(k);
                        const double cur = sel_theta(j);
                        const double nw = std::max(-4.0, std::min(4.0, cur - sel_lr * g * sm.feat[j]));
                        if (std::fabs(nw - cur) > 1e-12) { learned[k] = nw; changed = true; (void)it; }
                    }
                    const std::string bk = "sel:b:" + std::to_string(sm.rule);
                    const double cur = sel_bias(sm.rule);
                    const double nw = std::max(-4.0, std::min(4.0, cur - sel_lr * g));
                    if (std::fabs(nw - cur) > 1e-12) { learned[bk] = nw; changed = true; }
                }
            }
        }
        if (changed) save_learned();
    }

    // Rules whose conditions are satisfied by the prompt and whose conclusion
    // is `doc` (used to attach a rule-firing node with why-provenance).
    std::vector<uint32_t> fired_rules_for(uint32_t doc, const std::string& prompt) const {
        std::vector<uint32_t> out;
        if (!has_graph || !rules || !rule_cond || sym_count == 0) return out;
        std::vector<uint64_t> terms;
        detail::tokenize_hashed(prompt, terms);
        std::unordered_map<uint32_t, bool> active;
        for (uint64_t h : terms) {
            const VocabRec* v = find_term(h);
            if (!v) continue;
            const uint32_t sym = static_cast<uint32_t>(1 + (v - vocab));
            if (sym < sym_count) active[sym] = true;
        }
        for (size_t ri = 0; ri < rule_count; ++ri) {
            const RuleRec& r = rules[ri];
            if (r.cond_count == 0) continue;
            if (r.cond_off > rule_cond_count || r.cond_count > rule_cond_count - r.cond_off) continue;
            if (r.concl < doc_base || r.concl >= sym_count) continue;
            if (r.concl - doc_base != doc) continue;
            uint32_t sat = 0;
            bool negated = false;
            for (uint32_t c = 0; c < r.cond_count; ++c) {
                uint32_t raw = rule_cond[r.cond_off + c];
                bool neg = (raw & kRuleCondNegated) != 0;
                uint32_t sym = raw & ~kRuleCondNegated;
                bool present = active.find(sym) != active.end();
                if (neg && present) { negated = true; break; }
                if (!neg && present) ++sat;
            }
            if (negated || sat == 0) continue;
            const double completeness = static_cast<double>(sat) / r.cond_count;
            if (completeness < 0.5 && sat < 2) continue;
            out.push_back(static_cast<uint32_t>(ri));
            if (out.size() >= 4) break;
        }
        return out;
    }

    static uint64_t user_hash(const std::string& prompt) {
        return v11::fnv1a64(prompt);
    }

    bool load_session(v11::QwanSessionStateV1_1& st) const {
        std::ifstream f(state_path(), std::ios::binary);
        if (!f) return false;
        f.read(reinterpret_cast<char*>(&st), sizeof(st));
        return f.good() && st.magic == v11::QSTS_V1_1_MAGIC &&
               st.history_len <= 256;
    }

    void save_session(const v11::QwanSessionStateV1_1& st) const {
        std::ofstream f(state_path(), std::ios::binary | std::ios::trunc);
        if (!f) return;
        f.write(reinterpret_cast<const char*>(&st), sizeof(st));
    }

    static void append_token(v11::QwanSessionStateV1_1& st, uint16_t id) {
        if (st.history_len >= 256) {
            std::memmove(st.history_tokens, st.history_tokens + 1, 255 * sizeof(uint16_t));
            st.history_len = 255;
        }
        st.history_tokens[st.history_len++] = id;
    }

    std::vector<uint16_t> gen_encode(const std::string& text) const {
        std::vector<std::string> words;
        gen_words(text, words);
        std::vector<uint16_t> out;
        out.reserve(words.size());
        for (const std::string& w : words) {
            auto it = gen_token_ids.find(w);
            out.push_back(it == gen_token_ids.end() ? v11::GEN_UNK : it->second);
        }
        return out;
    }

    std::string gen_decode(const std::vector<uint16_t>& ids) const {
        std::string out;
        for (uint16_t id : ids) {
            if (id >= gen_token_text.size()) continue;
            std::string_view tok = gen_token_text[id];
            if (tok.empty()) continue;
            bool special = id < v11::GEN_SPECIAL_COUNT;
            if (special) continue;
            bool no_space = gen_punct_no_space(tok);
            if (!out.empty() && !no_space) {
                const char last = out.back();
                if (last != '(' && last != '[' && last != '{' && last != '-' && last != '/')
                    out.push_back(' ');
            }
            out.append(tok);
        }
        // Capitalize the first letter and sentence starts.
        bool cap = true;
        for (size_t i = 0; i < out.size(); ++i) {
            unsigned char c = static_cast<unsigned char>(out[i]);
            if (cap && std::isalpha(c)) {
                out[i] = static_cast<char>(std::toupper(c));
                cap = false;
            } else if (c == '.' || c == '!' || c == '?') {
                cap = true;
            } else if (c != ' ' && c != '\t' && c != '\n') {
                cap = false;
            }
        }
        // English first-person "i" / "i'" inside a sentence.
        for (size_t i = 0; i < out.size(); ++i) {
            if (out[i] != 'i') continue;
            const bool left_ok = (i == 0) || out[i - 1] == ' ' || out[i - 1] == '\t' ||
                                 out[i - 1] == '\n' || out[i - 1] == '(' || out[i - 1] == '-';
            if (!left_ok) continue;
            const char n = (i + 1 < out.size()) ? out[i + 1] : '\0';
            if (n == ' ' || n == '\'' || n == ',' || n == '.' || n == '!' || n == '?' || n == '\0')
                out[i] = 'I';
        }
        return out;
    }

    uint32_t gen_find_node(const std::vector<uint16_t>& ctx) const {
        if (!gen_ctx || gen_ctx_count == 0) return 0xffffffffu;
        const size_t max_k = std::min<size_t>(5, ctx.size());
        for (size_t k = max_k; k >= 1; --k) {
            const uint64_t h = v11::gen_ctx_hash(ctx.data() + (ctx.size() - k), k);
            size_t lo = 0, hi = gen_ctx_count;
            while (lo < hi) {
                size_t mid = lo + (hi - lo) / 2;
                if (gen_ctx[mid].ctx_hash < h) lo = mid + 1;
                else hi = mid;
            }
            if (lo < gen_ctx_count && gen_ctx[lo].ctx_hash == h) return gen_ctx[lo].node_id;
        }
        return 0xffffffffu;
    }

    std::string gen_generate(const std::string& prompt, const std::string& intent,
                             const AskOptions& opts, std::string& why) {
        if (!has_gen) return {};
        (void)opts;
        const auto call_start = std::chrono::steady_clock::now();
        v11::QwanSessionStateV1_1 st {};
        st.magic = v11::QSTS_V1_1_MAGIC;
        load_session(st);
        if (st.magic != v11::QSTS_V1_1_MAGIC || st.history_len > 256) {
            st = v11::QwanSessionStateV1_1{};
            st.magic = v11::QSTS_V1_1_MAGIC;
        }

        const uint64_t ph = user_hash(prompt);
        uint64_t last = 0;
        std::memcpy(&last, st.reserved, sizeof(last));
        const bool repeat = (last == ph && st.turn_count > 0);
        st.repeat_streak = repeat ? static_cast<uint16_t>(std::min<unsigned>(st.repeat_streak + 1, 65535)) : 0;
        std::memcpy(st.reserved, &ph, sizeof(ph));
        ++st.turn_count;
        st.last_updated_unix = static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::seconds>(
            std::chrono::system_clock::now().time_since_epoch()).count());

        Rng rng;
        rng.seed_urandom();

        std::vector<uint16_t> ctx;
        ctx.push_back(v11::GEN_BOS);
        ctx.push_back(v11::GEN_USER);
        for (uint16_t id : gen_encode(prompt)) ctx.push_back(id);
        if (repeat) ctx.push_back(v11::GEN_REPEAT);
        if (!intent.empty()) {
            for (uint16_t id : gen_encode(intent)) ctx.push_back(id);
        }
        ctx.push_back(v11::GEN_THINK);
        ctx.push_back(v11::GEN_BOT);

        for (uint16_t id : ctx) append_token(st, id);

        const auto gen_start = std::chrono::steady_clock::now();
        std::vector<uint16_t> generated;
        const size_t max_tokens = 64;
        size_t nodes_hit = 0;

        // Anti-repetition pressure affects surface choice only; a semantic
        // preservation check below guarantees content tokens survive. If the
        // first pass suppresses any prompt content token, we regenerate once
        // with the repeat bias disabled (silent fallback; better repetitive
        // than wrong).
        bool apply_repeat_bias = st.repeat_streak > 0;
        const uint8_t hist_len_base = st.history_len;
        const size_t ctx_base_size = ctx.size();

        // Content tokens: prompt words present in the gen vocab that are not
        // stopwords. Static inline stopword set (~40 common words).
        static const std::unordered_set<std::string> gen_content_stopwords = {
            "a", "an", "the", "is", "are", "was", "were", "what", "which",
            "who", "of", "in", "on", "at", "to", "for", "and", "or", "do",
            "does", "did", "can", "could", "i", "you", "me", "my", "your",
            "it", "that", "this", "tell", "about", "please", "write", "make",
            "how", "why", "when", "where", "'s", "be", "been", "with",
        };
        std::vector<std::string> content_tokens;
        {
            std::vector<std::string> pw;
            gen_words(prompt, pw);
            content_tokens.reserve(pw.size());
            for (const std::string& w : pw) {
                if (gen_content_stopwords.count(w)) continue;
                if (gen_token_ids.find(w) == gen_token_ids.end()) continue;
                content_tokens.push_back(w);
            }
        }

        // Hoisted anti-repetition lookup: group_id -> packed_trits. Constant
        // across steps, built once per call (O(1) candidate lookup later).
        std::unordered_map<uint32_t, uint32_t> rep_blocks;
        if (st.repeat_streak > 0 && gen_ternw_blocks &&
            gen_tern_repeat_start != SIZE_MAX) {
            const size_t span = std::min<size_t>(
                gen_ternw_blocks_count - gen_tern_repeat_start, 256);
            rep_blocks.reserve(span);
            for (size_t bi = 0; bi < span; ++bi) {
                const v11::GenTernaryBlock16& blk =
                    gen_ternw_blocks[gen_tern_repeat_start + bi];
                const uint32_t trit = blk.packed_trits & 3u;
                if (trit == 1 || trit == 2)
                    rep_blocks.emplace(static_cast<uint32_t>(blk.group_id),
                                       blk.packed_trits);
            }
        }

        // One full generation pass. `with_repeat_bias == false` treats the
        // streak as 0: the anti-repetition vector is skipped entirely.
        auto run_pass = [&](bool with_repeat_bias) {
            generated.clear();
            ctx.resize(ctx_base_size);
            st.history_len = hist_len_base;
            size_t pass_nodes = 0;
            const bool bias_on = with_repeat_bias && st.repeat_streak > 0;
        for (size_t step = 0; step < max_tokens; ++step) {
            const uint32_t node = gen_find_node(ctx);
            if (node == 0xffffffffu) break;
            ++pass_nodes;
            if (node + 1 >= gen_trans_off_count) break;
            const uint32_t begin = gen_trans_off[node];
            const uint32_t end = gen_trans_off[node + 1];
            if (begin > gen_trans_count || end > gen_trans_count || begin >= end) break;

            struct Cand { double w; uint16_t tok; };
            std::vector<Cand> cands;
            cands.reserve(std::min<uint32_t>(end - begin, 64));

            // Ternary context bias: +1/-1 is stored per 16-token group. The
            // runtime applies it as an integer offset to candidate log-weights.
            std::pair<uint32_t, int> group_bias[8];
            size_t group_bias_n = 0;
            if (gen_ternary && gen_ternary_off && node + 1 < gen_ternary_off_count) {
                uint32_t tb = gen_ternary_off[node];
                uint32_t te = gen_ternary_off[node + 1];
                if (tb <= te && te <= gen_ternary_count) {
                    for (uint32_t bi = tb; bi < te && group_bias_n < 8; ++bi) {
                        const v11::GenTernaryBlock16& blk = gen_ternary[bi];
                        // Read the first lane; every lane in a group is equal.
                        const uint32_t trit = blk.packed_trits & 3u;
                        if (trit == 1 || trit == 2)
                            group_bias[group_bias_n++] = {blk.group_id, (trit == 1 ? 1 : -1)};
                    }
                }
            }

            // v1.1 real ternary weight row for this node: per-lane trits.
            // Fixed-size block table (max 64 blocks, like group_bias above).
            struct TernWBlk { uint32_t group_id; uint32_t packed_trits; };
            TernWBlk row_blocks[64];
            size_t row_blocks_n = 0;
            double row_scale = 0.0;
            const v11::GenTernWRow* row = nullptr;
            if (gen_ternw && gen_ternw_off && node < gen_ternw_count &&
                node + 1 < gen_ternw_off_count) {
                const v11::GenTernWRow& r = gen_ternw[node];
                if (r.block_count > 0 && r.block_off == gen_ternw_off[node] &&
                    r.block_off <= gen_ternw_blocks_count &&
                    r.block_count <= gen_ternw_blocks_count - r.block_off) {
                    row = &r;
                    row_scale = static_cast<double>(r.scale_q8) / 256.0;
                    for (uint32_t bi = 0;
                         bi < r.block_count && row_blocks_n < 64; ++bi) {
                        const v11::GenTernaryBlock16& blk =
                            gen_ternw_blocks[r.block_off + bi];
                        row_blocks[row_blocks_n++] = {blk.group_id, blk.packed_trits};
                    }
                }
            }

            // Count recent tokens once per step instead of per candidate.
            const size_t recent_begin = ctx.size() > 48 ? ctx.size() - 48 : 0;
            std::unordered_map<uint16_t, unsigned> recent;
            recent.reserve(ctx.size() - recent_begin);
            for (size_t j = recent_begin; j < ctx.size(); ++j) ++recent[ctx[j]];

            for (uint32_t i = begin; i < end && cands.size() < 64; ++i) {
                const v11::GenTransition& t = gen_trans[i];
                if (t.next_token >= gen_vocab_count) continue;
                if (t.next_token < v11::GEN_SPECIAL_COUNT &&
                    t.next_token != v11::GEN_EOS) continue;
                double w = std::max<double>(1.0, t.q_logprob);
                // Repetition penalty over the recent window.
                auto rit = recent.find(t.next_token);
                const unsigned seen = rit == recent.end() ? 0u : rit->second;
                if (seen) w *= 1.0 / (1.0 + 0.9 * static_cast<double>(seen));
                if (t.next_token >= v11::GEN_SPECIAL_COUNT) {
                    const uint32_t tok32 = static_cast<uint32_t>(t.next_token);
                    const uint32_t grp = tok32 / 16u;
                    const uint32_t lane = tok32 % 16u;
                    bool applied_row = false;
                    if (row) {
                        // Prefer real per-lane ternary weights over the legacy
                        // group-level bias.
                        for (size_t ri = 0; ri < row_blocks_n; ++ri) {
                            if (row_blocks[ri].group_id != grp) continue;
                            const uint32_t trit =
                                (row_blocks[ri].packed_trits >> (lane * 2u)) & 3u;
                            if (trit == 1) {
                                w += 2.0 * row_scale;
                            } else if (trit == 2) {
                                w = std::max(0.5, w - 2.0 * row_scale);
                            }
                            applied_row = true;
                            break;
                        }
                    }
                    if (!applied_row) {
                        for (size_t gi = 0; gi < group_bias_n; ++gi) {
                            if (group_bias[gi].first == grp) {
                                w = std::max(0.5, w + group_bias[gi].second * 2.0);
                                break;
                            }
                        }
                    }
                    // Anti-repetition vector: pressure on tokens that keep
                    // reappearing across repeated identical prompts; capped
                    // at a streak of 3 so the pressure plateaus instead of
                    // escalating further (avoids suppressing required answer
                    // tokens).
                    if (bias_on && !rep_blocks.empty()) {
                        auto rbit = rep_blocks.find(grp);
                        if (rbit != rep_blocks.end()) {
                            const uint32_t trit =
                                (rbit->second >> (lane * 2u)) & 3u;
                            const uint16_t capped =
                                std::min<uint16_t>(st.repeat_streak, 3);
                            if (trit == 2) {
                                w *= 1.0 / (1.0 + 1.5 *
                                    static_cast<double>(capped));
                            } else if (trit == 1) {
                                w *= 1.0 + 0.15 *
                                    static_cast<double>(capped);
                            }
                        }
                    }
                }
                cands.push_back({w, t.next_token});
            }
            if (cands.empty()) break;

            // Temperature-scaled softmax over log-weights, then Top-P nucleus.
            const double temperature = 0.75;
            const double top_p = 0.90;
            std::sort(cands.begin(), cands.end(), [](const Cand& a, const Cand& b) {
                return a.w > b.w;
            });
            if (cands.size() > 32) cands.resize(32);
            // Apply temperature: w^(1/temperature).
            double max_w = cands.empty() ? 1.0 : cands.front().w;
            double total = 0.0;
            for (Cand& c : cands) {
                c.w = std::exp((std::log(std::max(c.w, 1e-9)) - std::log(max_w)) / temperature);
                total += c.w;
            }
            // Top-P: keep smallest prefix whose cumulative mass >= top_p.
            double cum = 0.0;
            size_t keep = cands.size();
            for (size_t i = 0; i < cands.size(); ++i) {
                cum += cands[i].w / total;
                if (cum >= top_p) { keep = i + 1; break; }
            }
            if (keep < cands.size()) cands.resize(keep);
            total = 0.0;
            for (const Cand& c : cands) total += c.w;
            double target = rng.unit() * total;
            uint16_t chosen = cands.front().tok;
            for (const Cand& c : cands) {
                target -= c.w;
                if (target <= 0.0) { chosen = c.tok; break; }
            }

            if (chosen == v11::GEN_EOS) break;
            if (chosen >= v11::GEN_SPECIAL_COUNT) {
                generated.push_back(chosen);
                ctx.push_back(chosen);
                append_token(st, chosen);
            }

            // Speculative MTP: accept a 2-token lookahead when the first token
            // matches and the stored confidence is very high.
            if (gen_mtp && node < gen_mtp_count) {
                const v11::GenMtpEntry& m = gen_mtp[node];
                if (m.next[0] == chosen && m.confidence[1] >= 220 &&
                    m.next[1] >= v11::GEN_SPECIAL_COUNT) {
                    generated.push_back(m.next[1]);
                    ctx.push_back(m.next[1]);
                    append_token(st, m.next[1]);
                    if (m.confidence[2] >= 235 && m.next[2] >= v11::GEN_SPECIAL_COUNT) {
                        generated.push_back(m.next[2]);
                        ctx.push_back(m.next[2]);
                        append_token(st, m.next[2]);
                    }
                }
            }
        }
            nodes_hit = pass_nodes;
        };

        // First pass: apply the anti-repetition bias when the streak is live.
        run_pass(apply_repeat_bias);

        // Semantic preservation check: every prompt content token must survive
        // in the generated answer's token set. If the anti-repetition pressure
        // suppressed one, regenerate once with the repeat bias disabled and
        // emit that result regardless (better to be repetitive than wrong).
        // Silent fallback: nothing is logged to stdout.
        if (apply_repeat_bias && !content_tokens.empty()) {
            std::vector<std::string> gw;
            gen_words(gen_decode(generated), gw);
            std::unordered_set<std::string> got(gw.begin(), gw.end());
            bool all_present = true;
            for (const std::string& t : content_tokens) {
                if (!got.count(t)) { all_present = false; break; }
            }
            if (!all_present) {
                apply_repeat_bias = false;
                run_pass(false);
                gen_words(gen_decode(generated), gw);
                got = std::unordered_set<std::string>(gw.begin(), gw.end());
            }
        }
        append_token(st, v11::GEN_EOS);
        save_session(st);

        std::string out = gen_decode(generated);
        std::ostringstream tr;
        const double ms = std::chrono::duration<double, std::milli>(
            std::chrono::steady_clock::now() - gen_start).count();
        const double call_ms = std::chrono::duration<double, std::milli>(
            std::chrono::steady_clock::now() - call_start).count();
        const double tok_s = ms > 0.0 ? (generated.size() * 1000.0 / ms) : 0.0;
        tr << "gen tokens=" << generated.size() << " nodes=" << nodes_hit
           << " repeat=" << (repeat ? 1 : 0) << " streak=" << st.repeat_streak
           << " gen_ms=" << ms << " tok_per_s=" << tok_s
           << " state_ms=" << (call_ms - ms)
           << " state=" << state_path()
           << " vocab=" << gen_vocab_count << " mtp=" << (gen_mtp ? gen_mtp_count : 0);
        why = tr.str();
        return out;
    }

    std::string answer(const std::string& prompt, const AskOptions& opts) {
        const auto start = std::chrono::steady_clock::now();
        trace.clear();
        std::ostringstream tr;
        std::string clean = rt::trim(prompt);
        if (clean.empty()) return "";
        const std::string original = clean;

        // Chain-of-thought narration. Every branch writes "thought: ..." lines
        // into the trace in the order a reflective reasoner would: understand,
        // recall, compare, verify, compose. The UI renders these as the model's
        // thinking steps; the raw trace lines stay for diagnostics.
        auto thought = [&](const std::string& line) {
            if (!line.empty()) tr << "thought: " << line << "\n";
        };
        auto source_label = [&](uint32_t di) -> std::string {
            if (di >= doc_count) return "unknown source";
            std::string q = rt::trim(std::string(str(docs[di].question)));
            if (q.size() > 70) q = q.substr(0, 67) + "...";
            if (!q.empty()) return "\"" + q + "\"";
            std::string p = std::string(str(docs[di].path));
            const size_t hash = p.find('#');
            if (hash != std::string::npos) p = p.substr(0, hash);
            const size_t slash = p.find_last_of('/');
            if (slash != std::string::npos) p = p.substr(slash + 1);
            if (p.size() > 60) p = p.substr(0, 57) + "...";
            return p;
        };

        // ---- proof-producing controller state (local to this answer) --------
        ProofCertificate pc;
        pc.goal = clean;
        pc.consistency_threshold = opts.consistency_threshold;
        pc.spectral_gap_threshold = opts.spectral_gap;
        auto sec_of = [](double cov, double ov, bool type_ok, bool consistency_ok) {
            return std::vector<double>{
                std::max(0.0, std::min(1.0, cov)),
                std::max(0.0, std::min(1.0, ov)),
                type_ok ? 1.0 : 0.0,
                consistency_ok ? 1.0 : 0.0};
        };
        auto ensure_goal = [&]() -> std::string {
            if (!pc.nodes.empty() && pc.nodes[0].kind == "goal") return pc.nodes[0].id;
            ProofNode n;
            n.kind = "goal";
            n.label = clean;
            n.rel = "goal";
            n.src_type = "Goal";
            n.dst_type = "Goal";
            n.token = "g:goal";
            n.section = {1.0, 1.0, 1.0, 1.0};
            return proof_add_node(pc, std::move(n));
        };
        auto add_chain = [&](uint32_t doc, const std::vector<double>& sec,
                             const std::string& claim_label) -> std::string {
            const std::string goal_id = ensure_goal();
            std::string kws;
            for (const auto& t : key_terms_of(clean)) {
                if (kws.size() > 48) break;
                if (!kws.empty()) kws += "+";
                kws += t;
            }
            if (kws.empty()) kws = "query";
            ProofNode cn;
            cn.kind = "operator";
            cn.label = "query concepts: " + kws;
            cn.rel = "seed";
            cn.src_type = "Goal";
            cn.dst_type = "Concept";
            cn.token = "c:" + kws + ":" + std::to_string(doc);
            cn.premises = {goal_id};
            cn.weight = op_weight("op:seed");
            const std::string concept_id = proof_add_node(pc, std::move(cn));

            ProofNode ev;
            ev.kind = "evidence";
            ev.label = source_label(doc) + (doc < doc_count ? " [" + std::string(str(docs[doc].path)) + "]" : "");
            ev.rel = "mentions";
            ev.src_type = "Concept";
            ev.dst_type = "Document";
            ev.token = "e:doc" + std::to_string(doc);
            ev.doc_id = doc;
            ev.premises = {concept_id};
            ev.weight = op_weight("op:mentions");
            ev.section = sec;
            const std::string ev_id = proof_add_node(pc, std::move(ev));

            ProofNode hyp;
            hyp.kind = "operator";
            hyp.label = claim_label;
            hyp.rel = "supports";
            hyp.src_type = "Document";
            hyp.dst_type = "Hypothesis";
            hyp.token = "h:doc" + std::to_string(doc);
            hyp.premises = {ev_id};
            hyp.weight = op_weight("op:supports");
            hyp.section = sec;
            const std::string hyp_id = proof_add_node(pc, std::move(hyp));

            std::string proof_premise = hyp_id;
            const auto fired = fired_rules_for(doc, clean);
            if (!fired.empty()) {
                const uint32_t rid = fired.front();
                const RuleRec& r = rules[rid];
                ProofNode rn;
                rn.kind = "rule";
                rn.label = "rule #" + std::to_string(rid) + " concludes " + source_label(doc);
                rn.rel = "implies";
                rn.src_type = "Concept";
                rn.dst_type = "Hypothesis";
                rn.token = "r:" + std::to_string(rid);
                rn.rule_id = rid;
                rn.doc_id = doc;
                rn.premises = {concept_id, hyp_id};
                rn.weight = std::max(0.0, std::min(1.0, r.weight / 1000.0)) *
                            op_weight("rule:" + std::to_string(rid));
                rn.section = sec;
                proof_premise = proof_add_node(pc, std::move(rn));
            }

            ProofNode vn;
            vn.kind = "verify";
            vn.label = "verified: quiver-admissible evidence, sheaf-consistent section";
            vn.rel = "verify";
            vn.src_type = "Hypothesis";
            vn.dst_type = "Proof";
            vn.token = "v:verify:" + std::to_string(doc);
            vn.premises = {proof_premise};
            vn.section = sec;
            return proof_add_node(pc, std::move(vn));
        };
        auto add_claim = [&](const std::vector<double>& sec, const std::string& label,
                             const std::vector<std::string>& premises,
                             const std::string& token) -> std::string {
            ensure_goal();
            ProofNode n;
            n.kind = "claim";
            n.label = label;
            n.rel = "compose";
            n.src_type = "Proof";
            n.dst_type = "Claim";
            n.token = token;
            n.premises = premises;
            n.section = sec;
            return proof_add_node(pc, std::move(n));
        };
        auto add_plan_proof = [&](const std::string& reply) {
            const std::string gid = ensure_goal();
            ProofNode n;
            n.kind = "plan";
            n.label = "dependency-ordered plan for: " + clean;
            n.rel = "plan";
            n.src_type = "Goal";
            n.dst_type = "Plan";
            n.token = "plan:" + std::to_string(detail::fnv1a64(clean) & 0xffffffffull);
            n.premises = {gid};
            n.section = {1.0, 1.0, 1.0, 1.0};
            const std::string root = proof_add_node(pc, std::move(n));
            pc.claim = reply;
            pc.confidence = 0.9;
            proof_finalize(pc, true, false, root, "");
        };
        auto add_social_proof = [&](const std::string& intent, const std::string& reply) {
            const std::string gid = ensure_goal();
            ProofNode n;
            n.kind = "claim";
            n.label = "conversational intent: " + intent;
            n.rel = "social";
            n.src_type = "Goal";
            n.dst_type = "Claim";
            n.token = "social:" + intent;
            n.premises = {gid};
            n.section = {1.0, 1.0, 1.0, 1.0};
            const std::string root = proof_add_node(pc, std::move(n));
            pc.claim = reply;
            pc.confidence = 0.95;
            proof_finalize(pc, true, false, root, "");
        };
        auto add_reject_proof = [&](const std::string& rejection, const std::string& reply) {
            const std::string gid = ensure_goal();
            ProofNode n;
            n.kind = "reject";
            n.label = rejection;
            n.rel = "reject";
            n.src_type = "Goal";
            n.dst_type = "Abstention";
            n.token = "reject:" + std::to_string(detail::fnv1a64(rejection) & 0xffffffffull);
            n.premises = {gid};
            n.section = {0.0, 0.0, 0.0, 0.0};
            const std::string root = proof_add_node(pc, std::move(n));
            pc.claim = reply;
            pc.confidence = 0.0;
            proof_finalize(pc, false, true, root, rejection);
        };
        auto add_arith_proof = [&](const std::string& reply, const std::string& chain) {
            const std::string gid = ensure_goal();
            ProofNode n;
            n.kind = "arithmetic";
            n.label = "arithmetic chain: " + chain;
            n.rel = "arith";
            n.src_type = "Constraint";
            n.dst_type = "Claim";
            n.token = "arith:" + std::to_string(detail::fnv1a64(chain) & 0xffffffffull);
            n.premises = {gid};
            n.section = {1.0, 1.0, 1.0, 1.0};
            const std::string root = proof_add_node(pc, std::move(n));
            pc.claim = reply;
            pc.confidence = 0.99;
            proof_finalize(pc, true, false, root, "");
        };
        // Honest "better plan" appendix, built by the retrieval pipeline after
        // hop2 when pushback is on. Presentation only: commit_proof appends it
        // to abstained replies (all paths route through here), never to
        // admitted ones. Everything in it comes from compiled retrieval state.
        std::string pushback_note;
        auto commit_proof = [&](const std::string& reply) -> std::string {
            // Final consistency gate: an admitted proof must pass both the
            // quiver schema and the sheaf energy threshold.
            if (pc.admitted && (pc.consistency_energy > pc.consistency_threshold ||
                                pc.spectral_gap_value < pc.spectral_gap_threshold)) {
                pc.admitted = false;
                pc.abstained = true;
                pc.rejection = pc.consistency_energy > pc.consistency_threshold
                    ? "sheaf consistency energy exceeded threshold"
                    : "sheaf Laplacian spectral gap below threshold";
            }
            std::string out = reply;
            if (pc.abstained && opts.pushback > 0 && !pushback_note.empty()) {
                if (!out.empty() && out.back() != '\n') out += "\n\n";
                else if (!out.empty()) out += "\n";
                out += pushback_note;
                tr << "pushback appended mode=" << opts.pushback << "\n";
            }
            pc.claim = out;
            proof = pc;
            learn_proof(proof, opts);
            return out;
        };

        bool task = is_task_prompt(clean);

        // ---- Intent-conditioned controller ----------------------------------
        // Query -> embedding -> nearest-neighbor intent classification. Social
        // intents never touch retrieval; knowledge intents route to their own
        // structural composer and answer-type verifier.
        auto finish_reply = [&](const std::string& reply, const std::string& new_topic) -> std::string {
            if (opts.memory) {
                if (!new_topic.empty()) topic = new_topic;
                history.emplace_back("user", clean);
                history.emplace_back("assistant", reply);
                if (history.size() > 40) history.erase(history.begin(), history.begin() + 20);
            }
            if (opts.trace) trace = tr.str();
            return commit_proof(reply);
        };

        auto is_social_intent = [](const std::string& in) {
            static const char* kSocial[] = {
                "greeting", "gratitude", "farewell", "signoff", "identity", "capability",
                "affirmation", "apology", "praise", "frustration", "excitement", "empathy",
                "uncertainty", "smalltalk", "out_of_scope", "clarification", "continuity",
                "unknown"};
            for (const char* sname : kSocial) if (in == sname) return true;
            return false;
        };

        bool social = false;
        bool continuity = false;
        std::string intent;
        const Impl::IntentResult ir = classify_intent_nn(clean);
        if (intent_seed_count > 0) {
            intent = ir.intent;
            tr << "intent_nn=" << ir.raw_intent << " chosen=" << ir.intent
               << " confidence=" << ir.confidence << " margin=" << ir.margin
               << " second=" << ir.second << " accepted=" << (ir.accepted ? 1 : 0) << "\n";
            if (task && intent == "continuity" && !topic.empty()) {
                social = false;
            } else if (is_social_intent(intent) && !task) {
                social = true;
            }
        } else {
            intent = classify_social(clean, social);
            if (!task) {
                const std::string aliased = alias_intent(clean);
                if (!aliased.empty()) { intent = aliased; social = true; }
            }
        }
        if (!social && intent == "continuity" && !topic.empty()) {
            task = true;
            continuity = true;
            clean += " " + topic;
        }
        if (task && intent != "continuity" && intent_seed_count > 0 &&
            is_social_intent(intent)) {
            social = false;
        }
        if (task && intent == "continuity" && !continuity && topic.empty()) {
            social = false;
        }

        // 1a. Social fast path: per-intent generic template, sampled
        // deterministically by query hash. No document retrieval happens.
        if (social) {
            const uint64_t qhash = detail::fnv1a64(clean);
            std::string reply = render_intent_template(intent, {}, qhash);
            std::string source;
            if (!reply.empty()) {
                source = "template";
            } else {
                // Legacy models without TEMPLATE section: keep token generator.
                std::string why;
                if (intent != "identity" && intent != "capability" && has_gen) {
                    reply = gen_generate(clean, intent, opts, why);
                    if (!reply.empty()) { source = "generated"; tr << why << "\n"; }
                }
                if (reply.empty()) {
                    if (intent == "identity") reply = "I am QWAN, a local language engine.";
                    else if (intent == "capability") reply = "I can answer questions, write code, and plan tasks.";
                    else reply = "I'm here. Tell me what to build or ask.";
                    source = "fallback";
                }
            }
            thought("Intent-NN classified this as \"" + intent + "\" (confidence " +
                    std::to_string(ir.confidence).substr(0, 4) + ", margin " +
                    std::to_string(ir.margin).substr(0, 4) +
                    "), so it is conversational. I will answer from the generic per-intent response set, not retrieval.");
            tr << "intent=" << intent << " social=" << source
               << " confidence=" << ir.confidence << " margin=" << ir.margin << "\n";
            if (opts.memory) {
                history.emplace_back("user", clean);
                history.emplace_back("assistant", reply);
                if (history.size() > 40) history.erase(history.begin(), history.begin() + 20);
            }
            tr << "intent=" << intent << " social=1\n";
            add_social_proof(intent, reply);
            tr << "proof " << (pc.admitted ? "admitted" : "abstained") << " nodes=" << pc.nodes.size()
               << " energy=" << pc.consistency_energy << "\n";
            if (opts.trace) trace = tr.str();
            return commit_proof(reply);
        }

        // ---- Structural intent handlers (definition / fact / how-to / comparison)
        auto multi_part = decompose_prompt(clean).size() > 1;
        const bool special_intent = intent == "definition" || intent == "fact_lookup" ||
                                    intent == "how_to" || intent == "comparison";

        if (opts.think && !multi_part && !task && special_intent) {
            auto doc_text_for = [&](uint32_t di, const std::string& qtext) -> std::string {
                if (di >= doc_count) return {};
                std::string a = s(docs[di].answer);
                if (!a.empty()) return a;
                return snippet(docs[di], rt::words(qtext), 4000);
            };
            auto is_code_doc = [&](uint32_t di) -> bool {
                const std::string p = rt::lower(s(docs[di].path));
                static const char* kExt[] = {".py", ".pyi", ".cpp", ".cc", ".cxx", ".c", ".h", ".hpp",
                                             ".js", ".jsx", ".ts", ".tsx", ".rs", ".go", ".java",
                                             ".rb", ".php", ".sh", ".css", ".scss", ".html", ".htm",
                                             ".sql", ".yaml", ".yml", ".toml", ".ini"};
                for (const char* e : kExt) {
                    const size_t el = std::strlen(e);
                    if (p.size() >= el && p.compare(p.size() - el, el, e) == 0) return true;
                }
                return false;
            };
            auto gather_docs_for = [&](const std::string& qtext) -> std::vector<uint32_t> {
                std::unordered_map<uint32_t, double> scores;
                size_t qt = 0;
                auto hs = retrieve(qtext, std::max<size_t>(16, opts.retrieve_top_k * 8), qt);
                for (const auto& h : hs) {
                    if (h.doc >= doc_count) continue;
                    auto it = scores.find(h.doc);
                    if (it == scores.end() || h.score > it->second) scores[h.doc] = h.score;
                }
                if (opts.reason_graph && has_graph) {
                    ReasonStats rs;
                    std::string trail;
                    auto rh = reason_retrieve(qtext, opts, rs, trail);
                    for (const auto& h : rh) {
                        if (h.doc >= doc_count) continue;
                        auto it = scores.find(h.doc);
                        if (it == scores.end() || h.score > it->second) scores[h.doc] = h.score;
                    }
                    if (!trail.empty()) tr << trail;
                }
                // Re-rank candidates by how much of the query's distinctive
                // vocabulary the document actually covers. BM25 favours long
                // code files that repeat one query term; intent handlers need
                // passages that address the whole question.
                const auto qterms = key_terms_of(qtext);
                std::vector<std::tuple<double, uint32_t, double>> ranked;
                ranked.reserve(scores.size());
                for (const auto& [d, sc] : scores) {
                    const std::string text = doc_text_for(d, qtext);
                    if (text.empty()) continue;
                    auto tw = rt::words(text);
                    double cov = 0.0;
                    if (!qterms.empty()) {
                        for (const auto& t : qterms) if (term_in_words(t, tw)) cov += 1.0;
                        cov /= static_cast<double>(qterms.size());
                    }
                    ranked.emplace_back(cov, d, sc);
                }
                std::sort(ranked.begin(), ranked.end(), [](const auto& a, const auto& b) {
                    const double ca = std::get<0>(a), cb = std::get<0>(b);
                    if (std::fabs(ca - cb) > 1e-6) return ca > cb;
                    const double sa = std::get<2>(a), sb = std::get<2>(b);
                    if (sa != sb) return sa > sb;
                    return std::get<1>(a) < std::get<1>(b);
                });
                std::vector<uint32_t> out;
                for (const auto& entry : ranked) {
                    const double cov = std::get<0>(entry);
                    const uint32_t d = std::get<1>(entry);
                    const double sc = std::get<2>(entry);
                    if (out.size() >= 12) break;
                    if ((docs[d].flags & kDocHasAnswer) == 0 && str(docs[d].answer).empty()) {
                        if (snippet(docs[d], rt::words(qtext), 400).empty()) continue;
                    }
                    out.push_back(d);
                    if (out.size() <= 2) {
                        tr << "intent_doc doc=" << d << " coverage=" << cov
                           << " score=" << sc << "\n";
                    }
                }
                tr << "intent_pool query=\"" << qtext << "\" docs=" << out.size() << " terms=" << qt << "\n";
                return out;
            };
            const auto def_cues = cue_phrases("definition");
            auto has_cue = [](const std::string& lower, const std::vector<std::string>& cs) -> bool {
                for (const auto& c : cs) if (!c.empty() && lower.find(c) != std::string::npos) return true;
                return false;
            };
            auto first_cue_pos = [](const std::string& lower, const std::vector<std::string>& cs) -> size_t {
                size_t best = std::string::npos;
                for (const auto& c : cs) {
                    if (c.empty()) continue;
                    size_t p = lower.find(c);
                    if (p != std::string::npos && (best == std::string::npos || p < best)) best = p;
                }
                return best;
            };
            auto clean_definition_sentence = [](std::string sent, const std::vector<std::string>& terms,
                                                size_t cue_pos) -> std::string {
                sent = rt::trim(sent);
                const std::string low = rt::lower(sent);
                std::string phrase;
                for (const auto& t : terms) {
                    if (t.empty()) continue;
                    if (!phrase.empty()) phrase += " ";
                    phrase += t;
                }
                size_t subj = std::string::npos;
                if (!phrase.empty()) {
                    const size_t p = low.find(phrase);
                    if (p != std::string::npos) subj = p;
                }
                if (subj == std::string::npos) {
                    for (const auto& t : terms) {
                        if (t.empty()) continue;
                        const size_t p = low.find(t);
                        if (p != std::string::npos && (subj == std::string::npos || p < subj)) subj = p;
                    }
                }
                if (subj != std::string::npos && subj > 0 && subj < cue_pos) {
                    const std::string prefix = low.substr(0, subj);
                    const bool noisy = prefix.find('{') != std::string::npos ||
                                       prefix.find('}') != std::string::npos ||
                                       prefix.find("texhtml") != std::string::npos ||
                                       prefix.find("span") != std::string::npos ||
                                       prefix.size() > 70;
                    size_t boundary = std::string::npos;
                    for (const char* sep : {". ", "; ", "? ", "! ", "\n"}) {
                        const size_t p = low.rfind(sep, subj);
                        if (p != std::string::npos && (boundary == std::string::npos || p > boundary))
                            boundary = p + std::strlen(sep);
                    }
                    if (noisy) {
                        sent = rt::trim(sent.substr(subj));
                    } else if (boundary != std::string::npos && boundary < subj && subj - boundary > 45) {
                        sent = rt::trim(sent.substr(boundary));
                    }
                }
                return sent;
            };
            auto extract_definition = [&](const std::string& qtext,
                                          const std::vector<std::string>& terms,
                                          uint32_t& best_doc, double& best_ov,
                                          std::string& best_sent) -> bool {
                double best_score = -1.0;
                bool found = false;
                auto docs_pool = gather_docs_for(qtext);
                for (uint32_t di : docs_pool) {
                    const std::string text = doc_text_for(di, qtext);
                    if (text.empty()) continue;
                    auto sents = split_sentences_bounded(text, 100);
                    for (size_t si = 0; si < sents.size(); ++si) {
                        const std::string raw = rt::trim(sents[si]);
                        if (raw.size() < 12 || raw.size() > 600) continue;
                        const std::string slow_raw = rt::lower(raw);
                        if (!has_cue(slow_raw, def_cues)) continue;
                        const size_t cue_pos = first_cue_pos(slow_raw, def_cues);
                        std::string sent = clean_definition_sentence(raw, terms, cue_pos);
                        if (sent.size() < 12) continue;
                        const std::string slow = rt::lower(sent);
                        const size_t cue2 = first_cue_pos(slow, def_cues);
                        auto ws = rt::words(sent);
                        double ov = 0.0;
                        size_t subject_hits = 0;
                        for (const auto& t : terms) {
                            if (term_in_words(t, ws)) {
                                ov += 1.0;
                                const size_t tp = slow.find(t);
                                if (tp != std::string::npos && (cue2 == std::string::npos || tp < cue2))
                                    ++subject_hits;
                            }
                        }
                        if (!terms.empty()) ov /= static_cast<double>(terms.size());
                        // Definition answer type: the full subject phrase must
                        // be covered and must appear before the definitional cue.
                        if (ov < 0.75 || subject_hits == 0) continue;
                        double score = 2.4 * ov + 0.8 * static_cast<double>(subject_hits) -
                                       0.015 * static_cast<double>(si);
                        if (score > best_score) {
                            best_score = score;
                            best_doc = di;
                            best_ov = ov;
                            best_sent = sent;
                            found = true;
                        }
                    }
                }
                return found;
            };
            auto commit_structured = [&](const std::vector<double>& sec, const std::string& label,
                                         const std::vector<std::string>& premises,
                                         const std::string& token, double conf,
                                         const std::string& reply,
                                         const std::string& abstain_reply,
                                         const std::string& rejection) -> std::string {
                const std::string cid = add_claim(sec, label, premises, token);
                pc.confidence = conf;
                proof_finalize(pc, true, false, cid, "");
                if (pc.admitted) {
                    tr << "proof admitted kind=" << token << " nodes=" << pc.nodes.size()
                       << " energy=" << pc.consistency_energy
                       << " gap=" << pc.spectral_gap_value << "\n";
                    return finish_reply(reply, "");
                }
                const std::string why = pc.rejection.empty() ? rejection : pc.rejection;
                tr << "proof gate rejected: " << why << "\n";
                pc = ProofCertificate();
                pc.goal = clean;
                pc.consistency_threshold = opts.consistency_threshold;
                pc.spectral_gap_threshold = opts.spectral_gap;
                add_reject_proof(why, abstain_reply);
                tr << "proof abstained reason=" << why << "\n";
                return finish_reply(abstain_reply, "");
            };

            // ---- definition(term) ----
            if (intent == "definition") {
                std::string term = clean;
                std::string lt = rt::lower(clean);
                auto take_after = [&](const std::string& prefix) {
                    if (lt.rfind(prefix, 0) == 0) term = rt::trim(clean.substr(prefix.size()));
                };
                take_after("what is the meaning of ");
                if (term == clean) take_after("what is the definition of ");
                if (term == clean) take_after("what does ");
                if (term == clean) take_after("what is ");
                if (term == clean) take_after("what are ");
                if (term == clean) take_after("what's ");
                if (term == clean) take_after("define ");
                if (term == clean) take_after("meaning of ");
                if (term == clean) take_after("definition of ");
                if (term == clean) take_after("explain what ");
                if (rt::lower(term).find(" mean") != std::string::npos && term == clean) {
                    const size_t pos = rt::lower(term).find(" mean");
                    term = rt::trim(term.substr(0, pos));
                }
                // "what does X mean" path: prefix "what does " already handled.
                if (rt::lower(term).find(" mean") != std::string::npos) {
                    const size_t pos = rt::lower(term).find(" mean");
                    term = rt::trim(term.substr(0, pos));
                }
                auto lterm = rt::lower(term);
                for (const char* art : {"a ", "an ", "the "}) {
                    if (lterm.rfind(art, 0) == 0) { term = rt::trim(term.substr(std::strlen(art))); lterm = rt::lower(term); }
                }
                if (rt::lower(clean).rfind("what is the ", 0) == 0) {
                    const std::string rest = rt::trim(clean.substr(12));
                    if (rt::lower(rest).rfind("meaning of ", 0) == 0) term = rt::trim(rest.substr(11));
                    else if (rt::lower(rest).rfind("definition of ", 0) == 0) term = rt::trim(rest.substr(14));
                }
                auto terms = key_terms_of(term.empty() ? clean : term);
                thought("Intent-NN chose \"definition\" (conf " +
                        std::to_string(ir.confidence).substr(0, 4) +
                        "): I will retrieve candidate passages, keep sentences with a definitional cue whose subject matches \"" +
                        (term.empty() ? clean : term) + "\", and verify that type before answering.");
                uint32_t d = 0;
                double ov = 0.0;
                std::string sent;
                if (!terms.empty() && extract_definition(clean, terms, d, ov, sent)) {
                    if (sent.empty() || sent.back() != '.' && sent.back() != '!' && sent.back() != '?') sent += ".";
                    std::map<std::string, std::string> slots;
                    slots["term"] = term.empty() ? clean : term;
                    slots["definition"] = sent;
                    std::string out = render_intent_template("definition", slots, detail::fnv1a64(clean));
                    if (out.empty()) out = slots["term"] + ": " + sent;
                    // Answer-type verification: definitional cue + subject overlap.
                    const std::string slow = rt::lower(out);
                    bool type_ok = has_cue(slow, def_cues) && term_overlap(terms, out) >= 0.34;
                    thought("Candidate definition from " + source_label(d) +
                            " passes the definitional-cue and subject-match check (overlap " +
                            std::to_string(static_cast<int>(std::round(ov * 100.0))) + "%).");
                    auto sec = sec_of(ov, std::max(0.5, ov), type_ok, true);
                    std::string vid = add_chain(d, sec, "definitional evidence from doc " + std::to_string(d));
                    std::string abstain = render_intent_template("definition:abstain", slots, detail::fnv1a64(clean));
                    if (abstain.empty()) abstain = "I found material on '" + slots["term"] +
                        "' but none of it defines the term.";
                    if (!type_ok) {
                        tr << "atype definition failed term_overlap=" << term_overlap(terms, out) << "\n";
                        add_reject_proof("definition answer failed answer-type verification", abstain);
                        tr << "proof abstained reason=definition-type-check\n";
                        return finish_reply(abstain, "");
                    }
                    tr << "chosen doc=" << d << " via=definition term=\"" << slots["term"]
                       << "\" overlap=" << ov << "\n";
                    return commit_structured(sec, "definition of " + slots["term"], {vid},
                                             "claim:definition", 0.75, out, abstain,
                                             "definition rejected by proof gate");
                }
                std::string abstain = render_intent_template("definition:abstain",
                                                             {{"term", term.empty() ? clean : term}},
                                                             detail::fnv1a64(clean));
                if (abstain.empty()) abstain = "I found material on '" + (term.empty() ? clean : term) +
                    "' but none of it defines the term.";
                thought("No retrieved sentence both carries a definitional cue and has the term as its subject, so I must abstain rather than dump a related excerpt.");
                tr << "atype definition failed no_definitional_sentence\n";
                add_reject_proof("no definitional sentence with cue and term subject", abstain);
                tr << "proof abstained reason=no-definition\n";
                return finish_reply(abstain, "");
            }

            // ---- how_to(task) ----
            if (intent == "how_to") {
                std::string task_phrase = clean;
                std::string lt = rt::lower(clean);
                auto strip_prefix = [&](const std::string& p) {
                    if (rt::lower(task_phrase).rfind(p, 0) == 0)
                        task_phrase = rt::trim(task_phrase.substr(p.size()));
                };
                strip_prefix("how do i ");
                strip_prefix("how do we ");
                strip_prefix("how can i ");
                strip_prefix("how should i ");
                strip_prefix("how to ");
                strip_prefix("steps to ");
                strip_prefix("guide to ");
                strip_prefix("procedure for ");
                strip_prefix("instructions for ");
                const auto step_cues = cue_phrases("step");
                const auto imp_cues = cue_phrases("imperative");
                auto starts_imperative = [&](const std::string& sent_lower) -> bool {
                    auto ws = rt::words(sent_lower);
                    if (ws.empty()) return false;
                    for (const auto& v : imp_cues) {
                        std::string vv = rt::trim(v);
                        if (vv.empty()) continue;
                        if (ws[0] == vv) return true;
                    }
                    return false;
                };
                struct StepCand { std::string text; uint32_t doc; size_t ord; };
                std::vector<StepCand> steps;
                auto docs_pool = gather_docs_for(clean);
                thought("Intent-NN chose \"how_to\" (conf " +
                        std::to_string(ir.confidence).substr(0, 4) +
                        "): I will extract ordered procedure sentences (step cues or imperative actions) from the most query-relevant passage and require at least two before answering.");
                auto code_like = [](const std::string& s) -> bool {
                    int parens = 0, quotes = 0, symbols = 0;
                    for (char c : s) {
                        if (c == '(') ++parens;
                        else if (c == ')') --parens;
                        else if (c == '"' || c == '\'') ++quotes;
                        else if (c == '=' || c == '{' || c == '}' || c == ';' || c == '<' || c == '>' || c == '\\') ++symbols;
                    }
                    if (parens != 0 || quotes > 0 || symbols > 0) return true;
                    // Require enough prose words.
                    size_t words = 0;
                    for (const auto& w : rt::words(s)) if (!detail::stopword(w)) ++words;
                    return words < 3;
                };
                for (uint32_t di : docs_pool) {
                    if (is_code_doc(di)) continue;
                    const std::string text = doc_text_for(di, clean);
                    if (text.empty()) continue;
                    std::vector<StepCand> doc_steps;
                    std::unordered_set<std::string> seen_steps;
                    auto sents = split_sentences_bounded(text, 80);
                    for (size_t si = 0; si < sents.size(); ++si) {
                        std::string sent = rt::trim(sents[si]);
                        if (sent.size() < 16 || sent.size() > 260) continue;
                        // Strip list markers ("1.", "-", "Step 1:").
                        while (!sent.empty() && (sent[0] == '-' || sent[0] == '*' || sent[0] == ' ')) sent.erase(0, 1);
                        size_t p = 0;
                        while (p < sent.size() && std::isdigit(static_cast<unsigned char>(sent[p]))) ++p;
                        if (p > 0 && p < sent.size() && (sent[p] == '.' || sent[p] == ')')) {
                            sent = rt::trim(sent.substr(p + 1));
                            const std::string sl = rt::lower(sent);
                            if (sl.rfind("step ", 0) == 0) {
                                const size_t colon = sent.find(':');
                                if (colon != std::string::npos && colon < 12) sent = rt::trim(sent.substr(colon + 1));
                            }
                        }
                        if (sent.empty()) continue;
                        if (sent[0] == '#' || sent[0] == '/' || sent[0] == '{' || sent[0] == '[') continue;
                        std::string slow = rt::lower(sent);
                        bool cue = has_cue(slow, step_cues) || starts_imperative(slow);
                        if (!cue) continue;
                        if (code_like(sent)) continue;
                        std::string norm = rt::canonical(sent);
                        if (norm.empty() || !seen_steps.insert(norm).second) continue;
                        doc_steps.push_back({sent, di, si});
                        if (doc_steps.size() >= 8) break;
                    }
                    if (doc_steps.size() >= 2) {
                        steps = std::move(doc_steps);
                        break;
                    }
                    // Keep the best single-passage result if nothing better appears.
                    if (steps.size() < doc_steps.size()) steps = std::move(doc_steps);
                }
                if (steps.size() >= 2) {
                    std::map<std::string, std::string> slots;
                    slots["task"] = task_phrase.empty() ? clean : task_phrase;
                    std::ostringstream out;
                    std::string opener = render_intent_template("how_to", slots, detail::fnv1a64(clean));
                    if (opener.empty()) opener = "Steps for " + slots["task"] + ":";
                    out << opener << "\n";
                    for (size_t i = 0; i < steps.size(); ++i) {
                        std::string st = rt::trim(steps[i].text);
                        if (st.empty() || (st.back() != '.' && st.back() != '!' && st.back() != '?')) st += ".";
                        out << (i + 1) << ". " << st << "\n";
                    }
                    std::string reply = rt::trim(out.str());
                    const uint32_t d = steps.front().doc;
                    double ov = term_overlap(key_terms_of(task_phrase.empty() ? clean : task_phrase), reply);
                    auto sec = sec_of(std::max(0.6, ov), std::max(0.5, ov), true, true);
                    std::string vid = add_chain(d, sec, "procedure steps from doc " + std::to_string(d));
                    tr << "atype how_to steps=" << steps.size() << " doc=" << d << "\n";
                    thought("I extracted " + std::to_string(steps.size()) +
                            " ordered step(s) from " + source_label(d) +
                            ", which satisfies the procedure answer type (>= 2 steps).");
                    return commit_structured(sec, "procedure extracted from doc " + std::to_string(d),
                                             {vid}, "claim:howto", 0.72, reply,
                                             "I found material but not enough ordered steps to call it a procedure.",
                                             "how_to answer failed proof gate");
                }
                std::map<std::string, std::string> slots;
                slots["n"] = std::to_string(steps.size());
                slots["task"] = task_phrase.empty() ? clean : task_phrase;
                std::string abstain = render_intent_template("how_to:abstain", slots, detail::fnv1a64(clean));
                if (abstain.empty()) abstain = "I found " + std::to_string(steps.size()) +
                    " step(s) for that; I need at least 2 to call it a procedure.";
                tr << "atype how_to failed steps=" << steps.size() << "\n";
                thought("Only " + std::to_string(steps.size()) +
                        " step(s) were extracted; one sentence is not a procedure, so I will abstain.");
                add_reject_proof("how_to extraction found fewer than 2 steps", abstain);
                tr << "proof abstained reason=insufficient-steps\n";
                return finish_reply(abstain, "");
            }

            // ---- comparison(A, B) ----
            if (intent == "comparison") {
                std::string a, b;
                std::string lc = rt::lower(clean);
                auto clean_part = [](std::string x) {
                    x = rt::trim(x);
                    for (const char* art : {"a ", "an ", "the "}) {
                        if (rt::lower(x).rfind(art, 0) == 0) x = rt::trim(x.substr(std::strlen(art)));
                    }
                    while (!x.empty() && (x.back() == '?' || x.back() == '.' || x.back() == ' ')) x.pop_back();
                    return rt::trim(x);
                };
                auto split_on = [&](const std::string& sep) -> bool {
                    const size_t p = lc.find(sep);
                    if (p == std::string::npos) return false;
                    const std::string rhs_start = clean.substr(p + sep.size());
                    if (rhs_start.empty()) return false;
                    // Find left start for "between X and Y" / "compare X and Y".
                    std::string lhs = clean.substr(0, p);
                    const size_t kw = rt::lower(lhs).find("between ");
                    const size_t ck = rt::lower(lhs).find("compare ");
                    const size_t df = rt::lower(lhs).find("contrast ");
                    size_t cut = std::string::npos;
                    if (kw != std::string::npos) cut = kw + 8;
                    else if (ck != std::string::npos) cut = ck + 8;
                    else if (df != std::string::npos) cut = df + 9;
                    if (cut != std::string::npos) lhs = lhs.substr(cut);
                    a = clean_part(lhs);
                    b = clean_part(rhs_start);
                    return !a.empty() && !b.empty();
                };
                if (!split_on(" and ")) {
                    if (!split_on(" versus ")) {
                        if (!split_on(" vs. ")) {
                            if (!split_on(" vs ")) {
                                // "difference between X and Y" already handled by " and ".
                                if (lc.rfind("which is better ", 0) == 0) split_on(" or ");
                            }
                        }
                    }
                }
                if (a.empty() || b.empty()) {
                    // fall back to key terms around "between"
                    auto kt = key_terms_of(clean);
                    if (kt.size() >= 2) { a = kt[kt.size() - 2]; b = kt.back(); }
                }
                thought("Intent-NN chose \"comparison\" (conf " +
                        std::to_string(ir.confidence).substr(0, 4) +
                        "): I will resolve both sides independently and only compose them if both have verified facts.");
                uint32_t da = 0, db = 0;
                double ova = 0, ovb = 0;
                std::string sa, sb;
                bool oka = !a.empty() && extract_definition(clean, key_terms_of(a), da, ova, sa);
                bool okb = !b.empty() && extract_definition(clean, key_terms_of(b), db, ovb, sb);
                if (oka && okb) {
                    std::map<std::string, std::string> slots;
                    slots["a"] = a;
                    slots["b"] = b;
                    slots["fact_a"] = sa;
                    slots["fact_b"] = sb;
                    std::string out = render_intent_template("comparison", slots, detail::fnv1a64(clean));
                    if (out.empty()) out = a + ": " + sa + "\n" + b + ": " + sb;
                    double both = (ova + ovb) / 2.0;
                    auto sec = sec_of(std::max(0.6, both), std::max(0.5, both), true, true);
                    std::string v1 = add_chain(da, sec, "comparison side A evidence: " + a);
                    std::string v2 = add_chain(db, sec, "comparison side B evidence: " + b);
                    tr << "atype comparison resolved=2 a=\"" << a << "\" b=\"" << b << "\"\n";
                    thought("Both sides resolved to definitional evidence (A: " + source_label(da) +
                            ", B: " + source_label(db) + "), so the two-facts answer type passes.");
                    return commit_structured(sec, "comparison of " + a + " and " + b, {v1, v2},
                                             "claim:comparison", 0.72, out,
                                             "I could only resolve one side; I need both to compare them.",
                                             "comparison answer failed proof gate");
                }
                const int resolved = (oka ? 1 : 0) + (okb ? 1 : 0);
                std::map<std::string, std::string> slots;
                slots["resolved"] = std::to_string(resolved);
                slots["a"] = a.empty() ? "first item" : a;
                slots["b"] = b.empty() ? "second item" : b;
                std::string abstain = render_intent_template("comparison:abstain", slots, detail::fnv1a64(clean));
                if (abstain.empty()) abstain = "I could only resolve " + std::to_string(resolved) +
                    " of " + slots["a"] + " and " + slots["b"] + "; I need both to compare them.";
                tr << "atype comparison resolved=" << resolved << "\n";
                thought("Only " + std::to_string(resolved) +
                        " side(s) resolved to a definitional fact; without both there is no valid two-facts proof, so I abstain.");
                add_reject_proof("comparison could not resolve both sides", abstain);
                tr << "proof abstained reason=comparison-incomplete\n";
                return finish_reply(abstain, "");
            }

            // ---- fact_lookup(entity, relation) ----
            if (intent == "fact_lookup") {
                std::string entity, relation;
                std::string lc = rt::lower(clean);
                auto after_phrase = [&](const std::string& p) -> std::string {
                    const size_t pos = lc.find(p);
                    if (pos == std::string::npos) return "";
                    std::string out = rt::trim(clean.substr(pos + p.size()));
                    while (!out.empty() && (out.back() == '?' || out.back() == '.')) out.pop_back();
                    return rt::trim(out);
                };
                auto starts = [&](const std::string& p) { return lc.rfind(p, 0) == 0; };
                if (starts("what is the capital of ")) { relation = "capital"; entity = after_phrase("capital of "); }
                else if (starts("what's the capital of ")) { relation = "capital"; entity = after_phrase("capital of "); }
                else if (starts("what is the population of ")) { relation = "population"; entity = after_phrase("population of "); }
                else if (starts("what is the boiling point of ")) { relation = "boiling point"; entity = after_phrase("boiling point of "); }
                else if (starts("what is the chemical symbol for ")) { relation = "chemical symbol"; entity = after_phrase("chemical symbol for "); }
                else if (starts("what is the speed of ")) { relation = "speed"; entity = after_phrase("speed of "); }
                else if (starts("who invented ")) { relation = "inventor"; entity = after_phrase("who invented "); }
                else if (starts("who discovered ")) { relation = "discoverer"; entity = after_phrase("who discovered "); }
                else if (starts("who wrote ")) { relation = "author"; entity = after_phrase("who wrote "); }
                else if (starts("who painted ")) { relation = "creator"; entity = after_phrase("who painted "); }
                else if (starts("who built ")) { relation = "builder"; entity = after_phrase("who built "); }
                else if (starts("where is ")) { relation = "location"; entity = after_phrase("where is "); }
                else if (starts("where was ")) { relation = "location"; entity = after_phrase("where was "); }
                else if (starts("how tall is ")) { relation = "height"; entity = after_phrase("how tall is "); }
                else if (starts("how high is ")) { relation = "height"; entity = after_phrase("how high is "); }
                else if (starts("how far is ")) { relation = "distance"; entity = after_phrase("how far is "); }
                else if (starts("how many ")) { relation = "count"; entity = after_phrase("how many "); }
                else if (starts("when did ")) { relation = "date"; entity = after_phrase("when did "); }
                else if (starts("when was ")) { relation = "date"; entity = after_phrase("when was "); }
                else if (starts("what year did ")) { relation = "year"; entity = after_phrase("what year did "); }
                else if (starts("what year was ")) { relation = "year"; entity = after_phrase("what year was "); }
                else if (starts("what is the largest ")) { relation = "fact"; entity = after_phrase("what is the "); }
                else if (starts("who was ")) { relation = "description"; entity = after_phrase("who was "); }
                else if (starts("who is ")) { relation = "description"; entity = after_phrase("who is "); }
                else if (starts("what is ")) { relation = "fact"; entity = after_phrase("what is "); }
                else if (starts("what's ")) { relation = "fact"; entity = after_phrase("what's "); }
                else {
                    relation = "fact";
                    auto kt = key_terms_of(clean);
                    for (size_t i = 0; i < kt.size(); ++i) {
                        auto kw = rt::words(kt[i]);
                        if (kw.size() == 1 && !detail::stopword(kw[0])) {
                            if (kw[0] == "capital" || kw[0] == "population" || kw[0] == "inventor" ||
                                kw[0] == "invented" || kw[0] == "wrote" || kw[0] == "discovered") {
                                if (kw[0] == "invented") relation = "inventor";
                                else if (kw[0] == "wrote") relation = "author";
                                else if (kw[0] == "discovered") relation = "discoverer";
                                else relation = kw[0];
                            }
                        }
                    }
                    entity = rt::trim(clean);
                }
                for (const char* art : {"a ", "an ", "the "}) {
                    if (rt::lower(entity).rfind(art, 0) == 0) entity = rt::trim(entity.substr(std::strlen(art)));
                }
                // Interrogative tails ("when did World War II end") are not part
                // of the entity name.
                for (int guard = 0; guard < 3; ++guard) {
                    static const char* kTails[] = {" end", " start", " begin", " built", " made",
                                                   " founded", " created", " invented", " discovered",
                                                   " written", " painted", " die", " happen", " occurred",
                                                   " take place", " finish", " come out", " released"};
                    bool stripped = false;
                    const std::string le = rt::lower(entity);
                    for (const char* t : kTails) {
                        const size_t tl = std::strlen(t);
                        if (le.size() > tl && le.compare(le.size() - tl, tl, t) == 0) {
                            entity = rt::trim(entity.substr(0, entity.size() - tl));
                            stripped = true;
                            break;
                        }
                    }
                    if (!stripped) break;
                }
                auto entity_terms = key_terms_of(entity);
                auto query_terms = key_terms_of(clean);
                auto docs_pool = gather_docs_for(clean);
                thought("Intent-NN chose \"fact_lookup\" (conf " +
                        std::to_string(ir.confidence).substr(0, 4) +
                        "): I will look for (" + entity + ", " + relation +
                        ") in the sparse knowledge graph first, then fall back to a BM25 fact passage.");
                // Sparse-graph lookup: match entity/relation term symbols to docs.
                bool graph_hit = false;
                if (opts.reason_graph && has_graph) {
                    ReasonStats rs;
                    std::string trail;
                    auto rh = reason_retrieve(clean, opts, rs, trail);
                    if (!trail.empty()) tr << trail;
                    graph_hit = !rh.empty();
                    tr << "fact_graph relation=" << relation << " entity=\"" << entity
                       << "\" grounded=" << rs.grounded << " rules=" << rs.rules_fired
                       << " hit=" << (graph_hit ? 1 : 0) << "\n";
                }
                uint32_t best_doc = 0;
                double best_score = -1.0;
                std::string best_value;
                std::string best_sent;
                auto relation_matches = [&](const std::string& slow) -> bool {
                    auto has = [&](const std::string& p) { return slow.find(p) != std::string::npos; };
                    if (relation == "fact" || relation == "description") return true;
                    if (relation == "capital") return has("capital");
                    if (relation == "population") return has("population");
                    if (relation == "boiling point") return has("boiling point") || has("boils");
                    if (relation == "chemical symbol") return has("symbol");
                    if (relation == "speed") return has("speed");
                    if (relation == "height") return has("height") || has("high") || has("tall") || has("elevation");
                    if (relation == "distance") return has("distance") || has("away") || has(" km") || has(" miles") || has(" far");
                    if (relation == "count") return has("number") || std::any_of(slow.begin(), slow.end(),
                        [](unsigned char c) { return std::isdigit(c); });
                    if (relation == "date" || relation == "year") {
                        for (size_t k = 0; k + 4 <= slow.size(); ++k) {
                            if (slow[k] == '1' || slow[k] == '2') {
                                bool all_digits = true;
                                for (size_t j = 0; j < 4; ++j)
                                    if (!std::isdigit(static_cast<unsigned char>(slow[k + j]))) all_digits = false;
                                if (all_digits) return true;
                            }
                        }
                        return has(" in 1") || has(" in 2") || has(" on ");
                    }
                    if (relation == "inventor") return has("invent");
                    if (relation == "discoverer") return has("discover");
                    if (relation == "author") return has("wrote") || has("written") || has("author") || has("penned");
                    if (relation == "creator") return has("painted") || has("created") || has("sculpted") || has("composed");
                    if (relation == "builder") return has("built") || has("constructed") || has("designed");
                    if (relation == "location") return has(" in ") || has(" on ") || has(" located") || has(" lies ") || has(" is in ");
                    return has(relation);
                };
                for (uint32_t di : docs_pool) {
                    if (is_code_doc(di)) continue;
                    const std::string text = doc_text_for(di, clean);
                    if (text.empty()) continue;
                    auto sents = split_sentences_bounded(text, 100);
                    for (size_t si = 0; si < sents.size(); ++si) {
                        const std::string sent = rt::trim(sents[si]);
                        if (sent.size() < 10 || sent.size() > 600) continue;
                        if (sent[0] == '#' || sent[0] == '{' || sent[0] == '[') continue;
                        const std::string slow = rt::lower(sent);
                        auto ws = rt::words(sent);
                        double ov = 0.0;
                        for (const auto& t : query_terms) if (term_in_words(t, ws)) ov += 1.0;
                        if (!query_terms.empty()) ov /= static_cast<double>(query_terms.size());
                        // Entity and relation must both be grounded in the same
                        // sentence; a passage that merely shares a keyword is
                        // not evidence for a fact.
                        double entity_frac = 0.0;
                        if (!entity_terms.empty()) {
                            for (const auto& t : entity_terms) if (term_in_words(t, ws)) entity_frac += 1.0;
                            entity_frac /= static_cast<double>(entity_terms.size());
                        }
                        const bool entity_hit = entity_terms.empty() || entity_frac >= 0.6;
                        if (!entity_hit) continue;
                        const bool relation_hit = relation_matches(slow);
                        if (!relation_hit) continue;

                        auto trim_val = [](std::string v) {
                            v = rt::trim(v);
                            while (!v.empty() && (v.back() == ',' || v.back() == ';' || v.back() == '.' ||
                                                  v.back() == ':' || v.back() == ' ')) v.pop_back();
                            if (v.size() > 180) v = v.substr(0, 177) + "...";
                            return rt::trim(v);
                        };
                        auto cut_boundary = [](const std::string& v) {
                            static const char* kBounds[] = {" and ", "; ", ", ", " in ", " on ", " for ",
                                                            " which ", " that ", " where ", " when ",
                                                            " because ", " but ", " while "};
                            size_t cut = v.size();
                            for (const char* b : kBounds) {
                                const size_t p = v.find(b);
                                if (p != std::string::npos && p >= 2 && p < cut) cut = p;
                            }
                            return v.substr(0, cut);
                        };
                        std::string value;
                        auto is_numeric_relation = [&]() {
                            return relation == "population" || relation == "boiling point" ||
                                   relation == "speed" || relation == "height" ||
                                   relation == "distance" || relation == "count" ||
                                   relation == "date" || relation == "year";
                        };
                        if (is_numeric_relation()) {
                            size_t dig = std::string::npos;
                            if (relation == "date" || relation == "year") {
                                std::vector<size_t> years;
                                for (size_t k = 0; k + 4 <= sent.size(); ++k) {
                                    if ((sent[k] == '1' || sent[k] == '2') &&
                                        std::isdigit(static_cast<unsigned char>(sent[k + 1])) &&
                                        std::isdigit(static_cast<unsigned char>(sent[k + 2])) &&
                                        std::isdigit(static_cast<unsigned char>(sent[k + 3])) &&
                                        (k + 4 == sent.size() ||
                                         !std::isdigit(static_cast<unsigned char>(sent[k + 4])))) {
                                        years.push_back(k);
                                        k += 3;
                                    }
                                }
                                if (!years.empty()) {
                                    const std::string lq = rt::lower(clean);
                                    const bool asks_end = lq.find(" end") != std::string::npos ||
                                                          lq.find("ended") != std::string::npos ||
                                                          lq.find("finish") != std::string::npos;
                                    dig = asks_end ? years.back() : years.front();
                                    value = sent.substr(dig, 4);
                                }
                            } else {
                                for (size_t k = 0; k < sent.size(); ++k)
                                    if (std::isdigit(static_cast<unsigned char>(sent[k]))) { dig = k; break; }
                                if (dig != std::string::npos) {
                                    // Reject identifiers / code constants (e.g. "-1" in a source file).
                                    const bool ident_ctx = dig > 0 &&
                                        (std::isalpha(static_cast<unsigned char>(sent[dig - 1])) || sent[dig - 1] == '_');
                                    if (!ident_ctx) {
                                        size_t a = dig;
                                        if (a > 0 && (sent[a - 1] == '-' || sent[a - 1] == '+')) --a;
                                        size_t z = dig;
                                        while (z < sent.size() &&
                                               (std::isdigit(static_cast<unsigned char>(sent[z])) ||
                                                sent[z] == ',' || sent[z] == '.' || sent[z] == '/')) ++z;
                                        // Include up to two unit words ("million", "metres per second").
                                        for (int u = 0; u < 2 && z < sent.size(); ++u) {
                                            size_t q = z;
                                            while (q < sent.size() && sent[q] == ' ') ++q;
                                            size_t r = q;
                                            while (r < sent.size() && std::isalpha(static_cast<unsigned char>(sent[r]))) ++r;
                                            if (r == q || r - q > 14) break;
                                            z = r;
                                        }
                                        value = trim_val(sent.substr(a, z - a));
                                        if (value.size() > 60) value = trim_val(value.substr(0, 60));
                                    }
                                }
                            }
                        } else if (relation == "capital" || relation == "chemical symbol") {
                            const size_t is = slow.find(" is ");
                            if (is != std::string::npos) {
                                const std::string lhs = sent.substr(0, is);
                                const std::string lhs_low = slow.substr(0, is);
                                // "Paris is the capital of France" -> value is the subject.
                                if (relation == "capital" && lhs_low.find("capital") == std::string::npos &&
                                    slow.substr(is).find("capital") != std::string::npos) {
                                    value = trim_val(lhs);
                                } else {
                                    value = trim_val(cut_boundary(sent.substr(is + 4)));
                                }
                            }
                        } else if (relation == "inventor" || relation == "discoverer" ||
                                   relation == "author" || relation == "creator" || relation == "builder") {
                            static const char* kVerbs[] = {" invented ", " discovered ", " wrote ",
                                                           " painted ", " built ", " created ",
                                                           " developed ", " composed "};
                            const size_t by = slow.find(" by ");
                            if (by != std::string::npos) {
                                value = trim_val(cut_boundary(sent.substr(by + 4)));
                            } else {
                                for (const char* vb : kVerbs) {
                                    const size_t p = slow.find(vb);
                                    if (p != std::string::npos && p > 0) {
                                        std::string lhs = rt::trim(sent.substr(0, p));
                                        // Drop leading article from "The telephone was invented..."
                                        value = trim_val(lhs);
                                        break;
                                    }
                                }
                            }
                        } else {
                            size_t is = std::string::npos;
                            size_t vlen = 0;
                            for (const char* vb : {" is ", " was ", " are ", " were ", " refers to ", " means "}) {
                                const size_t p = slow.find(vb);
                                if (p != std::string::npos && (is == std::string::npos || p < is)) {
                                    is = p;
                                    vlen = std::strlen(vb);
                                }
                            }
                            if (is != std::string::npos) {
                                std::string rhs = sent.substr(is + vlen);
                                value = trim_val(rhs);
                                if (value.size() > 180) value = trim_val(value.substr(0, 160));
                            }
                        }
                        if (value.empty() || value.size() < 2) continue;
                        const bool numeric_expected = is_numeric_relation();
                        if (!numeric_expected) {
                            // Entity-value slots should be name-like, not excerpts
                            // starting with quotes, list markers, or digits.
                            const char f = value.front();
                            if (!std::isalpha(static_cast<unsigned char>(f)) && f != '$' && f != '(') continue;
                            if (value.find('"') != std::string::npos || value.find('\'') != std::string::npos) continue;
                            if (relation == "inventor" || relation == "discoverer" ||
                                relation == "author" || relation == "creator" || relation == "builder") {
                                auto vw = rt::words(value);
                                if (vw.empty() || vw.size() > 6) continue;
                                const std::string vf = rt::lower(vw.front());
                                if (vf == "saying" || vf == "that" || vf == "the" || vf == "a" || vf == "this" ||
                                    vf == "which" || vf == "when" || vf == "while") continue;
                            }
                            if ((relation == "capital" || relation == "chemical symbol")) {
                                auto vw = rt::words(value);
                                if (vw.empty() || vw.size() > 5) continue;
                            }
                        } else if (!std::any_of(value.begin(), value.end(),
                                                 [](unsigned char c) { return std::isdigit(c); })) {
                            continue;
                        }
                        if ((relation == "date" || relation == "year") && value.size() != 4) continue;
                        // Reject values that echo the question scaffolding rather
                        // than the answer slot.
                        const std::string vlow = rt::lower(value);
                        if (vlow.find("what ") == 0 || vlow.find("which ") == 0 ||
                            vlow.find("who ") == 0) continue;
                        double score = 2.0 * ov + 0.8 + 0.6 * entity_frac - 0.01 * static_cast<double>(si);
                        if (relation == "capital" && slow.find("capital") != std::string::npos) score += 1.0;
                        if (score > best_score) {
                            best_score = score;
                            best_doc = di;
                            best_value = value;
                            best_sent = sent;
                        }
                    }
                }
                if (!best_value.empty()) {
                    std::map<std::string, std::string> slots;
                    slots["entity"] = entity.empty() ? clean : entity;
                    slots["relation"] = relation;
                    slots["value"] = best_value;
                    std::string out = render_intent_template("fact_lookup", slots, detail::fnv1a64(clean));
                    if (out.empty()) out = "The " + relation + " of " + slots["entity"] + " is " + best_value + ".";
                    // Answer-type verification: entity referenced + non-empty value.
                    bool type_ok = !best_value.empty() && out.size() >= 12 &&
                                   term_overlap(entity_terms, out) > 0.0;
                    auto sec = sec_of(std::max(0.5, best_score / 3.0), std::max(0.5, best_score / 3.0),
                                      type_ok, true);
                    std::string vid = add_chain(best_doc, sec, "fact evidence from doc " +
                                                std::to_string(best_doc));
                    std::string abstain = render_intent_template("fact_lookup:abstain", slots,
                                                                 detail::fnv1a64(clean));
                    if (abstain.empty()) abstain = "I don't have " + slots["entity"] + "'s " +
                        relation + " in my knowledge base. Try: qwan-studio scrape \"" +
                        slots["entity"] + "\"";
                    if (!type_ok) {
                        tr << "atype fact_lookup failed entity_overlap=0\n";
                        add_reject_proof("fact_lookup answer failed answer-type verification", abstain);
                        tr << "proof abstained reason=fact-type-check\n";
                        return finish_reply(abstain, "");
                    }
                    tr << "atype fact_lookup entity=\"" << slots["entity"] << "\" relation=" << relation
                       << " value=\"" << best_value << "\" doc=" << best_doc
                       << " graph_hit=" << (graph_hit ? 1 : 0) << "\n";
                    thought("Fact extraction produced (" + slots["entity"] + ", " + relation + ", " +
                            best_value + ") from " + source_label(best_doc) +
                            "; the value is non-empty and references the entity, so the entity_value answer type passes.");
                    return commit_structured(sec, "fact: " + relation + " of " + slots["entity"],
                                             {vid}, "claim:fact", 0.68, out, abstain,
                                             "fact_lookup answer failed proof gate");
                }
                std::map<std::string, std::string> slots;
                slots["entity"] = entity.empty() ? clean : entity;
                slots["relation"] = relation;
                std::string abstain = render_intent_template("fact_lookup:abstain", slots,
                                                             detail::fnv1a64(clean));
                if (abstain.empty()) abstain = "I don't have " + slots["entity"] + "'s " + relation +
                    " in my knowledge base. Try: qwan-studio scrape \"" + slots["entity"] + "\"";
                tr << "atype fact_lookup failed no_value\n";
                thought("No retrieved passage yields a value for (" + slots["entity"] + ", " +
                        relation + "), so I will abstain instead of guessing.");
                add_reject_proof("fact_lookup found no value for entity/relation", abstain);
                tr << "proof abstained reason=fact-not-found\n";
                return finish_reply(abstain, "");
            }
        }


        // 1b. Think pipeline: decompose -> multi-hop retrieve -> verify -> synthesize.
        if (opts.think) {
            auto subs = decompose_prompt(clean);
            std::vector<std::vector<std::string>> sub_terms;
            for (auto& s : subs) sub_terms.push_back(key_terms_of(s));
            auto feats = salient_features(original);
            ArithCheck arith = try_arithmetic(original);
            tr << "think=1 decompose subtasks=" << subs.size() << ": ";
            for (size_t i = 0; i < subs.size(); ++i) tr << "[" << i << "] " << subs[i] << " | ";
            tr << "\nfeatures=";
            for (size_t i = 0; i < feats.size() && i < 8; ++i) tr << feats[i] << ",";
            tr << " arith=" << (arith.applicable ? arith.chain : std::string("n/a")) << "\n";

            {
                std::string shown = original.size() > 140 ? original.substr(0, 137) + "..." : original;
                thought("Let me understand the request: \"" + shown + "\". " +
                        (task ? "It reads as a task or build request, so I need a plan with ordered steps."
                              : "It reads as a question, so I need to find evidence and verify it."));
                auto iterms = key_terms_of(clean);
                std::string kws;
                for (size_t i = 0; i < iterms.size() && i < 8; ++i) {
                    if (!kws.empty()) kws += ", ";
                    kws += iterms[i];
                }
                if (subs.size() > 1) {
                    std::string parts;
                    for (size_t i = 0; i < subs.size(); ++i) {
                        if (!parts.empty()) parts += "; ";
                        parts += "(" + std::to_string(i + 1) + ") " + subs[i];
                    }
                    thought("This has " + std::to_string(subs.size()) + " partly independent parts: " + parts +
                            ". I'll gather evidence for each before composing one answer.");
                } else if (!kws.empty()) {
                    thought("The core concepts to look for are: " + kws +
                            ". I should prefer passages that contain these terms together, not just one of them.");
                }
                if (!feats.empty()) {
                    std::string fs;
                    for (size_t i = 0; i < feats.size() && i < 6; ++i) {
                        if (!fs.empty()) fs += ", ";
                        fs += feats[i];
                    }
                    thought("Named entities/constraints I should preserve exactly: " + fs + ".");
                }
                if (arith.applicable) {
                    thought("There is an explicit arithmetic constraint here: " + arith.chain +
                            ". I can use this to cross-check whatever passage I retrieve.");
                }
            }

            auto done = [&](const std::string& reply, const std::string& new_topic) -> std::string {
                if (opts.memory) {
                    if (!new_topic.empty()) topic = new_topic;
                    history.emplace_back("user", clean);
                    history.emplace_back("assistant", reply);
                    if (history.size() > 40) history.erase(history.begin(), history.begin() + 20);
                }
                if (opts.trace) trace = tr.str();
                return commit_proof(reply);
            };

            const DocRec* dummy = nullptr; (void)dummy;
            auto doc_answer = [&](uint32_t di) -> std::string {
                const DocRec& d = docs[di];
                std::string a = s(d.answer);
                if (!a.empty()) return a;
                return snippet(d, rt::words(clean), 2000);
            };

            // Multi-hop retrieval pool (dedupe by doc, keep best score).
            struct PoolHit { Hit hit; int hop = 1; };
            std::map<uint32_t, PoolHit> pool;
            auto merge_into = [&](const std::vector<Hit>& hs, int hop) {
                for (auto& h : hs) {
                    auto it = pool.find(h.doc);
                    if (it == pool.end()) pool[h.doc] = PoolHit{h, hop};
                    else if (h.score > it->second.hit.score) { it->second.hit = h; it->second.hop = hop; }
                    else if (h.matched > it->second.hit.matched) it->second.hit.matched = h.matched;
                }
            };
            size_t orig_terms = 0;
            auto orig_hits = retrieve(clean, std::max<size_t>(1, opts.retrieve_top_k), orig_terms);
            merge_into(orig_hits, 1);
            tr << "hop1 query=\"" << clean << "\" terms=" << orig_terms
               << (opts.creativity > 0 ? " creative=1" : "")
               << " depth=" << opts.max_hops << " beam=" << opts.beam_width
               << " pushback=" << opts.pushback << " top:";
            for (size_t i = 0; i < orig_hits.size() && i < 3; ++i)
                tr << " doc" << orig_hits[i].doc << "(" << str(docs[orig_hits[i].doc].path) << ",s=" << orig_hits[i].score << ")";
            tr << "\n";
            if (orig_hits.empty()) {
                thought("I searched the compiled knowledge bank for these concepts and found no lexical match at all. "
                        "I'll still check the symbol graph and sub-parts before deciding I don't know.");
            } else if (task) {
                thought("I also scanned the knowledge bank for related implementation context (top hit: " +
                        source_label(orig_hits[0].doc) + "), though a build request is answered with a plan rather than by quoting a passage.");
            } else {
                thought("I recall " + std::to_string(orig_hits.size()) + " candidate passage(s). The strongest match is " +
                        source_label(orig_hits[0].doc) + " (score " +
                        fmt_num(std::round(orig_hits[0].score * 10.0) / 10.0) +
                        "), which contains the most distinctive query terms.");
            }
            if (opts.reason_graph && has_graph) {
                ReasonStats rs;
                std::string trail;
                auto rhits = reason_retrieve(clean, opts, rs, trail);
                merge_into(rhits, 2);
                if (!trail.empty()) tr << trail;
                if (rs.grounded > 0) {
                    thought("The symbolic reasoning graph grounds " + std::to_string(rs.grounded) +
                            " query concept(s) to knowledge nodes; " +
                            (rs.rules_fired > 0
                                 ? std::to_string(rs.rules_fired) + " inference rule(s) fire and add related candidate passages."
                                 : "no inference rule adds a new passage, so the graph mostly confirms the lexical ranking."));
                }
            }
            if (subs.size() > 1) {
                for (auto& s : subs) {
                    size_t qt = 0;
                    auto hs = retrieve(s, std::max<size_t>(1, opts.retrieve_top_k), qt);
                    merge_into(hs, 1);
                    if (opts.reason_graph && has_graph) {
                        ReasonStats rs;
                        std::string trail;
                        auto rhits = reason_retrieve(s, opts, rs, trail);
                        merge_into(rhits, 2);
                    }
                    tr << "hop1 subquery terms=" << qt << " query=\"" << s << "\" top:";
                    for (size_t i = 0; i < hs.size() && i < 2; ++i)
                        tr << " doc" << hs[i].doc << "(" << str(docs[hs[i].doc].path) << ")";
                    tr << "\n";
                }
                auto kt = key_terms_of(clean);
                std::string kw;
                for (auto& w : kt) { if (!kw.empty()) kw += " "; kw += w; }
                if (!kw.empty()) {
                    size_t qt = 0;
                    auto hs = retrieve(kw, std::max<size_t>(1, opts.retrieve_top_k), qt);
                    merge_into(hs, 1);
                    tr << "hop1 keyword-only query=\"" << kw << "\"\n";
                }
            }
            // Hop2: salient terms from top-2 original answers not already in prompt.
            {
                auto clean_ws = rt::words(clean);
                std::vector<std::string> extra;
                auto add_extra = [&](const std::string& t) {
                    if (extra.size() >= 8) return;
                    std::string lt = rt::lower(t);
                    if (lt.size() < 3 || lt.size() > 32) return;
                    // Skip bare numbers, footnote/citation markers and anything
                    // with symbols: they pull hop2 into layout noise instead of
                    // concepts.
                    bool all_digits = true, clean_word = true;
                    for (unsigned char c : lt) {
                        if (!std::isdigit(c)) all_digits = false;
                        if (!std::isalnum(c) && c != '_' && c != '-' && c != ' ') clean_word = false;
                    }
                    if (all_digits || !clean_word) return;
                    bool has_alpha = false;
                    for (unsigned char c : lt) if (std::isalpha(c)) { has_alpha = true; break; }
                    if (!has_alpha) return;
                    for (auto& w : clean_ws) if (w == lt) return;
                    if (std::find(extra.begin(), extra.end(), lt) == extra.end()) extra.push_back(lt);
                };
                std::map<std::string, int> freq;
                for (size_t i = 0; i < orig_hits.size() && i < 2; ++i) {
                    if ((docs[orig_hits[i].doc].flags & kDocHasAnswer) == 0) continue;
                    std::string ans = s(docs[orig_hits[i].doc].answer);
                    // Drop a scraped CSS/template prefix before extracting terms.
                    const size_t cl = ans.rfind('}');
                    if (ans.find('{') != std::string::npos && cl != std::string::npos &&
                        cl + 24 < ans.size() && cl < 800)
                        ans = ans.substr(cl + 1);
                    for (auto& f : salient_features(ans)) add_extra(f);
                    for (auto& n : scan_numbers(ans)) {
                        std::string ns = n.raw;
                        bool inprompt = false;
                        for (auto& pn : scan_numbers(clean)) if (std::fabs(pn.v - n.v) < 1e-9) inprompt = true;
                        if (!inprompt) add_extra(ns);
                    }
                    for (auto& w : rt::words(ans))
                        if (w.size() >= 5 && !detail::stopword(w)) freq[w]++;
                }
                std::vector<std::pair<std::string, int>> fw(freq.begin(), freq.end());
                std::sort(fw.begin(), fw.end(), [](auto& a, auto& b) { return a.second > b.second; });
                for (auto& p : fw) { if (extra.size() >= 8) break; add_extra(p.first); }
                if (!extra.empty()) {
                    std::string q2 = clean;
                    for (auto& e : extra) { q2 += " "; q2 += e; }
                    size_t qt = 0;
                    auto hs = retrieve(q2, std::max<size_t>(1, opts.retrieve_top_k), qt);
                    merge_into(hs, 2);
                    tr << "hop2 query=\"" << q2 << "\" terms=" << qt << " top:";
                    for (size_t i = 0; i < hs.size() && i < 3; ++i)
                        tr << " doc" << hs[i].doc << "(" << str(docs[hs[i].doc].path) << ",s=" << hs[i].score << ")";
                    tr << "\n";
                    if (task) {
                        thought("I expanded the search with related terms from those passages to look for implementation notes, "
                                "then moved on to the plan.");
                    } else {
                        std::string extras;
                        for (size_t i = 0; i < extra.size() && i < 6; ++i) {
                            if (!extras.empty()) extras += ", ";
                            extras += extra[i];
                        }
                        thought("The top passage suggested related concepts (" + extras +
                                "), so I searched again with them to check whether a more direct, better-grounded passage exists.");
                    }
                } else {
                    tr << "hop2 none (no new salient terms)\n";
                    if (!task)
                        thought("No new salient terms stood out in the top passages, so a second hop would not add evidence.");
                }
            }

            // ---- honest pushback: "no + better plan" appendix -----------------
            // Built from the retrieval pool only (top hits with score > 0 and
            // their salient terms). Deterministic given the same retrieval
            // state; appended by commit_proof only when the reply abstains.
            auto closest_topic = [&](uint32_t di) -> std::string {
                if (di >= doc_count) return std::string();
                std::string q = rt::trim(std::string(str(docs[di].question)));
                if (!q.empty()) {
                    if (q.size() > 60) q = q.substr(0, 57) + "...";
                    return q;
                }
                std::string p = std::string(str(docs[di].path));
                const size_t hash = p.find('#');
                if (hash != std::string::npos) p = p.substr(0, hash);
                const size_t slash = p.find_last_of('/');
                if (slash != std::string::npos) p = p.substr(slash + 1);
                if (p.size() > 60) p = p.substr(0, 57) + "...";
                return p;
            };
            if (opts.pushback > 0) {
                std::vector<std::pair<double, uint32_t>> ranked;
                for (auto& [di, ph] : pool)
                    if (ph.hit.score > 0) ranked.push_back({ph.hit.score, di});
                std::sort(ranked.begin(), ranked.end(),
                          [](const auto& a, const auto& b) {
                              if (a.first != b.first) return a.first > b.first;
                              return a.second < b.second;
                          });
                if (!ranked.empty()) {
                    const uint32_t cdoc = ranked[0].second;
                    std::string closest = source_label(cdoc);
                    if (ranked.size() > 1 && ranked[1].first > 0)
                        closest += " or " + source_label(ranked[1].second);
                    // Salient terms from the closest doc that the query did
                    // not already contain: likely answerable adjacent topics.
                    auto qw = rt::words(clean);
                    std::vector<std::string> terms;
                    for (auto& f : salient_features(doc_answer(cdoc))) {
                        if (terms.size() >= 2) break;
                        std::string lf = rt::lower(f);
                        if (lf.size() < 3 || lf.size() > 32) continue;
                        bool in_q = false;
                        for (auto& w : qw) if (w == lf) { in_q = true; break; }
                        if (in_q) continue;
                        if (std::find(terms.begin(), terms.end(), lf) == terms.end())
                            terms.push_back(lf);
                    }
                    std::string note =
                        "No — I don't have a verified answer for that in my compiled knowledge.";
                    if (!terms.empty()) {
                        auto subj_ws = key_terms_of(clean);
                        std::string train_subj = subj_ws.empty() ? clean : subj_ws.front();
                        note += "\nBetter plan: try asking about " + terms[0] +
                                (terms.size() > 1 ? " or " + terms[1] : std::string()) +
                                "; train more with: qwan-studio train \"" + train_subj + "\" --loop";
                    }
                    note += "\nClosest thing I do have: " + closest;
                    if (opts.pushback >= 2) {
                        std::string qt = closest_topic(cdoc);
                        if (!qt.empty())
                            note += "\nOr ask: \"what is " + qt + "\" — that I can answer from compiled facts.";
                    }
                    pushback_note = note;
                    tr << "pushback suffix mode=" << opts.pushback << " closest=doc" << cdoc
                       << " terms=" << terms.size() << "\n";
                } else {
                    // No positive hits at all: still give a human plan — the
                    // training command plus a sample of topics it CAN answer
                    // (deterministic: first answerable docs in bank order).
                    std::string note =
                        "No — I don't have a verified answer for that in my compiled knowledge.";
                    auto subj_ws = key_terms_of(clean);
                    std::string train_subj = subj_ws.empty() ? clean : subj_ws.front();
                    note += "\nBetter plan: train more with: qwan-studio train \"" +
                            train_subj + "\" --loop";
                    std::vector<std::string> sample;
                    for (size_t di = 0; di < doc_count && sample.size() < 2; ++di) {
                        if ((docs[di].flags & qwan::kDocHasAnswer) == 0) continue;
                        std::string q(str(docs[di].question));
                        if (q.empty()) continue;
                        if (q.size() > 60) q = q.substr(0, 57) + "...";
                        sample.push_back(q);
                    }
                    if (!sample.empty()) {
                        note += "\nTopics I can answer include: \"" + sample[0] + "\"";
                        if (sample.size() > 1) note += " or \"" + sample[1] + "\"";
                        if (opts.pushback >= 2)
                            note += "\nOr ask: \"" + sample[0] +
                                    "\" — that I can answer from compiled facts.";
                    }
                    pushback_note = note;
                    tr << "pushback suffix mode=" << opts.pushback
                       << " (no positive hits; fallback plan)\n";
                }
            }

            // ---- creativity aside: analogical pointer to another subject ------
            // One extra BM25 retrieval seeded from the top hit's own terms; a
            // candidate only qualifies if it matches >=2 terms AND its doc
            // path shares no significant terms with the top hit (different
            // subject). Still pure retrieval over compiled facts.
            auto analogy_aside = [&](uint32_t top_doc) -> std::string {
                if (top_doc >= doc_count) return std::string();
                auto path_terms = [&](uint32_t di) {
                    std::vector<std::string> t;
                    for (auto& w : rt::words(std::string(str(docs[di].path))))
                        if (w.size() >= 3 && !detail::stopword(w))
                            t.push_back(rt::lower(w));
                    return t;
                };
                const auto top_terms = path_terms(top_doc);
                auto shares_subject = [&](uint32_t di) {
                    const auto t = path_terms(di);
                    for (auto& a : t)
                        for (auto& b : top_terms)
                            if (a == b) return true;
                    return false;
                };
                // Seed query: distinctive title/question terms of the top doc.
                std::string q;
                for (auto& w : rt::words(std::string(str(docs[top_doc].question)))) {
                    std::string lw = rt::lower(w);
                    if (lw.size() >= 4 && !detail::stopword(lw)) { q += lw; q += " "; }
                }
                if (q.empty())
                    for (auto& f : salient_features(doc_answer(top_doc))) {
                        if (f.size() >= 4 && !detail::stopword(f)) { q += f; q += " "; }
                        if (q.size() > 80) break;
                    }
                if (q.empty()) return std::string();
                size_t qt = 0;
                auto hits2 = retrieve(q, std::max<size_t>(2, opts.retrieve_top_k / 2), qt);
                tr << "analogy query=\"" << (q.size() > 60 ? q.substr(0, 60) : q)
                   << "\" hits=" << hits2.size() << "\n";
                for (auto& h : hits2) {
                    if (h.doc == top_doc || h.score <= 0 || h.matched < 2) continue;
                    if (shares_subject(h.doc)) continue;
                    tr << "analogy candidate doc=" << h.doc << " matched=" << h.matched << "\n";
                    return "\nLike: " + source_label(h.doc);
                }
                return std::string();
            };

            // Verify candidates.
            struct Cand {
                uint32_t doc = 0; double bm25 = 0; uint32_t matched = 0; int hop = 1;
                std::vector<char> covered; double coverage = 0; double final_score = 0;
                double contr = 0; double arith_bonus = 0; double ans_ov = 0; double conf = 0;
                bool type_ok = true;
                std::string ans;
            };
            double max_bm = 0;
            for (auto& [_, ph] : pool) max_bm = std::max(max_bm, ph.hit.score);
            if (max_bm <= 0) max_bm = 1.0;
            auto clean_terms = key_terms_of(clean);
            // IDF weight per content term: rare, distinctive query terms matter
            // far more than generic ones ("undo" in "undo a commit in git").
            std::unordered_map<std::string, double> term_idf;
            double total_idf = 0.0;
            for (const auto& t : clean_terms) {
                std::vector<uint64_t> th;
                detail::tokenize_hashed(t, th);
                double idf = 1.0;
                if (!th.empty()) {
                    const VocabRec* v = find_term(th[0]);
                    if (v) {
                        const double df = static_cast<double>(v->df);
                        idf = std::max(0.3, std::log(1.0 + (static_cast<double>(doc_count) - df + 0.5) / (df + 0.5)));
                    }
                }
                term_idf[t] = idf;
                total_idf += idf;
            }
            auto weighted_overlap = [&](const std::string& text) -> double {
                if (clean_terms.empty() || total_idf <= 0.0) return 0.0;
                const auto ws = rt::words(text);
                double hit = 0.0;
                for (const auto& t : clean_terms)
                    if (term_in_words(t, ws)) hit += term_idf[t];
                return hit / total_idf;
            };
            std::vector<Cand> cands;
            for (auto& [di, ph] : pool) {
                const DocRec& d = docs[di];
                if ((d.flags & kDocHasAnswer) == 0) continue;
                Cand c; c.doc = di; c.bm25 = ph.hit.score; c.matched = ph.hit.matched; c.hop = ph.hop;
                c.ans = doc_answer(di);
                if (c.ans.empty()) continue;
                for (auto& st : sub_terms) c.covered.push_back(term_overlap(st, c.ans) >= 0.25 ? 1 : 0);
                size_t covn = 0; for (char x : c.covered) covn += x ? 1 : 0;
                c.coverage = subs.empty() ? 0 : static_cast<double>(covn) / subs.size();
                // Strict overlap: IDF-weighted fraction of the user's content
                // terms found in the candidate answer (not just one term per
                // sub-question).
                c.ans_ov = weighted_overlap(c.ans);
                // Contradiction: negation sentence sharing a key term with prompt.
                int neg_sents = 0;
                for (auto& sent : split_sentences_bounded(c.ans, 20)) {
                    auto sws = rt::words(sent);
                    bool neg = false;
                    for (auto& w : sws) if (w == "not" || w == "no" || w == "never" || w == "cannot" ||
                                            w == "cant" || w == "doesnt" || w == "dont" || w == "isnt") neg = true;
                    if (!neg) continue;
                    for (auto& t : clean_terms) if (t.size() >= 4 && term_in_words(t, sws)) { ++neg_sents; break; }
                }
                c.contr = std::min(0.24, neg_sents * 0.08);
                if (arith.applicable) c.arith_bonus = answers_contain_number(c.ans, arith.computed) ? 0.25 : -0.25;
                // Answer-type check: a "why" question needs a causal/explanatory
                // cue somewhere in the passage, not just the right nouns.
                const std::string qlow0 = rt::lower(clean);
                if (qlow0.rfind("why", 0) == 0 || qlow0.find(" why ") != std::string::npos) {
                    const std::string alow = rt::lower(c.ans);
                    bool causal = false;
                    for (const char* cue : {"because", "due to", "reason", "cause", "since", "so that",
                                            "results in", "leads to", "reflect", "absorb", "scatter",
                                            "allows", "enables", "helps", "means", "effect", "therefore"}) {
                        if (alow.find(cue) != std::string::npos) { causal = true; break; }
                    }
                    c.type_ok = causal;
                }
                c.final_score = 0.60 * (c.bm25 / max_bm) + 0.45 * c.coverage +
                                0.30 * c.ans_ov - c.contr + c.arith_bonus;
                c.conf = std::max(0.0, std::min(1.0, 0.4 * c.coverage + 0.35 * c.ans_ov +
                                                     0.25 * (c.bm25 / max_bm)));
                if (!c.type_ok) { c.final_score -= 0.45; c.conf *= 0.45; }
                cands.push_back(std::move(c));
            }
            std::sort(cands.begin(), cands.end(), [](const Cand& a, const Cand& b) {
                if (a.final_score != b.final_score) return a.final_score > b.final_score;
                return a.bm25 > b.bm25;
            });
            for (size_t i = 0; i < cands.size() && i < 5; ++i) {
                auto& c = cands[i];
                tr << "verify cand" << i << " doc=" << c.doc << " path=" << str(docs[c.doc].path)
                   << " bm25=" << c.bm25 << " hop=" << c.hop << " coverage=" << c.coverage << " covered=[";
                for (size_t j = 0; j < c.covered.size(); ++j) tr << (c.covered[j] ? '1' : '0');
                tr << "] ans_overlap=" << c.ans_ov << " confidence=" << c.conf
                   << " type_ok=" << (c.type_ok ? 1 : 0)
                   << " final=" << c.final_score << " contr_penalty=" << c.contr;
                if (arith.applicable)
                    tr << " arith=" << (answers_contain_number(c.ans, arith.computed) ? "match computed=" : "MISMATCH computed=") << arith.computed;
                tr << "\n";
            }
            if (arith.applicable) tr << "arithmetic check: " << arith.chain << "\n";
            if (task) {
                thought("The passages are background only; none is the deliverable. "
                        "My next step is to turn the request itself into an ordered plan.");
            } else if (cands.empty()) {
                thought("None of the retrieved passages actually contain an answer I can quote, "
                        "so there is nothing trustworthy to verify yet.");
            } else {
                const Cand& top = cands.front();
                if (!top.type_ok)
                    thought("The closest passage mentions the question's nouns but does not actually explain \"why\" "
                            "(no causal link in it), so it should not be treated as a verified answer.");
                thought("Now I compare the candidate answers against the question. The best is " +
                        source_label(top.doc) + " with answer overlap " +
                        std::to_string(static_cast<int>(std::round(top.ans_ov * 100.0))) + "%" +
                        " (coverage of the sub-question(s) " +
                        std::to_string(static_cast<int>(std::round(top.coverage * 100.0))) + "%, confidence " +
                        std::to_string(static_cast<int>(std::round(top.conf * 100.0))) + "%).");
                if (cands.size() > 1) {
                    const Cand& second = cands[1];
                    thought("The next-best alternative is " + source_label(second.doc) + " with overlap " +
                            std::to_string(static_cast<int>(std::round(second.ans_ov * 100.0))) + "% and confidence " +
                            std::to_string(static_cast<int>(std::round(second.conf * 100.0))) + "%; it ranks lower" +
                            (top.contr > 0 ? ", and the top candidate also carries a small contradiction penalty." : "."));
                }
            }

            auto plan_sentence_for = [&](const std::string& text) -> std::string {
                auto goals = topo_sort_goals(build_goal_plan(text));
                const Goal* pickg = nullptr;
                double best_ov = -1;
                auto sub_terms = key_terms_of(text);
                for (auto& g : goals) {
                    if (g.id == "plan") continue;
                    double ov = term_overlap(sub_terms, g.title + " " + g.description);
                    if (ov > best_ov) { best_ov = ov; pickg = &g; }
                }
                if (!pickg) return "";
                std::string s = pickg->description;
                if (!s.empty() && s.back() != '.') s += ".";
                return s;
            };

            std::function<std::string()> make_plan = [&]() -> std::string {
                auto goals = topo_sort_goals(build_goal_plan(clean));
                std::ostringstream out;
                const std::string opener = pick_move("plan_opener", {});
                out << (opener.empty() ? "Plan first, then code. Sequence:" : opener) << "\n";
                size_t n = 0;
                std::vector<std::string> verify;
                auto add_verify = [&](const char* id, const char* phrase) {
                    for (auto& g : goals) if (g.id == id) verify.push_back(phrase);
                };
                for (const auto& g : goals) {
                    if (g.id == "plan") continue;
                    out << ++n << ". " << g.description << "\n";
                }
                if (n == 0) out << "1. Handle the request directly.\n";
                add_verify("tests", "run the test suite");
                add_verify("validation", "try bad-input cases");
                add_verify("api", "curl each endpoint");
                add_verify("performance", "record a before/after timing");
                add_verify("schema", "apply the migration to a scratch database");
                add_verify("security", "check auth-failure cases");
                add_verify("ui", "exercise the main user flow");
                add_verify("deploy", "run a deploy dry-run");
                add_verify("docs", "check the README renders");
                if (!verify.empty()) {
                    out << "Verify:";
                    for (size_t vi = 0; vi < verify.size(); ++vi) out << (vi == 0 ? " " : "; ") << verify[vi];
                    out << ".\n";
                }
                std::map<std::string, std::string> slots;
                slots["count"] = std::to_string(n);
                const std::string closer = pick_move("plan_closer", slots);
                if (!closer.empty()) {
                    std::string c = closer;
                    if (n == 1) {
                        size_t pos = 0;
                        while ((pos = c.find("1 steps", pos)) != std::string::npos) c.replace(pos, 7, "1 step");
                        pos = 0;
                        while ((pos = c.find(" steps", pos)) != std::string::npos) c.replace(pos, 6, " step");
                    }
                    out << c;
                } else {
                    out << "Say \"go\" and I'll start at step one.";
                }
                std::vector<std::string> keys;
                for (const auto& w : rt::words(clean))
                    if (w.size() >= 4 && !detail::stopword(w)) keys.push_back(w);
                std::vector<std::string> evidence;
                size_t scanned = std::min<size_t>(symbol_count, 200000);
                for (size_t i = 0; i < scanned && evidence.size() < 3; ++i) {
                    const auto toks = symbol_tokens(std::string(str(symbols[i].name)) + " " +
                                                    std::string(str(docs[symbols[i].doc].path)));
                    bool found = false;
                    for (const auto& k : keys) {
                        for (const auto& t : toks)
                            if (t == k || (k.size() >= 5 && t.compare(0, k.size(), k) == 0)) { found = true; break; }
                        if (found) break;
                    }
                    if (found) {
                        std::string line = std::string(str(symbols[i].name)) + " — " + std::string(str(docs[symbols[i].doc].path));
                        if (std::find(evidence.begin(), evidence.end(), line) == evidence.end()) evidence.push_back(line);
                    }
                }
                if (!evidence.empty()) {
                    out << "\n";
                    for (const auto& e : evidence) out << "  evidence: " << e << "\n";
                }
                std::string ids;
                for (auto& g : goals) { if (!ids.empty()) ids += ","; ids += g.id; }
                tr << "plan topo order=" << ids << " goals=" << n << "\n";
                thought("I mapped the request to " + std::to_string(n) + " work item(s) in dependency order [" + ids + "]" +
                        (evidence.empty() ? "." : ", pulled matching code symbols as evidence,") +
                        (verify.empty() ? " and I'll keep the plan short." :
                         " and I'll attach concrete verification checks (" + verify.front() + ", ...)."));
                thought("I'll present the sequence so each step builds on the previous one, and end with how to verify it.");
                return rt::trim(out.str());
            };

            auto make_fallback = [&](const std::vector<std::string>& uncovered) -> std::string {
                std::string topic_short;
                for (auto& w : clean_terms) { if (!topic_short.empty()) topic_short += " "; topic_short += w; if (topic_short.size() > 40) break; }
                if (topic_short.empty()) topic_short = subs.empty() ? clean : subs[0];
                std::string miss;
                for (auto& u : uncovered) { if (!miss.empty()) miss += "; "; miss += u; }
                if (miss.empty()) miss = "no sub-question verified";
                std::string searched = clean.size() > 100 ? clean.substr(0, 100) : clean;
                return "I don't have a confident verified answer for that in the compiled bank. "
                       "Searched: \"" + searched + "\"; missing/unverified: " + miss +
                       ". Add it with `qwan-studio scrape \"" + topic_short +
                       "\"`, then recompile the .qbin and ask again.";
            };

            auto finalize_or_reject = [&](const std::vector<double>& sec, const std::string& label,
                                          const std::vector<std::string>& premises,
                                          const std::string& token, double conf,
                                          const std::string& fallback) -> bool {
                const std::string cid = add_claim(sec, label, premises, token);
                pc.confidence = conf;
                proof_finalize(pc, true, false, cid, "");
                if (pc.admitted) return true;
                const std::string why = pc.rejection.empty() ? "proof gate rejected" : pc.rejection;
                tr << "proof gate rejected: " << why << " energy=" << pc.consistency_energy
                   << "/" << pc.consistency_threshold << "\n";
                pc = ProofCertificate();
                pc.goal = clean;
                pc.consistency_threshold = opts.consistency_threshold;
                pc.spectral_gap_threshold = opts.spectral_gap;
                add_reject_proof(why, fallback);
                return false;
            };

            Cand* best = cands.empty() ? nullptr : &cands[0];
            size_t best_covn = 0;
            if (best) for (char x : best->covered) best_covn += x ? 1 : 0;

            // Single-part retrieval (non-task): verbatim grounded answer when verified.
            if (subs.size() == 1 && !task) {
                Cand* chosen = nullptr;
                if (best && best->type_ok && best->coverage >= 0.5 && best->ans_ov >= 0.34) chosen = best;
                else if (best && best->type_ok && best->coverage >= 0.5 && best->conf >= 0.55) chosen = best;
                if (!chosen) {  // legacy rule on the original query
                    uint32_t needed = static_cast<uint32_t>(std::max<size_t>(1, (orig_terms + 2) / 3));
                    for (auto& h : orig_hits) {
                        if ((docs[h.doc].flags & kDocHasAnswer) == 0) continue;
                        if (h.matched >= needed)
                            for (auto& c : cands) if (c.doc == h.doc && c.type_ok) chosen = &c;
                        break;
                    }
                    if (chosen) tr << "verify verdict=legacy matched>=needed accepted doc=" << chosen->doc << "\n";
                }
                if (chosen) {
                    std::string out = focus_answer(chosen->ans, clean, clean_terms, opts.max_answer_chars);
                    thought("Verification passes: this passage overlaps enough of the question's distinctive terms "
                            "and no better-supported alternative exists, so I can answer from " + source_label(chosen->doc) + ".");
                    if (out != chosen->ans)
                        thought("The original passage was long and partly off-topic, so I'm keeping only the sentences that best match the question.");
                    if (arith.applicable && !answers_contain_number(out, arith.computed)) {
                        // Fully explicit chain disagrees with retrieved text: state the computed value.
                        out += "\nArithmetic check: " + arith.chain + ".";
                        tr << "verdict arithmetic override computed=" << arith.computed << "\n";
                        thought("The retrieved text does not contain the number the explicit arithmetic gives (" +
                                fmt_num(arith.computed) + "), so I'll trust the calculation and state it alongside the passage.");
                    } else if (arith.applicable) {
                        thought("The arithmetic check independently confirms the number in the answer (" +
                                fmt_num(arith.computed) + ").");
                    }
                    if (out.size() > opts.max_answer_chars) out.resize(opts.max_answer_chars);
                    tr << "chosen doc=" << chosen->doc << " via=verified-single coverage=" << chosen->coverage
                       << " ans_overlap=" << chosen->ans_ov << " confidence=" << chosen->conf
                       << " focused=" << (out != chosen->ans ? 1 : 0) << "\n";
                    const bool arith_ok = !arith.applicable || answers_contain_number(out, arith.computed);
                    auto sec = sec_of(chosen->coverage, chosen->ans_ov, chosen->type_ok, arith_ok);
                    std::string vid = add_chain(chosen->doc, sec, "answer candidate from doc " +
                                                std::to_string(chosen->doc));
                    std::string fb = make_fallback(subs);
                    if (!finalize_or_reject(sec, "answer from " + source_label(chosen->doc),
                                            {vid}, "claim:single", chosen->conf, fb))
                        return done(fb, "");
                    if (opts.creativity > 0) {
                        std::string like = analogy_aside(chosen->doc);
                        if (!like.empty()) out += like;
                    }
                    std::string kt = s(docs[chosen->doc].kind);
                    return done(out, kt);
                }
                if (arith.applicable) {
                    tr << "verdict arithmetic-only computed=" << arith.computed << "\n";
                    thought("No passage passed retrieval, but the question contains a complete arithmetic chain, "
                            "so I can still answer by computing it directly: " + arith.chain + ".");
                    const std::string out = "Arithmetic check: " + arith.chain + ".";
                    add_arith_proof(out, arith.chain);
                    tr << "proof admitted nodes=" << pc.nodes.size() << " energy=" << pc.consistency_energy << "\n";
                    return done(out, "");
                }
                tr << "fallback no confident verified candidate\n";
                thought("No candidate clears the verification threshold (enough overlap with the question's key terms). "
                        "Answering from a weak match would be guessing, so the honest response is to say the knowledge "
                        "bank does not contain a verified answer yet.");
                const std::string fb = make_fallback(subs);
                add_reject_proof("no candidate passed retrieval and verification", fb);
                tr << "proof abstained reason=no-confident-verified-candidate\n";
                return done(fb, "");
            }

            // Multi-part synthesis: best evidence sentence per sub-question.
            // Imperative build tasks ("build an api ... and tests") must keep
            // the symbolic-plan behaviour, not fragment synthesis.
            bool imperative_task = false;
            {
                auto cw = rt::words(clean);
                static const char* kBuildVerbs[] = {"build", "make", "create", "add", "fix",
                    "implement", "refactor", "design", "deploy", "write", "generate",
                    "scaffold", "rewrite", "migrate", "update", "change", "setup"};
                if (!cw.empty() && task)
                    for (const char* v : kBuildVerbs) if (cw[0] == v) imperative_task = true;
                tr << "imperative_task=" << (imperative_task ? 1 : 0) << "\n";
            }
            if (subs.size() > 1) {
                std::vector<std::string> pieces;
                std::vector<std::string> uncovered;
                std::vector<std::string> seen_norm;
                std::vector<std::string> verify_ids;
                size_t covered_n = 0;
                for (size_t si = 0; si < subs.size(); ++si) {
                    double best_ov = -1, best_score = -1;
                    std::string best_sent, best_src;
                    for (auto& [di, ph] : pool) {
                        (void)ph;
                        std::string text = doc_answer(di);
                        if (text.empty()) continue;
                        std::string body = text.size() > 4000 ? text.substr(0, 4000) : text;
                        for (auto& sent : split_sentences_bounded(body, 40)) {
                            double ov = term_overlap(sub_terms[si], sent);
                            double sc = ov + 0.05 * (ph.hit.score / max_bm);
                            if (sc > best_score) { best_score = sc; best_ov = ov; best_sent = sent; best_src = "doc" + std::to_string(di); }
                        }
                        if (best_ov >= 0.99) break;
                    }
                    bool ok = best_ov >= 0.34;
                    if (!ok && is_task_prompt(subs[si])) {
                        std::string ps = plan_sentence_for(subs[si]);
                        if (!ps.empty()) { best_sent = ps.substr(0, ps.size() - (ps.back() == '.' ? 1 : 0)); best_src = "plan"; ok = term_overlap(sub_terms[si], best_sent) >= 0.34; }
                    }
                    tr << "synthesis sub" << si << " overlap=" << best_ov << " source=" << best_src
                       << " sentence=\"" << (best_sent.size() > 120 ? best_sent.substr(0, 120) : best_sent) << "\"\n";
                    if (ok) {
                        ++covered_n;
                        std::string norm = rt::canonical(best_sent);
                        if (std::find(seen_norm.begin(), seen_norm.end(), norm) == seen_norm.end()) {
                            seen_norm.push_back(norm);
                            std::string piece = rt::trim(best_sent);
                            if (piece.empty() || piece.back() != '.') piece += ".";
                            pieces.push_back(piece);
                            uint32_t sdoc = static_cast<uint32_t>(std::strtoul(best_src.c_str() + 3, nullptr, 10));
                            std::vector<double> psec = sec_of(1.0, best_ov, true, true);
                            verify_ids.push_back(add_chain(sdoc, psec, "synthesized evidence: " + piece));
                        }
                    } else uncovered.push_back(subs[si]);
                }
                size_t need_n = (subs.size() + 1) / 2;
                bool best_covers_all = best && best_covn == subs.size();
                if (!imperative_task && best_covers_all && best->coverage >= 0.99) {
                    // (covered below by synthesis dedupe anyway; prefer verbatim single doc)
                    thought("One passage (" + source_label(best->doc) + ") covers every sub-question, so I don't need to splice sources; I'll focus it on the relevant sentences.");
                    std::string out = focus_answer(best->ans, clean, clean_terms, opts.max_answer_chars);
                    if (out.size() > opts.max_answer_chars) out.resize(opts.max_answer_chars);
                    tr << "chosen doc=" << best->doc << " via=verified-single-multi confidence=" << best->conf << "\n";
                    const bool arith_ok = !arith.applicable || answers_contain_number(out, arith.computed);
                    auto sec = sec_of(best->coverage, best->ans_ov, best->type_ok, arith_ok);
                    std::string vid = add_chain(best->doc, sec, "multi-part answer from doc " +
                                                std::to_string(best->doc));
                    std::string fb = make_fallback(subs);
                    if (!finalize_or_reject(sec, "multi-part answer from " + source_label(best->doc),
                                            {vid}, "claim:multi-single", best->conf, fb))
                        return done(fb, "");
                    if (opts.creativity > 0) {
                        std::string like = analogy_aside(best->doc);
                        if (!like.empty()) out += like;
                    }
                    return done(out, std::string(str(docs[best->doc].kind)));
                }
                if (!imperative_task && covered_n >= need_n && covered_n > best_covn) {
                    thought("No single passage covers every part, but I verified evidence for " +
                            std::to_string(covered_n) + " of " + std::to_string(subs.size()) +
                            " sub-questions. I'll combine those verified sentences into one answer" +
                            (uncovered.empty() ? "." : " and explicitly flag the parts I could not verify."));
                    std::string out;
                    for (auto& p : pieces) { if (!out.empty()) out += " "; out += p; }
                    if (!uncovered.empty()) {
                        std::string miss;
                        for (auto& u : uncovered) { if (!miss.empty()) miss += "; "; miss += u; }
                        out += "\nI could not verify in the bank: " + miss +
                               ". Add it with `qwan-studio scrape \"" + (clean_terms.empty() ? subs[0] : clean_terms[0]) +
                               "\"`, then recompile.";
                    }
                    if (out.size() > opts.max_answer_chars) out.resize(opts.max_answer_chars);
                    tr << "synthesis covered=" << covered_n << "/" << subs.size() << " pieces=" << pieces.size() << "\n";
                    std::vector<double> csec = sec_of(static_cast<double>(covered_n) / subs.size(),
                                                      static_cast<double>(covered_n) / subs.size(), true, true);
                    std::string fb = make_fallback(uncovered.empty() ? subs : uncovered);
                    if (!finalize_or_reject(csec, "synthesized answer from " + std::to_string(pieces.size()) + " source(s)",
                                            verify_ids, "claim:synth", static_cast<double>(covered_n) / subs.size(), fb))
                        return done(fb, "");
                    std::string kt = best ? std::string(str(docs[best->doc].kind)) : std::string();
                    return done(out, kt);
                }
                if (task) {
                    thought("This is a multi-part build request, so a dependency-ordered plan is more useful than quoting passages.");
                    std::string reply = make_plan();
                    add_plan_proof(reply);
                    tr << "proof admitted kind=plan nodes=" << pc.nodes.size() << "\n";
                    if (!continuity) topic = original;
                    return done(reply, "");
                }
                tr << "fallback multi-part uncovered=" << uncovered.size() << "\n";
                thought("Even across all parts I could not verify enough evidence (" +
                        std::to_string(uncovered.size()) + " part(s) unverified), so I won't invent an answer.");
                const std::string fb = make_fallback(uncovered.empty() ? subs : uncovered);
                add_reject_proof("multi-part synthesis lacked verified evidence", fb);
                return done(fb, "");
            }

            // Single-part task prompt: symbolic plan (topo-sorted, with Verify).
            if (task || intent == "continuity") {
                thought("This is an actionable build task, so I'll turn it into concrete ordered work items and a verification checklist.");
                std::string reply = make_plan();
                add_plan_proof(reply);
                tr << "proof admitted kind=plan nodes=" << pc.nodes.size() << "\n";
                if (!continuity) topic = original;
                return done(reply, "");
            }

            tr << "fallback elapsed\n";
            thought("I exhausted retrieval and verification without a confident grounded match; I should be transparent about that.");
            const std::string fb = make_fallback(subs);
            add_reject_proof("retrieval exhausted without verified evidence", fb);
            return done(fb, "");
        }

        // 2. Retrieval over grounded QA/knowledge (legacy path, think=false).
        thought("I'll answer with direct retrieval: find the most relevant grounded passage for \"" +
                (clean.size() > 100 ? clean.substr(0, 97) + "..." : clean) + "\".");
        size_t qterms = 0;
        auto hits = retrieve(clean, std::max<size_t>(1, opts.retrieve_top_k), qterms);
        if (opts.reason_graph && has_graph) {
            ReasonStats rs;
            std::string trail;
            auto rhits = reason_retrieve(clean, opts, rs, trail);
            for (const auto& h : rhits) {
                auto it = std::find_if(hits.begin(), hits.end(),
                                       [&](const Hit& x) { return x.doc == h.doc; });
                if (it == hits.end()) hits.push_back(h);
                else if (h.score > it->score) *it = h;
            }
            std::sort(hits.begin(), hits.end(), [](const Hit& a, const Hit& b) {
                if (a.score != b.score) return a.score > b.score;
                return a.matched > b.matched;
            });
            if (hits.size() > opts.retrieve_top_k) hits.resize(opts.retrieve_top_k);
            if (!trail.empty()) tr << trail;
        }

        // Document-level anti-repetition: re-rank (ranking only) with a 0.85
        // penalty for documents recently emitted in this session. Scores are
        // never modified; if a seen document is still the only candidate above
        // the correctness threshold it is returned — repetition is correct
        // when there is only one valid answer. Content is never suppressed.
        if (!hits.empty()) {
            const uint64_t skey = v11::fnv1a64(state_path());
            std::stable_sort(hits.begin(), hits.end(),
                             [&](const Hit& a, const Hit& b) {
                const double pa = a.score * session_doc_penalty(skey, a.doc);
                const double pb = b.score * session_doc_penalty(skey, b.doc);
                if (pa != pb) return pa > pb;
                return a.matched > b.matched;
            });
        }
        const auto qws = rt::words(clean);
        size_t best_with_answer = SIZE_MAX;
        uint32_t best_matched = 0;
        for (const auto& h : hits) {
            const DocRec& d = docs[h.doc];
            if ((d.flags & kDocHasAnswer) == 0) continue;
            best_with_answer = h.doc;
            best_matched = h.matched;
            break;
        }
        tr << "terms=" << qterms << " candidates=" << hits.size();
        if (opts.creativity > 0)
            tr << " creative=1 depth=" << opts.max_hops << " beam=" << opts.beam_width;
        if (!hits.empty()) {
            tr << " top_score=" << hits[0].score << " top_matched=" << hits[0].matched
               << " top_kind=" << str(docs[hits[0].doc].kind)
               << " top_path=" << str(docs[hits[0].doc].path);
        }
        tr << "\n";

        if (!task && best_with_answer != SIZE_MAX && qterms > 0) {
            const uint32_t needed = static_cast<uint32_t>(std::max<size_t>(1, (qterms + 2) / 3));
            if (best_matched >= needed) {
                const DocRec& d = docs[best_with_answer];
                std::string out(str(d.answer));
                if (out.empty()) out = snippet(d, qws, opts.max_answer_chars);
                else out = focus_answer(out, clean, key_terms_of(clean), opts.max_answer_chars);
                if (out.size() > opts.max_answer_chars) out.resize(opts.max_answer_chars);
                if (!out.empty()) {
                    thought("The top passage " + source_label(best_with_answer) +
                            " matches enough query terms, so I'll answer from it.");
                    tr << "answer=retrieval doc=" << best_with_answer << "\n";
                    auto sec = sec_of(static_cast<double>(best_matched) / std::max<uint32_t>(1, qterms),
                                      term_overlap(key_terms_of(clean), out), true, true);
                    std::string vid = add_chain(best_with_answer, sec, "direct retrieval answer from doc " +
                                                std::to_string(best_with_answer));
                    std::string cid = add_claim(sec, "retrieval-grounded answer", {vid}, "claim:retrieval");
                    pc.confidence = static_cast<double>(best_matched) / std::max<uint32_t>(1, qterms);
                    proof_finalize(pc, true, false, cid, "");
                    if (pc.admitted) {
                        // Note the emitted document for document-level
                        // anti-repetition (in-memory, per session key).
                        session_doc_note(v11::fnv1a64(state_path()), best_with_answer);
                        tr << "proof admitted kind=retrieval nodes=" << pc.nodes.size()
                           << " energy=" << pc.consistency_energy << "\n";
                        if (opts.memory) {
                            topic = str(d.kind).empty() ? topic : std::string(str(d.kind));
                            history.emplace_back("user", clean);
                            history.emplace_back("assistant", out);
                            if (history.size() > 40) history.erase(history.begin(), history.begin() + 20);
                        }
                        if (opts.trace) trace = tr.str();
                        return commit_proof(out);
                    }
                    pc = ProofCertificate();
                    pc.goal = clean;
                    pc.consistency_threshold = opts.consistency_threshold;
                    pc.spectral_gap_threshold = opts.spectral_gap;
                }
            }
        }

        // 3. Symbolic task plan.
        if (task || intent == "continuity") {
            thought("The retrieval did not settle a factual answer, so for this task I'll use the symbolic planner.");
            auto goals = build_goal_plan(clean);
            std::ostringstream out;
            const std::string opener = pick_move("plan_opener", {});
            out << (opener.empty() ? "Plan first, then code. Sequence:" : opener) << "\n";
            size_t n = 0;
            for (const auto& g : goals) {
                if (g.id == "plan") continue;
                out << ++n << ". " << g.description << "\n";
            }
            if (n == 0) out << "1. Handle the request directly.\n";
            std::map<std::string, std::string> slots;
            slots["count"] = std::to_string(n);
            const std::string closer = pick_move("plan_closer", slots);
            if (!closer.empty()) {
                std::string c = closer;
                if (n == 1) {
                    size_t pos = 0;
                    while ((pos = c.find("1 steps", pos)) != std::string::npos) c.replace(pos, 7, "1 step");
                    pos = 0;
                    while ((pos = c.find(" steps", pos)) != std::string::npos) c.replace(pos, 6, " step");
                }
                out << c;
            } else {
                out << "Say \"go\" and I'll start at step one.";
            }

            // Evidence: show a couple of real declarations whose names match
            // the request's most distinctive words.
            std::vector<std::string> keys;
            for (const auto& w : qws) {
                if (w.size() >= 4 && !detail::stopword(w)) keys.push_back(w);
            }
            std::vector<std::string> evidence;
            size_t scanned = std::min<size_t>(symbol_count, 200000);
            for (size_t i = 0; i < scanned && evidence.size() < 3; ++i) {
                const auto toks = symbol_tokens(std::string(str(symbols[i].name)) + " " +
                                                std::string(str(docs[symbols[i].doc].path)));
                bool found = false;
                for (const auto& k : keys) {
                    for (const auto& t : toks) {
                        if (t == k || (k.size() >= 5 && t.compare(0, k.size(), k) == 0)) {
                            found = true;
                            break;
                        }
                    }
                    if (found) break;
                }
                if (found) {
                    std::string line = std::string(str(symbols[i].name)) + " — " + std::string(str(docs[symbols[i].doc].path));
                    if (std::find(evidence.begin(), evidence.end(), line) == evidence.end()) evidence.push_back(line);
                }
            }
            if (!evidence.empty()) {
                out << "\n";
                for (const auto& e : evidence) out << "  evidence: " << e << "\n";
            }

            double elapsed = std::chrono::duration<double>(
                std::chrono::steady_clock::now() - start).count();
            tr << "plan_goals=" << n << " elapsed_ms=" << (elapsed * 1000.0) << "\n";

            std::string reply = rt::trim(out.str());
            add_plan_proof(reply);
            if (pc.admitted) tr << "proof admitted kind=plan nodes=" << pc.nodes.size() << "\n";
            if (opts.memory) {
                if (!continuity) topic = original;
                history.emplace_back("user", clean);
                history.emplace_back("assistant", reply);
                if (history.size() > 40) history.erase(history.begin(), history.begin() + 20);
            }
            if (opts.trace) trace = tr.str();
            return commit_proof(reply);
        }

        // 4. Grounded fallback: no confident answer.
        thought("No retrieved passage clears the confidence threshold, so I'll say I don't know instead of guessing.");
        double elapsed = std::chrono::duration<double>(
            std::chrono::steady_clock::now() - start).count();
        tr << "fallback elapsed_ms=" << (elapsed * 1000.0) << "\n";
        {
            const std::string fb = "I don't have a confident answer for that in the compiled bank. "
                                   "Ask about code, math, or a build task.";
            add_reject_proof("no confident grounded answer in bank", fb);
        }
        if (opts.trace) trace = tr.str();
        return commit_proof(pc.claim);
    }

    std::string inspect() const {
        std::ostringstream out;
        out << "qbin: " << path << "\n";
        out << "version: " << (is_v11 ? "1.1" : "1.0") << "\n";
        out << "size: " << header.file_size << " bytes\n";
        out << "sections: " << header.section_count << "\n";
        out << "documents: " << doc_count << "\n";
        out << "postings: " << posting_count << "\n";
        out << "vocabulary: " << vocab_count << " terms\n";
        out << "patterns: " << pattern_count << "\n";
        out << "aliases: " << alias_count << "\n";
        out << "pins: " << pin_count << "\n";
        out << "symbols: " << symbol_count << "\n";
        if (has_graph) {
            out << "reasoning symbols: " << sym_count << "\n";
            out << "reasoning postings: " << sym_post_count << "\n";
            out << "reasoning edges: " << edge_count << "\n";
            out << "reasoning rules: " << rule_count << "\n";
            out << "reasoning templates: " << template_count << "\n";
            out << "intent seeds: " << intent_seed_count << "\n";
            out << "intent templates: " << intent_template_count << "\n";
            out << "answer types: " << intent_atype_count << "\n";
            out << "cue phrases: " << cue_count << "\n";
            out << "state rules: " << state_rule_count << "\n";
            out << "logic rules: " << logic_rule_count << "\n";
            out << "evidence links: " << evidence_link_count << "\n";
            out << "slot templates: " << slot_template_count << "\n";
            out << "chunks: " << chunk_meta_count << "\n";
            out << "gen vocab: " << gen_vocab_count << "\n";
            out << "gen ctx nodes: " << gen_ctx_count << "\n";
            out << "gen transitions: " << gen_trans_count << "\n";
            out << "gen ternary blocks: " << gen_ternary_count << "\n";
            out << "gen ternary w rows: " << gen_ternw_count << "\n";
            out << "gen ternary w blocks: " << gen_ternw_blocks_count << "\n";
            if (gen_tern_repeat_start != SIZE_MAX && gen_ternw_blocks &&
                gen_tern_repeat_start < gen_ternw_blocks_count) {
                out << "gen ternary repeat vector: yes ("
                    << (gen_ternw_blocks_count - gen_tern_repeat_start)
                    << " blocks)\n";
            }
            // Ternary layer summary: how densely the ternw block pool is used
            // vs. a fully dense layer (rows × ceil(vocab/16) blocks).
            {
                const unsigned long long rows = (unsigned long long)gen_ternw_count;
                const unsigned long long blocks = (unsigned long long)gen_ternw_blocks_count;
                const unsigned long long vocab = (unsigned long long)gen_vocab_count;
                const unsigned long long row_width = (vocab + 15) / 16;  // 16 codes/block
                if (rows > 0 && row_width > 0) {
                    const double density =
                        100.0 * (double)blocks / ((double)rows * (double)row_width);
                    unsigned long long repeat_blocks = 0;
                    if (gen_tern_repeat_start != SIZE_MAX &&
                        gen_tern_repeat_start < gen_ternw_blocks_count)
                        repeat_blocks = gen_ternw_blocks_count - gen_tern_repeat_start;
                    char dens[32];
                    std::snprintf(dens, sizeof(dens), "%.1f%%", density);
                    out << "ternary layer: density " << dens << " (" << blocks
                        << " blocks / " << rows << " rows × " << row_width
                        << " blocks/row), repeat vector blocks: " << repeat_blocks << "\n";
                }
            }
            out << "gen mtp rows: " << gen_mtp_count << "\n";
            out << "native kernels: " << native_meta_count << " (" << native_code_size << " bytes)\n";
            out << "native dispatch: " << (kernels.native() ? "on" : "fallback") << "\n";
        } else {
            out << "reasoning graph: absent (BM25 fallback)\n";
        }
        for (const auto& [id, e] : sections) {
            out << "  section " << id << ": off=" << e.offset << " size=" << e.size
                << " count=" << e.count << "\n";
        }
        return out.str();
    }
};

Model::Model() : impl_(new Impl()) {}
Model::~Model() = default;

std::unique_ptr<Model> Model::open(const std::string& path, std::string& error) {
    std::unique_ptr<Model> m(new Model());
    if (!m->impl_->load(path)) {
        error = m->impl_->error;
        return nullptr;
    }
    error.clear();
    return m;
}

std::string Model::ask(const std::string& prompt, const AskOptions& opts_in) {
    if (!impl_ || !impl_->map.base) return "";
    AskOptions opts = opts_in;
    // Env default so creativity is testable without CLI plumbing.
    // Env default so creativity/pushback are testable without CLI plumbing.
    if (opts.creativity == 0) {
        if (const char* env = std::getenv("QWAN_CREATIVITY")) {
            try {
                int v = std::stoi(env);
                if (v > 0) opts.creativity = std::min(v, 2);
            } catch (...) {}
        }
    }
    if (opts.pushback == 0) {
        if (const char* env = std::getenv("QWAN_PUSHBACK")) {
            try {
                int v = std::stoi(env);
                if (v > 0) opts.pushback = std::min(v, 2);
            } catch (...) {}
        }
    }
    if (opts.creativity > 0) {
        // Creative mode: deeper proof search + wider beam + lower rule-firing
        // threshold. Derivation-structure knobs only; verification/gates
        // unchanged, so every output stays certified or abstains honestly.
        opts.max_hops = std::min<size_t>(opts.max_hops * 2, 6);
        opts.beam_width = std::min<size_t>(opts.beam_width * 2, 16);
        opts.retrieve_top_k = std::min<size_t>(opts.retrieve_top_k * 2, 16);
        opts.consistency_threshold =
            std::max(0.4, opts.consistency_threshold - 0.1 * opts.creativity);
    }
    return impl_->answer(prompt, opts);
}

const std::string& Model::last_trace() const {
    static const std::string empty;
    return impl_ ? impl_->trace : empty;
}

const ProofCertificate& Model::last_proof() const {
    static const ProofCertificate empty;
    return impl_ ? impl_->proof : empty;
}

bool Model::verify_proof(const ProofCertificate& cert) const {
    if (!impl_) return false;
    if (cert.nodes.empty() || cert.root.empty()) return false;
    if (!cert.admitted && !cert.abstained) return false;
    // Quiver schema + reference checks.
    std::unordered_map<std::string, size_t> index;
    for (size_t i = 0; i < cert.nodes.size(); ++i) {
        const ProofNode& n = cert.nodes[i];
        if (n.id.empty() || !index.emplace(n.id, i).second) return false;
        if (!proof_edge_admissible(n.rel, n.src_type, n.dst_type)) return false;
        if (n.kind == "rule" || n.rule_id != 0xffffffffu) {
            if (n.rule_id == 0xffffffffu || n.rule_id >= impl_->rule_count) return false;
            // Re-evaluate the Datalog rule's conclusion/condition witness.
            const RuleRec& r = impl_->rules[n.rule_id];
            if (n.doc_id == 0xffffffffu || r.concl < impl_->doc_base ||
                r.concl - impl_->doc_base != n.doc_id) return false;
            if (r.cond_count == 0 || r.cond_off > impl_->rule_cond_count ||
                r.cond_count > impl_->rule_cond_count - r.cond_off) return false;
            for (uint32_t c = 0; c < r.cond_count; ++c) {
                const uint32_t sym = impl_->rule_cond[r.cond_off + c] & ~kRuleCondNegated;
                if (sym == 0 || sym >= impl_->sym_count) return false;
            }
            bool has_premise = false;
            for (const auto& pid : n.premises)
                if (cert.nodes[index[pid]].kind == "operator" ||
                    cert.nodes[index[pid]].kind == "evidence") has_premise = true;
            if (!has_premise) return false;
        }
        if (n.doc_id != 0xffffffffu && n.doc_id >= impl_->doc_count) return false;
        if (n.kind == "evidence" && n.doc_id == 0xffffffffu) return false;
    }
    // Premises must refer to existing nodes with no cycles, and every
    // node's why-provenance must match independent semiring recomputation.
    for (size_t i = 0; i < cert.nodes.size(); ++i) {
        for (const auto& pid : cert.nodes[i].premises) {
            auto it = index.find(pid);
            if (it == index.end()) return false;
            if (it->second == i) return false;
            // Enforce acyclic derivation: premises must be earlier nodes.
            if (it->second > i) return false;
        }
        const std::string recomputed = proof_node_prov(cert, i);
        if (recomputed != cert.nodes[i].provenance) return false;
    }
    // Sheaf consistency recomputation.
    const double energy = proof_compute_energy(cert);
    if (std::fabs(energy - cert.consistency_energy) > 1e-6) return false;
    auto rit = index.find(cert.root);
    if (rit == index.end()) return false;
    const ProofNode& root = cert.nodes[rit->second];
    const double gap = proof_spectral_gap(cert);
    if (std::fabs(gap - cert.spectral_gap_value) > 1e-6) return false;
    if (cert.admitted) {
        if (energy > cert.consistency_threshold) return false;
        if (gap < cert.spectral_gap_threshold) return false;
        if (root.kind != "claim" && root.kind != "plan" && root.kind != "arithmetic") return false;
        // Must have a goal node at the root of the quiver.
        bool has_goal = false;
        for (const auto& n : cert.nodes) if (n.kind == "goal" && n.rel == "goal") has_goal = true;
        if (!has_goal) return false;
    } else {
        if (root.kind != "reject") return false;
        if (cert.rejection.empty()) return false;
    }
    return true;
}

void Model::reset() {
    if (!impl_) return;
    impl_->topic.clear();
    impl_->history.clear();
    impl_->cursors.clear();
    impl_->trace.clear();
    std::remove(impl_->state_path().c_str());
}

const std::string& Model::topic() const {
    static const std::string empty;
    return impl_ ? impl_->topic : empty;
}

size_t Model::turns() const { return impl_ ? impl_->history.size() / 2 : 0; }
bool Model::good() const { return impl_ && impl_->map.base != nullptr; }
const std::string& Model::path() const {
    static const std::string empty;
    return impl_ ? impl_->path : empty;
}
uint64_t Model::doc_count() const { return impl_ ? impl_->doc_count : 0; }
uint64_t Model::posting_count() const { return impl_ ? impl_->posting_count : 0; }
uint64_t Model::file_size() const { return impl_ ? impl_->header.file_size : 0; }
uint64_t Model::sym_count() const { return impl_ ? impl_->sym_count : 0; }
uint64_t Model::edge_count() const { return impl_ ? impl_->edge_count : 0; }
uint64_t Model::rule_count() const { return impl_ ? impl_->rule_count : 0; }
std::string Model::inspect() const { return impl_ ? impl_->inspect() : std::string(); }

// Section id -> human-readable name for the section table. Unknown ids are
// reported by id only (and flagged in health.unknown_sections).
static const char* section_name(uint32_t id) {
    switch (id) {
        case 1:  return "Meta";
        case 2:  return "Strings";
        case 3:  return "Patterns";
        case 4:  return "Aliases";
        case 5:  return "Pins";
        case 6:  return "Docs";
        case 7:  return "Content";
        case 8:  return "Vocab";
        case 9:  return "Postings";
        case 10: return "DocLen";
        case 11: return "Symbols";
        case 12: return "Sym";
        case 13: return "SymSpan";
        case 14: return "Post";
        case 15: return "EdgeOff";
        case 16: return "Edge";
        case 17: return "Rule";
        case 18: return "RuleCond";
        case 20: return "StateRules";
        case 21: return "LogicRules";
        case 22: return "Evidence";
        case 24: return "NativeCode";
        case 25: return "NativeMeta";
        case 26: return "ChunkTable";
        case 27: return "GenVocab";
        case 28: return "CtxIndex";
        case 29: return "TransOff";
        case 30: return "TransData";
        case 31: return "TernaryOff";
        case 32: return "Ternary";
        case 33: return "Mtp";
        case 34: return "Hv";
        case 35: return "Rop";
        case 36: return "Intent";
        case 37: return "TypeSchema";
        case 38: return "Cues";
        case 39: return "TernWOff";
        case 40: return "TernW";
        case 41: return "TernRepeat";
        default: return nullptr;
    }
}
static bool section_known(uint32_t id) { return section_name(id) != nullptr; }

std::string Model::inspect_json() const {
    if (!impl_) return "{}";
    std::ostringstream out;
    out << "{";
    out << "\"documents\":" << impl_->doc_count;
    out << ",\"terms\":" << impl_->vocab_count;
    out << ",\"patterns\":" << impl_->pattern_count;
    out << ",\"symbols\":" << impl_->symbol_count;
    out << ",\"postings\":" << impl_->posting_count;
    out << ",\"edges\":" << impl_->edge_count;
    out << ",\"rules\":" << impl_->rule_count;
    out << ",\"types\":" << impl_->intent_atype_count;
    out << ",\"cues\":" << impl_->cue_count;
    // Ternary weight layer (learned at compile time from dataset statistics).
    size_t ternary_rows = impl_->gen_ternw_count;
    size_t ternary_blocks = impl_->gen_ternw_blocks_count;
    size_t repeat_blocks = 0;
    if (impl_->gen_tern_repeat_start != SIZE_MAX &&
        impl_->gen_tern_repeat_start < impl_->gen_ternw_blocks_count)
        repeat_blocks = impl_->gen_ternw_blocks_count - impl_->gen_tern_repeat_start;
    out << ",\"ternary_rows\":" << ternary_rows;
    out << ",\"ternary_blocks\":" << ternary_blocks;
    out << ",\"repeat_blocks\":" << repeat_blocks;
    // Section list (id/name/items/bytes/status).
    out << ",\"sections\":[";
    bool first = true;
    for (const auto& [id, e] : impl_->sections) {
        if (!first) out << ",";
        first = false;
        out << "{\"id\":" << id << ",\"name\":\"";
        if (const char* nm = section_name(id)) out << nm;
        else out << "section " << id;
        out << "\",\"items\":" << e.count
            << ",\"bytes\":" << e.size << ",\"status\":\"ok\"}";
    }
    out << "]";
    // Health.
    bool footer_ok = impl_->is_v11 ? true : impl_->map.size >= sizeof(QbinHeader);
    bool digest_ok = impl_->map.base != nullptr;
    out << ",\"health\":{\"footer_ok\":" << (footer_ok ? "true" : "false")
        << ",\"digest_ok\":" << (digest_ok ? "true" : "false")
        << ",\"unknown_sections\":[";
    first = true;
    for (const auto& [id, e] : impl_->sections) {
        if (!section_known(id)) {
            if (!first) out << ",";
            first = false;
            out << id;
        }
    }
    out << "]";
    out << ",\"warnings\":[";
    first = true;
    auto warn = [&](const char* code, const char* detail) {
        if (!first) out << ",";
        first = false;
        out << "{\"code\":\"" << code << "\",\"detail\":\"" << detail << "\"}";
    };
    if (!digest_ok) warn("BANK_LOAD_FAILED", impl_->error.c_str());
    warn("DOC_TABLE_INCOMPLETE", "sections 20-38 have no format-doc rows");
    out << "]}";
    out << "}";
    return out.str();
}

}  // namespace qwan

// ---------------------------------------------------------------------------
// C API
// ---------------------------------------------------------------------------

extern "C" {

void* qwan_open(const char* path) {
    if (!path) return nullptr;
    std::string err;
    auto m = qwan::Model::open(path, err);
    if (!m) return nullptr;
    return new std::unique_ptr<qwan::Model>(std::move(m));
}

char* qwan_ask(void* model, const char* prompt) {
    if (!model || !prompt) return nullptr;
    auto* holder = static_cast<std::unique_ptr<qwan::Model>*>(model);
    if (!*holder) return nullptr;
    std::string out = (*holder)->ask(prompt);
    char* buf = static_cast<char*>(std::malloc(out.size() + 1));
    if (!buf) return nullptr;
    std::memcpy(buf, out.c_str(), out.size() + 1);
    return buf;
}

void qwan_reset(void* model) {
    if (!model) return;
    auto* holder = static_cast<std::unique_ptr<qwan::Model>*>(model);
    if (*holder) (*holder)->reset();
}

void qwan_close(void* model) {
    if (!model) return;
    delete static_cast<std::unique_ptr<qwan::Model>*>(model);
}

void qwan_free(char* text) { std::free(text); }

const char* qwan_last_error(void* model) {
    (void)model;
    return "";
}

}  // extern "C"
