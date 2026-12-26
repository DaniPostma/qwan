#pragma once

#include "budget.hpp"
#include "checkpoint.hpp"
#include "corpus.hpp"
#include "json.hpp"
#include "settings.hpp"
#include "tokenizer_feed.hpp"
#include "train_handoff.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace qwan::pipeline {

// End-to-end pipeline driver options.
//
// Inputs may be individual files or directories. Directory discovery is
// deterministic (sorted paths), recursive by default, and skips the pipeline
// output directory so a corpus can live inside an input tree without being
// re-ingested. Supported inputs:
//   * JSONL / NDJSON: streamed line-by-line, resumable at arbitrary lines.
//   * JSON: document object, document array, or {"documents":[...]}.
//   * HTML / Markdown / text / CSV: one document per file.
// A custom TokenizerFeed can be injected through `tokenizer` (non-owning) or
// `tokenizer_holder` (owning). Without one, the deterministic byte feed is
// used when settings.tokenizer_name is "byte".
struct PipelineOptions {
    std::vector<std::string> inputs;
    std::string output_dir;
    PipelineSettings settings;

    bool recursive = true;
    bool follow_symlinks = false;
    std::vector<std::string> extensions;  // optional filter, e.g. {".jsonl", ".json"}

    const TokenizerFeed* tokenizer = nullptr;
    std::shared_ptr<TokenizerFeed> tokenizer_holder;

    bool build_handoff = false;
    std::string handoff_dir;  // empty => <output_dir>/handoff

    // Deterministic default (0). Set to a wall-clock value if corpus ids need
    // to reflect creation time; this value is persisted in the checkpoint.
    uint64_t created_unix = 0;

    bool write_initial_manifest = true;
};

// Optional lifecycle hooks. Callback exceptions are swallowed so monitoring
// code cannot corrupt pipeline accounting or abort a run.
struct PipelineHooks {
    std::function<void(Stage, const std::string&)> on_stage;
    std::function<void(const Document&)> on_document;
    std::function<void(const Chunk&)> on_chunk;
    std::function<void(const PipelineStats&)> on_progress;
    std::function<void(const Diagnostic&)> on_diagnostic;
    std::function<void(const BudgetSnapshot&)> on_budget;
    BudgetHooks budget;
};

struct PipelineReport {
    bool ok = false;
    bool resumed = false;
    bool already_finished = false;
    bool complete = false;
    bool truncated_by_budget = false;

    uint64_t files_discovered = 0;
    uint64_t source_index = 0;
    uint64_t byte_offset = 0;
    uint64_t record_index = 0;

    Manifest manifest;
    PipelineStats stats;
    BudgetSnapshot budget;
    std::vector<Diagnostic> diagnostics;

    bool handoff_written = false;
    std::string handoff_dir;
    std::string error;

    JsonValue to_json() const;
    std::string render_text() const;
};

// Deterministic sorted source discovery helper exposed for callers/tests.
std::vector<std::string> discover_pipeline_sources(
    const std::vector<std::string>& inputs, bool recursive, bool follow_symlinks,
    const std::vector<std::string>& extensions, const std::string& exclude_dir,
    bool* ok = nullptr, std::string* error = nullptr);

class CorpusPipeline {
public:
    CorpusPipeline(PipelineOptions options, PipelineHooks hooks = {});
    PipelineReport run();

private:
    PipelineOptions options_;
    PipelineHooks hooks_;
};

PipelineReport run_pipeline(PipelineOptions options, PipelineHooks hooks = {});

}  // namespace qwan::pipeline
