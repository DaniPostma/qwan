#include "budget.hpp"

namespace qwan::pipeline {

bool validate_budget_config(const BudgetConfig& /*config*/, std::string* /*error*/) {
    // All zero/positive limits are valid; zero means unlimited.
    return true;
}

bool BudgetTracker::can_accept_document() const {
    return config_.max_documents == 0 || documents_ < config_.max_documents;
}

bool BudgetTracker::can_read_bytes(uint64_t additional) const {
    if (config_.max_input_bytes == 0) return true;
    return input_bytes_ <= config_.max_input_bytes &&
           additional <= config_.max_input_bytes - input_bytes_;
}

bool BudgetTracker::can_accept_chunk(uint64_t tokens, uint64_t record_bytes) const {
    if (config_.max_chunks != 0 && chunks_ >= config_.max_chunks) return false;
    if (config_.max_tokens != 0) {
        if (tokens > config_.max_tokens || tokens_ > config_.max_tokens - tokens) return false;
    }
    if (config_.max_output_bytes != 0) {
        if (record_bytes > config_.max_output_bytes ||
            output_bytes_ > config_.max_output_bytes - record_bytes) {
            return false;
        }
    }
    return true;
}

void BudgetTracker::consume_document() { ++documents_; }
void BudgetTracker::consume_input(uint64_t bytes) { input_bytes_ = saturating_add(input_bytes_, bytes); }

void BudgetTracker::consume_chunk(uint64_t tokens, uint64_t record_bytes) {
    ++chunks_;
    tokens_ = saturating_add(tokens_, tokens);
    output_bytes_ = saturating_add(output_bytes_, record_bytes);
}

void BudgetTracker::reset() {
    documents_ = 0;
    chunks_ = 0;
    tokens_ = 0;
    input_bytes_ = 0;
    output_bytes_ = 0;
}

BudgetSnapshot BudgetTracker::snapshot() const {
    BudgetSnapshot s;
    s.limits = config_;
    s.documents = documents_;
    s.chunks = chunks_;
    s.tokens = tokens_;
    s.input_bytes = input_bytes_;
    s.output_bytes = output_bytes_;
    s.documents_exhausted = config_.max_documents != 0 && documents_ >= config_.max_documents;
    s.chunks_exhausted = config_.max_chunks != 0 && chunks_ >= config_.max_chunks;
    s.tokens_exhausted = config_.max_tokens != 0 && tokens_ >= config_.max_tokens;
    s.input_exhausted = config_.max_input_bytes != 0 && input_bytes_ >= config_.max_input_bytes;
    s.output_exhausted = config_.max_output_bytes != 0 && output_bytes_ >= config_.max_output_bytes;
    s.exhausted = s.documents_exhausted || s.chunks_exhausted || s.tokens_exhausted ||
                  s.input_exhausted || s.output_exhausted;
    return s;
}

bool BudgetTracker::exhausted() const { return snapshot().exhausted; }

}  // namespace qwan::pipeline
