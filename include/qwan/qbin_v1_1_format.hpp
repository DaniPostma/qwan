#pragma once

// ---------------------------------------------------------------------------
// QWAN Binary v1.1 on-disk types.
//
// This header is intentionally dependency-free and packed. It is the ABI shared
// by the compiler and runtime. Multi-byte integers are little-endian.
//
// Note on the header size: the fields below total 168 bytes. The prose spec
// calls the header "128 bytes"; that is not possible with the declared fields,
// so the compiler asserts the real layout instead of silently truncating.
// ---------------------------------------------------------------------------

#include <cstddef>
#include <cstdint>

namespace qwan::v1_1 {

constexpr uint8_t  QBIN_V1_1_MAGIC[8] = {'Q','W','A','N','B','1','1','\0'};
constexpr uint8_t  QBIN_V1_1_END[8]   = {'Q','B','I','N','_','E','N','D'};
constexpr uint32_t QBIN_VERSION_MAJOR = 1;
constexpr uint32_t QBIN_VERSION_MINOR = 1;
constexpr uint32_t QSTS_V1_1_MAGIC    = 0x31315351;  // "QS11" little-endian
constexpr uint32_t PAGE_ALIGN         = 4096;
constexpr uint32_t CACHE_ALIGN        = 64;

enum KernelArch : uint32_t {
    ARCH_NONE          = 0,
    ARCH_X86_64_SYSV   = 1,
    ARCH_AARCH64_AAPCS = 2,
    ARCH_QVM_BYTECODE  = 3,  // Portable deterministic VM bytecode fallback
};

enum RelId : uint16_t {
    REL_NONE       = 0,
    REL_IS_A       = 1,
    REL_CAUSES     = 2,
    REL_ENABLES    = 3,
    REL_CONTRADICTS= 4,
    REL_PART_OF    = 5,
    REL_REQUIRES   = 6,
    REL_SOLVES     = 7,
    REL_NEXT_STEP  = 8,
    REL_DOC_TERM   = 9,
};

enum RuleType : uint16_t {
    RULE_DEDUCT         = 0,
    RULE_REINFORCE      = 1,
    RULE_CONFLICT_CHECK = 2,
};

enum SlotMask : uint32_t {
    SLOT_CLAIM     = 1u << 0,
    SLOT_PREMISE   = 1u << 1,
    SLOT_CAVEAT    = 1u << 2,
    SLOT_NEXT_STEP = 1u << 3,
};

#pragma pack(push, 1)

struct QbinHeaderV1_1 {
    uint8_t  magic[8];              // "QWANB11\0"
    uint16_t version_major;         // 1
    uint16_t version_minor;         // 1
    uint32_t flags;                 // bit 0: has_native_code, bit 1: strict_grounding
    uint32_t sym_count;
    uint32_t chunk_count;
    uint32_t state_rule_count;
    uint32_t logic_rule_count;
    uint32_t evidence_link_count;
    uint32_t template_count;        // retired: always 0 (templates are not model data)
    uint64_t sym_table_off;
    uint64_t string_pool_off;
    uint64_t string_pool_size;
    uint64_t post_off_off;
    uint64_t post_data_off;
    uint64_t edge_off_off;
    uint64_t edge_data_off;
    uint64_t state_rules_off;
    uint64_t logic_rules_off;
    uint64_t evidence_off;
    uint64_t templates_off;         // retired: always 0
    uint64_t native_code_off;
    uint64_t native_code_size;
    uint64_t chunk_table_off;
    uint64_t footer_off;
    uint64_t header_hash64;         // FNV-1a over bytes [0 .. header_hash64)
};

struct QbinEdgeV1_1 {
    uint32_t dst_sym;
    uint16_t rel_id;
    uint16_t hop_cost;              // [1..1000]
    int32_t  weight;                // [-10000..+10000]
};

struct QbinStateRuleV1_1 {
    uint32_t intent_sym;            // grounded intent this rule reacts to
    uint32_t require_sym;           // optional context symbol (0 = none)
    uint32_t set_topic_sym;         // carry-over topic (0 = keep)
    uint32_t next_intent_sym;       // intent to hand to the answer path
    int16_t  confidence;            // [0..1000]
    uint16_t flags;
};

struct QbinLogicRuleV1_1 {
    uint32_t cond_sym_a;
    uint32_t cond_sym_b;
    uint32_t cond_sym_c;
    uint32_t forbid_sym_not;
    uint32_t infer_sym_out;
    int32_t  weight_delta;
    uint16_t rule_type;
    uint16_t reserved;
};

struct QbinEvidenceLink {
    uint32_t chunk_id;
    uint32_t premise_sym;
    uint32_t support_sym;
    int16_t  strength;              // [0..1000]
    uint16_t flags;
};

struct QbinNativeKernelMeta {
    uint32_t kernel_id;
    uint32_t arch;
    uint64_t code_offset;
    uint64_t code_size;
    uint64_t entry_offset;
    uint64_t code_hash64;
};

struct QbinChunkMetaV1_1 {
    uint64_t content_hash;
    uint32_t str_offset;            // chunk body inside STRING_POOL/content
    uint32_t str_len;
    uint32_t intent_tag;
    uint32_t primary_sym;
    uint16_t source_id;
    uint16_t flags;                 // bit 0 has_slots, bit 1 verified_fact
};

struct QbinFooterTrailer {
    uint64_t total_file_size;
    uint64_t whole_file_hash64;
    uint8_t  end_magic[8];          // "QBIN_END"
};

// Optional internal section index entry. v1.1 header offsets cover the hot
// tables; this index covers the legacy payloads (docs, vocabulary, etc.) that
// keep v1.0 files and the existing answer pipeline working.
struct QbinSectionEntryV1_1 {
    uint32_t id;
    uint32_t flags;
    uint64_t offset;
    uint64_t size;
    uint64_t count;
};

// ---- generative layer ------------------------------------------------------

enum GenToken : uint16_t {
    GEN_PAD = 0,
    GEN_UNK = 1,
    GEN_BOS = 2,
    GEN_EOS = 3,
    GEN_USER = 4,
    GEN_BOT = 5,
    GEN_THINK = 6,
    GEN_REPEAT = 7,
    GEN_NL = 8,
    GEN_SP = 9,
    GEN_SPECIAL_COUNT = 10,
};

struct GenVocabEntry {
    uint32_t str_off;
    uint16_t str_len;
    uint16_t merge_rank;
    uint8_t  token_flags;          // bit 0: is_special
    uint8_t  reserved[3];
};

struct GenCtxBucket {
    uint64_t ctx_hash;
    uint32_t node_id;
    uint16_t backoff_node_id;
    uint16_t total_freq;
};

struct GenTransition {
    uint16_t next_token;
    uint8_t  q_logprob;
    uint8_t  role_mask;
};

// Ternary weight block over one 16-token group of the generative vocab.
// packed_trits carries a REAL per-lane trit for lanes 0..15 (token id =
// group_id*16 + lane): 00=0, 01=+1, 10=-1. Written by the compiler from
// quantized dataset statistics, never a constant fill.
struct GenTernaryBlock16 {
    uint32_t packed_trits;         // 2 bits per trit: 00=0, 01=+1, 10=-1
    int16_t  scale;                // Q8.8
    uint16_t group_id;
};

// One dense ternary weight row (one per generative context node). Blocks are
// stored CSR-style in kSectionTernW; each block covers token group
// (group_id*16 .. group_id*16+15) with an independent trit per lane.
struct GenTernWRow {
    uint32_t block_off;            // first GenTernaryBlock16 in kSectionTernW
    uint32_t block_count;          // 0 = no learned weights for this node
    uint16_t scale_q8;             // bias strength, Q8.8 (256 = 1.0)
    uint16_t flags;                // bit 0: trained on repeat-streak contexts
};

struct GenMtpEntry {
    uint16_t next[3];
    uint8_t  confidence[3];
    uint8_t  flags;
    uint16_t reserved;
};

// Disposable SSD token context (544 bytes). `reserved` carries the last user
// prompt hash in its first 8 bytes so repeat detection survives restarts.
struct QwanSessionStateV1_1 {
    uint32_t magic;
    uint32_t turn_count;
    uint64_t last_updated_unix;
    uint16_t history_len;
    uint16_t repeat_streak;
    uint16_t history_tokens[256];
    uint8_t  reserved[12];
};

#pragma pack(pop)

static_assert(sizeof(QbinHeaderV1_1) == 168, "v1.1 header layout drifted");
static_assert(sizeof(QbinEdgeV1_1) == 12, "QbinEdgeV1_1 must be 12 bytes");
static_assert(sizeof(QbinStateRuleV1_1) == 20, "QbinStateRuleV1_1 must be 20 bytes");
static_assert(sizeof(QbinLogicRuleV1_1) == 28, "QbinLogicRuleV1_1 must be 28 bytes");
static_assert(sizeof(QbinEvidenceLink) == 16, "QbinEvidenceLink must be 16 bytes");
static_assert(sizeof(QbinNativeKernelMeta) == 40, "QbinNativeKernelMeta must be 40 bytes");
static_assert(sizeof(QbinChunkMetaV1_1) == 28, "QbinChunkMetaV1_1 must be 28 bytes");
static_assert(sizeof(QbinFooterTrailer) == 24, "QbinFooterTrailer must be 24 bytes");
static_assert(sizeof(QbinSectionEntryV1_1) == 32, "QbinSectionEntryV1_1 must be 32 bytes");
static_assert(sizeof(GenVocabEntry) == 12, "GenVocabEntry must be 12 bytes");
static_assert(sizeof(GenCtxBucket) == 16, "GenCtxBucket must be 16 bytes");
static_assert(sizeof(GenTransition) == 4, "GenTransition must be 4 bytes");
static_assert(sizeof(GenTernaryBlock16) == 8, "GenTernaryBlock16 must be 8 bytes");
static_assert(sizeof(GenTernWRow) == 12, "GenTernWRow must be 12 bytes");
static_assert(sizeof(GenMtpEntry) == 12, "GenMtpEntry must be 12 bytes");
static_assert(sizeof(QwanSessionStateV1_1) == 544, "session state must be 544 bytes");

}  // namespace qwan::v1_1
