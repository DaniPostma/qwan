#pragma once

// Shared types, utilities, accounting and budget hooks for the QWAN
// reasoning trace cache and distillation subsystem (A21, Run 3).
//
// C++17 standard library only. No third-party AI/inference dependencies.
// Deterministic behavior: all ordering is explicit, content addresses use
// SHA-256, and no wall-clock/pseudo-random state enters canonical bytes.

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace qwan {
namespace reasoning {
namespace cache {

constexpr std::uint32_t kTraceFormatVersion = 1;
constexpr std::uint32_t kObjectFormatVersion = 1;
constexpr std::uint32_t kBundleSchemaVersion = 1;
constexpr std::uint32_t kCacheFormatVersion = 1;
constexpr std::uint32_t kTrainingFormatVersion = 1;

constexpr std::size_t kSha256HexSize = 64;

struct CacheError : std::runtime_error {
    std::string code;
    CacheError(std::string error_code, const std::string& message)
        : std::runtime_error(message), code(std::move(error_code)) {}
};

// Canonical event kinds used by deterministic quality/distillation heuristics
// and qbin v3 trace event kind codes.
enum class TraceEventKind : std::uint16_t {
    System = 0,
    User = 1,
    Assistant = 2,
    ToolCall = 3,
    ToolResult = 4,
    Reasoning = 5,
    Observation = 6,
    Error = 7,
    Final = 8,
    Other = 9,
};

const char* event_kind_name(TraceEventKind kind) noexcept;
bool parse_event_kind(std::string_view text, TraceEventKind& out) noexcept;
std::uint16_t event_kind_code(std::string_view kind) noexcept;
std::string event_kind_from_code(std::uint16_t code);

// Normalizes a kind string to lowercase canonical spelling; known synonyms
// (human, thought, tool-call, final_answer, ...) map to canonical names.
// Unknown non-empty kinds are preserved as lowercase safe identifiers.
std::string canonicalize_event_kind(std::string_view kind);

// ---------------------------------------------------------------------------
// Accounting and budget hooks
// ---------------------------------------------------------------------------

struct Accounting {
    std::uint64_t traces_read = 0;
    std::uint64_t traces_written = 0;
    std::uint64_t events_in = 0;
    std::uint64_t events_out = 0;
    std::uint64_t bytes_in = 0;
    std::uint64_t bytes_out = 0;
    std::uint64_t store_hits = 0;
    std::uint64_t store_misses = 0;
    std::uint64_t store_evictions = 0;
    std::uint64_t similarity_candidates = 0;
    std::uint64_t similarity_comparisons = 0;
    std::uint64_t similarity_hits = 0;
    std::uint64_t cache_hits = 0;
    std::uint64_t cache_misses = 0;
    std::uint64_t distill_input_events = 0;
    std::uint64_t distill_output_events = 0;
    std::uint64_t distill_input_bytes = 0;
    std::uint64_t distill_output_bytes = 0;
    std::uint64_t quality_evaluations = 0;
    std::uint64_t replay_steps = 0;
    std::uint64_t export_count = 0;
    std::uint64_t import_count = 0;
    std::uint64_t budget_rejections = 0;

    void reset() noexcept;
    std::string to_json(bool pretty = false) const;
};

// Caller-provided limits for one subsystem operation. Limits of zero mean
// "unlimited" for that field. `enabled == false` disables enforcement.
struct BudgetLimits {
    bool enabled = true;
    std::uint64_t max_bytes = 64ULL * 1024ULL * 1024ULL;
    std::uint64_t max_events = 100000ULL;
    std::uint64_t max_similarity_comparisons = 1000000ULL;
    std::uint64_t max_replay_steps = 100000ULL;
};

struct BudgetTracker {
    BudgetLimits limits;
    std::uint64_t bytes_used = 0;
    std::uint64_t events_used = 0;
    std::uint64_t comparisons_used = 0;
    std::uint64_t replay_steps_used = 0;
    std::string last_error;

    BudgetTracker() = default;
    explicit BudgetTracker(const BudgetLimits& l) : limits(l) {}

    bool consume_bytes(std::uint64_t n);
    bool consume_events(std::uint64_t n);
    bool consume_comparisons(std::uint64_t n);
    bool consume_replay_steps(std::uint64_t n);
    bool exceeded() const noexcept { return !last_error.empty(); }
    void reset() noexcept;
};

// ---------------------------------------------------------------------------
// String / binary helpers
// ---------------------------------------------------------------------------

std::string trim_copy(std::string_view text);
std::string lower_ascii(std::string_view text);
bool starts_with(std::string_view text, std::string_view prefix) noexcept;
bool ends_with(std::string_view text, std::string_view suffix) noexcept;
std::vector<std::string> split(std::string_view text, char delimiter, bool skip_empty = true);

std::string hex_encode(std::string_view bytes);
bool hex_decode(std::string_view hex, std::string& out);

bool is_valid_utf8(std::string_view text);
std::string sanitize_utf8(std::string_view text);
std::string strip_control_chars(std::string_view text, bool keep_newlines = true);
std::string normalize_whitespace(std::string_view text);
std::string truncate_utf8(std::string_view text, std::size_t max_bytes,
                          const std::string& marker = "[truncated]");
std::string redact_secrets(std::string_view text);
bool contains_secret_like(std::string_view text);

std::uint32_t float_to_bits(float value) noexcept;
float bits_to_float(std::uint32_t bits) noexcept;
double round_to(double value, int decimals);

// ---------------------------------------------------------------------------
// Deterministic file helpers (best-effort atomic replace via sibling temp)
// ---------------------------------------------------------------------------

bool ensure_directory(const std::filesystem::path& path, std::string* error = nullptr);
bool atomic_write_file(const std::filesystem::path& path, std::string_view data,
                       std::string* error = nullptr);
bool read_text_file(const std::filesystem::path& path, std::string& out,
                    std::string* error = nullptr);
bool read_binary_file(const std::filesystem::path& path, std::string& out,
                      std::string* error = nullptr);

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
