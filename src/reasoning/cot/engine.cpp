#include "engine.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <map>
#include <set>
#include <sstream>

namespace qwan::reasoning::cot {

namespace {

std::string mode_directive(PromptMode mode, const std::string& base_instruction) {
    switch (mode) {
        case PromptMode::Direct:
            return "Respond directly and concisely.";
        case PromptMode::Concise:
            return base_instruction.empty() ? "Reason briefly, then answer."
                                            : base_instruction;
        case PromptMode::StepByStep:
            return base_instruction.empty()
                       ? "Reason step by step before the final answer."
                       : base_instruction;
        case PromptMode::Socratic:
            return (base_instruction.empty() ? "" : base_instruction + " ") +
                   "Question assumptions, consider alternatives, and synthesize a clear answer.";
        case PromptMode::Debate:
            return (base_instruction.empty() ? "" : base_instruction + " ") +
                   "Argue both sides briefly, then resolve to the best-supported answer.";
        case PromptMode::Reflexion:
            return (base_instruction.empty() ? "" : base_instruction + " ") +
                   "Plan, act, observe, critique the result, and repair before answering.";
    }
    return base_instruction;
}

std::string extract_keywords(const std::string& prompt, std::size_t limit) {
    std::vector<std::string> words;
    std::string current;
    auto flush = [&]() {
        if (current.size() >= 4) {
            words.push_back(current);
        }
        current.clear();
    };
    for (unsigned char c : prompt) {
        if (std::isalnum(c) || c == '_' || c == '-') {
            current.push_back(static_cast<char>(std::tolower(c)));
        } else {
            flush();
        }
        if (words.size() >= limit) break;
    }
    flush();
    if (words.size() > limit) words.resize(limit);
    std::ostringstream os;
    for (std::size_t i = 0; i < words.size(); ++i) {
        if (i) os << ", ";
        os << words[i];
    }
    return os.str();
}

std::string normalize_answer_key(const std::string& answer) {
    std::string out;
    for (unsigned char c : answer) {
        if (std::isalnum(c)) {
            out.push_back(static_cast<char>(std::tolower(c)));
        } else if (!out.empty() && out.back() != ' ') {
            out.push_back(' ');
        }
    }
    return trim_copy(out);
}

void enforce_trace_limit(TraceRecord& trace, uint32_t max_bytes) {
    if (max_bytes == 0 || trace.estimated_bytes() <= max_bytes) {
        return;
    }
    trace.truncated = true;
    trace.events.clear();
    if (trace.estimated_bytes() <= max_bytes) {
        return;
    }
    trace.thought.steps.clear();
    if (trace.estimated_bytes() <= max_bytes) {
        return;
    }
    auto excess = [&]() -> std::size_t {
        std::size_t est = trace.estimated_bytes();
        return est > max_bytes ? est - max_bytes : 0;
    };
    auto shrink_string = [&](std::string& field) {
        std::size_t ex = excess();
        if (ex == 0 || field.empty()) return;
        std::size_t keep = field.size() > ex + 16 ? field.size() - ex - 16 : 0;
        field = clip_text(field, keep);
    };
    shrink_string(trace.prompt);
    shrink_string(trace.public_output);
    shrink_string(trace.compressed.summary);
    shrink_string(trace.summary);
    shrink_string(trace.compressed.final_answer);
    shrink_string(trace.answer);
    while (trace.estimated_bytes() > max_bytes && !trace.compressed.steps.empty()) {
        trace.compressed.steps.pop_back();
    }
    if (trace.estimated_bytes() > max_bytes) {
        trace.metadata.clear();
    }
}

CotResult make_cached_result(const TraceRecord& cached, Mode mode, uint64_t seed,
                             const GenerationRequest& request) {
    CotResult res;
    res.ok = true;
    res.mode = mode;
    res.seed = seed;
    res.request_id = cached.request_id.empty()
                         ? (request.request_id.empty()
                                ? hex_u64(digest128(request.prompt).first)
                                : request.request_id)
                         : cached.request_id;
    res.trace_id = cached.trace_id;
    res.stop_reason = StopReason::CacheHit;
    res.answer = cached.answer;
    res.public_output = cached.public_output;
    res.thought = cached.thought;
    res.compressed = cached.compressed;
    res.output.text = cached.public_output;
    res.output.answer = cached.answer;
    res.output.chars = static_cast<uint32_t>(cached.public_output.size());
    res.output.steps_kept = cached.compressed.kept_steps;
    res.output.truncated = cached.truncated;
    res.trace = cached;
    res.trace.cache_hit = true;
    res.usage.steps = cached.steps;
    res.usage.tokens = cached.tokens;
    res.usage.chars = cached.chars;
    res.usage.elapsed_ms = cached.elapsed_ms;
    res.elapsed_ms = cached.elapsed_ms;
    res.distilled = cached.distilled;
    res.truncated = cached.truncated;
    return res;
}

}  // namespace

StepProvider deterministic_step_provider() {
    return [](const StepContext& ctx, StepProposal& out) -> bool {
        const std::string prompt =
            normalize_whitespace(ctx.request ? ctx.request->prompt : std::string());
        const bool direct =
            ctx.policy &&
            (ctx.policy->prompt_mode == PromptMode::Direct ||
             ctx.policy->style == ReasoningStyle::Off ||
             (ctx.config && ctx.config->max_steps > 0 && ctx.config->max_steps <= 1));
        auto make_answer = [&]() -> std::string {
            if (prompt.empty()) {
                return "No request content was provided.";
            }
            if (ctx.mode == Mode::Creative && ctx.branch > 0) {
                return "Interpretation " + std::to_string(ctx.branch + 1) + ": " +
                       clip_text(prompt, 200);
            }
            return clip_text(prompt, 240);
        };
        if (direct) {
            std::string answer = make_answer();
            out.step.kind = ThoughtKind::Final;
            out.step.title = "Direct answer";
            out.step.content = answer;
            out.step.confidence = 0.55;
            out.is_final = true;
            out.final_answer = answer;
            return true;
        }
        const uint32_t stage = ctx.step_index;
        const std::string seed_hex =
            hex_u64(derive_seed(ctx.branch_seed, static_cast<uint64_t>(stage) + 17ULL));
        const double jitter = static_cast<double>(std::stoul(seed_hex.substr(0, 4), nullptr, 16)) /
                              65535.0 * 0.04;
        if (stage == 0) {
            out.step.kind = ThoughtKind::Plan;
            out.step.title = "Plan";
            out.step.content =
                "Plan: identify the goal, constraints, and a small set of verifiable sub-steps.";
            out.step.confidence = 0.52 + jitter;
            return true;
        }
        if (stage == 1) {
            std::string keys = extract_keywords(prompt, 6);
            if (keys.empty()) keys = "the explicit request";
            out.step.kind = ThoughtKind::Analyze;
            out.step.title = "Analyze";
            out.step.content = "Analyze the request around: " + keys + ".";
            out.step.confidence = 0.62 + jitter;
            return true;
        }
        if (stage == 2) {
            const bool critique = ctx.policy && ctx.policy->self_critique;
            out.step.kind = critique ? ThoughtKind::Critique : ThoughtKind::Verify;
            out.step.title = critique ? "Critique" : "Verify";
            out.step.content =
                critique
                    ? "Critique: check each intermediate claim against the prompt and drop unsupported ones."
                    : "Verify: re-check internal consistency and the final answer wording.";
            out.step.confidence = 0.70 + jitter;
            return true;
        }
        if (stage == 3) {
            std::string answer = make_answer();
            out.step.kind = ThoughtKind::Final;
            out.step.title = "Final answer";
            out.step.content = answer;
            out.step.confidence = 0.80 + jitter;
            out.is_final = true;
            out.final_answer = answer;
            return true;
        }
        return false;
    };
}

CotEngine::CotEngine()
    : base_config_(default_config()),
      modes_(),
      provider_(deterministic_step_provider()) {
    // token_counter_ stays empty: a deterministic byte-based estimator is used
    // until a caller injects a tokenizer.
    cache_ = std::make_shared<MemoryTraceCache>(TraceCacheConfig());
    distiller_ = std::make_shared<TraceLatentDistiller>();
}

CotEngine::CotEngine(const CotConfig& base_config)
    : base_config_(base_config),
      modes_(),
      provider_(deterministic_step_provider()) {
    cache_ = std::make_shared<MemoryTraceCache>(TraceCacheConfig());
    distiller_ = std::make_shared<TraceLatentDistiller>();
}

void CotEngine::set_mode_table(const ModePolicyTable& table) {
    modes_.table() = table;
}

bool CotEngine::set_mode(Mode mode, const std::string& reason, uint64_t seed) {
    return modes_.switch_mode(mode, reason, seed);
}

bool CotEngine::set_mode(std::string_view name, const std::string& reason,
                         uint64_t seed) {
    return modes_.switch_mode(name, reason, seed);
}

void CotEngine::set_step_provider(StepProvider provider) {
    provider_ = provider ? std::move(provider) : deterministic_step_provider();
}

void CotEngine::set_token_counter(TokenCounter counter) {
    token_counter_ = std::move(counter);
}

void CotEngine::set_clock(BudgetTracker::ClockFn clock) {
    clock_ = std::move(clock);
}

void CotEngine::set_trace_cache(std::shared_ptr<TraceCache> cache) {
    cache_ = std::move(cache);
}

void CotEngine::set_distiller(std::shared_ptr<TraceLatentDistiller> distiller) {
    distiller_ = std::move(distiller);
}

std::string CotEngine::build_prompt(const CotConfig& config, const ModePolicy& policy,
                                    const std::string& user_prompt) const {
    std::ostringstream os;
    if (!config.prompting.system_prefix.empty()) {
        os << config.prompting.system_prefix << "\n\n";
    }
    if (config.prompting.enabled) {
        std::string directive =
            mode_directive(config.prompting.default_mode, config.prompting.instruction);
        if (!directive.empty()) {
            os << directive << "\n";
        }
        os << "Mode: " << mode_name(policy.mode)
           << " | style: " << reasoning_style_name(config.style)
           << " | verbosity: " << verbosity_name(config.verbosity) << "\n";
    }
    os << "User request:\n" << user_prompt;
    return os.str();
}

TraceCacheKey CotEngine::cache_key_for(const GenerationRequest& request, Mode mode,
                                       const CotConfig& config, uint64_t seed) const {
    return make_trace_cache_key(request.prompt, mode, config, request.model_id, seed);
}

bool CotEngine::resolve_request(const GenerationRequest& request, Mode& mode,
                                CotConfig& config, ModePolicy& policy, uint64_t& seed,
                                std::string& prompt_used, std::string& error) const {
    mode = request.mode_override.value_or(modes_.current_mode());
    policy = modes_.policy_for(mode);
    error.clear();
    if (!modes_.resolve(base_config_, mode, request.overrides, config, error)) {
        return false;
    }
    seed = derive_request_seed(config.seed, request.prompt, static_cast<uint32_t>(mode),
                               request.seed);
    prompt_used = build_prompt(config, policy, request.prompt);
    return true;
}

CotResult CotEngine::run(const GenerationRequest& request) {
    Mode mode = modes_.current_mode();
    CotConfig config = base_config_;
    ModePolicy policy = modes_.policy_for(mode);
    uint64_t seed = 0;
    std::string prompt_used;
    std::string error;
    if (!resolve_request(request, mode, config, policy, seed, prompt_used, error)) {
        CotResult failed;
        failed.ok = false;
        failed.error = error;
        failed.mode = mode;
        failed.stop_reason = StopReason::Error;
        failed.request_id = request.request_id;
        return failed;
    }

    const TraceCacheKey key = cache_key_for(request, mode, config, seed);
    const bool cache_allowed = cache_ && config.cache_enabled && request.use_cache;
    if (cache_allowed) {
        TraceRecord cached;
        if (cache_->lookup(key, cached)) {
            CotResult res = make_cached_result(cached, mode, seed, request);
            res.prompt_used = prompt_used;
            if (config.distill_enabled && request.distill && config.distill_on_cache_hit &&
                distiller_ && distiller_->has_hooks()) {
                if (configure_distiller_) {
                    distiller_->set_options(DistillationOptions::from_config(config, seed));
                }
                if (distiller_->emit(res.trace, &res.compressed, nullptr)) {
                    res.distilled = true;
                    res.trace.distilled = true;
                }
            }
            return res;
        }
    }

    auto token_count = [&](const std::string& text) -> uint32_t {
        return token_counter_ ? token_counter_(text) : default_token_counter(text);
    };

    BudgetTracker budget(BudgetLimits::from_config(config), clock_);
    budget.start();

    ScratchpadOptions pad_opts;
    pad_opts.max_entries = std::max<uint32_t>(
        16, std::max<uint32_t>(1, config.max_steps) *
                std::max<uint32_t>(1, config.control.branch_count) + 8);
    pad_opts.max_chars = config.formats.max_chars > 0 ? config.formats.max_chars : 65536;
    pad_opts.max_tokens = config.budget.enabled ? effective_token_budget(config) : 0;
    pad_opts.max_depth = config.max_depth > 0 ? config.max_depth : 16;
    pad_opts.token_counter = token_counter_;
    Scratchpad pad(pad_opts);

    const uint32_t branches = std::max<uint32_t>(1, config.control.branch_count);

    struct BranchOutcome {
        uint32_t branch = 0;
        uint64_t branch_seed = 0;
        bool produced_final = false;
        std::string answer;
        double confidence = 0.0;
        uint32_t last_step_id = 0;
        double last_confidence = 0.0;
    };
    std::vector<BranchOutcome> outcomes;
    outcomes.reserve(branches);

    bool any_budget_stop = false;
    for (uint32_t b = 0; b < branches; ++b) {
        if (budget.stopped()) {
            any_budget_stop = true;
            break;
        }
        BranchOutcome outcome;
        outcome.branch = b;
        outcome.branch_seed = derive_seed(seed, static_cast<uint64_t>(b) + 1ULL);
        DeterministicRng rng(derive_seed(outcome.branch_seed, 0x9E3779B97F4A7C15ULL));

        uint32_t step_index = 0;
        const uint32_t hard_iteration_cap = 100000;
        while (step_index < hard_iteration_cap) {
            BudgetCheck pre = budget.check(0);
            if (!pre.allowed) {
                any_budget_stop = true;
                break;
            }
            StepContext ctx;
            ctx.request = &request;
            ctx.config = &config;
            ctx.policy = &policy;
            ctx.mode = mode;
            ctx.branch = b;
            ctx.branch_count = branches;
            ctx.step_index = step_index;
            ctx.total_steps = budget.usage().steps;
            ctx.scratchpad = &pad;
            ctx.budget = &budget;
            ctx.rng = &rng;
            ctx.seed = seed;
            ctx.branch_seed = outcome.branch_seed;
            ctx.finalize_pass = false;

            StepProposal proposal;
            bool produced = provider_ ? provider_(ctx, proposal) : false;
            if (!produced) {
                break;
            }
            ThoughtStep step = proposal.step;
            const bool is_final = proposal.is_final || step.kind == ThoughtKind::Final;
            if (is_final) {
                step.kind = ThoughtKind::Final;
                if (proposal.final_answer.empty() && !step.content.empty()) {
                    proposal.final_answer = step.content;
                }
                if (step.content.empty() && !proposal.final_answer.empty()) {
                    step.content = proposal.final_answer;
                }
                if (step.title.empty()) {
                    step.title = "Final answer";
                }
            }
            if (step.empty() && proposal.final_answer.empty()) {
                break;
            }
            step.branch = b;
            if (step.seed == 0) {
                step.seed = derive_seed(outcome.branch_seed,
                                        static_cast<uint64_t>(step_index) + 1ULL);
            }
            if (step.depth == 0 && step.parent != 0) {
                if (const ScratchpadEntry* parent_entry = pad.find(step.parent)) {
                    step.depth = parent_entry->step.depth + 1;
                }
            }
            uint32_t id = pad.append(step);
            if (id == 0) {
                if (step.depth > pad_opts.max_depth) {
                    budget.request_stop(StopReason::MaxDepth);
                    any_budget_stop = true;
                }
                break;
            }
            const ScratchpadEntry* stored_entry = pad.find(id);
            ThoughtStep stored = stored_entry ? stored_entry->step : step;

            StepMeasurement m;
            m.tokens = stored.tokens != 0 ? stored.tokens : token_count(stored.content);
            m.chars = static_cast<uint32_t>(stored.content.size());
            m.depth = stored.depth;
            m.confidence = stored.confidence;
            m.content_hash = fnv1a64(normalize_whitespace(stored.content));
            m.repeated_ratio = pad.repetition_ratio();
            BudgetCheck post = budget.record_step(m);
            ++step_index;
            outcome.last_step_id = id;
            outcome.last_confidence = stored.confidence;

            if (is_final) {
                outcome.produced_final = true;
                outcome.answer = proposal.final_answer.empty() ? stored.content
                                                               : proposal.final_answer;
                if (outcome.answer.empty()) {
                    outcome.answer = stored.content;
                }
                outcome.confidence = stored.confidence;
                pad.set_final_answer(outcome.answer);
                break;
            }
            if (!post.allowed) {
                any_budget_stop = true;
                break;
            }
        }
        outcomes.push_back(std::move(outcome));
    }

    auto support_count = [&](const std::string& answer) -> uint32_t {
        const std::string key_norm = normalize_answer_key(answer);
        if (key_norm.empty()) {
            return 0;
        }
        uint32_t count = 0;
        for (const BranchOutcome& o : outcomes) {
            if (o.produced_final && normalize_answer_key(o.answer) == key_norm) {
                ++count;
            }
        }
        return count;
    };

    const BranchOutcome* selected = nullptr;
    double selected_score = -1.0;
    uint32_t selected_support = 0;
    for (const BranchOutcome& o : outcomes) {
        const uint32_t support = o.produced_final ? support_count(o.answer) : 0;
        const double conf = o.produced_final ? o.confidence : o.last_confidence;
        const double score = conf + 0.02 * static_cast<double>(support);
        bool better = false;
        if (!selected) {
            better = true;
        } else if (o.produced_final != selected->produced_final) {
            better = o.produced_final;
        } else if (score > selected_score + 1e-12) {
            better = true;
        } else if (std::fabs(score - selected_score) <= 1e-12 &&
                   support > selected_support) {
            better = true;
        }
        if (better) {
            selected = &o;
            selected_score = score;
            selected_support = support;
        }
    }

    StopReason stop = StopReason::ProviderStopped;
    bool any_final = false;
    for (const BranchOutcome& o : outcomes) {
        if (o.produced_final) {
            any_final = true;
            break;
        }
    }
    if (any_final) {
        stop = StopReason::Completed;
    } else if (budget.stopped()) {
        stop = budget.stop_reason();
    } else if (any_budget_stop) {
        stop = budget.stop_reason() != StopReason::None ? budget.stop_reason()
                                                        : StopReason::ProviderStopped;
    }

    StructuredThought thought;
    const uint32_t selected_branch = selected ? selected->branch : 0;
    std::string answer = selected && selected->produced_final ? selected->answer : std::string();
    double answer_confidence = selected ? (selected->produced_final ? selected->confidence
                                                                    : selected->last_confidence)
                                        : 0.0;
    // Reconstruct active steps of the selected branch in stable ordinal order.
    for (const ScratchpadEntry& entry : pad.entries()) {
        if (!entry.active || entry.trimmed) {
            continue;
        }
        if (entry.step.branch != selected_branch) {
            continue;
        }
        thought.steps.push_back(entry.step);
    }
    bool has_final_step = false;
    uint32_t max_id = 0;
    uint32_t max_ordinal = 0;
    for (const ThoughtStep& s : thought.steps) {
        if (s.kind == ThoughtKind::Final && !s.content.empty()) {
            has_final_step = true;
        }
        max_id = std::max(max_id, s.id);
        max_ordinal = std::max(max_ordinal, s.ordinal);
    }
    if (answer.empty()) {
        for (auto it = thought.steps.rbegin(); it != thought.steps.rend(); ++it) {
            if (!it->content.empty()) {
                answer = it->content;
                break;
            }
        }
    }
    if (answer.empty()) {
        if (config.verification.fallback_direct && !request.prompt.empty()) {
            answer = clip_text(normalize_whitespace(request.prompt), 240);
        } else {
            answer = "No answer was produced.";
        }
    }
    if (!has_final_step) {
        ThoughtStep synthetic;
        synthetic.id = max_id + 1;
        synthetic.parent = kUnsetId;
        synthetic.branch = selected_branch;
        synthetic.depth = 0;
        synthetic.ordinal = max_ordinal + 1;
        synthetic.kind = ThoughtKind::Final;
        synthetic.title = "Final answer";
        synthetic.content = answer;
        synthetic.confidence = answer_confidence;
        synthetic.tokens = token_count(synthetic.content);
        synthetic.chars = static_cast<uint32_t>(synthetic.content.size());
        synthetic.seed = selected ? selected->branch_seed : seed;
        thought.steps.push_back(std::move(synthetic));
    }
    thought.final_answer = answer;
    thought.mode_name = mode_name(mode);
    const auto prompt_digest = digest128(request.prompt);
    thought.prompt_digest = hex_u64_pair(prompt_digest.first, prompt_digest.second);
    thought.metadata["mode"] = mode_name(mode);
    thought.metadata["style"] = reasoning_style_name(config.style);
    thought.metadata["branches"] = std::to_string(outcomes.size());
    thought.metadata["branch_count"] = std::to_string(branches);
    thought.metadata["selected_branch"] = std::to_string(selected_branch);
    thought.metadata["stop_reason"] = stop_reason_name(stop);
    thought.metadata["seed"] = hex_u64(seed);
    thought.metadata["prompt_digest"] = thought.prompt_digest;
    const ScratchpadStats pad_stats = pad.stats();
    thought.metadata["scratchpad_trimmed"] = std::to_string(pad_stats.trimmed_entries);
    thought.metadata["repeated_ratio"] = std::to_string(pad_stats.repeated_ratio);

    return finalize_result(request, mode, config, policy, seed, std::move(thought),
                           answer, stop, budget, prompt_used, key, true);
}

CotResult CotEngine::process_thought(const GenerationRequest& request,
                                     const StructuredThought& input_thought,
                                     const std::string& answer,
                                     StopReason reason) {
    Mode mode = modes_.current_mode();
    CotConfig config = base_config_;
    ModePolicy policy = modes_.policy_for(mode);
    uint64_t seed = 0;
    std::string prompt_used;
    std::string error;
    if (!resolve_request(request, mode, config, policy, seed, prompt_used, error)) {
        CotResult failed;
        failed.ok = false;
        failed.error = error;
        failed.mode = mode;
        failed.stop_reason = StopReason::Error;
        failed.request_id = request.request_id;
        return failed;
    }

    const TraceCacheKey key = cache_key_for(request, mode, config, seed);
    const bool cache_allowed = cache_ && config.cache_enabled && request.use_cache;
    if (cache_allowed) {
        TraceRecord cached;
        if (cache_->lookup(key, cached)) {
            CotResult res = make_cached_result(cached, mode, seed, request);
            res.prompt_used = prompt_used;
            if (config.distill_enabled && request.distill && config.distill_on_cache_hit &&
                distiller_ && distiller_->has_hooks()) {
                if (configure_distiller_) {
                    distiller_->set_options(DistillationOptions::from_config(config, seed));
                }
                if (distiller_->emit(res.trace, &res.compressed, nullptr)) {
                    res.distilled = true;
                    res.trace.distilled = true;
                }
            }
            return res;
        }
    }

    auto token_count = [&](const std::string& text) -> uint32_t {
        return token_counter_ ? token_counter_(text) : default_token_counter(text);
    };

    BudgetTracker budget(BudgetLimits::from_config(config), clock_);
    budget.start();

    ScratchpadOptions pad_opts;
    pad_opts.max_entries = static_cast<uint32_t>(
        std::max<std::size_t>(16, input_thought.steps.size() + 8));
    pad_opts.max_chars = config.formats.max_chars > 0 ? config.formats.max_chars : 65536;
    pad_opts.max_tokens = config.budget.enabled ? effective_token_budget(config) : 0;
    pad_opts.max_depth = config.max_depth > 0 ? config.max_depth : 16;
    pad_opts.token_counter = token_counter_;
    Scratchpad pad(pad_opts);

    StopReason stop = reason == StopReason::None ? StopReason::Completed : reason;
    const std::size_t total = input_thought.steps.size();
    for (std::size_t i = 0; i < total; ++i) {
        const ThoughtStep& input_step = input_thought.steps[i];
        if (input_step.empty()) {
            continue;
        }
        BudgetCheck pre = budget.check(input_step.depth);
        if (!pre.allowed) {
            stop = pre.reason;
            break;
        }
        ThoughtStep step = input_step;
        if (step.seed == 0) {
            step.seed = derive_seed(seed, static_cast<uint64_t>(i) + 1ULL);
        }
        const uint32_t id = pad.append(step);
        if (id == 0) {
            if (step.depth > pad_opts.max_depth) {
                budget.request_stop(StopReason::MaxDepth);
                stop = StopReason::MaxDepth;
            }
            break;
        }
        const ScratchpadEntry* stored_entry = pad.find(id);
        ThoughtStep stored = stored_entry ? stored_entry->step : step;
        StepMeasurement m;
        m.tokens = stored.tokens != 0 ? stored.tokens : token_count(stored.content);
        m.chars = static_cast<uint32_t>(stored.content.size());
        m.depth = stored.depth;
        m.confidence = stored.confidence;
        m.content_hash = fnv1a64(normalize_whitespace(stored.content));
        m.repeated_ratio = pad.repetition_ratio();
        BudgetCheck post = budget.record_step(m);
        if (!post.allowed) {
            const bool consumed_all = (i + 1 == total);
            if (!consumed_all) {
                stop = post.reason;
                break;
            }
            if (post.reason == StopReason::RepeatedOutput) {
                stop = post.reason;
            }
        }
    }

    StructuredThought thought = pad.to_thought(0);
    thought.metadata = input_thought.metadata;
    if (thought.metadata.find("mode") == thought.metadata.end()) {
        thought.metadata["mode"] = mode_name(mode);
    }
    if (thought.metadata.find("style") == thought.metadata.end()) {
        thought.metadata["style"] = reasoning_style_name(config.style);
    }
    if (thought.metadata.find("stop_reason") == thought.metadata.end()) {
        thought.metadata["stop_reason"] = stop_reason_name(stop);
    }
    const auto prompt_digest = digest128(request.prompt);
    if (thought.prompt_digest.empty()) {
        thought.prompt_digest = hex_u64_pair(prompt_digest.first, prompt_digest.second);
    }
    thought.metadata["seed"] = hex_u64(seed);
    thought.metadata["prompt_digest"] = thought.prompt_digest;
    thought.mode_name = mode_name(mode);
    const ScratchpadStats pad_stats = pad.stats();
    thought.metadata["scratchpad_trimmed"] = std::to_string(pad_stats.trimmed_entries);
    thought.metadata["repeated_ratio"] = std::to_string(pad_stats.repeated_ratio);

    std::string final_answer = answer;
    if (final_answer.empty()) {
        final_answer = input_thought.final_answer;
    }
    if (final_answer.empty()) {
        for (const ThoughtStep& s : thought.steps) {
            if (s.kind == ThoughtKind::Final && !s.content.empty()) {
                final_answer = s.content;
                break;
            }
        }
    }
    if (final_answer.empty()) {
        for (auto it = thought.steps.rbegin(); it != thought.steps.rend(); ++it) {
            if (!it->content.empty()) {
                final_answer = it->content;
                break;
            }
        }
    }
    if (final_answer.empty()) {
        final_answer = "No answer was produced.";
    }
    bool has_final_step = false;
    uint32_t max_id = 0;
    uint32_t max_ordinal = 0;
    for (const ThoughtStep& s : thought.steps) {
        if (s.kind == ThoughtKind::Final && !s.content.empty()) {
            has_final_step = true;
        }
        max_id = std::max(max_id, s.id);
        max_ordinal = std::max(max_ordinal, s.ordinal);
    }
    if (!has_final_step) {
        ThoughtStep synthetic;
        synthetic.id = max_id + 1;
        synthetic.parent = kUnsetId;
        synthetic.branch = 0;
        synthetic.depth = 0;
        synthetic.ordinal = max_ordinal + 1;
        synthetic.kind = ThoughtKind::Final;
        synthetic.title = "Final answer";
        synthetic.content = final_answer;
        synthetic.confidence =
            thought.steps.empty() ? 0.0 : thought.steps.back().confidence;
        synthetic.tokens = token_count(synthetic.content);
        synthetic.chars = static_cast<uint32_t>(synthetic.content.size());
        synthetic.seed = seed;
        thought.steps.push_back(std::move(synthetic));
    }
    thought.final_answer = final_answer;

    return finalize_result(request, mode, config, policy, seed, std::move(thought),
                           final_answer, stop, budget, prompt_used, key, true);
}

CotResult CotEngine::finalize_result(const GenerationRequest& request, Mode mode,
                                     const CotConfig& config, const ModePolicy& policy,
                                     uint64_t seed, StructuredThought thought,
                                     std::string answer, StopReason stop,
                                     BudgetTracker& budget, const std::string& prompt_used,
                                     const TraceCacheKey& key, bool allow_cache_store) {
    (void)policy;
    auto token_count = [&](const std::string& text) -> uint32_t {
        return token_counter_ ? token_counter_(text) : default_token_counter(text);
    };

    FormatOptions format_opts = FormatOptions::from_config(config);
    FormattedMonologue output = MonologueFormatter::format(thought, format_opts);
    answer = output.answer;
    thought.final_answer = answer;

    CompressorOptions compressor_opts = CompressorOptions::from_config(config);
    compressor_opts.token_counter = token_counter_;
    TraceCompressor compressor(compressor_opts);
    CompressedTrace compressed = compressor.compress(thought);

    const uint64_t elapsed = budget.usage().elapsed_ms != 0 ? budget.usage().elapsed_ms
                                                            : budget.elapsed_ms();
    const auto prompt_digest = digest128(request.prompt);
    const std::string request_id =
        request.request_id.empty() ? hex_u64(prompt_digest.first) : request.request_id;

    TraceRecord trace;
    trace.format_version = 1;
    trace.request_id = request_id;
    trace.model_id = request.model_id;
    trace.prompt_digest = hex_u64_pair(prompt_digest.first, prompt_digest.second);
    trace.mode = mode;
    trace.style = config.style;
    trace.verbosity = config.verbosity;
    trace.seed = seed;
    trace.stop_reason = stop;
    trace.elapsed_ms = elapsed;
    trace.steps = budget.usage().steps;
    trace.tokens = budget.usage().tokens;
    trace.chars = budget.usage().chars;
    trace.confidence = thought.average_confidence();
    trace.answer = answer;
    trace.summary = compressed.summary;
    trace.public_output = output.text;
    if (config.traces.redact_traces) {
        trace.prompt = MonologueFormatter::redact_sensitive(
            prompt_used, config.safety.redact_private, config.safety.pii_scrub);
    } else {
        trace.prompt = prompt_used;
    }
    trace.thought = thought;
    trace.compressed = compressed;

    for (const ThoughtStep& step : thought.steps) {
        trace.add_event(step.ordinal, "step", step.id,
                        std::string(thought_kind_name(step.kind)) +
                            (step.title.empty() ? std::string() : ":" + step.title));
    }
    trace.add_event(budget.usage().steps + 1, "stop", 0, stop_reason_name(stop));
    trace.add_event(0, "mode", 0, mode_name(mode));

    trace.metadata["mode"] = mode_name(mode);
    trace.metadata["style"] = reasoning_style_name(config.style);
    trace.metadata["stop_reason"] = stop_reason_name(stop);
    trace.metadata["trace_level"] = trace_level_name(config.traces.trace_level);
    trace.metadata["cache_enabled"] = config.cache_enabled ? "true" : "false";
    trace.metadata["distill_enabled"] = config.distill_enabled ? "true" : "false";
    trace.metadata["seed"] = hex_u64(seed);
    for (const char* meta_key : {"branches", "branch_count", "selected_branch",
                                 "scratchpad_trimmed", "repeated_ratio"}) {
        auto it = thought.metadata.find(meta_key);
        if (it != thought.metadata.end()) {
            trace.metadata[meta_key] = it->second;
        }
    }

    enforce_trace_limit(trace, config.traces.max_trace_bytes);
    if (trace.truncated) {
        trace.metadata["trace_truncated"] = "true";
    }

    bool distilled = false;
    if (config.distill_enabled && request.distill && distiller_) {
        if (configure_distiller_) {
            distiller_->set_options(DistillationOptions::from_config(config, seed));
        }
        if (distiller_->has_hooks()) {
            std::string distill_error;
            distilled = distiller_->emit(trace, &trace.compressed, &distill_error);
            if (distilled) {
                trace.distilled = true;
            } else if (!distill_error.empty()) {
                trace.metadata["distill_error"] = distill_error;
            }
        }
    }
    trace.finalize_id();

    if (allow_cache_store && cache_ && config.cache_enabled && request.use_cache) {
        cache_->store(key, trace);
    }

    CotResult res;
    res.ok = true;
    res.mode = mode;
    res.request_id = request_id;
    res.trace_id = trace.trace_id;
    res.seed = seed;
    res.stop_reason = stop;
    res.answer = answer;
    res.public_output = output.text;
    res.prompt_used = prompt_used;
    res.thought = trace.thought;
    res.compressed = trace.compressed;
    res.output = output;
    res.trace = trace;
    res.usage = budget.usage();
    res.elapsed_ms = elapsed;
    res.cache_hit = false;
    res.distilled = distilled;
    res.truncated = trace.truncated || output.truncated;
    (void)token_count;
    return res;
}

}  // namespace qwan::reasoning::cot
