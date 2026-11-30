// ---------------------------------------------------------------------------
// qwan-studio compile — pack the dataset into one QWAN Binary (.qbin).
//
//   qwan-studio compile [--dataset DIR] [--out FILE] [--no-corpus] [--no-expanded]
//                [--no-dialogue] [--no-code] [--limit N] [--verbose]
//
// The compiler walks the dataset once, interns metadata strings, concatenates
// document content, builds a BM25 inverted index and a declaration/evidence
// index, then writes the sections described in include/qwan/qbin.hpp.
// ---------------------------------------------------------------------------

#include "qwan/qbin.hpp"
#include "qwan/qbin_codec.hpp"

#include <algorithm>
#include <atomic>
#include <cctype>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
#include <sys/stat.h>
#endif

namespace fs = std::filesystem;

namespace {

using qwan::AliasRec;
using qwan::DocRec;
using qwan::EdgeRec;
using qwan::MetaRec;
using qwan::PatternRec;
using qwan::PinRec;
using qwan::PostingRec;
using qwan::RuleRec;
using qwan::IntentSeedRec;
using qwan::TypeRec;
using qwan::CueRec;
using qwan::StrRef;
using qwan::SymPostRec;
using qwan::SymRec;
using qwan::SymSpanRec;
using qwan::SymbolRec;
using qwan::VocabRec;

namespace v11 = qwan::v1_1;

// x86_64 SysV machine-code kernels packed into NATIVE_CODE_BLOB. Each is tiny,
// self-contained, and hash-checked before execution; the runtime always keeps a
// C++17 fallback.
namespace kernels {

// uint64_t unpack4(uint64_t packed, uint32_t index):
//   eax = index; ecx = eax << 2; rax = packed >> cl; eax &= 0xF; ret
constexpr uint8_t kUnpack4[] = {
    0x89, 0xF0,             // mov eax, esi
    0xC1, 0xE0, 0x02,       // shl eax, 2
    0x89, 0xC1,             // mov ecx, eax
    0x48, 0x89, 0xF8,       // mov rax, rdi
    0x48, 0xD3, 0xE8,       // shr rax, cl
    0x83, 0xE0, 0x0F,       // and eax, 0xF
    0xC3,                   // ret
};

// int32_t beam_score(int32_t score, int32_t weight):
//   eax = weight; eax >>= 4; eax += score; ret
constexpr uint8_t kBeamScore[] = {
    0x89, 0xF0,             // mov eax, esi
    0xC1, 0xF8, 0x04,       // sar eax, 4
    0x01, 0xF8,             // add eax, edi
    0xC3,                   // ret
};

}  // namespace kernels

struct Options {
    fs::path dataset;
    fs::path out;
    bool corpus = true;
    bool expanded = true;
    bool dialogue = true;
    bool code = true;
    bool scraped = true;
    bool dedup = true;
    bool verbose = false;
    bool ternary_only = false;  // --ternary-only: refuse non-ternary weights
    bool incremental = false;   // --incremental: skip files unchanged since the
                                // last successful compile (compile_state.json)
    size_t limit = 0;
    int jobs = -1;  // -1: env QWAN_JOBS or hardware_concurrency; 0: all cores
};

struct Interner {
    std::unordered_map<std::string, uint32_t> ids;
    // Suffix sharing: strings that are the tail of an already-pooled string
    // reuse that region instead of appending a copy. Every consumer reads
    // pool strings as (offset, length) views, so a shared tail is ABI-safe.
    // Index: last-8-byte key -> (offset, length) candidates.
    std::unordered_map<std::string, std::vector<std::pair<uint32_t, uint32_t>>> tails;
    std::string pool;

    StrRef intern(std::string_view s) {
        if (s.empty()) return {};
        auto it = ids.find(std::string(s));
        if (it != ids.end()) return {it->second, static_cast<uint32_t>(s.size())};
        if (pool.size() + s.size() > 0xffffffffull) return {};
        uint32_t off = static_cast<uint32_t>(pool.size());
        if (s.size() >= 8) {
            auto tit = tails.find(std::string(s.substr(s.size() - 8)));
            if (tit != tails.end()) {
                for (const auto& [cand_off, cand_len] : tit->second) {
                    if (cand_len < s.size()) continue;
                    const uint32_t at = cand_off + cand_len - static_cast<uint32_t>(s.size());
                    if (std::memcmp(pool.data() + at, s.data(), s.size()) == 0) {
                        ids.emplace(std::string(s), at);
                        return {at, static_cast<uint32_t>(s.size())};
                    }
                }
            }
        }
        pool.append(s.data(), s.size());
        ids.emplace(std::string(s), off);
        if (s.size() >= 8)
            tails[std::string(s.substr(s.size() - 8))].emplace_back(
                off, static_cast<uint32_t>(s.size()));
        return {off, static_cast<uint32_t>(s.size())};
    }
};

struct DocBuild {
    StrRef path;
    StrRef kind;
    StrRef lang;
    StrRef source;
    StrRef meta;
    StrRef question;
    StrRef answer;
    uint64_t content_off = 0;
    uint64_t content_len = 0;
    uint32_t tokens = 0;
    uint32_t flags = 0;
    uint64_t hash = 0;              // normalized body hash for dedup / chunk table
    bool scan_symbols = false;
};

// One unit of ingestion discovered by a loader. Loaders only append these
// (deduped by path via seen_paths); a worker later reads/tokenizes the file
// into a StagedDoc, and the main thread merges staged docs in sorted order.
enum class WorkMode { kRaw, kJson, kExpanded, kTraceLine };

struct WorkItem {
    std::string display_path;       // stored path (may carry "#id" for lines)
    std::string sort_key;           // display_path + seq: deterministic order
    WorkMode mode = WorkMode::kRaw;
    fs::path file;                  // source file (unused for kTraceLine)
    size_t max_bytes = 0;           // 0 = unlimited
    std::string manifest_kind, manifest_lang, manifest_source;
    // Preset fields for kRaw / kTraceLine.
    std::string kind, lang, source, meta, question, answer;
    uint32_t flags = 0;
    bool scan_symbols = false;
    std::string inline_body;        // kTraceLine body (the jsonl line)
    std::string group;              // loader name, for per-source counts
};

// ---- rich C/C++ code-graph scanning ----------------------------------------

// One structured symbol extracted from a C/C++ document. Heuristic line-based
// scan, but structured: kind + name + line + optional parent (owning class) +
// optional target (include path / base class).
struct CodeSym {
    enum Kind : uint8_t { kFunction, kClass, kInclude };
    uint8_t kind = kFunction;
    std::string name;       // function/class name or include target
    uint32_t line = 0;
    std::string parent;     // owning class for member declarations
    std::string target;     // base class (kClass) / include target (kInclude)
};

inline bool cpp_lang(const std::string& lang) {
    return lang == "c" || lang == "cpp" || lang == "c++" ||
           lang == "h" || lang == "hpp";
}

inline bool identifier_start(char c) {
    return std::isalpha(static_cast<unsigned char>(c)) || c == '_';
}
inline bool identifier_char(char c) {
    return std::isalnum(static_cast<unsigned char>(c)) || c == '_';
}

// Reads an identifier starting at `i`; advances `i` past it.
std::string read_ident(const std::string& line, size_t& i) {
    if (i >= line.size() || !identifier_start(line[i])) return {};
    size_t start = i;
    while (i < line.size() && identifier_char(line[i])) ++i;
    return line.substr(start, i - start);
}

struct StagedDoc {
    bool ok = false;
    std::string skip_reason;        // "empty" / "oversize" when !ok
    std::string body;
    std::string kind, lang, source, meta, question, answer;
    uint32_t flags = 0;
    bool scan_symbols = false;
    std::vector<uint64_t> tokens;
    std::unordered_map<uint64_t, uint32_t> tf;  // counted in the worker
    std::vector<std::pair<std::string, uint32_t>> symbols;  // (name,line), worker-scanned
    std::vector<CodeSym> code_syms;  // structured C/C++ graph scan, worker-scanned
    uint64_t hash = 0;              // dedup hash over normalized body
};

struct Builder {
    Interner strings;
    std::vector<PatternRec> patterns;
    std::vector<AliasRec> aliases;
    std::vector<PinRec> pins;
    std::vector<DocBuild> docs;
    std::vector<MetaRec> meta;
    std::string content;
    std::unordered_map<uint64_t, std::vector<PostingRec>> postings;
    std::vector<SymbolRec> symbols;
    std::vector<std::vector<CodeSym>> doc_code_syms;  // parallel to docs
    std::unordered_set<std::string> seen_paths;
    uint64_t total_tokens = 0;

    // Sparse reasoning layer (built in write_qbin once vocab/doc ids are final).
    std::vector<SymRec> syms;
    std::vector<SymSpanRec> sym_spans;
    std::vector<SymPostRec> sym_posts;
    std::vector<uint32_t> edge_off;
    std::vector<EdgeRec> edges;
    std::vector<RuleRec> rules;
    std::vector<uint32_t> rule_cond;
    // Templates are intentionally absent: composition is neural/engine-side.
    // Bipolar VSA layer: symbol hypervectors + precomputed rule operators.
    std::vector<qwan::HvRec> sym_hv;
    std::vector<qwan::HvRec> rule_rop;

    // Intent-conditioned controller sections.
    std::vector<IntentSeedRec> intent_seeds;
    std::vector<TypeRec> type_schema;
    std::vector<CueRec> cues;

    // v1.1 state / logic / evidence / slots / native kernels / chunks.
    std::vector<v11::QbinStateRuleV1_1> state_rules;
    std::vector<v11::QbinLogicRuleV1_1> logic_rules;
    std::vector<v11::QbinEvidenceLink> evidence_links;
    std::vector<v11::QbinChunkMetaV1_1> chunks;
    std::vector<v11::QbinNativeKernelMeta> native_meta;
    std::vector<uint8_t> native_code;
    // Generative layer.
    std::vector<v11::GenVocabEntry> gen_vocab;
    std::vector<v11::GenCtxBucket> gen_ctx;
    std::vector<uint32_t> gen_trans_off;
    std::vector<v11::GenTransition> gen_trans;
    std::vector<uint32_t> gen_ternary_off;
    std::vector<v11::GenTernaryBlock16> gen_ternary;
    std::vector<v11::GenMtpEntry> gen_mtp;
    // Real ternary weight layer: per-node per-lane trits quantized from the
    // node's actual transition distribution, plus one global anti-repetition
    // weight vector learned from the repeat-streak training sequences.
    std::vector<uint32_t> gen_ternw_off;         // [node_count + 1] CSR
    std::vector<v11::GenTernWRow> gen_ternw;     // [node_count]
    std::vector<v11::GenTernaryBlock16> gen_ternw_data;
    std::vector<v11::GenTernaryBlock16> gen_tern_repeat;

    DocBuild& add_doc(const std::string& path, const std::string& kind,
                      const std::string& lang, const std::string& source,
                      const std::string& meta_text, const std::string& question,
                      const std::string& answer, const std::string& body,
                      uint32_t flags, bool scan_symbols) {
        DocBuild d;
        d.path = strings.intern(path);
        d.kind = strings.intern(kind);
        d.lang = strings.intern(lang);
        d.source = strings.intern(source);
        d.meta = strings.intern(meta_text);
        d.question = strings.intern(question);
        d.answer = strings.intern(answer);
        d.content_off = content.size();
        d.content_len = body.size();
        d.flags = flags;
        d.hash = v11::fnv1a64(body);
        d.scan_symbols = scan_symbols;
        content.append(body);

        std::string index_text;
        index_text.reserve(question.size() + answer.size() + meta_text.size() + 64);
        index_text += question;
        index_text += ' ';
        index_text += answer;
        index_text += ' ';
        index_text += path;
        index_text += ' ';
        index_text += meta_text;
        if (answer.empty()) index_text += body;

        std::vector<uint64_t> toks;
        qwan::detail::tokenize_hashed(index_text, toks);
        d.tokens = static_cast<uint32_t>(std::min<size_t>(toks.size(), 0xffffffffu));
        total_tokens += toks.size();

        const uint32_t doc_id = static_cast<uint32_t>(docs.size());
        std::unordered_map<uint64_t, uint32_t> tf;
        tf.reserve(toks.size() / 2 + 8);
        for (uint64_t h : toks) ++tf[h];
        for (const auto& [h, n] : tf) postings[h].push_back({doc_id, n});

        docs.push_back(d);
        return docs.back();
    }

    // Main-thread merge of one staged doc: intern, append, post, scan.
    void add_staged(const std::string& path, StagedDoc&& s) {
        DocBuild d;
        d.path = strings.intern(path);
        d.kind = strings.intern(s.kind);
        d.lang = strings.intern(s.lang);
        d.source = strings.intern(s.source);
        d.meta = strings.intern(s.meta);
        d.question = strings.intern(s.question);
        d.answer = strings.intern(s.answer);
        d.content_off = content.size();
        d.content_len = s.body.size();
        d.flags = s.flags;
        d.hash = s.hash;
        d.scan_symbols = s.scan_symbols;
        content.append(s.body);
        d.tokens = static_cast<uint32_t>(std::min<size_t>(s.tokens.size(), 0xffffffffu));
        total_tokens += s.tokens.size();
        const uint32_t doc_id = static_cast<uint32_t>(docs.size());
        for (const auto& [h, n] : s.tf) postings[h].push_back({doc_id, n});
        docs.push_back(d);
        for (const auto& [name, line] : s.symbols) {
            SymbolRec sr;
            sr.name = strings.intern(name);
            sr.doc = doc_id;
            sr.line = line;
            symbols.push_back(sr);
        }
        doc_code_syms.push_back(std::move(s.code_syms));
    }
};

std::string read_file(const fs::path& p, size_t max_bytes = 0) {
    std::ifstream f(p, std::ios::binary);
    if (!f) return {};
    f.seekg(0, std::ios::end);
    std::streamoff n = f.tellg();
    if (n < 0) return {};
    if (max_bytes && static_cast<uint64_t>(n) > max_bytes) n = static_cast<std::streamoff>(max_bytes);
    f.seekg(0, std::ios::beg);
    std::string out(static_cast<size_t>(n), '\0');
    f.read(out.data(), n);
    out.resize(static_cast<size_t>(f.gcount()));
    return out;
}

void append_utf8(std::string& out, uint32_t cp) {
    if (cp <= 0x7f) out.push_back(static_cast<char>(cp));
    else if (cp <= 0x7ff) {
        out.push_back(static_cast<char>(0xc0 | (cp >> 6)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    } else if (cp <= 0xffff) {
        out.push_back(static_cast<char>(0xe0 | (cp >> 12)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    } else {
        out.push_back(static_cast<char>(0xf0 | (cp >> 18)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3f)));
    }
}

// Reads the first "key": "value" pair starting at or after `from`.
std::string json_string(const std::string& text, const std::string& key, size_t from = 0) {
    const std::string pat = "\"" + key + "\"";
    size_t k = text.find(pat, from);
    if (k == std::string::npos) return {};
    size_t colon = text.find(':', k + pat.size());
    if (colon == std::string::npos) return {};
    size_t q = text.find('"', colon + 1);
    if (q == std::string::npos) return {};
    std::string out;
    for (size_t i = q + 1; i < text.size(); ++i) {
        char c = text[i];
        if (c == '"') break;
        if (c != '\\') { out.push_back(c); continue; }
        if (i + 1 >= text.size()) break;
        char esc = text[++i];
        switch (esc) {
            case 'n': out.push_back('\n'); break;
            case 't': out.push_back('\t'); break;
            case 'r': out.push_back('\r'); break;
            case 'b': out.push_back('\b'); break;
            case 'f': out.push_back('\f'); break;
            case 'u': {
                if (i + 4 < text.size()) {
                    uint32_t cp = 0;
                    bool ok = true;
                    for (int j = 1; j <= 4; ++j) {
                        char h = text[i + j];
                        cp <<= 4;
                        if (h >= '0' && h <= '9') cp |= static_cast<uint32_t>(h - '0');
                        else if (h >= 'a' && h <= 'f') cp |= static_cast<uint32_t>(h - 'a' + 10);
                        else if (h >= 'A' && h <= 'F') cp |= static_cast<uint32_t>(h - 'A' + 10);
                        else { ok = false; break; }
                    }
                    if (ok) { append_utf8(out, cp); i += 4; }
                }
                break;
            }
            default: out.push_back(esc); break;
        }
    }
    return out;
}

// Finds the '}' matching the '{' at `open`, string-aware.
size_t matching_brace(const std::string& text, size_t open, char a = '{', char b = '}') {
    int depth = 0;
    bool in_string = false, escaped = false;
    for (size_t i = open; i < text.size(); ++i) {
        char c = text[i];
        if (in_string) {
            if (escaped) escaped = false;
            else if (c == '\\') escaped = true;
            else if (c == '"') in_string = false;
            continue;
        }
        if (c == '"') { in_string = true; continue; }
        if (c == a) ++depth;
        else if (c == b && --depth == 0) return i;
    }
    return std::string::npos;
}

// Extracts role/content pairs from a "messages": [...] array.
std::vector<std::pair<std::string, std::string>> json_messages(const std::string& text) {
    std::vector<std::pair<std::string, std::string>> out;
    size_t mk = text.find("\"messages\"");
    if (mk == std::string::npos) return out;
    size_t arr = text.find('[', mk);
    if (arr == std::string::npos) return out;
    size_t pos = arr + 1;
    while (pos < text.size()) {
        size_t obj = text.find('{', pos);
        if (obj == std::string::npos) break;
        size_t end = matching_brace(text, obj);
        if (end == std::string::npos) break;
        std::string body = text.substr(obj, end - obj + 1);
        std::string role = json_string(body, "role");
        std::string content = json_string(body, "content");
        if (!role.empty() || !content.empty()) out.emplace_back(role, content);
        pos = end + 1;
        size_t next = text.find_first_not_of(" \t\r\n,", pos);
        if (next == std::string::npos || text[next] == ']') break;
        pos = next;
    }
    return out;
}

std::string json_first_answer(const std::string& text) {
    size_t k = text.find("\"answers\"");
    if (k == std::string::npos) return {};
    size_t arr = text.find('[', k);
    if (arr == std::string::npos) return {};
    size_t close = text.find(']', arr);
    if (close == std::string::npos) return {};
    std::string body = text.substr(arr, close - arr + 1);
    std::string t = json_string(body, "text");
    if (!t.empty()) return t;
    // array-of-strings form
    size_t q = body.find('"');
    if (q != std::string::npos) {
        size_t e = body.find('"', q + 1);
        if (e != std::string::npos) return body.substr(q + 1, e - q - 1);
    }
    return {};
}

std::string kind_from_path(const std::string& path) {
    if (path.find("/reasoning/dialogue/") != std::string::npos) return "reasoning";
    if (path.find("/data/dialogue/conversations/") != std::string::npos) return "conversation";
    if (path.find("/expanded/design_thinking/") != std::string::npos) return "design_thinking";
    if (path.find("/expanded/thinking/") != std::string::npos) return "thinking";
    if (path.find("/expanded/insights/") != std::string::npos) return "insights";
    if (path.find("/expanded/questions/") != std::string::npos) return "question";
    if (path.find("/reasoning/expanded/") != std::string::npos) return "reasoning";
    // Legacy layout fallbacks.
    if (path.find("/dialogue/reasoning/") != std::string::npos) return "reasoning";
    if (path.find("/dialogue/conversations/") != std::string::npos) return "conversation";
    if (path.find("/expanded/reasoning/") != std::string::npos) return "reasoning";
    if (path.find("/expanded/thinking/") != std::string::npos) return "thinking";
    if (path.find("/expanded/insights/") != std::string::npos) return "insights";
    if (path.find("/expanded/questions/") != std::string::npos) return "question";
    if (path.find("/expanded/design_thinking/") != std::string::npos) return "design_thinking";
    return "document";
}

// Manifest paths are stored relative to the dataset root (e.g.
// "data/corpus/c/libgit2/..."). Older manifests used a "dataset/" prefix or
// were relative to their old section root, so accept those too.
fs::path resolve_manifest_path(const fs::path& dataset, const std::string& rel) {
    std::string cleaned = rel;
    if (cleaned.rfind("dataset/", 0) == 0) cleaned = cleaned.substr(8);
    fs::path direct = dataset / cleaned;
    if (fs::exists(direct)) return direct;
    fs::path legacy = dataset / rel;
    if (fs::exists(legacy)) return legacy;
    fs::path parent = dataset.parent_path() / rel;
    if (fs::exists(parent)) return parent;
    return direct;
}

bool is_code_lang(const std::string& lang) {
    static const std::unordered_set<std::string> code = {
        "c", "cpp", "c++", "h", "hpp", "java", "javascript", "js", "typescript",
        "ts", "tsx", "jsx", "go", "rust", "rs", "python", "py", "css", "html"};
    return code.count(lang) > 0;
}

// Pure symbol-name scan (no interning): runs in workers.
std::vector<std::pair<std::string, uint32_t>> extract_symbol_names(const std::string& body) {
    static const char* prefixes[] = {
        "def ", "class ", "function ", "func ", "fn ", "struct ", "interface ",
        "type ", "const ", "export function ", "async def ", "public ", "impl ",
        "namespace ", "module ", "enum ", "trait ", "union "};
    std::vector<std::pair<std::string, uint32_t>> out;
    size_t line_no = 0;
    size_t pos = 0;
    while (pos <= body.size() && out.size() < 96) {
        size_t end = body.find('\n', pos);
        std::string_view line(body.data() + pos, (end == std::string::npos ? body.size() : end) - pos);
        ++line_no;
        for (const char* prefix : prefixes) {
            size_t at = line.find(prefix);
            if (at == std::string_view::npos) continue;
            size_t i = at + std::strlen(prefix);
            while (i < line.size() && (line[i] == ' ' || line[i] == '\t')) ++i;
            std::string name;
            while (i < line.size()) {
                unsigned char c = static_cast<unsigned char>(line[i]);
                if (!(std::isalnum(c) || c == '_' || c == ':' || c == '-' || c == '<')) break;
                if (c == '<') break;
                name.push_back(static_cast<char>(c));
                ++i;
            }
            if (name.size() >= 2) out.emplace_back(std::move(name), static_cast<uint32_t>(line_no));
            break;
        }
        if (end == std::string::npos) break;
        pos = end + 1;
    }
    return out;
}

// ---- rich C/C++ code-graph scanning ----------------------------------------


// Rich C/C++ symbol scan: function definitions, class/struct/namespace names
// with base classes, #include targets, and member function declarations.
// Keeps the global cap at 96 symbols per doc like the generic scanner.
std::vector<CodeSym> extract_cpp_symbols(const std::string& body) {
    std::vector<CodeSym> out;
    std::string cur_class;  // innermost "class Foo {" seen (heuristic scope)
    size_t line_no = 0;
    size_t pos = 0;
    while (pos <= body.size() && out.size() < 96) {
        size_t end = body.find('\n', pos);
        std::string line(body.data() + pos,
                         (end == std::string::npos ? body.size() : end) - pos);
        ++line_no;
        pos = (end == std::string::npos) ? body.size() + 1 : end + 1;

        // Strip line comments (naive; quotes are rare on declaration lines).
        if (size_t cm = line.find("//"); cm != std::string::npos) line.resize(cm);

        size_t i = line.find_first_not_of(" \t");
        if (i == std::string::npos) continue;

        // #include targets.
        if (line[i] == '#') {
            size_t j = i + 1;
            while (j < line.size() && (line[j] == ' ' || line[j] == '\t')) ++j;
            if (line.compare(j, 7, "include") == 0) {
                j += 7;
                while (j < line.size() && (line[j] == ' ' || line[j] == '\t')) ++j;
                if (j < line.size() && (line[j] == '"' || line[j] == '<')) {
                    char close = line[j] == '"' ? '"' : '>';
                    size_t s = ++j;
                    while (j < line.size() && line[j] != close) ++j;
                    if (j > s) {
                        CodeSym cs;
                        cs.kind = CodeSym::kInclude;
                        cs.name = line.substr(s, j - s);
                        cs.line = static_cast<uint32_t>(line_no);
                        out.push_back(std::move(cs));
                    }
                }
            }
            continue;
        }

        // Skip preprocessor noise and access specifiers.
        if (line[i] == '#' || line.compare(i, 6, "public") == 0 ||
            line.compare(i, 7, "private") == 0 ||
            line.compare(i, 9, "protected") == 0)
            continue;

        // Class / struct / namespace openings: "class Foo : public Bar {".
        {
            const char* kw = nullptr;
            static const char* words[] = {"class", "struct", "namespace"};
            for (const char* w : words) {
                if (line.compare(i, std::strlen(w), w) == 0 &&
                    !identifier_char(line[i + std::strlen(w)])) {
                    kw = w;
                    break;
                }
            }
            if (kw) {
                size_t j = i + std::strlen(kw);
                while (j < line.size() && (line[j] == ' ' || line[j] == '\t')) ++j;
                std::string name = read_ident(line, j);
                // Skip forward declarations and uses ("struct Foo;" declares too).
                if (name.size() >= 2) {
                    CodeSym cs;
                    cs.kind = CodeSym::kClass;
                    cs.name = name;
                    cs.parent = cur_class;
                    cs.line = static_cast<uint32_t>(line_no);
                    // Base-class list: up to '{' on the same line.
                    size_t brace = line.find('{', j);
                    if (brace != std::string::npos && std::strcmp(kw, "namespace") != 0) {
                        std::string bases = line.substr(j, brace - j);
                        if (bases.find(':') != std::string::npos) {
                            size_t b = 0;
                            while (b < bases.size()) {
                                while (b < bases.size() &&
                                       !(identifier_start(bases[b]) || bases[b] == ':'))
                                    ++b;
                                bool virt = false;
                                if (bases.compare(b, 6, "public") == 0 ||
                                    bases.compare(b, 7, "private") == 0 ||
                                    bases.compare(b, 9, "protected") == 0 ||
                                    bases.compare(b, 6, "virtual") == 0) {
                                    virt = true;
                                    while (b < bases.size() && identifier_char(bases[b])) ++b;
                                    while (b < bases.size() &&
                                           (bases[b] == ' ' || bases[b] == '\t'))
                                        ++b;
                                }
                                std::string base = read_ident(bases, b);
                                if (base.size() >= 2) cs.target = base;
                                break;  // first base only (keep it simple)
                            }
                        }
                    }
                    const bool has_brace = line.find('{', j) != std::string::npos;
                    if (has_brace) cur_class = name;  // heuristic scope tracking
                    out.push_back(std::move(cs));
                    continue;
                }
            }
        }

        // Function definitions and member declarations. Heuristic: a line
        // containing '(' whose last non-space char is '{' or ')' or ';' —
        // with an identifier directly before '(' and a return-type-ish token
        // before the identifier. Member declarations inherit cur_class.
        size_t paren = line.find('(', i);
        if (paren == std::string::npos || paren == i) continue;
        // Reject control keywords.
        static const char* ctrl[] = {"if", "for", "while", "switch", "return",
                                     "catch", "sizeof", "else"};
        bool is_ctrl = false;
        for (const char* c : ctrl) {
            size_t len = std::strlen(c);
            if (line.compare(i, len, c) == 0 && line[paren] == '(' &&
                line.find_first_not_of(" \t", i + len) == paren)
                is_ctrl = true;
        }
        if (is_ctrl) continue;
        // Identifier immediately before '('.
        size_t e = paren;
        while (e > i && (line[e - 1] == ' ' || line[e - 1] == '\t')) --e;
        size_t name_end = e;
        while (e > i && identifier_char(line[e - 1])) --e;
        if (e == name_end || e == i) continue;  // no name or no return type
        std::string name = line.substr(e, name_end - e);
        if (name.size() < 2) continue;
        // Reject operator overloads / lambdas / macros.
        if (name == "operator" || name == "lambda" ||
            name[0] == '_' && name.size() <= 3) continue;
        size_t ret = i;
        while (ret < e && (line[ret] == ' ' || line[ret] == '\t')) ++ret;
        if (ret == e) continue;  // needs a return type token
        size_t brace = line.find('{', paren);
        size_t semi = line.find(';', paren);
        const bool definition = brace != std::string::npos &&
                                (semi == std::string::npos || brace < semi);
        const bool declaration = semi != std::string::npos;
        if (!definition && !declaration) continue;
        CodeSym cs;
        cs.kind = CodeSym::kFunction;
        cs.name = name;
        cs.parent = cur_class;
        cs.line = static_cast<uint32_t>(line_no);
        out.push_back(std::move(cs));
    }
    return out;
}

// Pure extraction from a JSON body (no Builder): used by workers.
struct JsonFields {
    std::string kind, lang, source, meta, question, answer;
    uint32_t flags = 0;
    bool scan_symbols = false;
};

JsonFields extract_json_fields(const std::string& path, const std::string& body,
                               const std::string& manifest_kind,
                               const std::string& manifest_lang,
                               const std::string& manifest_source) {
    JsonFields f;
    f.kind = json_string(body, "kind");
    if (f.kind.empty()) f.kind = manifest_kind.empty() ? kind_from_path(path) : manifest_kind;
    f.source = json_string(body, "source");
    if (f.source.empty()) f.source = manifest_source;
    f.lang = manifest_lang;
    if (f.lang.empty()) f.lang = json_string(body, "language");
    f.meta = json_string(body, "category");
    if (f.meta.empty()) f.meta = json_string(body, "subject");
    const std::string title = json_string(body, "title");

    auto msgs = json_messages(body);
    for (const auto& [role, content] : msgs) {
        if (role == "user" && f.question.empty()) f.question = content;
        if (role == "assistant" && f.answer.empty()) f.answer = content;
    }
    if (f.question.empty()) f.question = json_string(body, "question");
    if (f.question.empty()) f.question = title;
    if (f.answer.empty()) f.answer = json_first_answer(body);
    if (f.answer.empty()) f.answer = json_string(body, "final_answer");
    if (f.answer.empty() && f.kind == "question") f.answer = json_string(body, "context");
    if (f.answer.empty() && f.kind == "insights") f.answer = json_string(body, "insight");

    if (!f.answer.empty()) f.flags |= qwan::kDocHasAnswer;
    if (f.kind.find("reason") != std::string::npos || f.kind == "thinking" ||
        f.kind == "insights" || f.kind == "question" || f.kind == "design_thinking") {
        f.flags |= qwan::kDocIsReasoning;
    }
    f.scan_symbols = is_code_lang(f.lang);
    return f;
}

// FNV-1a over the whitespace-collapsed, lowercased body, length-mixed and
// put through a splitmix64 finalizer to spread low-entropy inputs.
uint64_t dedup_hash(const std::string& body) {
    uint64_t h = 1469598103934665603ull;
    uint64_t norm_len = 0;
    bool pending_ws = false;  // emitted only before a non-ws char (trims ends)
    auto emit = [&](uint64_t v) { h ^= v; h *= 1099511628211ull; ++norm_len; };
    for (char ch : body) {
        unsigned char c = static_cast<unsigned char>(ch);
        if (std::isspace(c)) { pending_ws = true; continue; }
        if (pending_ws && norm_len > 0) emit(uint64_t{' '});
        pending_ws = false;
        emit(static_cast<uint64_t>(std::tolower(c)));
    }
    h ^= norm_len + 0x9e3779b97f4a7c15ull + (h << 6) + (h >> 2);
    h ^= h >> 30; h *= 0xbf58476d1ce4e5b9ull;
    h ^= h >> 27; h *= 0x94d049bb133111ebull;
    h ^= h >> 31;
    return h;
}

constexpr size_t kMaxBodyBytes = 32u << 20;

// Worker-side staging: read + extract + tokenize one item (thread-safe).
StagedDoc stage_work(const WorkItem& w) {
    StagedDoc s;
    if (w.mode == WorkMode::kTraceLine) {
        s.body = w.inline_body;
        s.kind = w.kind; s.lang = w.lang; s.source = w.source;
        s.meta = w.meta; s.question = w.question; s.answer = w.answer;
        s.flags = w.flags; s.scan_symbols = w.scan_symbols;
    } else {
        s.body = read_file(w.file, w.max_bytes);
        if (w.mode == WorkMode::kJson) {
            JsonFields f = extract_json_fields(w.display_path, s.body,
                                               w.manifest_kind, w.manifest_lang, w.manifest_source);
            s.kind = f.kind; s.lang = f.lang; s.source = f.source; s.meta = f.meta;
            s.question = f.question; s.answer = f.answer;
            s.flags = f.flags; s.scan_symbols = f.scan_symbols;
        } else if (w.mode == WorkMode::kExpanded) {
            if (!s.body.empty() && s.body[0] == '{' &&
                (s.body.find("\"messages\"") != std::string::npos ||
                 s.body.find("\"question\"") != std::string::npos)) {
                JsonFields f = extract_json_fields(w.display_path, s.body,
                                                   w.manifest_kind, w.manifest_lang, w.manifest_source);
                s.kind = f.kind; s.lang = f.lang; s.source = f.source; s.meta = f.meta;
                s.question = f.question; s.answer = f.answer;
                s.flags = f.flags; s.scan_symbols = f.scan_symbols;
            } else {
                s.kind = w.manifest_kind.empty() ? "document" : w.manifest_kind;
                s.lang = w.manifest_lang.empty() ? w.file.extension().string() : w.manifest_lang;
                s.source = w.manifest_source;
                s.flags = is_code_lang(s.lang) ? static_cast<uint32_t>(qwan::kDocIsCode) : 0u;
                s.scan_symbols = is_code_lang(s.lang);
            }
        } else {  // kRaw: preset fields
            s.kind = w.kind; s.lang = w.lang; s.source = w.source;
            s.meta = w.meta; s.flags = w.flags; s.scan_symbols = w.scan_symbols;
        }
    }
    if (s.body.empty()) { s.skip_reason = "empty body"; return s; }
    if (s.body.size() > kMaxBodyBytes) { s.skip_reason = "body exceeds 32MiB"; return s; }
    std::string index_text;
    index_text.reserve(s.question.size() + s.answer.size() + s.meta.size() + 64);
    index_text += s.question;
    index_text += ' ';
    index_text += s.answer;
    index_text += ' ';
    index_text += w.display_path;
    index_text += ' ';
    index_text += s.meta;
    if (s.answer.empty()) index_text += s.body;
    qwan::detail::tokenize_hashed(index_text, s.tokens);
    s.tf.reserve(s.tokens.size() / 2 + 8);
    for (uint64_t h : s.tokens) ++s.tf[h];
    if (s.scan_symbols) {
        s.symbols = extract_symbol_names(s.body);
        if (cpp_lang(s.lang)) s.code_syms = extract_cpp_symbols(s.body);
    }
    s.hash = dedup_hash(s.body);
    s.ok = true;
    return s;
}

void add_jsonl_patterns(Builder& b, const fs::path& file) {
    std::ifstream f(file);
    if (!f) return;
    std::string line;
    while (std::getline(f, line)) {
        if (line.find_first_not_of(" \t\r\n") == std::string::npos) continue;
        const std::string id = json_string(line, "id");
        const std::string intent = json_string(line, "intent");
        const std::string text = json_string(line, "text");
        if (id.empty() || intent.empty() || text.empty()) continue;
        PatternRec p;
        p.intent = b.strings.intern(intent);
        p.act = b.strings.intern(json_string(line, "act"));
        p.move = b.strings.intern(json_string(line, "move"));
        p.reg = b.strings.intern(json_string(line, "register"));
        p.text = b.strings.intern(text);
        b.patterns.push_back(p);
    }
}

void add_aliases(Builder& b, const fs::path& file) {
    std::ifstream f(file);
    if (!f) return;
    std::string line;
    while (std::getline(f, line)) {
        if (line.find_first_not_of(" \t\r\n") == std::string::npos) continue;
        const std::string canon = json_string(line, "canon");
        const std::string intent = json_string(line, "intent");
        if (canon.empty() || intent.empty()) continue;
        AliasRec a;
        a.alias = b.strings.intern(canon);
        a.intent = b.strings.intern(intent);
        b.aliases.push_back(a);
    }
}

void add_pins(Builder& b, const fs::path& file) {
    std::string text = read_file(file);
    if (text.empty()) return;
    // The engine's PINS format is {"domain": {"policy": "...", "deny": [...]}}.
    // Emit one constraint per top-level policy object we can identify.
    static const char* domains[] = {"security", "typing", "safety"};
    for (const char* domain : domains) {
        const std::string key = std::string("\"") + domain + "\"";
        size_t k = text.find(key);
        if (k == std::string::npos) continue;
        size_t obj = text.find('{', k);
        if (obj == std::string::npos) continue;
        size_t end = matching_brace(text, obj);
        if (end == std::string::npos) continue;
        std::string body = text.substr(obj, end - obj + 1);
        std::string policy = json_string(body, "policy");
        if (policy.empty()) policy = body.find("\"strict\"") != std::string::npos ? "strict" : "enforced";
        PinRec p;
        p.id = b.strings.intern(std::string("pin-") + domain);
        p.domain = b.strings.intern(domain);
        p.rule = b.strings.intern(body);
        p.weight = 1.0f;
        p.hard = 1;
        (void)policy;
        b.pins.push_back(p);
    }
}

void add_meta(Builder& b, const std::string& k, const std::string& v) {
    MetaRec m;
    m.key = b.strings.intern(k);
    m.value = b.strings.intern(v);
    b.meta.push_back(m);
}

// ---- Work-list collectors (discovery only; no reading/tokenizing) ----
// seen_paths dedup (by file path; trace lines by file#id path) happens here,
// in deterministic discovery order; `limit` caps discovered items per loader
// group (matching the previous per-loader caps, modulo unreadable/empty
// files which are now only known during staging).

// Incremental-compile state: path -> last-ingested mtime in ns. Files whose
// mtime is unchanged since the last successful compile are skipped entirely
// (their docs stay out of the builder; a full compile resets the map).
static fs::path g_inc_state_path;
static bool g_incremental = false;
static std::unordered_map<std::string, long long> g_inc_seen;
static std::unordered_map<std::string, long long> g_inc_now;

void inc_load_state() {
    std::ifstream f(g_inc_state_path);
    if (!f) return;
    std::string line;
    while (std::getline(f, line)) {
        // minimal format: "<mtime-ns> <path>" (path is last)
        const size_t sp = line.find(' ');
        if (sp == std::string::npos) continue;
        try { g_inc_seen[line.substr(sp + 1)] = std::stoll(line.substr(0, sp)); }
        catch (...) {}
    }
}

void inc_save_state() {
    fs::create_directories(g_inc_state_path.parent_path());
    std::ofstream f(g_inc_state_path, std::ios::trunc);
    if (!f) return;
    size_t n = 0;
    for (const auto& [path, mt] : g_inc_now) {
        f << mt << ' ' << path << '\n';
        if (++n >= 50000) break;
    }
    for (const auto& [path, mt] : g_inc_seen) {
        if (n >= 50000) break;
        if (g_inc_now.count(path)) continue;
        f << mt << ' ' << path << '\n';
        ++n;
    }
}

void push_work(std::vector<WorkItem>& work, WorkItem&& w) {
    if (!w.file.empty()) {
        std::error_code mec;
        const auto t = fs::last_write_time(w.file, mec);
        long long mt = mec ? -1 : static_cast<long long>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                t.time_since_epoch()).count());
        const std::string key = w.file.string();
        g_inc_now[key] = mt;
        if (g_incremental) {
            auto it = g_inc_seen.find(key);
            if (it != g_inc_seen.end() && it->second == mt) return;  // unchanged
        }
    }
    w.sort_key = w.display_path;
    work.push_back(std::move(w));
}

void collect_corpus(std::vector<WorkItem>& work, std::unordered_set<std::string>& seen,
                    const fs::path& dataset, size_t limit) {
    fs::path manifest = dataset / "metadata" / "manifests" / "corpus.jsonl";
    if (!fs::exists(manifest)) manifest = dataset / "CORPUS.jsonl";
    std::ifstream f(manifest);
    if (!f) {
        std::cerr << "qwan-studio compile: warning: missing " << manifest << "\n";
        return;
    }
    std::string line;
    size_t added = 0;
    while (std::getline(f, line)) {
        if (limit && added >= limit) break;
        const std::string rel = json_string(line, "path");
        const std::string lang = json_string(line, "language");
        const std::string source = json_string(line, "source");
        if (rel.empty()) continue;
        fs::path p = resolve_manifest_path(dataset, rel);
        if (!fs::exists(p) || !fs::is_regular_file(p)) continue;
        if (!seen.insert(p.string()).second) continue;
        WorkItem w;
        w.display_path = p.string();
        w.mode = WorkMode::kRaw;
        w.file = p;
        w.kind = "code";
        w.lang = lang;
        w.source = source;
        w.flags = qwan::kDocIsCode | qwan::kDocIsCorpus;
        w.scan_symbols = is_code_lang(lang);
        w.group = "corpus";
        push_work(work, std::move(w));
        ++added;
    }
}

void collect_expanded_manifest(std::vector<WorkItem>& work,
                               std::unordered_set<std::string>& seen,
                               const fs::path& dataset, const fs::path& manifest,
                               size_t limit, size_t& added) {
    std::ifstream f(manifest);
    if (!f) return;
    std::string line;
    while (std::getline(f, line)) {
        if (limit && added >= limit) break;
        const std::string rel = json_string(line, "path");
        const std::string kind = json_string(line, "kind");
        const std::string lang = json_string(line, "language");
        const std::string source = json_string(line, "source");
        if (rel.empty()) continue;
        fs::path p = resolve_manifest_path(dataset, rel);
        if (!fs::exists(p) || !fs::is_regular_file(p)) continue;
        if (!seen.insert(p.string()).second) continue;
        WorkItem w;
        w.display_path = p.string();
        w.mode = WorkMode::kExpanded;
        w.file = p;
        w.manifest_kind = kind;
        w.manifest_lang = lang;
        w.manifest_source = source;
        w.group = "expanded";
        push_work(work, std::move(w));
        ++added;
    }
}

void collect_expanded(std::vector<WorkItem>& work, std::unordered_set<std::string>& seen,
                      const fs::path& dataset, size_t limit) {
    size_t added = 0;
    fs::path dir = dataset / "metadata" / "manifests";
    bool found = false;
    for (const char* name : {"data-expanded.jsonl", "reasoning-expanded.jsonl"}) {
        fs::path manifest = dir / name;
        if (fs::exists(manifest)) {
            found = true;
            collect_expanded_manifest(work, seen, dataset, manifest, limit, added);
        }
    }
    if (!found) {
        fs::path legacy = dataset / "expanded" / "manifest.jsonl";
        if (fs::exists(legacy)) collect_expanded_manifest(work, seen, dataset, legacy, limit, added);
        else std::cerr << "qwan-studio compile: warning: missing expanded manifests\n";
    }
}

void collect_dialogue(std::vector<WorkItem>& work, std::unordered_set<std::string>& seen,
                      const fs::path& dataset, size_t limit) {
    size_t added = 0;
    std::vector<fs::path> dirs = {
        dataset / "reasoning" / "dialogue" / "reasoning",
        dataset / "data" / "dialogue" / "conversations",
    };
    if (!fs::exists(dirs[0]) && !fs::exists(dirs[1])) {
        dirs = {dataset / "dialogue" / "reasoning", dataset / "dialogue" / "conversations"};
    }
    for (const auto& dir : dirs) {
        if (!fs::exists(dir)) continue;
        for (const auto& entry : fs::directory_iterator(dir)) {
            if (limit && added >= limit) break;
            if (!entry.is_regular_file() || entry.path().extension() != ".json") continue;
            if (!seen.insert(entry.path().string()).second) continue;
            WorkItem w;
            w.display_path = entry.path().string();
            w.mode = WorkMode::kJson;
            w.file = entry.path();
            w.max_bytes = 8u << 20;
            w.manifest_kind = kind_from_path(entry.path().string());
            w.group = "dialogue";
            push_work(work, std::move(w));
            ++added;
        }
    }
}

// One jsonl trace line -> a kTraceLine item. `id` optional: falls back to the
// 1-based line number so paths stay unique and deterministic.
bool collect_trace_line(std::vector<WorkItem>& work,
                        std::unordered_set<std::string>& seen,
                        const fs::path& file, const std::string& line,
                        const std::string& source, const std::string& group,
                        size_t line_no) {
    if (line.find_first_not_of(" \t\r\n") == std::string::npos) return false;
    const std::string id = json_string(line, "id");
    const std::string topic = json_string(line, "topic");
    const std::string question = json_string(line, "question");
    const std::string answer = json_string(line, "answer");
    if (question.empty() || answer.empty()) return false;
    std::string disp = file.string() + "#" + (id.empty() ? std::to_string(line_no) : id);
    if (!seen.insert(disp).second) return false;
    WorkItem w;
    w.display_path = disp;
    w.sort_key = disp + "#" + std::to_string(line_no);
    w.mode = WorkMode::kTraceLine;
    w.file = file;
    w.kind = "reasoning";
    w.lang = "jsonl";
    w.source = source;
    w.meta = topic;
    w.question = question;
    w.answer = answer;
    w.flags = qwan::kDocIsReasoning | qwan::kDocHasAnswer;
    w.inline_body = line;
    w.group = group;
    work.push_back(std::move(w));
    return true;
}

void collect_reasoning_traces(std::vector<WorkItem>& work,
                              std::unordered_set<std::string>& seen,
                              const fs::path& dataset, size_t limit) {
    fs::path dir = dataset / "reasoning" / "traces";
    if (!fs::exists(dir)) return;
    size_t added = 0;
    std::error_code ec;
    for (const auto& entry : fs::directory_iterator(dir, ec)) {
        if (ec) break;
        if (!entry.is_regular_file() || entry.path().extension() != ".jsonl") continue;
        std::ifstream f(entry.path());
        std::string line;
        size_t line_no = 0;
        while (std::getline(f, line)) {
            ++line_no;
            if (limit && added >= limit) break;
            if (collect_trace_line(work, seen, entry.path(), line, "qwan-traces", "traces", line_no))
                ++added;
        }
    }
}

// Scraped data: dataset/scraped/docs/*.json (JSON docs, parsed like expanded
// JSON) and dataset/scraped/traces/*.jsonl ({topic,question,answer} lines).
void load_scraped(std::vector<WorkItem>& work, std::unordered_set<std::string>& seen,
                  const fs::path& dataset, size_t limit) {
    size_t added = 0;
    fs::path docs_dir = dataset / "scraped" / "docs";
    std::error_code ec;
    if (fs::exists(docs_dir)) {
        for (const auto& entry : fs::directory_iterator(docs_dir, ec)) {
            if (ec) break;
            if (limit && added >= limit) break;
            if (!entry.is_regular_file() || entry.path().extension() != ".json") continue;
            if (!seen.insert(entry.path().string()).second) continue;
            WorkItem w;
            w.display_path = entry.path().string();
            w.mode = WorkMode::kJson;
            w.file = entry.path();
            w.group = "scraped";
            push_work(work, std::move(w));
            ++added;
        }
    }
    fs::path traces_dir = dataset / "scraped" / "traces";
    if (fs::exists(traces_dir)) {
        for (const auto& entry : fs::directory_iterator(traces_dir, ec)) {
            if (ec) break;
            if (!entry.is_regular_file() || entry.path().extension() != ".jsonl") continue;
            std::ifstream f(entry.path());
            std::string line;
            size_t line_no = 0;
            while (std::getline(f, line)) {
                ++line_no;
                if (limit && added >= limit) break;
                if (collect_trace_line(work, seen, entry.path(), line, "scraped", "scraped", line_no))
                    ++added;
            }
        }
    }
}

void collect_code_tree(std::vector<WorkItem>& work, std::unordered_set<std::string>& seen,
                       const fs::path& dataset, size_t limit) {
    size_t added = 0;
    std::error_code ec;
    fs::path code_dir = dataset / "data" / "python";
    if (!fs::exists(code_dir)) code_dir = dataset / "python";
    for (const auto& entry : fs::recursive_directory_iterator(code_dir, ec)) {
        if (ec) break;
        if (limit && added >= limit) break;
        if (!entry.is_regular_file()) continue;
        const auto ext = entry.path().extension().string();
        if (ext != ".cpp" && ext != ".hpp" && ext != ".h") continue;
        if (!seen.insert(entry.path().string()).second) continue;
        WorkItem w;
        w.display_path = entry.path().string();
        w.mode = WorkMode::kRaw;
        w.file = entry.path();
        w.kind = "code";
        w.lang = "cpp";
        w.source = "qwan";
        w.flags = qwan::kDocIsCode;
        w.scan_symbols = true;
        w.group = "code";
        push_work(work, std::move(w));
        ++added;
    }
    fs::path docs_dir = dataset / "reasoning" / "specs";
    if (!fs::exists(docs_dir)) docs_dir = dataset / "Development";
    for (const auto& entry : fs::directory_iterator(docs_dir, ec)) {
        if (ec) break;
        if (limit && added >= limit) break;
        if (!entry.is_regular_file()) continue;
        if (!seen.insert(entry.path().string()).second) continue;
        WorkItem w;
        w.display_path = entry.path().string();
        w.mode = WorkMode::kRaw;
        w.file = entry.path();
        w.kind = "document";
        w.lang = "markdown";
        w.source = "qwan";
        w.group = "code";
        push_work(work, std::move(w));
        ++added;
    }
}

unsigned resolve_jobs(int opt_jobs) {
    if (opt_jobs > 0) return static_cast<unsigned>(opt_jobs);
    if (opt_jobs < 0) {
        if (const char* env = std::getenv("QWAN_JOBS")) {
            try {
                int v = std::stoi(env);
                if (v > 0) return static_cast<unsigned>(v);
                if (v == 0) return std::max(1u, std::thread::hardware_concurrency());
            } catch (...) {
                std::cerr << "qwan-studio compile: ignoring invalid QWAN_JOBS=" << env << "\n";
            }
        }
        unsigned hc = std::thread::hardware_concurrency();
        return hc ? hc : 1u;
    }
    unsigned hc = std::thread::hardware_concurrency();  // opt_jobs == 0
    return hc ? hc : 1u;
}

template <typename T>
void append_pod(std::vector<uint8_t>& out, const std::vector<T>& vec) {
    const uint8_t* p = reinterpret_cast<const uint8_t*>(vec.data());
    out.insert(out.end(), p, p + vec.size() * sizeof(T));
}

struct Section {
    uint32_t id;
    std::vector<uint8_t> bytes;
    uint64_t count;
};

// Build the sparse reasoning layer after document ids and vocabulary order are
// final:
//   SYM     term + document nodes
//   POST    CSR symbol -> document postings
//   EDGE    CSR document -> term graph
//   RULE    IF question-term(s) THEN answer-document
//   TEMPLATE output frames with typed slots
// Term symbol ids are 1 + vocab index; document symbol ids are
// 1 + vocabulary.size() + doc id. Symbol 0 is reserved.
void build_reason_sections(Builder& b, const std::vector<VocabRec>& vocab,
                           const std::vector<PostingRec>& flat,
                           const std::vector<DocRec>& docs,
                           const std::vector<std::vector<CodeSym>>& code_syms) {
    const size_t term_count = vocab.size();
    const size_t doc_count = docs.size();

    // Code knowledge-graph symbols: interned per unique name/kind, ids live in
    // a block AFTER terms and BEFORE docs so doc_base stays sym_count-doc_count
    // (runtime invariant) and code edges can reference term/doc symbols.
    uint32_t code_sym_count = 0;
    std::unordered_map<std::string, uint32_t> code_id;   // kind|name -> sym id
    std::vector<std::pair<uint32_t, const CodeSym*>> doc_sym_refs;  // (doc, sym)
    {
        std::vector<uint32_t> doc_base_of(code_syms.size(), 0);
        // First pass: count unique symbols to fix the doc block offset.
        auto key_of = [&](const CodeSym& cs) {
            return std::to_string(cs.kind) + "|" + cs.name;
        };
        std::unordered_map<std::string, uint32_t> id_assign;
        std::vector<CodeSym> ordered;
        for (const auto& vec : code_syms) {
            for (const CodeSym& cs : vec) {
                const std::string k = key_of(cs);
                if (id_assign.emplace(k, 0).second) ordered.push_back(cs);
            }
        }
        code_sym_count = static_cast<uint32_t>(ordered.size());
        const uint32_t doc_base_new =
            static_cast<uint32_t>(1 + term_count + code_sym_count);
        for (size_t i = 0; i < ordered.size(); ++i)
            id_assign[key_of(ordered[i])] = static_cast<uint32_t>(1 + term_count + i);
        code_id = std::move(id_assign);
        (void)doc_base_of;

        // Second pass: record doc->symbol define references with final ids.
        for (size_t d = 0; d < code_syms.size() && d < doc_count; ++d) {
            for (const CodeSym& cs : code_syms[d]) {
                auto it = code_id.find(key_of(cs));
                if (it != code_id.end()) doc_sym_refs.emplace_back(
                    static_cast<uint32_t>(d), nullptr);  // placeholder, fixed below
            }
        }
        (void)doc_base_new;
    }
    if (term_count + code_sym_count + doc_count + 1 > 0xffffffffull) return;
    const uint32_t sym_count =
        static_cast<uint32_t>(1 + term_count + code_sym_count + doc_count);
    const uint32_t doc_base = static_cast<uint32_t>(1 + term_count + code_sym_count);
    const uint32_t kNoDoc = 0xffffffffu;

    b.syms.assign(sym_count, SymRec{});
    b.syms[0].key = 0;
    b.syms[0].name = {};
    b.syms[0].kind = qwan::kSymUnknown;
    b.syms[0].doc = kNoDoc;

    for (size_t i = 0; i < term_count; ++i) {
        SymRec& s = b.syms[1 + i];
        s.key = vocab[i].hash;
        s.name = {};
        s.kind = qwan::kSymTerm;
        s.doc = kNoDoc;
    }
    for (size_t d = 0; d < doc_count; ++d) {
        SymRec& s = b.syms[doc_base + d];
        s.key = 0;
        s.name = docs[d].path;
        s.kind = qwan::kSymDoc;
        s.doc = static_cast<uint32_t>(d);
    }
    for (const auto& [key, id] : code_id) {
        if (id >= sym_count) continue;
        SymRec& s = b.syms[id];
        const size_t bar = key.find('|');
        s.key = 0;
        s.name = b.strings.intern(key.substr(bar + 1));
        const uint8_t kind = static_cast<uint8_t>(std::stoul(key.substr(0, bar)));
        s.kind = kind == CodeSym::kFunction ? qwan::kSymFunction
               : kind == CodeSym::kClass    ? qwan::kSymClass
                                            : qwan::kSymInclude;
        s.doc = kNoDoc;
    }

    // POST: one CSR row per symbol. Term rows carry the document postings.
    b.sym_spans.assign(sym_count, SymSpanRec{0, 0});
    b.sym_posts.clear();
    b.sym_posts.reserve(flat.size());
    for (size_t i = 0; i < term_count; ++i) {
        SymSpanRec& span = b.sym_spans[1 + i];
        span.off = static_cast<uint32_t>(b.sym_posts.size());
        span.count = vocab[i].post_count;
        if (vocab[i].post_off > flat.size() || vocab[i].post_count > flat.size() - vocab[i].post_off) {
            span.count = 0;
            continue;
        }
        for (uint32_t j = 0; j < vocab[i].post_count; ++j) {
            const PostingRec& p = flat[vocab[i].post_off + j];
            b.sym_posts.push_back(SymPostRec{p.doc, p.tf});
        }
    }
    if (b.sym_posts.size() > 0xffffffffull) {
        b.sym_posts.clear();
        b.sym_spans.assign(sym_count, SymSpanRec{0, 0});
    }

    // EDGE: document -> term rows in CSR form (term rows are empty).
    b.edges.clear();
    b.edges.reserve(b.sym_posts.size());
    std::vector<std::vector<EdgeRec>> per_doc(doc_count);
    for (size_t i = 0; i < term_count; ++i) {
        const SymSpanRec span = b.sym_spans[1 + i];
        const uint32_t term_sym = static_cast<uint32_t>(1 + i);
        for (uint32_t j = 0; j < span.count; ++j) {
            const SymPostRec& sp = b.sym_posts[span.off + j];
            if (sp.doc >= doc_count) continue;
            int w = static_cast<int>(sp.tf) * 64;
            if (w > 32767) w = 32767;
            if (w < 1) w = 1;
            per_doc[sp.doc].push_back(EdgeRec{term_sym, qwan::kRelDocTerm,
                                              static_cast<int16_t>(w)});
        }
    }
    b.edge_off.assign(sym_count + 1, 0);
    for (size_t s = 0; s <= term_count; ++s) b.edge_off[s] = 0;  // sentinel + terms
    // EDGE (code graph): doc --defines--> codeSym, codeSym --calls/includes/
    // derives--> codeSym. Appended to each doc's edge row after term edges,
    // BEFORE CSR emission so offsets stay monotone.
    {
        auto key_of = [&](const CodeSym& cs) {
            return std::to_string(cs.kind) + "|" + cs.name;
        };
        for (size_t d = 0; d < doc_count && d < code_syms.size(); ++d) {
            if (code_syms[d].empty()) continue;
            for (const CodeSym& cs : code_syms[d]) {
                auto it = code_id.find(key_of(cs));
                if (it == code_id.end()) continue;
                const uint32_t sid = it->second;
                per_doc[d].push_back(EdgeRec{sid, qwan::kRelDefines, 512});
                if (cs.kind == CodeSym::kInclude && !cs.target.empty()) {
                    CodeSym t; t.kind = CodeSym::kInclude; t.name = cs.target;
                    auto ti = code_id.find(key_of(t));
                    if (ti != code_id.end())
                        per_doc[d].push_back(EdgeRec{ti->second, qwan::kRelIncludes, 256});
                } else if (cs.kind == CodeSym::kClass && !cs.target.empty()) {
                    CodeSym t; t.kind = CodeSym::kClass; t.name = cs.target;
                    auto ti = code_id.find(key_of(t));
                    if (ti != code_id.end())
                        per_doc[d].push_back(EdgeRec{ti->second, qwan::kRelDerives, 256});
                } else if (cs.kind == CodeSym::kFunction && !cs.parent.empty()) {
                    CodeSym t; t.kind = CodeSym::kClass; t.name = cs.parent;
                    auto ti = code_id.find(key_of(t));
                    if (ti != code_id.end())
                        per_doc[d].push_back(EdgeRec{ti->second, qwan::kRelDefines, 256});
                }
                for (const CodeSym& other : code_syms[d]) {
                    if (other.kind != CodeSym::kFunction || other.name == cs.name)
                        continue;
                    auto oi = code_id.find(key_of(other));
                    if (oi != code_id.end() && oi->second != sid)
                        per_doc[d].push_back(EdgeRec{oi->second, qwan::kRelCalls, 128});
                }
            }
            std::sort(per_doc[d].begin(), per_doc[d].end(),
                      [](const EdgeRec& a, const EdgeRec& bb) {
                          return a.dst != bb.dst ? a.dst < bb.dst
                                                 : a.rel < bb.rel;
                      });
            per_doc[d].erase(
                std::unique(per_doc[d].begin(), per_doc[d].end(),
                            [](const EdgeRec& a, const EdgeRec& bb) {
                                return a.dst == bb.dst && a.rel == bb.rel;
                            }),
                per_doc[d].end());
            if (per_doc[d].size() > 0xffffu) per_doc[d].resize(0xffffu);
        }
    }

    for (size_t d = 0; d < doc_count; ++d) {
        b.edge_off[doc_base + d] = static_cast<uint32_t>(b.edges.size());
        b.edges.insert(b.edges.end(), per_doc[d].begin(), per_doc[d].end());
    }
    b.edge_off[sym_count] = static_cast<uint32_t>(b.edges.size());

    // RULE: question terms -> the document that answers them.
    b.rules.clear();
    b.rule_cond.clear();
    auto sym_for_hash = [&](uint64_t h) -> uint32_t {
        size_t lo = 0, hi = term_count;
        while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2;
            if (vocab[mid].hash < h) lo = mid + 1;
            else hi = mid;
        }
        if (lo < term_count && vocab[lo].hash == h) return static_cast<uint32_t>(1 + lo);
        return 0;
    };
    for (size_t d = 0; d < doc_count; ++d) {
        if ((docs[d].flags & qwan::kDocHasAnswer) == 0) continue;
        std::string_view q = b.strings.pool.data() ? std::string_view(
            b.strings.pool.data() + docs[d].question.off, docs[d].question.len) : std::string_view();
        if (q.empty()) continue;
        std::vector<uint64_t> toks;
        qwan::detail::tokenize_hashed(q, toks);
        std::sort(toks.begin(), toks.end());
        toks.erase(std::unique(toks.begin(), toks.end()), toks.end());
        std::vector<uint32_t> conds;
        for (uint64_t h : toks) {
            uint32_t sym = sym_for_hash(h);
            if (sym == 0) continue;
            if (std::find(conds.begin(), conds.end(), sym) != conds.end()) continue;
            conds.push_back(sym);
            if (conds.size() >= 6) break;
        }
        if (conds.empty()) continue;
        RuleRec r;
        r.cond_off = static_cast<uint32_t>(b.rule_cond.size());
        r.cond_count = static_cast<uint16_t>(conds.size());
        r.flags = 0;
        r.concl = doc_base + static_cast<uint32_t>(d);
        r.weight = 900;
        r.rel = qwan::kRelRule;
        b.rule_cond.insert(b.rule_cond.end(), conds.begin(), conds.end());
        b.rules.push_back(r);
    }

    // RULE (code graph): function/class name tokens -> the doc that defines
    // them, plus call-chain rules (F's tokens + G's tokens -> G's doc) so
    // "how does X use Y" becomes a graph-walkable query.
    {
        auto key_of = [&](const CodeSym& cs) {
            return std::to_string(cs.kind) + "|" + cs.name;
        };
        // doc -> its defined function symbols
        std::unordered_map<uint32_t, std::vector<uint32_t>> doc_fns;
        for (size_t d = 0; d < doc_count && d < code_syms.size(); ++d) {
            for (const CodeSym& cs : code_syms[d]) {
                if (cs.kind != CodeSym::kFunction || cs.name.size() < 3) continue;
                auto it = code_id.find(key_of(cs));
                if (it == code_id.end()) continue;
                doc_fns[static_cast<uint32_t>(d)].push_back(it->second);
            }
        }
        for (auto& [d, fns] : doc_fns) {
            std::sort(fns.begin(), fns.end());
            fns.erase(std::unique(fns.begin(), fns.end()), fns.end());
            if (fns.size() > 12) fns.resize(12);
            for (uint32_t f : fns) {
                // tokens of the function name -> defining doc
                const SymRec& fs = b.syms[f];
                if (!fs.name.len) continue;
                const char* np = b.strings.pool.data() + fs.name.off;
                std::string nm(np, fs.name.len);
                std::vector<uint64_t> toks;
                qwan::detail::tokenize_hashed(nm, toks);
                std::sort(toks.begin(), toks.end());
                toks.erase(std::unique(toks.begin(), toks.end()), toks.end());
                std::vector<uint32_t> conds;
                for (uint64_t h : toks) {
                    uint32_t sym = sym_for_hash(h);
                    if (sym == 0) continue;
                    if (std::find(conds.begin(), conds.end(), sym) == conds.end())
                        conds.push_back(sym);
                    if (conds.size() >= 6) break;
                }
                conds.push_back(f);  // the function symbol itself as condition
                if (conds.empty()) continue;
                RuleRec r;
                r.cond_off = static_cast<uint32_t>(b.rule_cond.size());
                r.cond_count = static_cast<uint16_t>(std::min<size_t>(conds.size(), 0xffff));
                r.flags = 0;
                r.concl = doc_base + static_cast<uint32_t>(d);
                r.weight = 700;  // below direct QA rules (900)
                r.rel = qwan::kRelRule;
                b.rule_cond.insert(b.rule_cond.end(), conds.begin(), conds.end());
                b.rules.push_back(r);
            }
        }
    }

    // HV: deterministic bipolar hypervectors, one per symbol.
    b.sym_hv.assign(sym_count, qwan::HvRec{});
    for (uint32_t sym = 1; sym < sym_count; ++sym) b.sym_hv[sym] = qwan::hv_make(sym);

    // ROP: precomputed composite rule operator T = h_head XOR (XOR cond h).
    // For a fully-bound query condition set q, T XOR q = h_head exactly, so a
    // runtime rule firing becomes one XOR + cosine lookup.
    b.rule_rop.assign(b.rules.size(), qwan::HvRec{});
    for (size_t ri = 0; ri < b.rules.size(); ++ri) {
        const RuleRec& r = b.rules[ri];
        qwan::HvRec op = (r.concl < sym_count) ? b.sym_hv[r.concl] : qwan::HvRec{};
        for (uint32_t c = 0; c < r.cond_count; ++c) {
            if (r.cond_off + c >= b.rule_cond.size()) break;
            const uint32_t sym = b.rule_cond[r.cond_off + c] & ~qwan::kRuleCondNegated;
            if (sym > 0 && sym < sym_count) qwan::hv_xor_inplace(op, b.sym_hv[sym]);
        }
        b.rule_rop[ri] = op;
    }

}

// ---- v1.1 state / logic / evidence / slot / chunk / native builders --------

uint64_t phrase_hash(std::string_view text) {
    std::string norm;
    norm.reserve(text.size());
    bool pending_space = false;
    for (unsigned char c : text) {
        if (std::isalnum(c) || c == '_') {
            if (pending_space && !norm.empty()) norm.push_back(' ');
            pending_space = false;
            norm.push_back(static_cast<char>(std::tolower(c)));
        } else if (!norm.empty()) {
            pending_space = true;
        }
    }
    return qwan::detail::fnv1a64(norm);
}

const std::vector<std::pair<std::string, std::string>>& intent_phrases() {
    static const std::vector<std::pair<std::string, std::string>> table = {
        {"hi", "intent:greeting"}, {"hello", "intent:greeting"},
        {"hey", "intent:greeting"}, {"how are you", "intent:greeting"},
        {"how are you doing", "intent:greeting"}, {"what's up", "intent:greeting"},
        {"good morning", "intent:greeting"}, {"thanks", "intent:gratitude"},
        {"thank you", "intent:gratitude"}, {"bye", "intent:signoff"},
        {"goodbye", "intent:signoff"}, {"who are you", "intent:identity"},
        {"what are you", "intent:identity"}, {"what can you do", "intent:capability"},
        {"can you help me", "intent:help_vague"},
        {"can you do something for me", "intent:help_vague"},
        {"help me", "intent:help_vague"}, {"i need help", "intent:help_vague"},
        {"can you help me with", "intent:project_help"},
        {"help me with", "intent:project_help"}, {"with a project", "intent:project_help"},
        {"with my project", "intent:project_help"}, {"on a project", "intent:project_help"},
        {"yes", "intent:affirmation"}, {"yeah", "intent:affirmation"},
        {"ok", "intent:affirmation"}, {"tell me more", "intent:continuity"},
        {"keep going", "intent:continuity"}, {"what is", "intent:question"},
        {"how does", "intent:question"}, {"why does", "intent:question"},
        {"explain", "intent:question"}, {"build", "intent:task"},
        {"fix", "intent:task"}, {"implement", "intent:task"},
    };
    return table;
}

void add_synthetic_symbols(std::vector<VocabRec>& vocab, std::vector<PostingRec>& flat) {
    std::unordered_set<uint64_t> have;
    have.reserve(vocab.size() * 2 + 64);
    for (const VocabRec& v : vocab) have.insert(v.hash);
    auto add = [&](uint64_t h) {
        if (h == 0 || !have.insert(h).second) return;
        VocabRec v;
        v.hash = h;
        v.df = 0;
        v.post_off = static_cast<uint32_t>(flat.size());
        v.post_count = 0;
        v.reserved = 0;
        vocab.push_back(v);
    };
    for (const auto& [phrase, intent] : intent_phrases()) {
        add(phrase_hash(phrase));
        add(phrase_hash(intent));
    }
    std::sort(vocab.begin(), vocab.end(),
              [](const VocabRec& a, const VocabRec& b) { return a.hash < b.hash; });
}

void build_v1_1_extensions(Builder& b, const std::vector<VocabRec>& vocab,
                           const std::vector<DocRec>& docs, uint32_t doc_base,
                           uint32_t sym_count) {
    b.state_rules.clear();
    b.logic_rules.clear();
    b.evidence_links.clear();
    b.chunks.clear();
    b.native_meta.clear();
    b.native_code.clear();

    auto sym_for_hash = [&](uint64_t h) -> uint32_t {
        size_t lo = 0, hi = vocab.size();
        while (lo < hi) {
            size_t mid = lo + (hi - lo) / 2;
            if (vocab[mid].hash < h) lo = mid + 1;
            else hi = mid;
        }
        if (lo < vocab.size() && vocab[lo].hash == h) return static_cast<uint32_t>(1 + lo);
        return 0;
    };

    for (const auto& [phrase, intent] : intent_phrases()) {
        const uint32_t psym = sym_for_hash(phrase_hash(phrase));
        const uint32_t isym = sym_for_hash(phrase_hash(intent));
        if (!psym || !isym) continue;
        v11::QbinStateRuleV1_1 r {};
        r.intent_sym = psym;
        r.require_sym = 0;
        r.set_topic_sym = isym;
        r.next_intent_sym = isym;
        r.confidence = 900;
        r.flags = 0;
        b.state_rules.push_back(r);
    }

    // Multi-premise logic rules from authored Q&A pairs. A is required, B/C are
    // optional reinforce premises; the conclusion is the answer chunk symbol.
    std::vector<uint32_t> term_df(vocab.size(), 0);
    for (size_t i = 0; i < vocab.size(); ++i) term_df[i] = vocab[i].df;
    for (size_t d = 0; d < docs.size(); ++d) {
        if ((docs[d].flags & qwan::kDocHasAnswer) == 0) continue;
        std::string_view q = b.strings.pool.data() ? std::string_view(
            b.strings.pool.data() + docs[d].question.off, docs[d].question.len) : std::string_view();
        if (q.empty()) continue;
        std::vector<uint64_t> toks;
        qwan::detail::tokenize_hashed(q, toks);
        std::sort(toks.begin(), toks.end());
        toks.erase(std::unique(toks.begin(), toks.end()), toks.end());
        std::vector<std::pair<uint32_t, uint32_t>> ranked;  // (df, sym)
        for (uint64_t h : toks) {
            uint32_t sym = sym_for_hash(h);
            if (!sym) continue;
            ranked.emplace_back(term_df[sym - 1], sym);
        }
        std::sort(ranked.begin(), ranked.end());
        if (ranked.empty()) continue;
        v11::QbinLogicRuleV1_1 r {};
        r.cond_sym_a = ranked[0].second;
        r.cond_sym_b = ranked.size() > 1 ? ranked[1].second : 0;
        r.cond_sym_c = ranked.size() > 2 ? ranked[2].second : 0;
        r.forbid_sym_not = 0;
        r.infer_sym_out = doc_base + static_cast<uint32_t>(d);
        r.weight_delta = 700;
        r.rule_type = v11::RULE_DEDUCT;
        r.reserved = 0;
        b.logic_rules.push_back(r);

        // Evidence: question premises support this answer chunk.
        for (size_t i = 0; i < ranked.size() && i < 4; ++i) {
            v11::QbinEvidenceLink e {};
            e.chunk_id = static_cast<uint32_t>(d);
            e.premise_sym = ranked[i].second;
            e.support_sym = r.infer_sym_out;
            e.strength = static_cast<int16_t>(900 - i * 150);
            e.flags = 1;
            b.evidence_links.push_back(e);
        }
    }

    for (size_t d = 0; d < docs.size(); ++d) {
        v11::QbinChunkMetaV1_1 c {};
        c.content_hash = d < b.docs.size() ? b.docs[d].hash : 0;
        c.str_offset = static_cast<uint32_t>(docs[d].content_off);
        c.str_len = static_cast<uint32_t>(docs[d].content_len);
        c.intent_tag = (docs[d].flags & qwan::kDocHasAnswer) ? 1u : 0u;
        c.primary_sym = doc_base + static_cast<uint32_t>(d);
        c.source_id = 0;
        c.flags = static_cast<uint16_t>((docs[d].flags & qwan::kDocHasAnswer) ? 3u : 0u);
        b.chunks.push_back(c);
    }

    auto add_kernel = [&](uint32_t id, uint32_t arch, const uint8_t* code, size_t size) {
        const size_t align = 16;
        while (b.native_code.size() % align) b.native_code.push_back(0);
        v11::QbinNativeKernelMeta m {};
        m.kernel_id = id;
        m.arch = arch;
        m.code_offset = b.native_code.size();
        m.code_size = size;
        m.entry_offset = 0;
        m.code_hash64 = size ? v11::fnv1a64(code, size) : 0;
        if (size) b.native_code.insert(b.native_code.end(), code, code + size);
        b.native_meta.push_back(m);
    };
#if defined(__x86_64__)
    add_kernel(1, v11::ARCH_X86_64_SYSV, kernels::kUnpack4, sizeof(kernels::kUnpack4));
    add_kernel(2, v11::ARCH_NONE, nullptr, 0);  // varint batch: C++ fallback
    add_kernel(3, v11::ARCH_X86_64_SYSV, kernels::kBeamScore, sizeof(kernels::kBeamScore));
#else
    add_kernel(1, v11::ARCH_NONE, nullptr, 0);
    add_kernel(2, v11::ARCH_NONE, nullptr, 0);
    add_kernel(3, v11::ARCH_NONE, nullptr, 0);
#endif
    (void)sym_count;
}

// ---- generative n-gram / ternary / MTP builder -----------------------------

void gen_split_words(std::string_view text, std::vector<std::string>& out) {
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
        } else if (std::isspace(c)) {
            ++i;
        } else {
            out.emplace_back(1, static_cast<char>(c));
            ++i;
        }
    }
}

uint16_t gen_lookup(const std::unordered_map<std::string, uint16_t>& map,
                    const std::string& tok) {
    auto it = map.find(tok);
    return it == map.end() ? v11::GEN_UNK : it->second;
}

void build_generative_sections(Builder& b, const std::vector<DocRec>& docs) {
    b.gen_vocab.clear();
    b.gen_ctx.clear();
    b.gen_trans_off.clear();
    b.gen_trans.clear();
    b.gen_ternary_off.clear();
    b.gen_ternary.clear();
    b.gen_ternw_off.clear();
    b.gen_ternw.clear();
    b.gen_ternw_data.clear();
    b.gen_tern_repeat.clear();
    b.gen_mtp.clear();

    auto str = [&](StrRef r) -> std::string_view {
        if (r.len == 0 || !b.strings.pool.data()) return {};
        if (static_cast<uint64_t>(r.off) + r.len > b.strings.pool.size()) return {};
        return std::string_view(b.strings.pool.data() + r.off, r.len);
    };

    struct Pair { std::string user; std::string bot; std::string intent; };
    std::vector<Pair> pairs;
    std::unordered_map<std::string, uint32_t> freq;

    auto count_text = [&](std::string_view text) {
        std::vector<std::string> toks;
        gen_split_words(text, toks);
        for (const std::string& t : toks) ++freq[t];
    };

    // Authored social patterns, paired with every alias that maps to the intent.
    for (const PatternRec& p : b.patterns) {
        const std::string intent = std::string(str(p.intent));
        const std::string text = std::string(str(p.text));
        if (text.empty()) continue;
        count_text(text);
        count_text(intent);
        bool any = false;
        for (const AliasRec& a : b.aliases) {
            if (std::string(str(a.intent)) != intent) continue;
            const std::string alias = std::string(str(a.alias));
            if (alias.empty()) continue;
            count_text(alias);
            pairs.push_back({alias, text, intent});
            any = true;
        }
        if (!any) {
            // Use the intent name itself as the user-side seed.
            pairs.push_back({intent, text, intent});
        }    }

    // Authored Q&A pairs: the strongest source of grounded continuations.
    for (const DocRec& d : docs) {
        if ((d.flags & qwan::kDocHasAnswer) == 0) continue;
        const std::string q = std::string(str(d.question));
        const std::string a = std::string(str(d.answer));
        if (q.empty() || a.empty()) continue;
        count_text(q);
        count_text(a);
        pairs.push_back({q, a, ""});
    }

    // Vocabulary: 10 specials + the most frequent surface tokens (cap 16384).
    std::vector<std::pair<uint32_t, std::string>> ranked;
    ranked.reserve(freq.size());
    for (auto& [tok, n] : freq) ranked.emplace_back(n, tok);
    std::sort(ranked.begin(), ranked.end(), [](const auto& a, const auto& b) {
        if (a.first != b.first) return a.first > b.first;
        return a.second < b.second;
    });
    const size_t kMaxVocab = 16384;
    if (ranked.size() > kMaxVocab - v11::GEN_SPECIAL_COUNT)
        ranked.resize(kMaxVocab - v11::GEN_SPECIAL_COUNT);

    static const char* kSpecial[] = {
        "<pad>", "<unk>", "<bos>", "<eos>", "<user>",
        "<bot>", "<think>", "<repeat>", "<nl>", "<sp>",
    };
    std::unordered_map<std::string, uint16_t> token_id;
    token_id.reserve(ranked.size() * 2 + 16);
    for (uint16_t i = 0; i < v11::GEN_SPECIAL_COUNT; ++i) {
        token_id.emplace(kSpecial[i], i);
        v11::GenVocabEntry e {};
        e.str_off = b.strings.intern(kSpecial[i]).off;
        e.str_len = static_cast<uint16_t>(std::strlen(kSpecial[i]));
        e.merge_rank = i;
        e.token_flags = 1;
        b.gen_vocab.push_back(e);
    }
    for (size_t i = 0; i < ranked.size(); ++i) {
        const std::string& tok = ranked[i].second;
        const uint16_t id = static_cast<uint16_t>(v11::GEN_SPECIAL_COUNT + i);
        token_id.emplace(tok, id);
        v11::GenVocabEntry e {};
        StrRef r = b.strings.intern(tok);
        e.str_off = r.off;
        e.str_len = static_cast<uint16_t>(std::min<size_t>(r.len, 0xffff));
        e.merge_rank = static_cast<uint16_t>(std::min<size_t>(i, 0xffff));
        e.token_flags = 0;
        b.gen_vocab.push_back(e);
    }

    auto encode = [&](std::string_view text, std::vector<uint16_t>& out) {
        std::vector<std::string> toks;
        gen_split_words(text, toks);
        if (toks.size() > 240) toks.resize(240);
        for (const std::string& t : toks) out.push_back(gen_lookup(token_id, t));
    };

    struct Seq { std::vector<uint16_t> ids; };
    std::vector<Seq> sequences;
    sequences.reserve(pairs.size() + 16);
    // Token mass for learned anti-repetition weights: normal sequences vs
    // repeat-streak sequences are counted separately so the ratio between
    // their per-token frequencies can be turned into ternary trits.
    std::unordered_map<uint16_t, uint64_t> norm_mass;
    std::unordered_map<uint16_t, uint64_t> rep_mass;
    auto count_mass = [&](const Seq& s, std::unordered_map<uint16_t, uint64_t>& m) {
        for (uint16_t id : s.ids) {
            if (id < v11::GEN_SPECIAL_COUNT) continue;
            ++m[id];
        }
    };
    for (const Pair& p : pairs) {
        Seq s;
        s.ids.push_back(v11::GEN_BOS);
        s.ids.push_back(v11::GEN_USER);
        encode(p.user, s.ids);
        if (!p.intent.empty()) encode(p.intent, s.ids);
        s.ids.push_back(v11::GEN_THINK);
        s.ids.push_back(v11::GEN_BOT);
        encode(p.bot, s.ids);
        s.ids.push_back(v11::GEN_EOS);
        count_mass(s, norm_mass);
        sequences.push_back(std::move(s));
    }
    // Repeat-streak training: same prompt, marked as a repeat.
    for (const Pair& p : pairs) {
        if (p.user.empty() || p.user.size() > 24) continue;
        Seq s;
        s.ids.push_back(v11::GEN_BOS);
        s.ids.push_back(v11::GEN_USER);
        encode(p.user, s.ids);
        s.ids.push_back(v11::GEN_REPEAT);
        if (!p.intent.empty()) encode(p.intent, s.ids);
        s.ids.push_back(v11::GEN_THINK);
        s.ids.push_back(v11::GEN_BOT);
        encode(p.bot, s.ids);
        s.ids.push_back(v11::GEN_EOS);
        count_mass(s, rep_mass);
        sequences.push_back(std::move(s));
    }
    std::unordered_map<uint64_t, uint32_t> node_map;
    std::vector<uint64_t> node_hash;
    std::vector<uint8_t> node_k;  // k-gram length of each node (for pruning)
    std::vector<std::unordered_map<uint16_t, uint32_t>> node_counts;
    node_map.reserve(sequences.size() * 24 + 1024);

    for (const Seq& s : sequences) {
        for (size_t i = 1; i < s.ids.size(); ++i) {
            const size_t max_k = std::min<size_t>(5, i);
            for (size_t k = 1; k <= max_k; ++k) {
                const uint64_t h = v11::gen_ctx_hash(s.ids.data() + (i - k), k);
                auto it = node_map.find(h);
                uint32_t node;
                if (it == node_map.end()) {
                    node = static_cast<uint32_t>(node_counts.size());
                    node_map.emplace(h, node);
                    node_hash.push_back(h);
                    node_k.push_back(static_cast<uint8_t>(k));
                    node_counts.emplace_back();
                } else {
                    node = it->second;
                }
                ++node_counts[node][s.ids[i]];
            }
        }
    }

    // Density pruning: single-observation nodes (total count 1) with k >= 2
    // carry one deterministic continuation each but dominate the gen sections
    // (ctx/trans_off/ternw_off/ternw/mtp are all per-node). The runtime's
    // gen_find_node already backs off k=5..1, so a pruned longer context
    // simply falls back to its shorter prefix — same behavior, fewer bytes.
    {
        std::vector<uint64_t> keep_hash;
        std::vector<std::unordered_map<uint16_t, uint32_t>> keep_counts;
        keep_hash.reserve(node_hash.size() / 4 + 16);
        keep_counts.reserve(node_hash.size() / 4 + 16);
        for (size_t n = 0; n < node_counts.size(); ++n) {
            if (node_k[n] >= 2) {
                uint64_t total = 0;
                for (const auto& [tok, c] : node_counts[n]) { (void)tok; total += c; }
                if (total < 2) continue;  // prune single-observation k>=2 node
            }
            keep_hash.push_back(node_hash[n]);
            keep_counts.push_back(std::move(node_counts[n]));
        }
        node_hash.swap(keep_hash);
        node_counts.swap(keep_counts);
    }

    const size_t node_count = node_counts.size();
    b.gen_trans_off.assign(node_count + 1, 0);
    b.gen_ternary_off.assign(node_count + 1, 0);
    b.gen_ternw_off.assign(node_count + 1, 0);
    b.gen_ternw.assign(node_count, v11::GenTernWRow{});
    b.gen_mtp.assign(node_count, v11::GenMtpEntry{});
    b.gen_ctx.resize(node_count);

    for (size_t n = 0; n < node_count; ++n) {
        b.gen_ctx[n].ctx_hash = node_hash[n];
        b.gen_ctx[n].node_id = static_cast<uint32_t>(n);
        b.gen_ctx[n].backoff_node_id = 0;
        uint64_t total = 0;
        for (const auto& [tok, c] : node_counts[n]) { (void)tok; total += c; }
        b.gen_ctx[n].total_freq = static_cast<uint16_t>(std::min<uint64_t>(total, 0xffff));

        std::vector<std::pair<uint32_t, uint16_t>> ordered;
        ordered.reserve(node_counts[n].size());
        for (const auto& [tok, c] : node_counts[n]) ordered.emplace_back(c, tok);
        std::sort(ordered.begin(), ordered.end(), [](const auto& a, const auto& b) {
            if (a.first != b.first) return a.first > b.first;
            return a.second < b.second;
        });
        if (ordered.size() > 64) ordered.resize(64);
        b.gen_trans_off[n] = static_cast<uint32_t>(b.gen_trans.size());
        uint64_t kept = 0;
        for (const auto& [c, tok] : ordered) kept += c;
        for (size_t i = 0; i < ordered.size(); ++i) {
            v11::GenTransition t {};
            t.next_token = ordered[i].second;
            const double frac = kept ? static_cast<double>(ordered[i].first) / static_cast<double>(kept) : 0.0;
            int q = static_cast<int>(1.0 + 254.0 * frac);
            if (q < 1) q = 1;
            if (q > 255) q = 255;
            t.q_logprob = static_cast<uint8_t>(q);
            t.role_mask = 3;
            b.gen_trans.push_back(t);
            if (i < 3) {
                b.gen_mtp[n].next[i] = ordered[i].second;
                b.gen_mtp[n].confidence[i] = t.q_logprob;
            }
        }
        b.gen_mtp[n].flags = ordered.empty() ? 0 : 1;

        // Ternary semantic projection blocks. Each node's transition mass is
        // folded into 16-token groups; above-average groups get +1, clearly
        // below-average groups get -1, the rest 0. The runtime uses this as an
        // integer bias over candidate tokens (no float MACs).
        b.gen_ternary_off[n] = static_cast<uint32_t>(b.gen_ternary.size());
        std::unordered_map<uint32_t, uint64_t> group_mass;
        for (const auto& [c, tok] : ordered) {
            if (tok < v11::GEN_SPECIAL_COUNT) continue;
            group_mass[static_cast<uint32_t>(tok) / 16u] += c;
        }
        if (!group_mass.empty()) {
            double total_mass = 0.0;
            for (const auto& [g, m] : group_mass) { (void)g; total_mass += static_cast<double>(m); }
            const double mean = total_mass / static_cast<double>(group_mass.size());
            using GroupTrit = std::pair<uint32_t, int>;
            std::vector<GroupTrit> trits;
            trits.reserve(group_mass.size());
            for (const auto& [g, m] : group_mass) {
                const double v = static_cast<double>(m);
                int trit = 0;
                if (v > mean * 1.15) trit = 1;
                else if (v < mean * 0.5) trit = -1;
                if (trit != 0) trits.emplace_back(g, trit);
            }
            std::sort(trits.begin(), trits.end(), [](const GroupTrit& a, const GroupTrit& b) {
                return a.second != b.second ? a.second > b.second : a.first < b.first;
            });
            if (trits.size() > 8) trits.resize(8);
            for (const auto& [g, trit] : trits) {
                v11::GenTernaryBlock16 blk {};
                const uint32_t code = (trit > 0) ? 1u : 2u;  // 01=+1, 10=-1
                // Group-level semantic projection: all lanes in the group share
                // the same ternary weight.
                uint32_t packed = 0;
                for (uint32_t lane = 0; lane < 16; ++lane) packed |= (code << (lane * 2));
                blk.packed_trits = packed;
                blk.scale = 256;
                blk.group_id = static_cast<uint16_t>(g);
                b.gen_ternary.push_back(blk);
            }
        }

        // Per-lane ternary weights (v1.1): unlike the group-level projection
        // above, each token's kept-transition odds ratio against a uniform
        // distribution over the node's kept transitions becomes an individual
        // ternary weight, packed 2 bits per lane into GenTernaryBlock16 rows.
        const size_t ternw_block_off = b.gen_ternw_data.size();
        if (kept > 0 && !ordered.empty()) {
            std::map<uint32_t, uint32_t> lane_packed;  // group -> packed trits
            const double kk = static_cast<double>(ordered.size());
            for (const auto& [c, tok] : ordered) {
                if (tok < v11::GEN_SPECIAL_COUNT) continue;
                const double p = static_cast<double>(c) / static_cast<double>(kept);
                const double r = p * kk;  // odds ratio vs uniform
                int trit = 0;
                if (r >= 2.0) trit = 1;
                else if (r <= 0.5) trit = -1;
                if (trit == 0) continue;
                const uint32_t g = static_cast<uint32_t>(tok) / 16u;
                const uint32_t lane = static_cast<uint32_t>(tok) % 16u;
                const uint32_t code = (trit > 0) ? 1u : 2u;  // 01=+1, 10=-1
                lane_packed[g] |= (code << (lane * 2));
            }
            for (const auto& [g, packed] : lane_packed) {
                v11::GenTernaryBlock16 blk {};
                blk.packed_trits = packed;
                blk.scale = 256;  // Q8.8 1.0
                blk.group_id = static_cast<uint16_t>(g);
                b.gen_ternw_data.push_back(blk);
            }
        }
        v11::GenTernWRow& row = b.gen_ternw[n];
        row.block_off = static_cast<uint32_t>(ternw_block_off);
        row.block_count = static_cast<uint32_t>(b.gen_ternw_data.size() - ternw_block_off);
        row.scale_q8 = 256;
        row.flags = 0;
        b.gen_ternw_off[n] = row.block_off;
    }
    b.gen_trans_off[node_count] = static_cast<uint32_t>(b.gen_trans.size());
    b.gen_ternary_off[node_count] = static_cast<uint32_t>(b.gen_ternary.size());
    b.gen_ternw_off[node_count] = static_cast<uint32_t>(b.gen_ternw_data.size());

    // Learned anti-repetition vector: tokens that over-appear in repeat-streak
    // answers (relative to normal answers) get a -1 weight, tokens associated
    // with diversified answers get +1. Packed per-lane like the node weights;
    // the runtime applies it as a global bias to break repetition loops.
    {
        uint64_t norm_total = 0;
        uint64_t rep_total = 0;
        for (const auto& [t, m] : norm_mass) { (void)t; norm_total += m; }
        for (const auto& [t, m] : rep_mass) { (void)t; rep_total += m; }
        if (rep_total > 0 && norm_total > 0) {
            std::map<uint32_t, uint32_t> lane_packed;
            for (const auto& [tok, rm] : rep_mass) {
                auto nit = norm_mass.find(tok);
                if (nit == norm_mass.end()) continue;
                if (rm < 2 || nit->second < 3) continue;
                const double ratio =
                    (static_cast<double>(rm) / static_cast<double>(rep_total)) /
                    (static_cast<double>(nit->second) / static_cast<double>(norm_total));
                int trit = 0;
                if (ratio >= 1.25) trit = -1;      // over-appears in repeats
                else if (ratio <= 0.8) trit = 1;   // associated with diversity
                if (trit == 0) continue;
                const uint32_t g = static_cast<uint32_t>(tok) / 16u;
                const uint32_t lane = static_cast<uint32_t>(tok) % 16u;
                const uint32_t code = (trit > 0) ? 1u : 2u;
                lane_packed[g] |= (code << (lane * 2));
            }
            for (const auto& [g, packed] : lane_packed) {
                v11::GenTernaryBlock16 blk {};
                blk.packed_trits = packed;
                blk.scale = 256;
                blk.group_id = static_cast<uint16_t>(g);
                b.gen_tern_repeat.push_back(blk);
            }
        }
    }
    std::sort(b.gen_ctx.begin(), b.gen_ctx.end(),
              [](const v11::GenCtxBucket& a, const v11::GenCtxBucket& b) {
                  return a.ctx_hash < b.ctx_hash;
              });
}


void build_intent_sections(Builder& b) {
    b.intent_seeds.clear();
    b.type_schema.clear();
    b.cues.clear();
    auto str = [&](StrRef r) -> std::string {
        if (r.len == 0 || !b.strings.pool.data()) return {};
        if (static_cast<uint64_t>(r.off) + r.len > b.strings.pool.size()) return {};
        return std::string(b.strings.pool.data() + r.off, r.len);
    };
    std::unordered_set<std::string> seen_seed;
    size_t per_intent[64] = {0};
    std::unordered_map<std::string, size_t> intent_slot;
    auto add_seed = [&](const std::string& intent, const std::string& text) {
        if (intent.empty() || text.empty()) return;
        auto sit = intent_slot.find(intent);
        size_t slot;
        if (sit == intent_slot.end()) {
            slot = intent_slot.size() % 64;
            intent_slot[intent] = slot;
        } else slot = sit->second;
        if (per_intent[slot] >= 48) return;
        std::string norm;
        for (unsigned char c : text) if (std::isalnum(c) || c == ' ') norm.push_back(static_cast<char>(std::tolower(c)));
        norm = qwan::runtime_text::trim(norm);
        if (norm.empty() || !seen_seed.insert(intent + "|" + norm).second) return;
        IntentSeedRec r {};
        r.intent = b.strings.intern(intent);
        r.text = b.strings.intern(text);
        // Real neural embedding (all-MiniLM-L6-v2 via ONNX Runtime) when the
        // model/runtime are present; deterministic 384-d hashing fallback only
        // if the compiler machine has no neural assets.
        std::string emb_err;
        if (!qwan::detail::neural_embed(text, r.emb.v, &emb_err))
            qwan::detail::embed_text(text, r.emb.v);
        b.intent_seeds.push_back(r);
        ++per_intent[slot];
    };

    // Existing authored aliases become seed examples (same data, new classifier).
    for (const AliasRec& a : b.aliases) add_seed(str(a.intent), str(a.alias));

    // Hand-curated seed examples per intent class. These are examples, not
    // match patterns: the runtime uses nearest-neighbor cosine over embeddings.
    struct SeedList { const char* intent; std::initializer_list<const char*> texts; };
    const SeedList seeds[] = {
        {"greeting", {"hi", "hello", "hey", "yo", "sup", "howdy", "what's up", "wassup",
                      "hi there", "hello there", "hey there", "good morning", "morning",
                      "good evening", "evening", "gm", "heya", "hiya", "greetings", "yo there"}},
        {"gratitude", {"thanks", "thank you", "thanks a lot", "thank you so much", "thx",
                       "ty", "tyvm", "appreciate it", "much appreciated", "grateful",
                       "I appreciate that", "cheers", "thanks for the help"}},
        {"farewell", {"bye", "goodbye", "bye bye", "see ya", "see you", "see you later",
                      "cya", "g2g", "gtg", "ttyl", "talk to you later", "later", "take care",
                      "good night", "goodnight", "signing off", "logging off"}},
        {"signoff", {"good night", "goodnight", "sign off", "logging off", "I'm heading to bed",
                     "calling it a night", "done for today"}},
        {"identity", {"who are you", "what are you", "what's your name", "what is your name",
                      "who made you", "who built you", "who created you", "what model are you",
                      "what model is this", "are you human", "are you a bot", "are you an ai",
                      "are you chatgpt", "how old are you", "tell me about yourself"}},
        {"capability", {"what can you do", "what do you do", "what are your capabilities",
                        "can you help", "can you help me", "how can you help", "what are you good at",
                        "help me", "I need help", "what features do you have"}},
        {"affirmation", {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "bet", "aight",
                         "cool", "right", "sounds good", "got it", "alright", "agreed"}},
        {"apology", {"sorry", "my bad", "apologies", "I apologize", "excuse me", "oops",
                     "I made a mistake", "my mistake"}},
        {"praise", {"great", "awesome", "amazing", "perfect", "good job", "love it",
                    "nice work", "well done", "that's great", "brilliant", "excellent", "nice"}},
        {"frustration", {"frustrated", "I'm frustrated", "annoyed", "angry", "I hate this",
                         "stuck", "I'm stuck", "broken", "fed up", "this is broken", "ugh"}},
        {"excitement", {"excited", "I'm excited", "lets go", "let's go", "yay", "woo",
                        "awesome let's do it", "can't wait", "hyped"}},
        {"empathy", {"tired", "I'm tired", "sad", "I'm sad", "rough day", "overwhelmed",
                     "exhausted", "having a hard day", "I feel drained"}},
        {"uncertainty", {"idk", "I don't know", "dunno", "not sure", "I'm not sure", "confused",
                         "I'm confused", "no idea", "maybe", "I have no clue"}},
        {"smalltalk", {"lol", "lmao", "bruh", "bro", "ngl", "tbh", "wyd", "damn", "haha",
                       "what's new", "how's it going", "how are you", "how are you doing"}},
        {"out_of_scope", {"weather", "what's the weather", "news", "today's news", "sports",
                          "stock price", "politics", "tell me a joke", "a joke", "movie",
                          "what's playing", "live score"}},
        {"clarification", {"what do you mean", "clarify", "explain that", "which part",
                           "can you clarify", "what does that mean", "elaborate", "say more"}},
        {"continuity", {"where were we", "continue", "keep going", "pick up", "what about it",
                        "go on", "tell me more", "what's next", "resume", "back to that"}},
        {"unknown", {"hmm", "huh", "um", "uh", "what", "huh?", "???", "idk what to say"}},
        {"fact_lookup", {"what is the capital of France", "what's the capital of Japan",
                         "who invented the telephone", "who discovered penicillin",
                         "who invented the light bulb", "when did World War II end",
                         "when was the Eiffel Tower built", "where is Mount Everest",
                         "where is the Amazon river", "who wrote Hamlet", "who painted the Mona Lisa",
                         "what year did the Titanic sink", "how many bones are in the human body",
                         "how far is the Moon from Earth", "how tall is Mount Everest",
                         "what is the population of Tokyo", "who was Albert Einstein",
                         "what is the boiling point of water", "what is the capital of Germany",
                         "what is the chemical symbol for gold", "what is the speed of light",
                         "when did the Internet start", "what is the largest planet"}},
        {"definition", {"define binary indexed tree", "what is a binary indexed tree",
                        "what is a data structure", "what is photosynthesis", "what is a genome",
                        "what is an algorithm", "what is a cache", "what is a mutex",
                        "what does recursion mean", "what does idempotent mean",
                        "meaning of polymorphism", "definition of entropy",
                        "what are eukaryotes", "explain what a hash table is",
                        "what is the meaning of concurrency", "what is machine learning",
                        "what is a function", "what is HTTP", "what is DNS", "what is TCP",
                        "what is a docker container", "what is a kubernetes pod",
                        "what is a rest api endpoint", "what is a react component",
                        "what is graphql", "what is webpack", "what is typescript",
                        "what is recursion", "what is a stack data structure", "what is a binary tree",
                        "what is sql injection", "what is a database index", "what is a unit test",
                        "what is an integration test", "what is mocking in tests",
                        "what is a test fixture", "what is a linter", "what is a code formatter",
                        "what is semantic versioning", "what is rate limiting", "what is a webhook",
                        "what is cors", "what is csrf", "what is xss", "what is phishing",
                        "what is a denial of service", "what is an ssl certificate",
                        "what is a certificate authority", "what is openid connect",
                        "what is same origin policy", "what is dynamic programming",
                        "what is big o notation", "what is a graph algorithm",
                        "what is a relational database", "what is load balancing",
                        "what are microservices", "what is continuous integration",
                        "what is a 404 error", "explain depth-first search"}},
        {"how_to", {"how do I install Python", "how to install Python", "how do I make a git commit",
                    "how to make a git commit", "how do I undo a commit in git",
                    "how do I review a cache with background refresh",
                    "how do I write tests", "how can I optimize a slow query",
                    "how should I structure a REST API", "steps to deploy a Docker container",
                    "how to configure nginx", "how do I debug a segfault",
                    "procedure for setting up SSH keys", "guide to using git rebase",
                    "instructions for training a model", "how do I open a file in python",
                    "how do I parse json in javascript", "how do I make an html form",
                    "how do I center a div with css", "how do I write a unit test",
                    "how do I list files in linux", "how do I save and quit vim",
                    "how do I write a bash loop", "how do I design a rest api",
                    "how do I run a database migration", "how do I structure logs",
                    "how do I profile cpu usage", "how do I write a readme",
                    "how do I use an api key", "how does a hashmap work",
                    "how does quicksort work", "how does dns work", "how does oauth2 work",
                    "how does tls handshake work", "how does jwt authentication work",
                    "how does a car engine work", "how does the internet work"}},
        {"comparison", {"compare Python and Java", "what is the difference between TCP and UDP",
                        "difference between list and array", "process vs thread",
                        "Python versus Rust", "which is better SQLite or PostgreSQL",
                        "how does a mutex differ from a semaphore", "contrast HTTP and HTTPS",
                        "compare git merge and git rebase", "what is the difference between a stack and a queue",
                        "compare TCP and UDP", "compare HTTP and HTTPS", "compare SQL and NoSQL",
                        "compare REST and GraphQL", "compare stack and queue", "compare process and thread",
                        "compare list and tuple", "what is tcp vs udp", "tcp vs udp", "HTTP vs HTTPS",
                        "what is the difference between process and thread", "difference between TCP and UDP",
                        "what is the difference between X and Y", "compare X and Y", "X versus Y",
                        "how does X differ from Y", "what is the difference between A and B"}},
        {"general", {"tell me about the French Revolution", "explain how the internet works",
                     "why does the sky look blue", "why do plants need sunlight",
                     "how does photosynthesis work", "what causes earthquakes",
                     "how does a car engine work", "tell me something interesting",
                     "who won the World Cup", "what happened in 1969",
                     "how do black holes form", "why is the ocean salty"}},
    };
    for (const auto& sl : seeds)
        for (const char* t : sl.texts) add_seed(sl.intent, t);

    // Structural answer-type schema. This describes shape/range/cardinality,
    // not intent policy; the runtime maps each intent to one of these names.
    struct TypeDef {
        const char* name; const char* kind; const char* range;
        uint32_t min_items; uint32_t max_items; uint32_t flags;
    };
    const TypeDef types[] = {
        {"greeting_string", "text", "conversational", 1, 600, 0},
        {"entity_value", "scalar", "entity_relation_value", 1, 1,
         qwan::kTypeRequireGrounded},
        {"definition_sentence", "sentence", "subject_definition", 1, 3,
         qwan::kTypeRequireCue | qwan::kTypeSubjectBeforeCue | qwan::kTypeRequireGrounded},
        {"step_list", "list", "ordered_procedure", 2, 16,
         qwan::kTypeOrdered | qwan::kTypeRequireGrounded},
        {"two_facts", "facts", "dual_resolved_evidence", 2, 2,
         qwan::kTypeDistinctEvidence | qwan::kTypeRequireGrounded},
        {"plan", "list", "dependency_ordered", 1, 32, qwan::kTypeOrdered},
        {"any", "any", "proof_grounded", 0, 0, qwan::kTypeRequireGrounded},
    };
    for (const auto& t : types) {
        TypeRec r {};
        r.name = b.strings.intern(t.name);
        r.kind = b.strings.intern(t.kind);
        r.range = b.strings.intern(t.range);
        r.min_items = t.min_items;
        r.max_items = t.max_items;
        r.flags = t.flags;
        b.type_schema.push_back(r);
    }

    // Cue candidates are validated against the compiled prose corpus. Only
    // phrases attested in at least kMinCueDocs documents are written to CUES,
    // with occurrence/document counts kept as provenance. If the corpus does
    // not attest a family, the runtime keeps its engine-side fallback list.
    struct Cue { const char* kind; const char* text; };
    const Cue cue_candidates[] = {
        {"definition", " is a "}, {"definition", " is an "}, {"definition", " is the "},
        {"definition", " refers to "}, {"definition", " means "}, {"definition", " is defined as "},
        {"definition", " is used to "}, {"definition", " are "}, {"definition", " can be defined as "},
        {"definition", " is a type of "}, {"definition", " is the process "},
        {"definition", " is a set of "}, {"definition", " is an algorithm "},
        {"step", "first"}, {"step", "then"}, {"step", "next"}, {"step", "finally"},
        {"step", "after that"}, {"step", "1."}, {"step", "2."}, {"step", "3."},
        {"step", "step 1"}, {"step", "step 2"},
        {"causal", "because"}, {"causal", "due to"}, {"causal", "reason"}, {"causal", "cause"},
        {"causal", "since"}, {"causal", "so that"}, {"causal", "results in"}, {"causal", "leads to"},
        {"causal", "reflect"}, {"causal", "absorb"}, {"causal", "scatter"}, {"causal", "allows"},
        {"causal", "enables"}, {"causal", "helps"}, {"causal", "means"}, {"causal", "effect"},
        {"causal", "therefore"}, {"causal", "as a result"},
        {"imperative", "review"}, {"imperative", "check"}, {"imperative", "require"},
        {"imperative", "verify"}, {"imperative", "run"}, {"imperative", "install"},
        {"imperative", "open"}, {"imperative", "create"}, {"imperative", "add"},
        {"imperative", "use"}, {"imperative", "make"}, {"imperative", "set"},
        {"imperative", "configure"}, {"imperative", "test"}, {"imperative", "ensure"},
        {"imperative", "start"}, {"imperative", "stop"}, {"imperative", "write"},
    };
    constexpr uint32_t kMinCueDocs = 3;
    std::unordered_map<std::string, std::pair<uint32_t, uint32_t>> attest;  // key -> (support, docs)
    for (const auto& c : cue_candidates) attest[std::string(c.kind) + "\n" + c.text] = {0, 0};
    for (const DocBuild& d : b.docs) {
        if (d.flags & qwan::kDocIsCode) continue;
        if (d.content_len == 0) continue;
        std::string lower;
        for (char& ch : lower) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
        for (const auto& c : cue_candidates) {
            const std::string needle(c.text);
            size_t pos = lower.find(needle);
            if (pos == std::string::npos) continue;
            auto& a = attest[std::string(c.kind) + "\n" + c.text];
            ++a.second;
            while (pos != std::string::npos) {
                ++a.first;
                pos = lower.find(needle, pos + needle.size());
            }
        }
    }
    for (const auto& c : cue_candidates) {
        const auto& a = attest[std::string(c.kind) + "\n" + c.text];
        if (a.second < kMinCueDocs) continue;
        CueRec r {};
        r.kind = b.strings.intern(c.kind);
        r.text = b.strings.intern(c.text);
        r.support = a.first;
        r.docs = a.second;
        b.cues.push_back(r);
    }
}

bool write_qbin(const fs::path& out_path, Builder& b, uint64_t total_tokens,
                std::string& error, bool ternary_only = false) {
    // Flatten the inverted index in hash order.
    std::vector<uint64_t> hashes;
    hashes.reserve(b.postings.size());
    for (const auto& [h, _] : b.postings) hashes.push_back(h);
    std::sort(hashes.begin(), hashes.end());

    std::vector<VocabRec> vocab;
    std::vector<PostingRec> flat;
    vocab.reserve(hashes.size());
    size_t total_posts = 0;
    for (uint64_t h : hashes) total_posts += b.postings[h].size();
    flat.reserve(total_posts);
    for (uint64_t h : hashes) {
        auto& vec = b.postings[h];
        VocabRec v;
        v.hash = h;
        v.df = static_cast<uint32_t>(vec.size());
        v.post_off = static_cast<uint32_t>(flat.size());
        v.post_count = static_cast<uint32_t>(vec.size());
        v.reserved = 0;
        vocab.push_back(v);
        flat.insert(flat.end(), vec.begin(), vec.end());
        std::vector<PostingRec>().swap(vec);
    }
    if (flat.size() > 0xffffffffull) { error = "too many postings for 32-bit offsets"; return false; }
    if (b.strings.pool.size() > 0xffffffffull) { error = "string table exceeds 4 GiB"; return false; }

    std::vector<DocRec> docs;
    docs.reserve(b.docs.size());
    std::vector<uint32_t> doclen;
    doclen.reserve(b.docs.size());
    for (const auto& d : b.docs) {
        DocRec r;
        r.path = d.path; r.kind = d.kind; r.lang = d.lang; r.source = d.source;
        r.meta = d.meta; r.question = d.question; r.answer = d.answer;
        r.content_off = d.content_off;
        r.content_len = d.content_len;
        r.tokens = d.tokens;
        r.flags = d.flags;
        docs.push_back(r);
        doclen.push_back(d.tokens);
    }

    add_meta(b, "format", "QWAN Binary");
    add_meta(b, "version", std::to_string(qwan::kQbinVersion));
    add_meta(b, "documents", std::to_string(docs.size()));
    add_meta(b, "tokens", std::to_string(total_tokens));
    add_meta(b, "vocabulary", std::to_string(vocab.size()));
    add_meta(b, "postings", std::to_string(flat.size()));
    {
        size_t code_total = 0;
        for (const auto& v : b.doc_code_syms) code_total += v.size();
        add_meta(b, "code_symbols", std::to_string(code_total));
    }
    add_meta(b, "incremental", g_incremental ? "1" : "0");
    add_meta(b, "delta_docs", std::to_string(b.docs.size()));
    add_meta(b, "patterns", std::to_string(b.patterns.size()));
    add_meta(b, "symbols", std::to_string(b.symbols.size()));
    add_synthetic_symbols(vocab, flat);
    build_reason_sections(b, vocab, flat, docs, b.doc_code_syms);
    const uint32_t doc_base = static_cast<uint32_t>(1 + vocab.size());
    const uint32_t sym_total = static_cast<uint32_t>(1 + vocab.size() + docs.size());
    build_v1_1_extensions(b, vocab, docs, doc_base, sym_total);
    build_generative_sections(b, docs);
    build_intent_sections(b);
    add_meta(b, "reason_syms", std::to_string(b.syms.size()));
    add_meta(b, "reason_posts", std::to_string(b.sym_posts.size()));
    add_meta(b, "reason_edges", std::to_string(b.edges.size()));
    add_meta(b, "reason_rules", std::to_string(b.rules.size()));
    add_meta(b, "templates", "0");
    add_meta(b, "vsa_dim", std::to_string(qwan::kHvDim));
    add_meta(b, "vsa_symbols", std::to_string(b.sym_hv.size()));
    add_meta(b, "vsa_rule_ops", std::to_string(b.rule_rop.size()));
    add_meta(b, "intent_seeds", std::to_string(b.intent_seeds.size()));
    add_meta(b, "type_schema", std::to_string(b.type_schema.size()));
    add_meta(b, "cues", std::to_string(b.cues.size()));
    add_meta(b, "embed_model", qwan::detail::neural_embed_available() ? "all-MiniLM-L6-v2" : "hash-fallback-384");
    add_meta(b, "embed_dim", std::to_string(qwan::kEmbedDim));
    add_meta(b, "templates", "0");
    add_meta(b, "state_rules", std::to_string(b.state_rules.size()));
    add_meta(b, "logic_rules", std::to_string(b.logic_rules.size()));
    add_meta(b, "evidence_links", std::to_string(b.evidence_links.size()));
    add_meta(b, "chunks", std::to_string(b.chunks.size()));
    add_meta(b, "native_kernels", std::to_string(b.native_meta.size()));
    add_meta(b, "gen_vocab", std::to_string(b.gen_vocab.size()));
    add_meta(b, "gen_nodes", std::to_string(b.gen_ctx.size()));
    add_meta(b, "gen_transitions", std::to_string(b.gen_trans.size()));
    add_meta(b, "gen_ternary_blocks", std::to_string(b.gen_ternary.size()));
    add_meta(b, "gen_ternw_rows", std::to_string(b.gen_ternw.size()));
    add_meta(b, "gen_ternw_blocks", std::to_string(b.gen_ternw_data.size()));
    add_meta(b, "gen_tern_repeat_blocks", std::to_string(b.gen_tern_repeat.size()));
    if (docs.size() > 0 && b.edges.empty()) {
        error = "v1.1 compile check failed: edge_count == 0 on a non-empty dataset";
        return false;
    }
    auto now = std::chrono::system_clock::now();
    add_meta(b, "built_unix", std::to_string(std::chrono::duration_cast<std::chrono::seconds>(
        now.time_since_epoch()).count()));

    // Ternary-only validation: every weight-bearing section must be packed
    // trits with no invalid lane codes. GenTernaryBlock16 lanes use 2 bits:
    // 00=0, 01=+1, 10=-1 — code 11 is invalid. HV/ROP are bipolar bit-packs
    // (ternary-compatible by construction). Float sections (intent-seed
    // embeddings) are exempt by design: they are semantic data, not weights.
    bool ternary_validated = true;
    {
        uint64_t validated = 0;
        auto check_blocks = [&](const char* name,
                                const std::vector<v11::GenTernaryBlock16>& blocks)
                                -> bool {
            for (size_t i = 0; i < blocks.size(); ++i) {
                const uint32_t packed = blocks[i].packed_trits;
                for (uint32_t lane = 0; lane < 16; ++lane) {
                    if (((packed >> (lane * 2u)) & 3u) == 3u) {
                        error = std::string("ternary-only: section ") + name +
                                " block " + std::to_string(i) + " lane " +
                                std::to_string(lane) + " has invalid code 11";
                        return false;
                    }
                }
            }
            validated += blocks.size();
            return true;
        };
        ternary_validated = check_blocks("TERNARY", b.gen_ternary) &&
                            check_blocks("TERNW", b.gen_ternw_data) &&
                            check_blocks("TERN_REPEAT", b.gen_tern_repeat);
        if (!ternary_validated) return false;
        add_meta(b, "ternary_only", ternary_only ? "1" : "0");
    }

    std::vector<Section> sections;
    auto add_section = [&](uint32_t id, const void* data, size_t bytes, uint64_t count) {
        Section s;
        s.id = id;
        s.count = count;
        if (bytes > 0 && data) {
            const uint8_t* p = static_cast<const uint8_t*>(data);
            s.bytes.assign(p, p + bytes);
        }
        sections.push_back(std::move(s));
    };
    add_section(qwan::kSectionMeta, b.meta.data(), b.meta.size() * sizeof(MetaRec), b.meta.size());
    add_section(qwan::kSectionStrings, b.strings.pool.data(), b.strings.pool.size(), b.strings.pool.size());
    add_section(qwan::kSectionPatterns, b.patterns.data(), b.patterns.size() * sizeof(PatternRec), b.patterns.size());
    add_section(qwan::kSectionAliases, b.aliases.data(), b.aliases.size() * sizeof(AliasRec), b.aliases.size());
    add_section(qwan::kSectionPins, b.pins.data(), b.pins.size() * sizeof(PinRec), b.pins.size());
    add_section(qwan::kSectionDocs, docs.data(), docs.size() * sizeof(DocRec), docs.size());
    add_section(qwan::kSectionContent, b.content.data(), b.content.size(), b.content.size());
    add_section(qwan::kSectionVocab, vocab.data(), vocab.size() * sizeof(VocabRec), vocab.size());
    add_section(qwan::kSectionPostings, flat.data(), flat.size() * sizeof(PostingRec), flat.size());
    add_section(qwan::kSectionDocLen, doclen.data(), doclen.size() * sizeof(uint32_t), doclen.size());
    add_section(qwan::kSectionSymbols, b.symbols.data(), b.symbols.size() * sizeof(SymbolRec), b.symbols.size());
    add_section(qwan::kSectionSym, b.syms.data(), b.syms.size() * sizeof(SymRec), b.syms.size());
    add_section(qwan::kSectionSymSpan, b.sym_spans.data(), b.sym_spans.size() * sizeof(SymSpanRec), b.sym_spans.size());
    add_section(qwan::kSectionPost, b.sym_posts.data(), b.sym_posts.size() * sizeof(SymPostRec), b.sym_posts.size());
    add_section(qwan::kSectionEdgeOff, b.edge_off.data(), b.edge_off.size() * sizeof(uint32_t), b.edge_off.size());
    add_section(qwan::kSectionEdge, b.edges.data(), b.edges.size() * sizeof(EdgeRec), b.edges.size());
    add_section(qwan::kSectionRule, b.rules.data(), b.rules.size() * sizeof(RuleRec), b.rules.size());
    add_section(qwan::kSectionRuleCond, b.rule_cond.data(), b.rule_cond.size() * sizeof(uint32_t), b.rule_cond.size());
    add_section(qwan::kSectionHv, b.sym_hv.data(), b.sym_hv.size() * sizeof(qwan::HvRec), b.sym_hv.size());
    add_section(qwan::kSectionRop, b.rule_rop.data(), b.rule_rop.size() * sizeof(qwan::HvRec), b.rule_rop.size());
    add_section(qwan::kSectionStateRules, b.state_rules.data(), b.state_rules.size() * sizeof(v11::QbinStateRuleV1_1), b.state_rules.size());
    add_section(qwan::kSectionLogicRules, b.logic_rules.data(), b.logic_rules.size() * sizeof(v11::QbinLogicRuleV1_1), b.logic_rules.size());
    add_section(qwan::kSectionEvidence, b.evidence_links.data(), b.evidence_links.size() * sizeof(v11::QbinEvidenceLink), b.evidence_links.size());
    add_section(qwan::kSectionNativeCode, b.native_code.data(), b.native_code.size(), b.native_code.size());
    add_section(qwan::kSectionNativeMeta, b.native_meta.data(), b.native_meta.size() * sizeof(v11::QbinNativeKernelMeta), b.native_meta.size());
    add_section(qwan::kSectionChunkTable, b.chunks.data(), b.chunks.size() * sizeof(v11::QbinChunkMetaV1_1), b.chunks.size());
    add_section(qwan::kSectionGenVocab, b.gen_vocab.data(), b.gen_vocab.size() * sizeof(v11::GenVocabEntry), b.gen_vocab.size());
    add_section(qwan::kSectionCtxIndex, b.gen_ctx.data(), b.gen_ctx.size() * sizeof(v11::GenCtxBucket), b.gen_ctx.size());
    add_section(qwan::kSectionTransOff, b.gen_trans_off.data(), b.gen_trans_off.size() * sizeof(uint32_t), b.gen_trans_off.size());
    add_section(qwan::kSectionTransData, b.gen_trans.data(), b.gen_trans.size() * sizeof(v11::GenTransition), b.gen_trans.size());
    add_section(qwan::kSectionTernaryOff, b.gen_ternary_off.data(), b.gen_ternary_off.size() * sizeof(uint32_t), b.gen_ternary_off.size());
    add_section(qwan::kSectionTernary, b.gen_ternary.data(), b.gen_ternary.size() * sizeof(v11::GenTernaryBlock16), b.gen_ternary.size());
    // Per-node ternary weight rows: CSR offsets (one per node + finalizer) and
    // one GenTernWRow per node pointing into the shared block pool emitted
    // under kSectionTernRepeat below.
    add_section(qwan::kSectionTernWOff, b.gen_ternw_off.data(), b.gen_ternw_off.size() * sizeof(uint32_t), b.gen_ternw_off.size());
    add_section(qwan::kSectionTernW, b.gen_ternw.data(), b.gen_ternw.size() * sizeof(v11::GenTernWRow), b.gen_ternw.size());
    // Shared block pool under kSectionTernRepeat: first all per-node blocks
    // (addressed via kSectionTernW row block_off/block_count), then the global
    // learned anti-repetition vector, which implicitly starts at
    // gen_ternw_data.size() — i.e. after the last ternw row's
    // block_off + block_count.
    {
        std::vector<v11::GenTernaryBlock16> ternw_all;
        ternw_all.reserve(b.gen_ternw_data.size() + b.gen_tern_repeat.size());
        ternw_all.insert(ternw_all.end(), b.gen_ternw_data.begin(), b.gen_ternw_data.end());
        ternw_all.insert(ternw_all.end(), b.gen_tern_repeat.begin(), b.gen_tern_repeat.end());
        add_section(qwan::kSectionTernRepeat, ternw_all.data(), ternw_all.size() * sizeof(v11::GenTernaryBlock16), ternw_all.size());
    }
    add_section(qwan::kSectionMtp, b.gen_mtp.data(), b.gen_mtp.size() * sizeof(v11::GenMtpEntry), b.gen_mtp.size());
    add_section(qwan::kSectionIntent, b.intent_seeds.data(), b.intent_seeds.size() * sizeof(IntentSeedRec), b.intent_seeds.size());
    add_section(qwan::kSectionTypeSchema, b.type_schema.data(), b.type_schema.size() * sizeof(TypeRec), b.type_schema.size());
    add_section(qwan::kSectionCues, b.cues.data(), b.cues.size() * sizeof(CueRec), b.cues.size());

    // Per-section size report (bytes per major section): density accounting
    // for the "<10GB bank" claim. Printed after the index layout is final so
    // the numbers include alignment padding.
    {
        auto section_name = [](uint32_t id) -> const char* {
            switch (id) {
                case qwan::kSectionMeta: return "meta";
                case qwan::kSectionStrings: return "strings";
                case qwan::kSectionPatterns: return "patterns";
                case qwan::kSectionAliases: return "aliases";
                case qwan::kSectionPins: return "pins";
                case qwan::kSectionDocs: return "docs";
                case qwan::kSectionContent: return "content";
                case qwan::kSectionVocab: return "vocab";
                case qwan::kSectionPostings: return "postings";
                case qwan::kSectionDocLen: return "doclen";
                case qwan::kSectionSymbols: return "symbols";
                case qwan::kSectionSym: return "sym";
                case qwan::kSectionSymSpan: return "sym_span";
                case qwan::kSectionPost: return "sym_posts";
                case qwan::kSectionEdgeOff: return "edge_off";
                case qwan::kSectionEdge: return "edges";
                case qwan::kSectionRule: return "rules";
                case qwan::kSectionRuleCond: return "rule_cond";
                case qwan::kSectionHv: return "hv";
                case qwan::kSectionRop: return "rop";
                case qwan::kSectionStateRules: return "state_rules";
                case qwan::kSectionLogicRules: return "logic_rules";
                case qwan::kSectionEvidence: return "evidence";
                case qwan::kSectionNativeCode: return "native_code";
                case qwan::kSectionNativeMeta: return "native_meta";
                case qwan::kSectionChunkTable: return "chunk_table";
                case qwan::kSectionGenVocab: return "gen_vocab";
                case qwan::kSectionCtxIndex: return "gen_ctx";
                case qwan::kSectionTransOff: return "gen_trans_off";
                case qwan::kSectionTransData: return "gen_trans";
                case qwan::kSectionTernaryOff: return "gen_tern_off";
                case qwan::kSectionTernary: return "gen_ternary";
                case qwan::kSectionTernWOff: return "gen_ternw_off";
                case qwan::kSectionTernW: return "gen_ternw";
                case qwan::kSectionTernRepeat: return "tern_blocks";
                case qwan::kSectionMtp: return "gen_mtp";
                case qwan::kSectionIntent: return "intent_seeds";
                case qwan::kSectionTypeSchema: return "type_schema";
                case qwan::kSectionCues: return "cues";
                default: return "unknown";
            }
        };
        std::cout << "section bytes:\n";
        for (const auto& s : sections) {
            if (s.bytes.empty()) continue;
            std::cout << "  " << section_name(s.id) << " " << s.bytes.size()
                      << " (count=" << s.count << ")\n";
        }
        double total_section_bytes = 0;
        for (const auto& s : sections) total_section_bytes += double(s.bytes.size());
        std::cout << "density: bytes_per_doc="
                  << (docs.empty() ? 0.0 : total_section_bytes / double(docs.size()))
                  << " answerable_docs="
                  << std::count_if(docs.begin(), docs.end(), [](const DocRec& d) {
                         return (d.flags & qwan::kDocHasAnswer) != 0;
                     }) << "\n";
    }
    // (end section size report)

    const uint64_t index_off = v11::align_up(sizeof(v11::QbinHeaderV1_1), v11::CACHE_ALIGN);
    uint64_t offset = index_off + 8 + sections.size() * sizeof(v11::QbinSectionEntryV1_1);
    std::vector<v11::QbinSectionEntryV1_1> index;
    index.reserve(sections.size());
    std::map<uint32_t, uint64_t> section_off;
    auto section_align = [](uint32_t id) -> uint64_t {
        switch (id) {
            case qwan::kSectionStrings:
            case qwan::kSectionContent:
            case qwan::kSectionPost:
            case qwan::kSectionEdge:
            case qwan::kSectionSym:
            case qwan::kSectionVocab:
            case qwan::kSectionPostings:
                return v11::PAGE_ALIGN;
            default:
                return v11::CACHE_ALIGN;
        }
    };
    for (const auto& s : sections) {
        offset = v11::align_up(offset, section_align(s.id));
        v11::QbinSectionEntryV1_1 e {};
        e.id = s.id;
        e.flags = 0;
        e.offset = offset;
        e.size = s.bytes.size();
        e.count = s.count;
        index.push_back(e);
        section_off[s.id] = offset;
        offset += s.bytes.size();
    }
    const uint64_t footer_off = v11::align_up(offset, v11::CACHE_ALIGN);
    const uint64_t file_size = footer_off + sizeof(v11::QbinFooterTrailer);

    v11::QbinHeaderV1_1 header {};
    std::memcpy(header.magic, v11::QBIN_V1_1_MAGIC, 8);
    header.version_major = v11::QBIN_VERSION_MAJOR;
    header.version_minor = v11::QBIN_VERSION_MINOR;
    header.flags = 0;
    if (!b.native_code.empty()) header.flags |= 1u;
    header.flags |= 2u;  // strict grounding
    if (ternary_only && ternary_validated)
        header.flags |= 4u;  // bit 2: all weight sections ternary-validated
    header.sym_count = static_cast<uint32_t>(b.syms.size());
    header.chunk_count = static_cast<uint32_t>(b.chunks.size());
    header.state_rule_count = static_cast<uint32_t>(b.state_rules.size());
    header.logic_rule_count = static_cast<uint32_t>(b.logic_rules.size());
    header.evidence_link_count = static_cast<uint32_t>(b.evidence_links.size());
    header.template_count = 0;  // templates are not model data
    auto off_of = [&](uint32_t id) -> uint64_t {
        auto it = section_off.find(id);
        return it == section_off.end() ? 0 : it->second;
    };
    header.sym_table_off = off_of(qwan::kSectionSym);
    header.string_pool_off = off_of(qwan::kSectionStrings);
    header.string_pool_size = b.strings.pool.size();
    header.post_off_off = off_of(qwan::kSectionSymSpan);
    header.post_data_off = off_of(qwan::kSectionPost);
    header.edge_off_off = off_of(qwan::kSectionEdgeOff);
    header.edge_data_off = off_of(qwan::kSectionEdge);
    header.state_rules_off = off_of(qwan::kSectionStateRules);
    header.logic_rules_off = off_of(qwan::kSectionLogicRules);
    header.evidence_off = off_of(qwan::kSectionEvidence);
    header.templates_off = 0;   // retired field
    header.native_code_off = off_of(qwan::kSectionNativeCode);
    header.native_code_size = b.native_code.size();
    header.chunk_table_off = off_of(qwan::kSectionChunkTable);
    header.footer_off = footer_off;
    header.header_hash64 = v11::header_hash(header);

    std::error_code ec;
    fs::create_directories(out_path.parent_path(), ec);
    if (ec && !out_path.parent_path().empty()) {
        error = "cannot create output directory: " + ec.message();
        return false;
    }
    std::ofstream f(out_path, std::ios::binary | std::ios::trunc);
    if (!f) { error = "cannot open output " + out_path.string(); return false; }

    auto write_zeros = [&](uint64_t bytes) {
        static const char zero[4096] = {0};
        while (bytes > 0) {
            size_t chunk = static_cast<size_t>(std::min<uint64_t>(bytes, sizeof(zero)));
            f.write(zero, static_cast<std::streamsize>(chunk));
            bytes -= chunk;
        }
    };
    f.write(reinterpret_cast<const char*>(&header), sizeof(header));
    write_zeros(index_off - sizeof(header));
    const uint32_t section_count = static_cast<uint32_t>(sections.size());
    f.write(reinterpret_cast<const char*>(&section_count), sizeof(section_count));
    write_zeros(4);
    f.write(reinterpret_cast<const char*>(index.data()),
            static_cast<std::streamsize>(index.size() * sizeof(v11::QbinSectionEntryV1_1)));
    uint64_t wrote = index_off + 8 + index.size() * sizeof(v11::QbinSectionEntryV1_1);
    for (size_t i = 0; i < sections.size(); ++i) {
        if (wrote < index[i].offset) {
            write_zeros(index[i].offset - wrote);
            wrote = index[i].offset;
        }
        f.write(reinterpret_cast<const char*>(sections[i].bytes.data()),
                static_cast<std::streamsize>(sections[i].bytes.size()));
        wrote += sections[i].bytes.size();
    }
    if (wrote < footer_off) { write_zeros(footer_off - wrote); wrote = footer_off; }
    v11::QbinFooterTrailer footer {};
    footer.total_file_size = file_size;
    footer.whole_file_hash64 = 0;
    std::memcpy(footer.end_magic, v11::QBIN_V1_1_END, 8);
    f.write(reinterpret_cast<const char*>(&footer), sizeof(footer));
    f.flush();
    if (!f) { error = "write failed (disk full?)"; return false; }
    f.close();

    // Hash the finished image up to the footer, then patch the footer in place.
    uint64_t hash = 1469598103934665603ull;
    {
        std::ifstream in(out_path, std::ios::binary);
        if (!in) { error = "cannot reopen output for hashing"; return false; }
        std::vector<char> buf(1 << 20);
        uint64_t left = footer_off;
        while (left > 0) {
            size_t want = static_cast<size_t>(std::min<uint64_t>(left, buf.size()));
            in.read(buf.data(), static_cast<std::streamsize>(want));
            std::streamsize got = in.gcount();
            if (got <= 0) break;
            const uint8_t* p = reinterpret_cast<const uint8_t*>(buf.data());
            for (std::streamsize k = 0; k < got; ++k) {
                hash ^= p[k];
                hash *= 1099511628211ull;
            }
            left -= static_cast<uint64_t>(got);
        }
    }
    footer.whole_file_hash64 = hash;
    {
        std::fstream patch(out_path, std::ios::binary | std::ios::in | std::ios::out);
        if (!patch) { error = "cannot patch footer"; return false; }
        patch.seekp(static_cast<std::streamoff>(footer_off));
        patch.write(reinterpret_cast<const char*>(&footer), sizeof(footer));
        patch.flush();
        if (!patch) { error = "footer patch failed"; return false; }
    }
    return true;
}

void usage() {
    std::cout <<
        "Usage: qwan-studio compile [options]\n"
        "  --dataset DIR     dataset root (default: ./dataset)\n"
        "  --out FILE        output path (default: ./compiled/qwan.qbin)\n"
        "  --no-corpus       skip dataset/data/corpus\n"
        "  --no-expanded     skip dataset/data + dataset/reasoning\n"
        "  --no-dialogue     skip dialogue + reasoning traces\n"
        "  --no-code         skip dataset/data/python + dataset/reasoning/specs\n"
        "  --no-scraped      skip dataset/scraped/{docs,traces}\n"
        "  --no-dedup        keep exact-duplicate bodies (normalized hash)\n"
        "  --jobs N          worker threads for read+tokenize (0=all cores;\n"
        "                    default: $QWAN_JOBS or hardware_concurrency)\n"
        "  --ternary-only    refuse to write if any ternary weight lane is invalid\n"
        "  --incremental     skip files unchanged since the last successful\n"
        "                    compile (state: <dataset>/metadata/compile_state.json)\n"
        "  --limit N         cap each source at N documents (testing)\n"
        "  --verbose         progress on stderr\n"
        "  --help            this text\n";
}

}  // namespace

int qwan_compile_main(int argc, char** argv) {
    Options opt;
    // Dataset default: $QWAN_ROOT/dataset when the env is set (the global
    // qwan-studio wrapper exports it), so compile works from any cwd.
    {
        const char* root = std::getenv("QWAN_ROOT");
        opt.dataset = (root && *root) ? fs::path(root) / "dataset"
                                      : fs::path("dataset");
    }
    opt.out = "compiled/qwan.qbin";
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&](const char* what) -> std::string {
            if (i + 1 >= argc) {
                std::cerr << "qwan-studio compile: " << what << " needs a value\n";
                return {};
            }
            return argv[++i];
        };
        if (a == "--dataset") opt.dataset = next("--dataset");
        else if (a == "--out" || a == "-o") opt.out = next("--out");
        else if (a == "--no-corpus") opt.corpus = false;
        else if (a == "--no-expanded") opt.expanded = false;
        else if (a == "--no-dialogue") opt.dialogue = false;
        else if (a == "--no-code") opt.code = false;
        else if (a == "--no-scraped") opt.scraped = false;
        else if (a == "--no-dedup") opt.dedup = false;
        else if (a == "--jobs") opt.jobs = std::stoi(next("--jobs"));
        else if (a == "--ternary-only") opt.ternary_only = true;
        else if (a == "--incremental") opt.incremental = true;
        else if (a == "--verbose" || a == "-v") opt.verbose = true;
        else if (a == "--limit") opt.limit = static_cast<size_t>(std::stoull(next("--limit")));
        else if (a == "--help" || a == "-h") { usage(); return 0; }
        else { std::cerr << "qwan-studio compile: unknown option " << a << "\n"; return 2; }
        if (opt.dataset.empty() || opt.out.empty()) return 2;
    }

    fs::path dataset = opt.dataset;
    if (!fs::exists(dataset / "metadata") && fs::exists(dataset / "dataset" / "metadata")) {
        dataset = dataset / "dataset";
    }
    if (!fs::exists(dataset)) {
        std::cerr << "qwan-studio compile: dataset not found: " << dataset << "\n";
        return 1;
    }

    const auto start = std::chrono::steady_clock::now();
    std::cerr << "qwan-studio compile: dataset " << dataset << "\n";
    Builder b;

    if (opt.dialogue) {
        fs::path pat = dataset / "personality" / "patterns";
        if (!fs::exists(pat)) pat = dataset / "dialogue" / "patterns";
        if (fs::exists(pat)) {
            std::error_code ec;
            for (const auto& entry : fs::directory_iterator(pat, ec)) {
                if (ec) break;
                if (!entry.is_regular_file()) continue;
                if (entry.path().extension() != ".jsonl") continue;
                if (entry.path().filename() == "shorthand.jsonl") continue;
                add_jsonl_patterns(b, entry.path());
            }
            add_aliases(b, pat / "shorthand.jsonl");
        }
    }
    fs::path engine_pins = dataset / "metadata" / "pins" / "python.json";
    if (!fs::exists(engine_pins)) engine_pins = dataset / "python" / "PINS.json";
    if (fs::exists(engine_pins)) add_pins(b, engine_pins);

    // Collect the full work list, then stage in parallel and merge on this
    // thread in sorted order so the .qbin is identical for any --jobs.
    std::vector<WorkItem> work;
    std::unordered_set<std::string> seen;
    fs::path persona = dataset / "personality" / "persona.json";
    if (fs::exists(persona) && seen.insert(persona.string()).second) {
        WorkItem w;
        w.display_path = persona.string(); w.mode = WorkMode::kRaw; w.file = persona;
        w.kind = "persona"; w.lang = "json"; w.source = "qwan"; w.group = "persona";
        push_work(work, std::move(w));
    }
    fs::path recall = dataset / "personality" / "memory" / "recall_rules.json";
    if (!fs::exists(recall)) recall = dataset / "memory" / "recall_rules.json";
    if (fs::exists(recall) && seen.insert(recall.string()).second) {
        WorkItem w;
        w.display_path = recall.string(); w.mode = WorkMode::kRaw; w.file = recall;
        w.kind = "rules"; w.lang = "json"; w.source = "qwan"; w.group = "persona";
        push_work(work, std::move(w));
    }
    g_inc_state_path = dataset / "metadata" / "compile_state.json";
    if (opt.incremental) {
        g_incremental = true;
        inc_load_state();
        std::cerr << "qwan-studio compile: incremental (state "
                  << g_inc_seen.size() << " files)\n";
    } else {
        // Full compile: reset the mtime map so the saved state reflects this
        // compile only (an incremental run then skips everything unchanged).
        g_inc_seen.clear();
        g_inc_now.clear();
        g_incremental = true;  // record mtimes + save state, no skipping
    }
    if (opt.dialogue) {
        collect_dialogue(work, seen, dataset, opt.limit);
        collect_reasoning_traces(work, seen, dataset, opt.limit);
    }
    if (opt.expanded) collect_expanded(work, seen, dataset, opt.limit);
    if (opt.corpus) collect_corpus(work, seen, dataset, opt.limit);
    if (opt.code) collect_code_tree(work, seen, dataset, opt.limit);
    if (opt.scraped) load_scraped(work, seen, dataset, opt.limit);
    std::sort(work.begin(), work.end(),
              [](const WorkItem& a, const WorkItem& c) { return a.sort_key < c.sort_key; });

    const unsigned jobs = resolve_jobs(opt.jobs);
    const size_t discovered = work.size();
    if (opt.verbose)
        std::cerr << "  files discovered: " << discovered << " (jobs=" << jobs << ")\n";

    const auto stage_start = std::chrono::steady_clock::now();
    std::vector<StagedDoc> staged(work.size());
    if (jobs <= 1 || work.size() <= 1) {
        for (size_t i = 0; i < work.size(); ++i) staged[i] = stage_work(work[i]);
    } else {
        std::atomic<size_t> next_idx{0};
        unsigned nworkers = std::min<unsigned>(jobs, static_cast<unsigned>(work.size()));
        std::vector<std::thread> pool;
        pool.reserve(nworkers);
        for (unsigned t = 0; t < nworkers; ++t) {
            pool.emplace_back([&]() {
                for (;;) {
                    size_t i = next_idx.fetch_add(1, std::memory_order_relaxed);
                    if (i >= work.size()) break;
                    staged[i] = stage_work(work[i]);
                }
            });
        }
        for (auto& th : pool) th.join();
    }
    const auto stage_done = std::chrono::steady_clock::now();

    const auto merge_start = stage_done;
    std::unordered_map<std::string, size_t> group_counts;
    std::unordered_set<uint64_t> seen_hashes;
    if (opt.dedup) seen_hashes.reserve(work.size() * 2);
    size_t dedup_skipped = 0;
    for (size_t i = 0; i < work.size(); ++i) {
        StagedDoc& s = staged[i];
        if (!s.ok) {
            if (opt.verbose)
                std::cerr << "  skip " << work[i].display_path << ": " << s.skip_reason << "\n";
            continue;
        }
        if (opt.dedup && !seen_hashes.insert(s.hash).second) {
            ++dedup_skipped;
            continue;
        }
        ++group_counts[work[i].group];
        b.add_staged(work[i].display_path, std::move(s));
    }
    const auto merge_done = std::chrono::steady_clock::now();
    double stage_s = std::chrono::duration<double>(stage_done - stage_start).count();
    double merge_s = std::chrono::duration<double>(merge_done - merge_start).count();
    if (opt.verbose) {
        std::cerr << "  read+tokenize: " << stage_s << "s (jobs=" << jobs << ")\n";
        std::cerr << "  merge (intern+postings+symbols): " << merge_s << "s\n";
    }
    std::cerr << "dedup skipped: " << dedup_skipped << "\n";
    auto print_group = [&](const char* group, const char* label) {
        auto it = group_counts.find(group);
        std::cerr << "qwan-studio compile: " << label << ": " << (it == group_counts.end() ? 0 : it->second) << "\n";
    };
    if (opt.dialogue) {
        print_group("dialogue", "dialogue documents");
        if (fs::exists(dataset / "reasoning" / "traces")) print_group("traces", "reasoning traces");
    }
    if (opt.expanded) print_group("expanded", "expanded documents");
    if (opt.corpus) print_group("corpus", "corpus documents");
    if (opt.code) print_group("code", "code/docs documents");
    if (opt.scraped) print_group("scraped", "scraped documents");
    if (opt.verbose) {
        for (const auto& [g, n] : group_counts)
            std::cerr << "  group " << g << ": " << n << "\n";
    }
    const auto walked = std::chrono::steady_clock::now();
    std::cerr << "qwan-studio compile: indexing complete — " << b.docs.size() << " docs, "
              << b.postings.size() << " terms, " << b.strings.pool.size() << " string bytes, "
              << b.content.size() << " content bytes\n";

    std::string err;
    if (!write_qbin(opt.out, b, b.total_tokens, err, opt.ternary_only)) {
        std::cerr << "qwan-studio compile: " << err << "\n";
        return 1;
    }
    const auto done = std::chrono::steady_clock::now();
    if (g_incremental) inc_save_state();
    double walk_s = std::chrono::duration<double>(walked - start).count();
    double total_s = std::chrono::duration<double>(done - start).count();
    std::error_code ec;
    uint64_t bytes = fs::file_size(opt.out, ec);
    if (ec) bytes = 0;
    std::cout << "wrote " << opt.out << " (" << bytes << " bytes)\n";
    std::cout << "documents=" << b.docs.size()
              << " terms=" << b.postings.size()
              << " patterns=" << b.patterns.size()
              << " symbols=" << b.symbols.size() << "\n";
    std::cout << "reasoning: syms=" << b.syms.size()
              << " postings=" << b.sym_posts.size()
              << " edges=" << b.edges.size()
              << " rules=" << b.rules.size()
              << " types=" << b.type_schema.size()
              << " cues=" << b.cues.size() << "\n";
    std::cout << "walk=" << walk_s << "s total=" << total_s << "s\n";
    return 0;
}
