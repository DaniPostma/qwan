#include "types.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <sstream>

namespace qwan::train::pipeline {

const char* to_string(StatusCode code) {
    switch (code) {
        case StatusCode::Ok: return "ok";
        case StatusCode::InvalidArgument: return "invalid_argument";
        case StatusCode::Cancelled: return "cancelled";
        case StatusCode::BudgetExceeded: return "budget_exceeded";
        case StatusCode::IoError: return "io_error";
        case StatusCode::StateError: return "state_error";
        case StatusCode::HandlerError: return "handler_error";
        case StatusCode::EvalFailed: return "eval_failed";
        case StatusCode::ExportError: return "export_error";
        case StatusCode::Unsupported: return "unsupported";
        case StatusCode::Internal: return "internal";
    }
    return "unknown";
}

std::string Error::to_string() const {
    if (code == StatusCode::Ok) return "ok";
    std::string out = to_string(code);
    if (stage >= 0 && stage <= static_cast<int>(Stage::Done)) {
        out += " [stage=";
        out += to_string(static_cast<Stage>(stage));
        out += "]";
    }
    if (!message.empty()) {
        out += ": ";
        out += message;
    }
    return out;
}

const char* to_string(TaskKind kind) {
    switch (kind) {
        case TaskKind::Auto: return "auto";
        case TaskKind::Classification: return "classification";
        case TaskKind::Generation: return "generation";
        case TaskKind::RetrievalQA: return "retrieval_qa";
        case TaskKind::Summarization: return "summarization";
        case TaskKind::Code: return "code";
        case TaskKind::ToolUse: return "tool_use";
        case TaskKind::Embedding: return "embedding";
    }
    return "unknown";
}

const char* to_string(Strategy strategy) {
    switch (strategy) {
        case Strategy::Adapter: return "adapter";
        case Strategy::FastWeight: return "fast_weight";
        case Strategy::Distill: return "distill";
        case Strategy::Retrieval: return "retrieval";
        case Strategy::OnePass: return "one_pass";
    }
    return "unknown";
}

bool parse_strategy(const std::string& text, Strategy* out) {
    std::string lower;
    lower.reserve(text.size());
    for (char c : text) {
        if (c == '-' || c == ' ') {
            lower.push_back('_');
        } else if (c >= 'A' && c <= 'Z') {
            lower.push_back(static_cast<char>(c - 'A' + 'a'));
        } else {
            lower.push_back(c);
        }
    }
    Strategy parsed = Strategy::Adapter;
    if (lower == "adapter" || lower == "lora" || lower == "adapter_lora") {
        parsed = Strategy::Adapter;
    } else if (lower == "fast_weight" || lower == "fastweight" || lower == "fast_weights") {
        parsed = Strategy::FastWeight;
    } else if (lower == "distill" || lower == "distillation" || lower == "kd") {
        parsed = Strategy::Distill;
    } else if (lower == "retrieval" || lower == "rag" || lower == "index") {
        parsed = Strategy::Retrieval;
    } else if (lower == "one_pass" || lower == "onepass" || lower == "single_pass") {
        parsed = Strategy::OnePass;
    } else {
        return false;
    }
    if (out) *out = parsed;
    return true;
}

const char* to_string(Stage stage) {
    switch (stage) {
        case Stage::Scrape: return "scrape";
        case Stage::Ingest: return "ingest";
        case Stage::Adapt: return "adapt";
        case Stage::Evaluate: return "evaluate";
        case Stage::Ship: return "ship";
        case Stage::Done: return "done";
    }
    return "unknown";
}

const char* stage_slug(Stage stage) {
    return to_string(stage);
}

bool parse_stage(const std::string& text, Stage* out) {
    Stage parsed = Stage::Scrape;
    if (text == "scrape" || text == "crawl") {
        parsed = Stage::Scrape;
    } else if (text == "ingest" || text == "parse" || text == "clean") {
        parsed = Stage::Ingest;
    } else if (text == "adapt" || text == "train" || text == "compile") {
        parsed = Stage::Adapt;
    } else if (text == "evaluate" || text == "eval") {
        parsed = Stage::Evaluate;
    } else if (text == "ship" || text == "export") {
        parsed = Stage::Ship;
    } else if (text == "done" || text == "complete") {
        parsed = Stage::Done;
    } else {
        return false;
    }
    if (out) *out = parsed;
    return true;
}

const char* to_string(StageRunState state) {
    switch (state) {
        case StageRunState::Pending: return "pending";
        case StageRunState::Running: return "running";
        case StageRunState::Done: return "done";
        case StageRunState::Failed: return "failed";
        case StageRunState::Skipped: return "skipped";
        case StageRunState::Cancelled: return "cancelled";
    }
    return "unknown";
}

bool parse_stage_state(const std::string& text, StageRunState* out) {
    StageRunState parsed = StageRunState::Pending;
    if (text == "pending") {
        parsed = StageRunState::Pending;
    } else if (text == "running") {
        parsed = StageRunState::Running;
    } else if (text == "done" || text == "completed") {
        parsed = StageRunState::Done;
    } else if (text == "failed" || text == "error") {
        parsed = StageRunState::Failed;
    } else if (text == "skipped") {
        parsed = StageRunState::Skipped;
    } else if (text == "cancelled" || text == "canceled" || text == "stopped") {
        parsed = StageRunState::Cancelled;
    } else {
        return false;
    }
    if (out) *out = parsed;
    return true;
}

double CorpusStats::avg_tokens_per_document() const {
    if (documents == 0) return 0.0;
    return static_cast<double>(tokens) / static_cast<double>(documents);
}

double CorpusStats::avg_bytes_per_document() const {
    if (documents == 0) return 0.0;
    return static_cast<double>(bytes) / static_cast<double>(documents);
}

uint64_t HardwareProfile::total_memory_bytes() const {
    uint64_t total = memory_bytes;
    if (accelerator_count > 0) {
        const uint64_t acc = accelerator_memory_bytes;
        const uint64_t max = std::numeric_limits<uint64_t>::max();
        if (acc > max - total) {
            total = max;
        } else {
            total += acc;
        }
    }
    return total;
}

uint64_t HardwareProfile::usable_memory_bytes() const {
    const uint64_t total = total_memory_bytes();
    // Reserve 25% for runtime/allocator overhead.
    return total - total / 4;
}

double HardwareProfile::estimated_tokens_per_sec(Strategy strategy) const {
    const double threads = static_cast<double>(std::max<uint32_t>(1u, cpu_threads));
    const double lanes = static_cast<double>(std::max<uint32_t>(1u, simd_lanes));
    const double simd_scale = std::min(2.0, 0.35 + lanes / 16.0);
    // A conservative multiplier per strategy relative to a dense baseline;
    // deterministic and independent of wall clock.
    double strategy_scale = 1.0;
    switch (strategy) {
        case Strategy::Adapter: strategy_scale = 0.85; break;
        case Strategy::FastWeight: strategy_scale = 1.15; break;
        case Strategy::Distill: strategy_scale = 1.0; break;
        case Strategy::Retrieval: strategy_scale = 1.35; break;
        case Strategy::OnePass: strategy_scale = 1.25; break;
    }
    const double base = std::max(1.0, tokens_per_sec_per_thread);
    double tps = base * threads * simd_scale * strategy_scale;
    if (accelerator_count > 0) {
        tps *= 1.0 + 0.5 * static_cast<double>(std::min<uint32_t>(8u, accelerator_count));
    }
    if (!std::isfinite(tps) || tps < 1.0) tps = 1.0;
    return tps;
}

bool HardwareProfile::validate(std::string* error) const {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (cpu_threads == 0) return fail("hardware.cpu_threads must be >= 1");
    if (simd_lanes == 0) return fail("hardware.simd_lanes must be >= 1");
    if (memory_bytes == 0) return fail("hardware.memory_bytes must be > 0");
    if (storage_read_bps == 0) return fail("hardware.storage_read_bps must be > 0");
    if (storage_write_bps == 0) return fail("hardware.storage_write_bps must be > 0");
    if (!std::isfinite(tokens_per_sec_per_thread) || tokens_per_sec_per_thread <= 0.0) {
        return fail("hardware.tokens_per_sec_per_thread must be finite and > 0");
    }
    if (error) error->clear();
    return true;
}

void CancelToken::request_cancel(const std::string& reason) {
    std::lock_guard<std::mutex> lock(mutex_);
    reason_ = reason.empty() ? "cancelled" : reason;
    cancelled_.store(true, std::memory_order_release);
}

void CancelToken::reset() {
    std::lock_guard<std::mutex> lock(mutex_);
    reason_.clear();
    cancelled_.store(false, std::memory_order_release);
}

bool CancelToken::cancelled() const {
    return cancelled_.load(std::memory_order_acquire);
}

std::string CancelToken::reason() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return reason_.empty() ? "cancelled" : reason_;
}

SteadyClock::SteadyClock() : origin_(std::chrono::steady_clock::now()) {}

uint64_t SteadyClock::now_ms() const {
    const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - origin_);
    return elapsed.count() < 0 ? 0 : static_cast<uint64_t>(elapsed.count());
}

std::string format_duration_ms(uint64_t ms) {
    std::ostringstream oss;
    if (ms < 1000) {
        oss << ms << "ms";
    } else if (ms < 60000) {
        const double seconds = static_cast<double>(ms) / 1000.0;
        oss.setf(std::ios::fixed);
        oss.precision(2);
        oss << seconds << "s";
    } else {
        const uint64_t minutes = ms / 60000;
        const uint64_t rem_s = (ms % 60000) / 1000;
        oss << minutes << "m" << rem_s << "s";
    }
    return oss.str();
}

double safe_fraction(uint64_t used, uint64_t limit) {
    if (limit == 0) return 0.0;
    return static_cast<double>(used) / static_cast<double>(limit);
}

}  // namespace qwan::train::pipeline
