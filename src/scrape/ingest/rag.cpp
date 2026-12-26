#include "rag.hpp"

#include <algorithm>
#include <string>
#include <utility>

namespace qwan::ingest {

namespace {

std::string replace_all(std::string text, const std::string& needle, const std::string& value) {
    if (needle.empty()) return text;
    size_t pos = 0;
    while ((pos = text.find(needle, pos)) != std::string::npos) {
        text.replace(pos, needle.size(), value);
        pos += value.size();
    }
    return text;
}

}  // namespace

uint32_t HeuristicTokenEstimator::estimate(std::string_view text) const {
    if (text.empty()) return 0;
    return static_cast<uint32_t>((text.size() + 3) / 4);
}

RagAssembler::RagAssembler(const HybridIndex& index, RagAssemblyOptions options,
                           std::shared_ptr<const TokenEstimator> token_estimator)
    : index_(index), options_(std::move(options)), estimator_(std::move(token_estimator)) {
    if (!estimator_) estimator_ = std::make_shared<HeuristicTokenEstimator>();
}

std::string RagAssembler::format_citation(uint32_t index, const RetrievalHit& hit) const {
    std::string out = options_.citation_format;
    out = replace_all(out, "{index}", std::to_string(index));
    std::string title = hit.citation.title;
    if (title.empty()) title = hit.citation.external_id;
    out = replace_all(out, "{title}", title);
    out = replace_all(out, "{path}", hit.citation.path);
    out = replace_all(out, "{external_id}", hit.citation.external_id);
    out = replace_all(out, "{kind}", hit.citation.kind);
    return out;
}

Status RagAssembler::assemble(const RetrievalRequest& request,
                              RagAssemblyResult& out) const {
    out = RagAssemblyResult{};
    RetrievalRequest effective = request;
    if (options_.include_context) {
        effective.include_text = true;
        if (options_.max_context_chunks > 0 && effective.top_k < options_.max_context_chunks) {
            effective.top_k = options_.max_context_chunks;
        }
        if (options_.max_chunks_per_doc > 0 && effective.max_chunks_per_doc == 0) {
            effective.max_chunks_per_doc = options_.max_chunks_per_doc;
        }
    }
    RetrievalResponse response;
    if (options_.include_context) {
        Retriever retriever(index_);
        Status status = retriever.retrieve(effective, response);
        if (!status.ok()) {
            out.status = status;
            return status;
        }
    }
    Status status = assemble_from_response(effective, response, out);
    out.status = status;
    return status;
}

Status RagAssembler::assemble_from_response(const RetrievalRequest& request,
                                            const RetrievalResponse& response,
                                            RagAssemblyResult& out) const {
    out = RagAssemblyResult{};
    RagPromptBundle& prompt = out.prompt;
    prompt.user_query = request.query;
    prompt.retrieval_stats = response.stats;

    const std::string system = options_.system_prompt;
    const std::string user_line = options_.user_prefix + request.query;

    // Reserve room for fixed prompt scaffolding within max_prompt_chars.
    size_t fixed_overhead = system.size() + user_line.size() + options_.context_prefix.size();
    if (!system.empty()) fixed_overhead += 2;
    if (!options_.context_prefix.empty()) fixed_overhead += 2;
    fixed_overhead += 2;

    uint32_t char_budget = options_.max_context_chars;
    if (options_.max_prompt_chars > 0) {
        const uint32_t allowed =
            fixed_overhead < options_.max_prompt_chars
                ? static_cast<uint32_t>(options_.max_prompt_chars - fixed_overhead)
                : 0;
        if (char_budget > allowed) char_budget = allowed;
    }
    uint32_t token_budget = options_.max_context_tokens;

    std::string context_text;
    uint32_t used_chars = 0;
    uint32_t used_tokens = 0;
    bool truncated = false;

    if (options_.include_context && options_.max_context_chunks > 0 && char_budget > 0 &&
        token_budget > 0) {
        for (size_t i = 0; i < response.hits.size(); ++i) {
            if (out.selected.size() >= options_.max_context_chunks) {
                truncated = true;
                break;
            }
            const RetrievalHit& hit = response.hits[i];
            std::string body = hit.text;
            if (body.empty()) {
                const ChunkRecord* chunk = index_.find_chunk(hit.chunk_id);
                if (chunk != nullptr) index_.chunk_text(hit.chunk_id, body);
            }
            const uint32_t next_index = static_cast<uint32_t>(out.selected.size() + 1);
            const std::string header = format_citation(next_index, hit) + "\n";
            std::string block = header + body + "\n";

            const uint32_t remaining_chars = char_budget > used_chars ? char_budget - used_chars : 0;
            const uint32_t remaining_tokens = token_budget > used_tokens ? token_budget - used_tokens : 0;

            bool fits = block.size() <= remaining_chars;
            uint32_t block_tokens = estimator_->estimate(block);
            if (fits && block_tokens > remaining_tokens) fits = false;

            if (!fits) {
                const size_t min_keep = header.size() + 8;
                if (remaining_chars > min_keep && remaining_tokens > 0 && !body.empty()) {
                    size_t keep = remaining_chars - header.size() - 1;
                    if (keep > body.size()) keep = body.size();
                    std::string clipped = body.substr(0, keep);
                    std::string clipped_block = header + clipped + "...\n";
                    while (estimator_->estimate(clipped_block) > remaining_tokens &&
                           clipped.size() > 8) {
                        clipped.resize(clipped.size() * 3 / 4);
                        clipped_block = header + clipped + "...\n";
                    }
                    if (clipped_block.size() <= remaining_chars &&
                        estimator_->estimate(clipped_block) <= remaining_tokens) {
                        block = std::move(clipped_block);
                        block_tokens = estimator_->estimate(block);
                        fits = true;
                    }
                }
                if (fits) {
                    truncated = true;
                } else {
                    truncated = true;
                    break;
                }
            }

            context_text += block;
            used_chars = static_cast<uint32_t>(
                std::min<size_t>(context_text.size(), static_cast<size_t>(UINT32_MAX)));
            used_tokens = estimator_->estimate(context_text);

            RagContextChunk selected;
            selected.index = next_index;
            selected.hit = hit;
            if (selected.hit.text.empty()) selected.hit.text = body;
            selected.formatted = block;
            selected.estimated_tokens = block_tokens;
            out.selected.push_back(std::move(selected));

            if (truncated) break;
        }
    }

    // Guarantee the flat prompt fits max_prompt_chars even with edge-case
    // option values (e.g. tiny max_prompt_chars).
    auto build_flat = [&](const std::string& ctx) {
        const std::string context_section =
            options_.include_context && !ctx.empty() ? options_.context_prefix + ctx : std::string();
        std::string flat = system;
        if (!flat.empty() && !context_section.empty()) flat += "\n\n";
        if (!context_section.empty()) flat += context_section;
        if (!flat.empty() && !user_line.empty()) flat += "\n\n";
        flat += user_line;
        return flat;
    };
    std::string flat = build_flat(context_text);
    if (options_.max_prompt_chars > 0 && flat.size() > options_.max_prompt_chars) {
        truncated = true;
        const std::string base_flat = build_flat(std::string());
        const size_t allowed_total =
            options_.max_prompt_chars > base_flat.size()
                ? static_cast<size_t>(options_.max_prompt_chars) - base_flat.size()
                : 0;
        const size_t prefix_size = options_.context_prefix.size();
        if (options_.include_context && allowed_total >= prefix_size) {
            const size_t allowed_context = allowed_total - prefix_size;
            std::string kept_context;
            std::vector<RagContextChunk> kept_selected;
            for (const RagContextChunk& selected : out.selected) {
                if (selected.formatted.size() > allowed_context - kept_context.size()) break;
                kept_context += selected.formatted;
                kept_selected.push_back(selected);
            }
            context_text = std::move(kept_context);
            out.selected = std::move(kept_selected);
        } else {
            context_text.clear();
            out.selected.clear();
        }
        used_chars = static_cast<uint32_t>(
            std::min<size_t>(context_text.size(), static_cast<size_t>(UINT32_MAX)));
        used_tokens = estimator_->estimate(context_text);
        flat = build_flat(context_text);
        if (flat.size() > options_.max_prompt_chars) flat.resize(options_.max_prompt_chars);
    }

    prompt.system_prompt = system;
    prompt.context_text = context_text;
    prompt.flat_prompt = std::move(flat);
    prompt.used_chars = used_chars;
    prompt.used_tokens = used_tokens;
    prompt.total_prompt_tokens = estimator_->estimate(prompt.flat_prompt);
    prompt.truncated = truncated;

    if (!system.empty()) {
        PromptMessage msg;
        msg.role = PromptRole::system;
        msg.content = system;
        prompt.messages.push_back(std::move(msg));
    }
    if (options_.include_context && !context_text.empty()) {
        PromptMessage msg;
        msg.role = PromptRole::context;
        msg.content = options_.context_prefix + context_text;
        prompt.messages.push_back(std::move(msg));
    }
    if (!user_line.empty()) {
        PromptMessage msg;
        msg.role = PromptRole::user;
        msg.content = user_line;
        prompt.messages.push_back(std::move(msg));
    }

    for (const RagContextChunk& selected : out.selected) {
        prompt.citations.push_back(selected.hit);
        prompt.used_chunk_ids.push_back(selected.hit.chunk_id);
        prompt.used_doc_ids.push_back(selected.hit.doc_id);
    }
    return Status::success();
}

RagPipeline::RagPipeline(const HybridIndex& index, RagAssemblyOptions options,
                         std::shared_ptr<const TokenEstimator> token_estimator)
    : assembler_(index, std::move(options), std::move(token_estimator)) {}

Status RagPipeline::assemble(const RetrievalRequest& request, RagAssemblyResult& out) const {
    return assembler_.assemble(request, out);
}

Status RagPipeline::answer(const RetrievalRequest& request, const ModelInvoker& invoker,
                           RagAnswer& out) const {
    out = RagAnswer{};
    RagAssemblyResult assembly;
    Status status = assembler_.assemble(request, assembly);
    if (!status.ok()) {
        out.status = status;
        return status;
    }
    std::string completion;
    status = invoker.invoke(assembly.prompt, completion);
    if (!status.ok()) {
        out.status = status;
        return status;
    }
    out.prompt = std::move(assembly.prompt);
    out.text = std::move(completion);
    out.citations = out.prompt.citations;
    out.status = Status::success();
    return out.status;
}

}  // namespace qwan::ingest
