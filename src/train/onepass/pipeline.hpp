#pragma once

// A12 (Run 3) — One-pass knowledge compiler orchestrator and public
// "train on this file / document / corpus" APIs.

#include "adapter.hpp"
#include "chunking.hpp"
#include "fast_model.hpp"
#include "metrics.hpp"
#include "objective.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qwan::train::onepass {

class BudgetTracker {
public:
    explicit BudgetTracker(const BudgetConfig& cfg, std::function<double()> clock = {});

    void start();
    double elapsed() const;

    void add_document(uint64_t n = 1);
    void add_chunk(uint64_t n = 1);
    void add_micro_batch(uint64_t n = 1);
    void add_rows(uint64_t n);
    void add_tokens(uint64_t n);
    void set_steps(uint64_t steps);

    uint64_t steps() const { return steps_; }
    uint64_t documents() const { return documents_; }
    uint64_t chunks() const { return chunks_; }
    uint64_t micro_batches() const { return micro_batches_; }
    uint64_t tokens() const { return tokens_; }
    uint64_t rows() const { return rows_; }

    bool time_exhausted() const;
    bool steps_exhausted() const;
    bool micro_batches_exhausted() const;
    bool tokens_exhausted() const;
    bool documents_exhausted() const;

    // Empty when no budget is exhausted; otherwise the limiting budget name.
    std::string exhaustion_reason() const;
    BudgetState snapshot() const;

private:
    BudgetConfig cfg_;
    std::function<double()> clock_;
    double start_time_ = 0.0;
    bool started_ = false;
    uint64_t steps_ = 0;
    uint64_t documents_ = 0;
    uint64_t chunks_ = 0;
    uint64_t micro_batches_ = 0;
    uint64_t tokens_ = 0;
    uint64_t rows_ = 0;
};

class OnePassKnowledgeCompiler {
public:
    explicit OnePassKnowledgeCompiler(OnePassConfig config = OnePassConfig{});

    const OnePassConfig& config() const { return cfg_; }
    bool validate_config(std::string* error = nullptr) const;

    // Ingestion (one pass over source text; chunks are buffered for the
    // curriculum-ordered training pass). Hooks fire during ingestion.
    bool add_document(CorpusDocument document, std::string* error = nullptr);
    bool add_text(const std::string& id, const std::string& text, double weight = 1.0,
                  std::string* error = nullptr);
    bool add_tokens(const std::string& id, std::vector<int32_t> tokens, double weight = 1.0,
                    std::string* error = nullptr);
    bool add_file(const std::string& path, double weight = 1.0, std::string* error = nullptr);
    // Pulls documents from a streaming corpus-pipeline source until it returns
    // false or the document budget is reached.
    bool add_corpus(const CorpusSource& source, std::string* error = nullptr);

    // Runs the single training pass over all ingested chunks and produces
    // result()/knowledge(). Re-calling train() retrains from the same chunks.
    bool train(std::string* error = nullptr);

    const OnePassResult& result() const { return result_; }
    const CompiledKnowledge& knowledge() const { return result_.knowledge; }
    bool compile_to(KnowledgeAdapter& adapter, AdapterOutput& out,
                    std::string* error = nullptr) const;

    uint64_t document_count() const { return document_count_; }
    uint64_t chunk_count() const { return chunks_.size(); }
    void clear_documents();

private:
    OnePassConfig cfg_;
    HashingTokenizer default_tokenizer_;
    std::vector<TokenChunk> chunks_;
    uint64_t document_count_ = 0;
    OnePassResult result_;

    bool tokenize_document(const CorpusDocument& doc, std::vector<int32_t>& tokens,
                           std::string* error);
    std::vector<int32_t> stopword_ids() const;
};

// Convenience one-call APIs. Each compiles in one pass and leaves the full
// result (metrics, history, fast weights) in *out_result when non-null.
bool train_on_document(const std::string& text, const OnePassConfig& cfg,
                       OnePassResult* out_result = nullptr, std::string* error = nullptr);
bool train_on_file(const std::string& path, const OnePassConfig& cfg,
                   OnePassResult* out_result = nullptr, std::string* error = nullptr);
// Explicit alias for the "train on this file" entry point.
bool train_on_this_file(const std::string& path, const OnePassConfig& cfg,
                        OnePassResult* out_result = nullptr, std::string* error = nullptr);
bool train_on_corpus(const std::vector<std::string>& documents, const OnePassConfig& cfg,
                     OnePassResult* out_result = nullptr, std::string* error = nullptr);
bool train_on_files(const std::vector<std::string>& paths, const OnePassConfig& cfg,
                    OnePassResult* out_result = nullptr, std::string* error = nullptr);
bool train_on_corpus_source(const CorpusSource& source, const OnePassConfig& cfg,
                            OnePassResult* out_result = nullptr, std::string* error = nullptr);

}  // namespace qwan::train::onepass
