#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::pipeline {

inline constexpr const char* kPipelineVersion = "1.0.0";
inline constexpr const char* kCorpusManifestSchema = "qwan.corpus.manifest.v1";
inline constexpr const char* kCorpusChunkSchema = "qwan.corpus.chunk.v1";
inline constexpr const char* kCheckpointSchema = "qwan.pipeline.checkpoint.v1";
inline constexpr const char* kTrainHandoffSchema = "qwan.train.handoff.v1";
inline constexpr const char* kInspectionSchema = "qwan.corpus.inspection.v1";

enum class Stage : uint8_t {
    Crawl = 0,
    Parse = 1,
    Clean = 2,
    Chunk = 3,
    Dedup = 4,
    Quality = 5,
    Corpus = 6,
    Complete = 7,
};

inline const char* stage_name(Stage stage) {
    switch (stage) {
        case Stage::Crawl: return "crawl";
        case Stage::Parse: return "parse";
        case Stage::Clean: return "clean";
        case Stage::Chunk: return "chunk";
        case Stage::Dedup: return "dedup";
        case Stage::Quality: return "quality";
        case Stage::Corpus: return "corpus";
        case Stage::Complete: return "complete";
    }
    return "unknown";
}

enum class Severity : uint8_t {
    Info = 0,
    Warning = 1,
    Error = 2,
};

inline const char* severity_name(Severity s) {
    switch (s) {
        case Severity::Info: return "info";
        case Severity::Warning: return "warning";
        case Severity::Error: return "error";
    }
    return "info";
}

struct Diagnostic {
    Severity severity = Severity::Warning;
    Stage stage = Stage::Parse;
    std::string code;
    std::string message;
    std::string path;
    uint64_t offset = 0;
    uint64_t record = 0;
};

// Pipeline-wide accounting. All counters are monotonic and deterministic for
// identical inputs/settings/tokenizer; they are persisted in checkpoints and
// summarized in the corpus manifest.
struct PipelineStats {
    uint64_t files_discovered = 0;
    uint64_t files_processed = 0;
    uint64_t bytes_read = 0;
    uint64_t documents_parsed = 0;
    uint64_t parse_errors = 0;
    uint64_t documents_cleaned = 0;
    uint64_t documents_duplicate = 0;
    uint64_t documents_uncleanable = 0;
    uint64_t documents_kept = 0;
    uint64_t chunks_emitted = 0;
    uint64_t chunks_duplicate = 0;
    uint64_t chunks_exact_duplicate = 0;
    uint64_t chunks_near_duplicate = 0;
    uint64_t chunks_quality_rejected = 0;
    uint64_t chunks_kept = 0;
    uint64_t tokens_in = 0;
    uint64_t tokens_kept = 0;
    uint64_t shards_written = 0;
    uint64_t bytes_written = 0;
    uint64_t budget_stops = 0;
};

// ----------------------------- string utilities -----------------------------

std::string trim_copy(std::string_view s);
std::string trim_right_copy(std::string_view s);
std::string lower_ascii(std::string_view s);
std::string upper_ascii(std::string_view s);
bool starts_with(std::string_view s, std::string_view prefix);
bool ends_with(std::string_view s, std::string_view suffix);
std::vector<std::string> split_lines(std::string_view s);
std::vector<std::string> split_whitespace(std::string_view s);
std::string join_strings(const std::vector<std::string>& parts, std::string_view sep);
std::string sanitize_utf8(std::string_view input, uint64_t* replaced = nullptr);
bool is_valid_utf8(std::string_view input);
size_t utf8_codepoint_length(unsigned char lead);
size_t utf8_floor_boundary(std::string_view text, size_t pos);
size_t utf8_ceil_boundary(std::string_view text, size_t pos);
std::string html_to_text(std::string_view html);
std::string json_escape_short(std::string_view s);

// ------------------------------- hashing ------------------------------------

uint64_t splitmix64(uint64_t x);
uint64_t hash_combine(uint64_t a, uint64_t b);
uint64_t fnv1a64(std::string_view data);
std::string hex_u64(uint64_t v);
std::string hex_bytes(const uint8_t* data, size_t size);
bool parse_hex_bytes(std::string_view hex, std::vector<uint8_t>* out);
std::string format_double(double value, int precision = 6);

// Self-contained SHA-256 (FIPS 180-4). The full mid-state is exportable so a
// corpus writer can resume an in-progress shard byte-for-byte.
struct Sha256State {
    std::array<uint32_t, 8> h{};
    uint64_t total_bytes = 0;
    std::array<uint8_t, 64> block{};
    uint32_t block_len = 0;
};

void sha256_init(Sha256State& state);
void sha256_update(Sha256State& state, const uint8_t* data, size_t size);
void sha256_update(Sha256State& state, std::string_view text);
void sha256_final(const Sha256State& state, uint8_t out[32]);
std::string sha256_state_to_hex(const Sha256State& state);
bool sha256_state_from_hex(std::string_view hex, Sha256State* out);

std::string sha256_hex(std::string_view data);
std::string sha256_hex(const uint8_t* data, size_t size);

// Small deterministic helpers used by quality/dedup/checkpoint code.
double clamp01(double v);
uint64_t saturating_add(uint64_t a, uint64_t b);

// Atomic file helpers (temp sibling + flush/close + rename).
bool read_file_binary(const std::string& path, std::string* out, std::string* error = nullptr);
bool write_file_atomic(const std::string& path, std::string_view data,
                       bool fsync_hint = false, std::string* error = nullptr);

}  // namespace qwan::pipeline
