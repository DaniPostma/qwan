// Retrieval-augmented generation (RAG) wiring: context assembly with token
// accounting and a model-agnostic prompt/invocation contract.
#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

#include "common.hpp"
#include "hybrid_index.hpp"
#include "retrieval.hpp"

namespace qwan::ingest {

class TokenEstimator {
   public:
    virtual ~TokenEstimator() = default;
    virtual uint32_t estimate(std::string_view text) const = 0;
};

// Deterministic byte heuristic: ceil(bytes / 4), zero for empty input.
class HeuristicTokenEstimator final : public TokenEstimator {
   public:
    uint32_t estimate(std::string_view text) const override;
};

enum class PromptRole : uint32_t {
    system = 0,
    context = 1,
    user = 2,
    assistant = 3,
};

struct PromptMessage {
    PromptRole role = PromptRole::user;
    std::string content;
};

// Model-agnostic prompt payload: structured messages, flat prompt text,
// context blocks and citation metadata. Invokers translate this to whatever
// local model/template they target.
struct RagPromptBundle {
    std::string system_prompt;
    std::string user_query;
    std::string context_text;
    std::string flat_prompt;
    std::vector<PromptMessage> messages;
    std::vector<RetrievalHit> citations;
    std::vector<uint32_t> used_chunk_ids;
    std::vector<uint32_t> used_doc_ids;
    uint32_t used_chars = 0;
    uint32_t used_tokens = 0;
    uint32_t total_prompt_tokens = 0;
    bool truncated = false;
    RetrievalStats retrieval_stats;
};

struct RagContextChunk {
    uint32_t index = 0;  // 1-based citation index
    RetrievalHit hit;
    std::string formatted;
    uint32_t estimated_tokens = 0;
};

struct RagAssemblyOptions {
    uint32_t max_context_chunks = 8;
    uint32_t max_context_chars = 6000;
    uint32_t max_context_tokens = 1500;
    uint32_t max_prompt_chars = 24000;
    uint32_t max_chunks_per_doc = 0;
    bool include_context = true;
    std::string system_prompt =
        "Answer using the provided context. Cite sources with [n].";
    std::string user_prefix = "Question: ";
    std::string context_prefix = "Context:\n";
    std::string citation_format = "[{index}] {title} ({path})";
};

struct RagAssemblyResult {
    Status status;
    std::vector<RagContextChunk> selected;
    RagPromptBundle prompt;
};

// Model-agnostic invocation contract. Implementations call a local model,
// rules engine, or test double; this module never performs hosted inference.
class ModelInvoker {
   public:
    virtual ~ModelInvoker() = default;
    virtual std::string model_name() const { return "model"; }
    virtual Status invoke(const RagPromptBundle& prompt, std::string& completion) const = 0;
};

struct RagAnswer {
    Status status;
    RagPromptBundle prompt;
    std::string text;
    std::vector<RetrievalHit> citations;
};

class RagAssembler {
   public:
    RagAssembler(const HybridIndex& index, RagAssemblyOptions options = {},
                 std::shared_ptr<const TokenEstimator> token_estimator = nullptr);

    Status assemble(const RetrievalRequest& request, RagAssemblyResult& out) const;
    Status assemble_from_response(const RetrievalRequest& request,
                                  const RetrievalResponse& response,
                                  RagAssemblyResult& out) const;

    const HybridIndex& index() const noexcept { return index_; }
    const RagAssemblyOptions& options() const noexcept { return options_; }
    const TokenEstimator& token_estimator() const noexcept { return *estimator_; }

   private:
    std::string format_citation(uint32_t index, const RetrievalHit& hit) const;

    const HybridIndex& index_;
    RagAssemblyOptions options_;
    std::shared_ptr<const TokenEstimator> estimator_;
};

class RagPipeline {
   public:
    RagPipeline(const HybridIndex& index, RagAssemblyOptions options = {},
                std::shared_ptr<const TokenEstimator> token_estimator = nullptr);

    Status assemble(const RetrievalRequest& request, RagAssemblyResult& out) const;
    Status answer(const RetrievalRequest& request, const ModelInvoker& invoker,
                  RagAnswer& out) const;

    const RagAssembler& assembler() const noexcept { return assembler_; }

   private:
    RagAssembler assembler_;
};

}  // namespace qwan::ingest
