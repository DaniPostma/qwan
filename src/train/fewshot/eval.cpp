#include "eval.hpp"

#include "../types.hpp"

#include <cmath>
#include <utility>

namespace qwan::train::fewshot {

namespace {

uint64_t spec_episode_seed(const EvalHarnessSpec& spec) {
    return SplitMix64::mix(spec.seed, spec.episode.seed);
}

uint32_t infer_embedding_dim(const std::vector<LabeledExample>& pool) {
    for (const auto& ex : pool) {
        if (!ex.embedding.empty()) return static_cast<uint32_t>(ex.embedding.size());
    }
    return 0;
}

bool validate_fast_template(const FastWeightConfig& cfg, std::string* error) {
    if (!std::isfinite(cfg.learning_rate) || cfg.learning_rate <= 0.0f) {
        if (error) *error = "eval fast_weights learning_rate must be finite and > 0";
        return false;
    }
    if (!std::isfinite(cfg.weight_decay) || cfg.weight_decay < 0.0f) {
        if (error) *error = "eval fast_weights weight_decay must be finite and >= 0";
        return false;
    }
    if (!std::isfinite(cfg.init_scale) || cfg.init_scale < 0.0f) {
        if (error) *error = "eval fast_weights init_scale must be finite and >= 0";
        return false;
    }
    return true;
}

}  // namespace

bool validate_eval_spec(const EvalHarnessSpec& spec, std::string* error) {
    if (spec.name.empty()) {
        if (error) *error = "eval spec name must not be empty";
        return false;
    }
    if (spec.num_episodes == 0) {
        if (error) *error = "eval spec num_episodes must be >= 1";
        return false;
    }
    if (!validate_episode_config(spec.episode, error)) return false;
    if (!validate_classifier_config(spec.classifier, error)) return false;
    if (!validate_budget_limits(spec.budget, error)) return false;
    if (spec.use_fast_weights && !validate_fast_template(spec.fast_weights, error)) return false;
    for (std::size_t i = 0; i < spec.lora_layers.size(); ++i) {
        std::string local;
        if (!validate_lora_config(spec.lora_layers[i], &local)) {
            if (error) *error = "eval LoRA layer " + std::to_string(i) + ": " + local;
            return false;
        }
    }
    return true;
}

bool build_eval_plan(const EvalHarnessSpec& spec,
                     const std::vector<LabeledExample>& pool,
                     EvalPlan& plan,
                     std::string* error) {
    plan = EvalPlan{};
    plan.name = spec.name;
    plan.episodes = spec.num_episodes;
    if (!validate_eval_spec(spec, error)) return false;
    if (!validate_example_pool(pool, error)) return false;
    const uint32_t dim = spec.embedding_dim != 0 ? spec.embedding_dim : infer_embedding_dim(pool);
    if (dim == 0) {
        if (error) *error = "eval plan requires embeddings in the example pool";
        return false;
    }

    EpisodeConfig ec = spec.episode;
    ec.seed = spec_episode_seed(spec);
    EpisodicContextBuilder builder(ec);
    BudgetUsage usage;
    for (uint32_t i = 0; i < spec.num_episodes; ++i) {
        Episode ep;
        if (!builder.build_episode(pool, i, ep, nullptr, error)) {
            plan.usage = usage;
            return false;
        }
        usage.episodes += 1;
        usage.examples += ep.example_count();
        usage.context_tokens += ep.context_tokens.size();
        plan.support_examples += ep.support.size();
        plan.query_examples += ep.query.size();
        plan.context_tokens += ep.context_tokens.size();
        usage.forward_calls += ep.query.size();
        usage.compute_units += static_cast<double>(ep.query.size()) *
                               static_cast<double>(ep.ways) *
                               static_cast<double>(dim);
        if (spec.use_fast_weights) {
            const uint64_t s = ep.support.size();
            usage.forward_calls += s;
            usage.backward_calls += s;
            usage.gradient_steps += s;
            usage.parameter_updates += s;
        }
    }
    plan.usage = usage;
    plan.fits_budget = within_budget(spec.budget, usage);
    if (!plan.fits_budget) {
        if (error) *error = "eval plan exceeds configured budget";
        return false;
    }
    return true;
}

EvalReport aggregate_episode_metrics(const std::string& name,
                                     const std::vector<EpisodeMetrics>& metrics) {
    EvalReport report;
    report.name = name;
    report.episodes = static_cast<uint32_t>(metrics.size());
    double acc_sum = 0.0;
    double nll_sum = 0.0;
    for (const auto& m : metrics) {
        report.queries += m.queries;
        acc_sum += m.accuracy * static_cast<double>(m.queries);
        nll_sum += m.mean_nll * static_cast<double>(m.queries);
    }
    if (report.queries > 0) {
        report.accuracy = acc_sum / static_cast<double>(report.queries);
        report.mean_nll = nll_sum / static_cast<double>(report.queries);
    }
    report.per_episode = metrics;
    return report;
}

bool run_evaluation(const EvalHarnessSpec& spec,
                    const std::vector<LabeledExample>& pool,
                    EvalReport& report,
                    std::string* error) {
    report = EvalReport{};
    if (!validate_eval_spec(spec, error)) return false;
    if (!validate_example_pool(pool, error)) return false;
    const uint32_t dim = spec.embedding_dim != 0 ? spec.embedding_dim : infer_embedding_dim(pool);
    if (dim == 0) {
        if (error) *error = "eval requires embeddings in the example pool";
        return false;
    }
    BudgetTracker budget(spec.budget);
    if (!validate_budget_limits(spec.budget, error)) return false;

    AdapterConfig ac;
    ac.embedding_dim = dim;
    ac.num_classes = 0;
    ac.classifier = spec.classifier;
    ac.use_fast_weights = spec.use_fast_weights;
    ac.fast_weights = spec.fast_weights;
    ac.fast_weights.seed = SplitMix64::mix(spec.seed, 0xF00DULL);
    ac.lora_layers = spec.lora_layers;
    ac.seed = spec.seed;
    FewShotAdapter adapter = init_fewshot_adapter(ac, error);
    if (!adapter.valid()) {
        if (error && error->empty()) *error = "failed to initialize eval adapter";
        return false;
    }

    EpisodeConfig ec = spec.episode;
    ec.seed = spec_episode_seed(spec);
    EpisodicContextBuilder builder(ec);
    std::vector<EpisodeMetrics> metrics;
    metrics.reserve(spec.num_episodes);

    for (uint32_t i = 0; i < spec.num_episodes; ++i) {
        Episode ep;
        if (!builder.build_episode(pool, i, ep, &budget, error)) return false;
        if (!prepare_adapter_for_episode(adapter, ep, &budget, error)) return false;
        EpisodePredictions preds;
        if (!classify_episode(adapter, ep, preds, &budget, error)) return false;
        EpisodeMetrics em;
        em.episode_index = i;
        em.queries = ep.query.size();
        em.accuracy = preds.accuracy;
        em.mean_nll = preds.mean_nll;
        metrics.push_back(em);
    }

    report = aggregate_episode_metrics(spec.name, metrics);
    if (!spec.record_per_episode) report.per_episode.clear();
    report.usage = budget.usage();
    return true;
}

}  // namespace qwan::train::fewshot
