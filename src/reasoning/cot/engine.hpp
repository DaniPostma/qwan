// Chain-of-thought engine: scratchpad orchestration, mode switching, budget
// enforcement, early stop, trace compression, caching and distillation hooks.
#pragma once

#include "budget.hpp"
#include "compression.hpp"
#include "config.hpp"
#include "formatter.hpp"
#include "latent.hpp"
#include "mode.hpp"
#include "scratchpad.hpp"
#include "seed.hpp"
#include "trace.hpp"
#include "trace_cache.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace qwan::reasoning::cot {

struct GenerationRequest {
    std::string prompt;
    std::string request_id;
    std::string model_id;
    std::optional<Mode> mode_override;
    uint64_t seed = 0;           // extra per-request seed mixed with config seed
    KnobMap overrides;           // schema-path overrides applied after policy
    bool use_cache = true;
    bool distill = true;
};

struct StepContext {
    const GenerationRequest* request = nullptr;
    const CotConfig* config = nullptr;
    const ModePolicy* policy = nullptr;
    Mode mode = Mode::Think;
    uint32_t branch = 0;
    uint32_t branch_count = 1;
    uint32_t step_index = 0;     // 0-based within branch
    uint32_t total_steps = 0;    // admitted globally across branches
    const Scratchpad* scratchpad = nullptr;
    const BudgetTracker* budget = nullptr;
    DeterministicRng* rng = nullptr;
    uint64_t seed = 0;
    uint64_t branch_seed = 0;
    bool finalize_pass = false;
};

struct StepProposal {
    ThoughtStep step;
    bool is_final = false;
    std::string final_answer;
};

// Provider contract: fill `proposal` with the next step and return true, or
// return false to end the branch. Emitting a Final step or setting is_final
// completes the run. The default provider is a deterministic scaffold that is
// useful for dry runs/tests; real runtimes inject their own provider.
using StepProvider = std::function<bool(const StepContext&, StepProposal&)>;

StepProvider deterministic_step_provider();

struct CotResult {
    bool ok = true;
    std::string error;
    Mode mode = Mode::Think;
    std::string request_id;
    std::string trace_id;
    uint64_t seed = 0;
    StopReason stop_reason = StopReason::None;
    std::string answer;
    std::string public_output;
    std::string prompt_used;
    StructuredThought thought;
    CompressedTrace compressed;
    FormattedMonologue output;
    TraceRecord trace;
    BudgetUsage usage;
    uint64_t elapsed_ms = 0;
    bool cache_hit = false;
    bool distilled = false;
    bool truncated = false;
};

class CotEngine {
public:
    CotEngine();
    explicit CotEngine(const CotConfig& base_config);

    // Configuration and policy.
    void set_base_config(const CotConfig& config) { base_config_ = config; }
    const CotConfig& base_config() const { return base_config_; }
    ModeController& modes() { return modes_; }
    const ModeController& modes() const { return modes_; }
    void set_mode_table(const ModePolicyTable& table);
    bool set_mode(Mode mode, const std::string& reason = std::string(),
                  uint64_t seed = 0);
    bool set_mode(std::string_view name, const std::string& reason = std::string(),
                  uint64_t seed = 0);
    Mode current_mode() const { return modes_.current_mode(); }
    Mode cycle_mode(int delta = 1) { return modes_.cycle(delta); }

    // Execution hooks.
    void set_step_provider(StepProvider provider);
    const StepProvider& step_provider() const { return provider_; }
    void set_token_counter(TokenCounter counter);
    void set_clock(BudgetTracker::ClockFn clock);
    void set_trace_cache(std::shared_ptr<TraceCache> cache);
    const std::shared_ptr<TraceCache>& trace_cache() const { return cache_; }
    void set_distiller(std::shared_ptr<TraceLatentDistiller> distiller);
    const std::shared_ptr<TraceLatentDistiller>& distiller() const { return distiller_; }
    void set_configure_distiller(bool enabled) { configure_distiller_ = enabled; }

    // Resolve the effective prompt template for a request.
    std::string build_prompt(const CotConfig& config, const ModePolicy& policy,
                             const std::string& user_prompt) const;

    // Full run: resolve mode/config, consult cache, drive the provider under a
    // budget, select the best branch, emit trace and distillation hooks.
    CotResult run(const GenerationRequest& request);

    // Process pre-generated structured steps (from a runtime/graph executor)
    // without a provider: applies budget, early stop, formatting, compression,
    // trace cache and distillation.
    CotResult process_thought(const GenerationRequest& request,
                              const StructuredThought& thought,
                              const std::string& answer,
                              StopReason reason = StopReason::Completed);

    // Build the deterministic cache key for a request (exposed for A21).
    TraceCacheKey cache_key_for(const GenerationRequest& request, Mode mode,
                                const CotConfig& config, uint64_t seed) const;

private:
    bool resolve_request(const GenerationRequest& request, Mode& mode,
                         CotConfig& config, ModePolicy& policy, uint64_t& seed,
                         std::string& prompt_used, std::string& error) const;
    CotResult finalize_result(const GenerationRequest& request, Mode mode,
                              const CotConfig& config, const ModePolicy& policy,
                              uint64_t seed, StructuredThought thought,
                              std::string answer, StopReason stop,
                              BudgetTracker& budget, const std::string& prompt_used,
                              const TraceCacheKey& key, bool allow_cache_store);

    CotConfig base_config_;
    ModeController modes_;
    StepProvider provider_;
    TokenCounter token_counter_;
    BudgetTracker::ClockFn clock_;
    std::shared_ptr<TraceCache> cache_;
    std::shared_ptr<TraceLatentDistiller> distiller_;
    bool configure_distiller_ = true;
};

}  // namespace qwan::reasoning::cot
