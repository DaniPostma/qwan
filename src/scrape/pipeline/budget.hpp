#pragma once

#include "types.hpp"

#include <cstdint>
#include <functional>
#include <string>

namespace qwan::pipeline {

// Deterministic budget limits. Zero means unlimited. Budgets are evaluated
// before accepting a document/chunk/input file so results are deterministic
// and never partially write a chunk that would exceed a limit.
struct BudgetConfig {
    uint64_t max_documents = 0;
    uint64_t max_chunks = 0;
    uint64_t max_tokens = 0;
    uint64_t max_input_bytes = 0;
    uint64_t max_output_bytes = 0;
};

bool validate_budget_config(const BudgetConfig& config, std::string* error = nullptr);

struct BudgetSnapshot {
    BudgetConfig limits;
    uint64_t documents = 0;
    uint64_t chunks = 0;
    uint64_t tokens = 0;
    uint64_t input_bytes = 0;
    uint64_t output_bytes = 0;
    bool documents_exhausted = false;
    bool chunks_exhausted = false;
    bool tokens_exhausted = false;
    bool input_exhausted = false;
    bool output_exhausted = false;
    bool exhausted = false;
};

class BudgetTracker {
public:
    BudgetTracker() = default;
    explicit BudgetTracker(BudgetConfig config) : config_(config) {}

    const BudgetConfig& config() const { return config_; }
    void set_config(const BudgetConfig& config) { config_ = config; }

    bool can_accept_document() const;
    bool can_read_bytes(uint64_t additional) const;
    bool can_accept_chunk(uint64_t tokens, uint64_t record_bytes) const;

    void consume_document();
    void consume_input(uint64_t bytes);
    void consume_chunk(uint64_t tokens, uint64_t record_bytes);
    void reset();

    bool exhausted() const;
    BudgetSnapshot snapshot() const;

private:
    BudgetConfig config_;
    uint64_t documents_ = 0;
    uint64_t chunks_ = 0;
    uint64_t tokens_ = 0;
    uint64_t input_bytes_ = 0;
    uint64_t output_bytes_ = 0;
};

// Optional accounting/budget hook used by pipeline drivers and studio
// dashboards. Callbacks are isolated: exceptions are swallowed by the caller.
struct BudgetHooks {
    std::function<void(const BudgetSnapshot&)> on_checkpoint;
    std::function<void(const BudgetSnapshot&)> on_exhausted;
};

}  // namespace qwan::pipeline
