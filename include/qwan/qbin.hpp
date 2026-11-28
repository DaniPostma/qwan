#pragma once

// ---------------------------------------------------------------------------
// QWAN Binary (.qbin) — public format + runtime API.
//
// A .qbin is a single mmap-friendly file containing everything the runtime
// needs: authored dialogue patterns, aliases, PINS constraints, the document
// bank (corpus + expanded + dialogue), a BM25 inverted index, a symbol/evidence
// index, a sparse typed graph, inference rules, intent seeds/type schema,
// corpus-attested cues, and a string table. No dataset directory is required
// at runtime; templates are not model data and are never stored in a .qbin.
//
// Layout:
//   QbinHeader
//   SectionEntry[section_count]
//   section payloads (8-byte aligned)
//
// Reasoning sections (SYM/SYMSPAN/POST/EDGE/RULE) are optional:
// version-1 files written before them still load and fall back to BM25.
//
// All integers are little-endian. Records are POD structs with fixed widths.
// ---------------------------------------------------------------------------

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <string_view>
#include <unordered_set>
#include <vector>

#include "qwan/qbin_v1_1_format.hpp"

namespace qwan {

// Dense semantic embedding dimension of the neural embedder
// (sentence-transformers/all-MiniLM-L6-v2, 384-d). The deterministic
// feature-hashing fallback also projects into this same width.
constexpr uint32_t kEmbedDim = 384;

namespace detail {

inline uint64_t fnv1a64(std::string_view text) {
    uint64_t h = 1469598103934665603ull;
    for (unsigned char c : text) {
        h ^= c;
        h *= 1099511628211ull;
    }
    return h;
}

inline bool token_byte(unsigned char c) {
    return std::isalnum(c) != 0 || c == '_' || c >= 128;
}

inline bool stopword(std::string_view w) {
    static const std::unordered_set<std::string_view> kStop = {
        "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can",
        "could", "did", "do", "does", "for", "from", "had", "has", "have", "he",
        "her", "here", "him", "his", "how", "i", "if", "in", "into", "is", "it",
        "its", "just", "me", "my", "no", "not", "of", "on", "or", "our", "out",
        "she", "should", "so", "some", "such", "than", "that", "the", "their",
        "them", "then", "there", "these", "they", "this", "to", "too", "up",
        "us", "was", "we", "were", "what", "when", "where", "which", "who",
        "why", "will", "with", "would", "you", "your", "yours", "im", "ive",
        "dont", "doesnt", "didnt", "cant", "wont", "isnt", "arent", "wasnt",
    };
    return kStop.find(w) != kStop.end();
}

// Lowercase alphanumeric/_ tokenizer. Tokens shorter than 2 or stopwords are
// dropped. Must stay identical between compile and runtime.
// Signed random-projection (feature-hashing) embedding. Each word contributes
// a full-token feature and character 3-grams (so typos and morphology stay
// close), mapped into kEmbedDim signed buckets and L2-normalized.
inline void embed_feature(float* v, const std::string& feat, float weight) {
    const uint64_t h = fnv1a64(feat);
    const uint32_t idx = static_cast<uint32_t>(h % kEmbedDim);
    const float sign = ((h >> 32) & 1ull) ? 1.0f : -1.0f;
    v[idx] += sign * weight;
}
inline void embed_text(std::string_view text, float* out) {
    for (uint32_t i = 0; i < kEmbedDim; ++i) out[i] = 0.0f;
    size_t i = 0;
    while (i < text.size()) {
        unsigned char c = static_cast<unsigned char>(text[i]);
        if (!(std::isalnum(c) || c == '_' || c == '\'')) { ++i; continue; }
        size_t start = i;
        while (i < text.size()) {
            unsigned char d = static_cast<unsigned char>(text[i]);
            if (!(std::isalnum(d) || d == '_' || d == '\'')) break;
            ++i;
        }
        std::string w;
        w.reserve(i - start);
        for (size_t k = start; k < i; ++k)
            w.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(text[k]))));
        embed_feature(out, "w:" + w, 1.0f);
        if (w.size() >= 3) {
            const std::string b = "^" + w + "$";
            for (size_t k = 0; k + 3 <= b.size(); ++k)
                embed_feature(out, "t:" + b.substr(k, 3), 0.30f);
        }
    }
    double norm = 0.0;
    for (uint32_t k = 0; k < kEmbedDim; ++k) norm += static_cast<double>(out[k]) * out[k];
    if (norm > 1e-12) {
        const float inv = static_cast<float>(1.0 / std::sqrt(norm));
        for (uint32_t k = 0; k < kEmbedDim; ++k) out[k] *= inv;
    }
}
inline double embed_cosine(const float* a, const float* b) {
    double dot = 0.0, na = 0.0, nb = 0.0;
    for (uint32_t i = 0; i < kEmbedDim; ++i) {
        dot += static_cast<double>(a[i]) * b[i];
        na += static_cast<double>(a[i]) * a[i];
        nb += static_cast<double>(b[i]) * b[i];
    }
    if (na <= 1e-12 || nb <= 1e-12) return 0.0;
    return dot / std::sqrt(na * nb);
}

inline void tokenize_hashed(std::string_view text, std::vector<uint64_t>& out) {
    size_t i = 0;
    while (i < text.size()) {
        unsigned char c = static_cast<unsigned char>(text[i]);
        if (!token_byte(c)) { ++i; continue; }
        size_t start = i;
        while (i < text.size() && token_byte(static_cast<unsigned char>(text[i]))) ++i;
        std::string_view w = text.substr(start, i - start);
        if (w.size() < 2 || w.size() > 64) continue;
        bool ascii = true;
        std::string lower;
        lower.reserve(w.size());
        for (unsigned char ch : w) {
            if (ch >= 128) { ascii = false; break; }
            lower.push_back(static_cast<char>(std::tolower(ch)));
        }
        std::string_view norm = ascii ? std::string_view(lower) : w;
        if (ascii && stopword(norm)) continue;
        out.push_back(fnv1a64(norm));
    }
}

}  // namespace detail

namespace runtime_text {
inline std::string lower(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return s;
}
inline std::string trim(const std::string& s) {
    size_t a = s.find_first_not_of(" \t\r\n");
    if (a == std::string::npos) return "";
    size_t b = s.find_last_not_of(" \t\r\n");
    return s.substr(a, b - a + 1);
}
inline std::string canonical(const std::string& raw) {
    std::string out;
    for (unsigned char c : raw) {
        if (std::isalnum(c)) out.push_back(static_cast<char>(std::tolower(c)));
    }
    return out;
}
inline std::vector<std::string> words(const std::string& s) {
    std::vector<std::string> out;
    std::string cur;
    for (unsigned char c : s) {
        if (std::isalnum(c) || c == '_') {
            cur.push_back(static_cast<char>(std::tolower(c)));
        } else if (!cur.empty()) {
            out.push_back(cur);
            cur.clear();
        }
    }
    if (!cur.empty()) out.push_back(cur);
    return out;
}
}  // namespace runtime_text

constexpr char kQbinMagic[8] = {'Q', 'W', 'A', 'N', 'B', 'I', 'N', '\0'};
constexpr uint32_t kQbinVersion = 1;
constexpr uint32_t kQbinHeaderSize = 64;

enum SectionId : uint32_t {
    kSectionMeta = 1,
    kSectionStrings = 2,
    kSectionPatterns = 3,
    kSectionAliases = 4,
    kSectionPins = 5,
    kSectionDocs = 6,
    kSectionContent = 7,
    kSectionVocab = 8,
    kSectionPostings = 9,
    kSectionDocLen = 10,
    kSectionSymbols = 11,
    // Sparse reasoning layer (optional: older .qbin files still load).
    kSectionSym = 12,        // SymRec[]: term + document symbols
    kSectionSymSpan = 13,    // SymSpanRec[]: CSR row per symbol
    kSectionPost = 14,       // SymPostRec[]: symbol -> document postings
    kSectionEdgeOff = 15,    // uint32[sym_count + 1]: CSR row offsets
    kSectionEdge = 16,       // EdgeRec[]: typed graph edges
    kSectionRule = 17,       // RuleRec[]: condition -> conclusion rules
    kSectionRuleCond = 18,   // uint32[]: rule condition symbol ids
    // v1.1 reasoning / state layer.
    kSectionStateRules = 20,     // v1_1::QbinStateRuleV1_1[]
    kSectionLogicRules = 21,     // v1_1::QbinLogicRuleV1_1[]
    kSectionEvidence = 22,       // v1_1::QbinEvidenceLink[]
    kSectionNativeCode = 24,     // raw kernel bytes
    kSectionNativeMeta = 25,     // v1_1::QbinNativeKernelMeta[]
    kSectionChunkTable = 26,     // v1_1::QbinChunkMetaV1_1[]
    // v1.1 generative layer.
    kSectionGenVocab = 27,       // v1_1::GenVocabEntry[]
    kSectionCtxIndex = 28,       // v1_1::GenCtxBucket[] sorted by ctx_hash
    kSectionTransOff = 29,       // uint32_t[node_count + 1]
    kSectionTransData = 30,      // v1_1::GenTransition[]
    kSectionTernaryOff = 31,     // uint32_t[node_count + 1]
    kSectionTernary = 32,        // v1_1::GenTernaryBlock16[]
    kSectionMtp = 33,            // v1_1::GenMtpEntry[] per node
    // Bipolar VSA hypervectors (packed {-1,+1} bits, Hadamard binding = XOR).
    kSectionHv = 34,             // HvRec[sym_count]: symbol hypervectors
    kSectionRop = 35,            // HvRec[rule_count]: precomputed rule operators
    // Intent-conditioned controller data. Templates are intentionally NOT a
    // .qbin section: fixed social replies live in engine source; composed
    // answers are produced by the neural composer. Only compiler-transformed
    // data lives here: seed text -> neural embedding, the structural answer
    // type schema, and corpus-attested cue phrases.
    kSectionIntent = 36,          // IntentSeedRec[]: intent + seed text + neural embedding
    kSectionTypeSchema = 37,      // TypeRec[]: structural answer-type schema (kind/range/cardinality)
    kSectionCues = 38,            // CueRec[]: compiler-verified, corpus-attested cue phrases
    // Real ternary weight layer (learned from dataset statistics at compile
    // time; per-lane trits, CSR per generative node).
    kSectionTernWOff = 39,        // uint32_t[node_count + 1]: CSR row offsets
    kSectionTernW = 40,           // v1_1::GenTernWRow[node_count]
    // (kSectionTernWOff data blocks reuse kSectionTernary's block format)
    kSectionTernRepeat = 41,      // GenTernaryBlock16[]: learned anti-repetition weight vector
};

enum DocFlags : uint32_t {
    kDocHasAnswer = 1u << 0,
    kDocIsCode = 1u << 1,
    kDocIsReasoning = 1u << 2,
    kDocIsCorpus = 1u << 3,
};

// Symbol kinds in the SYM table.
enum SymKind : uint32_t {
    kSymUnknown = 0,
    kSymTerm = 1,     // token hash; key = 64-bit token hash
    kSymDoc = 2,      // document/record node; name = path, doc = doc id
    kSymEntity = 3,   // named entity (reserved for graph expansion)
    // Code knowledge-graph nodes (v1.1 compiler): scanned from code docs.
    // Ids live in a third block between term symbols and document symbols, so
    // the runtime invariant doc_base == sym_count - doc_count still holds.
    kSymFunction = 4, // function/method definition; name = symbol name
    kSymClass = 5,    // class/struct/namespace; name = symbol name
    kSymInclude = 6,  // #include target; name = header path
};

// Relation ids on EDGE rows.
enum RelId : uint16_t {
    kRelNone = 0,
    kRelDocTerm = 1,  // document -> term it contains
    kRelRule = 2,     // rule -> conclusion
    kRelEntity = 3,   // entity -> entity (code graph: defines/calls/includes/
                      // derives edges use this reserved slot's id space, with
                      // the concrete relation carried on EdgeRec.rel below)
    kRelDefines = 4,  // doc -> code symbol it defines
    kRelCalls = 5,    // function symbol -> function symbol it mentions/calls
    kRelIncludes = 6, // function/class/doc symbol -> include target symbol
    kRelDerives = 7,  // class symbol -> base class symbol
};

// High bit in a RuleCond entry marks a negated condition.
constexpr uint32_t kRuleCondNegated = 0x80000000u;

#pragma pack(push, 1)

struct QbinHeader {
    char magic[8];
    uint32_t version;
    uint32_t header_size;
    uint32_t section_count;
    uint32_t flags;
    uint64_t file_size;
    uint64_t created_unix;
    uint64_t doc_count;
    uint64_t posting_count;
    uint64_t reserved[1];
};
static_assert(sizeof(QbinHeader) == 64, "QbinHeader must be 64 bytes");

struct SectionEntry {
    uint32_t id;
    uint32_t type;
    uint64_t offset;
    uint64_t size;
    uint64_t count;
    uint32_t crc32;
    uint32_t flags;
};
static_assert(sizeof(SectionEntry) == 40, "SectionEntry must be 40 bytes");

// Offset/length into the STRINGS section.
struct StrRef {
    uint32_t off = 0;
    uint32_t len = 0;
};

struct PatternRec {
    StrRef intent;
    StrRef act;
    StrRef move;
    StrRef reg;
    StrRef text;
};
static_assert(sizeof(PatternRec) == 40, "PatternRec must be 40 bytes");

struct AliasRec {
    StrRef alias;
    StrRef intent;
};
static_assert(sizeof(AliasRec) == 16, "AliasRec must be 16 bytes");

struct PinRec {
    StrRef id;
    StrRef domain;
    StrRef rule;
    float weight;
    uint32_t hard;
};
static_assert(sizeof(PinRec) == 32, "PinRec must be 32 bytes");

struct DocRec {
    StrRef path;
    StrRef kind;
    StrRef lang;
    StrRef source;
    StrRef meta;      // category / subject / title
    StrRef question;  // user prompt, title, or empty
    StrRef answer;    // assistant reply / context / empty
    uint64_t content_off;
    uint64_t content_len;
    uint32_t tokens;
    uint32_t flags;
};
static_assert(sizeof(DocRec) == 80, "DocRec must be 80 bytes");

// Sorted by hash. Postings are PostingRec[post_count] at post_off.
struct VocabRec {
    uint64_t hash;
    uint32_t df;
    uint32_t post_off;
    uint32_t post_count;
    uint32_t reserved;
};
static_assert(sizeof(VocabRec) == 24, "VocabRec must be 24 bytes");

struct PostingRec {
    uint32_t doc;
    uint32_t tf;
};
static_assert(sizeof(PostingRec) == 8, "PostingRec must be 8 bytes");

struct SymbolRec {
    StrRef name;
    uint32_t doc;
    uint32_t line;
};
static_assert(sizeof(SymbolRec) == 16, "SymbolRec must be 16 bytes");

// ---- sparse reasoning layer -------------------------------------------------

// One node in the reasoning graph. Term symbols use the 64-bit token hash as
// `key` and have an empty `name`; document symbols point at a DocRec via
// `doc`. Symbol id 0 is reserved as "unknown".
struct SymRec {
    uint64_t key;     // token hash for terms, 0 otherwise
    StrRef name;      // display string (document path / entity name)
    uint32_t kind;    // SymKind
    uint32_t doc;     // DocRec id for document/entity symbols
};
static_assert(sizeof(SymRec) == 24, "SymRec must be 24 bytes");

// CSR row for the symbol -> document posting list (indexed by symbol id).
struct SymSpanRec {
    uint32_t off;
    uint32_t count;
};
static_assert(sizeof(SymSpanRec) == 8, "SymSpanRec must be 8 bytes");

struct SymPostRec {
    uint32_t doc;      // document id
    uint32_t tf;       // term frequency (weight derived from tf at query time)
};
static_assert(sizeof(SymPostRec) == 8, "SymPostRec must be 8 bytes");

// CSR graph edge. Rows are delimited by kSectionEdgeOff (sym_count + 1).
struct EdgeRec {
    uint32_t dst;      // destination symbol id
    uint16_t rel;      // RelId
    int16_t weight;    // -32768..32767 (signed for penalty edges)
};
static_assert(sizeof(EdgeRec) == 8, "EdgeRec must be 8 bytes");

// IF conditions THEN conclusion. Conditions are symbol ids in kSectionRuleCond;
// `cond_off`/`cond_count` slice that array. The conclusion is a symbol id.
struct RuleRec {
    uint32_t cond_off;
    uint16_t cond_count;
    uint16_t flags;    // reserved
    uint32_t concl;    // conclusion symbol id
    int16_t weight;    // confidence 0..1000
    uint16_t rel;      // RelId produced by the rule
};
static_assert(sizeof(RuleRec) == 16, "RuleRec must be 16 bytes");

// Output frame: {slot} text. `slots` is a bitmask of known slot kinds.
// Bipolar VSA hypervector: 512 dimensions packed as {-1,+1} sign bits.
// Binding is elementwise Hadamard product = bitwise XOR; unbinding is the same
// operation because every bipolar element is its own inverse.
constexpr uint32_t kHvWords = 8;
constexpr uint32_t kHvDim = kHvWords * 64;

struct HvRec {
    uint64_t w[kHvWords];
};
static_assert(sizeof(HvRec) == kHvWords * 8, "HvRec must be packed words");

// Deterministic bipolar hypervector for a symbol id. Uses splitmix64 so the
// compiler and runtime can regenerate the same vectors even on legacy files.
inline HvRec hv_make(uint32_t sym_id) {
    HvRec out {};
    uint64_t x = 0x5157414e56534131ull ^ (static_cast<uint64_t>(sym_id) * 0x9e3779b97f4a7c15ull);
    for (uint32_t i = 0; i < kHvWords; ++i) {
        uint64_t z = (x += 0x9e3779b97f4a7c15ull);
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ull;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebull;
        out.w[i] = z ^ (z >> 31);
    }
    if (sym_id == 0) {
        for (uint32_t i = 0; i < kHvWords; ++i) out.w[i] = 0;
    }
    return out;
}

// Bipolar binding / unbinding (elementwise product; self-inverse).
inline HvRec hv_bind(const HvRec& a, const HvRec& b) {
    HvRec out;
    for (uint32_t i = 0; i < kHvWords; ++i) out.w[i] = a.w[i] ^ b.w[i];
    return out;
}
inline HvRec& hv_xor_inplace(HvRec& a, const HvRec& b) {
    for (uint32_t i = 0; i < kHvWords; ++i) a.w[i] ^= b.w[i];
    return a;
}
inline double hv_cosine(const HvRec& a, const HvRec& b) {
    uint32_t diff = 0;
    for (uint32_t i = 0; i < kHvWords; ++i)
        diff += static_cast<uint32_t>(__builtin_popcountll(a.w[i] ^ b.w[i]));
    // Similarity of two bipolar vectors is 1 - 2 * fractional Hamming distance.
    return 1.0 - 2.0 * (static_cast<double>(diff) / static_cast<double>(kHvDim));
}

// Dense neural embedding record for an intent seed phrase (384-d MiniLM).
struct EmbRec {
    float v[kEmbedDim];
};
static_assert(sizeof(EmbRec) == kEmbedDim * sizeof(float), "EmbRec must be packed floats");

// Intent-NN seed: an intent label plus an example utterance and its neural
// embedding, computed at compile time by the embedding model.
struct IntentSeedRec {
    StrRef intent;
    StrRef text;
    EmbRec emb;
};
static_assert(sizeof(IntentSeedRec) == 16 + sizeof(EmbRec), "IntentSeedRec layout drifted");

// Structural answer-type schema. The .qbin defines WHAT each answer type is
// (kind, semantic range, cardinality, structural constraints). Which intent
// expects which type is engine policy, not model data.
enum TypeKind : uint32_t {
    kTypeAny = 0,
    kTypeText = 1,      // free text / conversational string
    kTypeScalar = 2,    // single grounded value (name, number, year, ...)
    kTypeSentence = 3,  // one subject-predicate sentence from evidence
    kTypeList = 4,      // ordered list of items
    kTypeFacts = 5,     // two or more independently grounded facts
};

enum TypeFlags : uint32_t {
    kTypeRequireGrounded = 1u << 0,       // every content item needs a proof witness
    kTypeRequireCue = 1u << 1,            // sentence must carry a type cue
    kTypeSubjectBeforeCue = 1u << 2,      // subject must precede the cue (definitions)
    kTypeOrdered = 1u << 3,               // list order is semantically meaningful
    kTypeDistinctEvidence = 1u << 4,      // facts must come from independent witnesses
};

struct TypeRec {
    StrRef name;        // schema id, e.g. "definition_sentence"
    StrRef kind;        // "any" | "scalar" | "sentence" | "list" | "facts"
    StrRef range;       // semantic range, e.g. "subject_definition"
    uint32_t min_items;
    uint32_t max_items; // 0 = unbounded
    uint32_t flags;
    uint32_t reserved;
};
static_assert(sizeof(TypeRec) == 40, "TypeRec must be 40 bytes");

// Compiler-verified cue phrase. Only phrases attested in enough corpus
// documents are emitted by the compiler; support/docs record the evidence.
struct CueRec {
    StrRef kind;        // "definition" | "step" | "causal" | "imperative"
    StrRef text;        // phrase as it occurs in the corpus (lowercase form)
    uint32_t support;   // total corpus occurrences
    uint32_t docs;      // distinct corpus documents containing it
};
static_assert(sizeof(CueRec) == 24, "CueRec must be 24 bytes");

struct MetaRec {
    StrRef key;
    StrRef value;
};
static_assert(sizeof(MetaRec) == 16, "MetaRec must be 16 bytes");

#pragma pack(pop)

// A node in a machine-checkable proof tree. Leaves are retrieved evidence
// documents or symbolic facts; internal nodes apply a typed relation (quiver
// edge) and combine premise provenances with the provenance semiring.
struct ProofNode {
    std::string id;           // "n0", "n1", ...
    std::string kind;         // evidence | rule | operator | verify | claim | plan | arithmetic | reject
    std::string label;        // human-readable content
    std::string rel;          // quiver relation: seed | mentions | implies | supports | verify | arith | plan | reject
    std::string src_type;     // quiver source type: Goal | Concept | Document | Hypothesis | Constraint
    std::string dst_type;     // quiver target type: Goal | Concept | Document | Hypothesis | Proof | Plan
    std::string token;        // provenance token for this node: e:doc7, r:3, o:metric, v:verify, ...
    std::string provenance;   // semiring polynomial over tokens (recomputed by verifier)
    uint32_t rule_id = 0xffffffffu;
    uint32_t doc_id = 0xffffffffu;
    std::vector<std::string> premises;  // node ids
    double weight = 1.0;
    // Local section values for the sheaf consistency gate. Dimension order for
    // evidence chains: [coverage, answer_overlap, type_ok, consistency_ok].
    std::vector<double> section;
};

// Proof-producing controller output for one ask() call.
struct ProofCertificate {
    bool admitted = false;    // proof checked and admitted
    bool abstained = false;   // no admissible proof; answer is an honest fallback
    std::string goal;         // typed goal text
    std::string claim;        // rendered answer/conclusion
    std::string root;         // root node id (empty if none)
    std::string rejection;    // reason when abstained
    double consistency_energy = 0.0;
    double consistency_threshold = 0.5;
    double spectral_gap_value = 1.0;
    double spectral_gap_threshold = 0.25;
    double confidence = 0.0;
    std::vector<ProofNode> nodes;
    std::string summary() const;
    std::string to_json() const;
};

struct AskOptions {
    bool trace = false;          // collect retrieval/plan diagnostics
    bool think = true;           // decompose/verify/synthesize pipeline (false = legacy flow)
    bool memory = true;          // update session topic/history
    bool reason_graph = true;    // sparse CSR graph/rule pass (false = BM25 only)
    bool prove = true;           // proof-producing controller + sheaf/provenance gate
    bool learn = true;           // online update of learned operator/rule weights
    bool llm_compose = true;     // compose admitted answers with the neural LLM composer
    bool semantic_rerank = true; // neural-embedding rerank of retrieved candidates
    double consistency_threshold = 0.5;  // sheaf consistency gate threshold
    double spectral_gap = 0.25;  // minimum sheaf Laplacian Fiedler gap (lambda2)
    size_t retrieve_top_k = 8;   // candidates scored per query
    size_t max_answer_chars = 4000;
    size_t max_hops = 2;         // deliberation hops over the sparse graph
    size_t beam_width = 8;       // live nodes kept per hop (top-K pruning)
    size_t max_active_syms = 64; // grounded symbols kept per query
    // Query-time creativity (0 = off/normal, 1-2 = creative): deeper proof
    // search, wider beam, more exploratory rule firing, novelty-weighted
    // surface selection. Changes derivation structure only — evidence,
    // verification, sheaf gate, and abstention are untouched. It never
    // invents facts; every leaf stays a compiled, provenanced fact.
    int creativity = 0;
    // Honest pushback (0 = off; 1 = "no + better plan"; 2 = plan + closest
    // known topic as an alternative question). Presentation only: appended to
    // abstained replies from compiled data (retrieval hits, salient terms);
    // never shown on admitted answers, never invents facts.
    int pushback = 0;
};

// One loaded .qbin. Thread-safe for concurrent ask() calls only if each thread
// uses its own Model instance; session state is per-instance.
class Model {
  public:
    ~Model();
    Model(const Model&) = delete;
    Model& operator=(const Model&) = delete;

    // Opens and validates a .qbin. Returns nullptr and fills `error` on failure.
    static std::unique_ptr<Model> open(const std::string& path, std::string& error);

    // Answer a prompt using the compiled bank: social intents, retrieval over
    // reasoning/code/question documents, and symbolic task decomposition.
    std::string ask(const std::string& prompt, const AskOptions& opts = {});

    // Last trace from ask() (empty unless AskOptions::trace was set).
    const std::string& last_trace() const;

    // Last proof certificate from ask() (admitted proof or abstention record).
    const ProofCertificate& last_proof() const;

    // Independently check a proof certificate against this loaded model:
    // quiver admissibility, rule/document references, sheaf gate and semiring
    // provenance recomputation.
    bool verify_proof(const ProofCertificate& cert) const;

    // Session control.
    void reset();
    const std::string& topic() const;
    size_t turns() const;

    // Introspection for CLIs and embedding hosts.
    bool good() const;
    const std::string& path() const;
    uint64_t doc_count() const;
    uint64_t posting_count() const;
    uint64_t file_size() const;
    uint64_t sym_count() const;     // reasoning symbols (0 on older .qbin)
    uint64_t edge_count() const;    // CSR graph edges
    uint64_t rule_count() const;    // inference rules
    std::string inspect() const;

    // Structured bank introspection (JSON). Adds nothing to the existing public
    // signatures; intended for protocol bridges that must not parse prose.
    std::string inspect_json() const;

  private:
    Model();
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

namespace detail {

// Neural embedding backend (ONNX Runtime + all-MiniLM-L6-v2). The implementation
// loads the runtime/model lazily from QWAN_EMBED_MODEL / the installed model
// directory. If unavailable, callers fall back to the deterministic 384-d
// feature-hashing projection above.
bool neural_embed_available();
bool neural_embed(std::string_view text, float* out, std::string* error = nullptr);
std::string neural_embed_path();

// Small-LLM proof-grounded composer backend (llama.cpp completion binary).
// Runs only after the symbolic proof gate admits an answer; never used to
// decide facts or bypass abstention.
bool llm_composer_available();
std::string llm_composer_path();

}  // namespace detail

}  // namespace qwan

// Stable C surface for bindings (also declared in qwan/qbin_c.h).
// The returned pointer must be freed with qwan_free.
extern "C" {
void* qwan_open(const char* path);
char* qwan_ask(void* model, const char* prompt);
void qwan_reset(void* model);
void qwan_close(void* model);
void qwan_free(char* text);
const char* qwan_last_error(void* model);
}
