#include "adapter.hpp"

#include "../types.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace qwan::train::fewshot {

namespace {

int32_t local_class_index(const std::vector<uint32_t>& class_ids, uint32_t global_id) {
    for (std::size_t i = 0; i < class_ids.size(); ++i) {
        if (class_ids[i] == global_id) return static_cast<int32_t>(i);
    }
    return -1;
}

}  // namespace

bool validate_adapter_config(const AdapterConfig& cfg, std::string* error) {
    if (cfg.embedding_dim == 0) {
        if (error) *error = "adapter embedding_dim must be >= 1";
        return false;
    }
    if (!validate_classifier_config(cfg.classifier, error)) return false;
    for (std::size_t i = 0; i < cfg.lora_layers.size(); ++i) {
        std::string local;
        if (!validate_lora_config(cfg.lora_layers[i], &local)) {
            if (error) *error = "adapter LoRA layer " + std::to_string(i) + ": " + local;
            return false;
        }
    }
    if (cfg.use_fast_weights) {
        if (!std::isfinite(cfg.fast_weights.learning_rate) || cfg.fast_weights.learning_rate <= 0.0f) {
            if (error) *error = "adapter fast-weight learning_rate must be finite and > 0";
            return false;
        }
        if (!std::isfinite(cfg.fast_weights.weight_decay) || cfg.fast_weights.weight_decay < 0.0f) {
            if (error) *error = "adapter fast-weight weight_decay must be finite and >= 0";
            return false;
        }
        if (!std::isfinite(cfg.fast_weights.init_scale) || cfg.fast_weights.init_scale < 0.0f) {
            if (error) *error = "adapter fast-weight init_scale must be finite and >= 0";
            return false;
        }
    }
    return true;
}

bool FewShotAdapter::valid() const {
    if (embedding_dim == 0) return false;
    if (!validate_classifier_config(classifier, nullptr)) return false;
    for (const auto& lora : lora_layers) {
        if (!lora.valid()) return false;
    }
    if (use_fast_weights) {
        if (!std::isfinite(fast_weights_config.learning_rate) ||
            fast_weights_config.learning_rate <= 0.0f) {
            return false;
        }
        if (!fast_head.weights.empty() && !fast_head.valid()) return false;
    }
    return true;
}

std::size_t FewShotAdapter::param_count() const {
    std::size_t total = 0;
    for (const auto& lora : lora_layers) total += lora.param_count();
    total += fast_head.param_count();
    for (const auto& p : prototypes.prototypes()) total += p.vector.size();
    return total;
}

FewShotAdapter init_fewshot_adapter(const AdapterConfig& cfg, std::string* error) {
    FewShotAdapter adapter;
    if (!validate_adapter_config(cfg, error)) return adapter;
    adapter.embedding_dim = cfg.embedding_dim;
    adapter.num_classes = cfg.num_classes;
    adapter.classifier = cfg.classifier;
    adapter.use_fast_weights = cfg.use_fast_weights;
    adapter.fast_weights_config = cfg.fast_weights;
    adapter.fast_weights_config.input_dim = cfg.embedding_dim;
    if (cfg.num_classes > 0) {
        adapter.fast_weights_config.output_dim = cfg.num_classes;
    }
    adapter.lora_layers.reserve(cfg.lora_layers.size());
    for (std::size_t i = 0; i < cfg.lora_layers.size(); ++i) {
        LoRAConfig lc = cfg.lora_layers[i];
        lc.seed = SplitMix64::mix(cfg.seed, i + 1);
        std::string local;
        LoRAAdapter layer = init_lora(lc, &local);
        if (!layer.valid()) {
            if (error) *error = "adapter LoRA init failed: " + local;
            adapter.lora_layers.clear();
            return adapter;
        }
        adapter.lora_layers.push_back(std::move(layer));
    }
    return adapter;
}

bool prepare_adapter_for_episode(FewShotAdapter& adapter,
                                 const Episode& episode,
                                 BudgetTracker* budget,
                                 std::string* error) {
    if (!adapter.valid()) {
        if (error) *error = "few-shot adapter is invalid";
        return false;
    }
    if (episode.ways == 0 || episode.class_ids.size() != episode.ways) {
        if (error) *error = "episode class ids do not match ways";
        return false;
    }
    if (!episode.has_embeddings()) {
        if (error) *error = "adapter preparation requires episode embeddings";
        return false;
    }
    if (episode.embedding_dim() != adapter.embedding_dim) {
        if (error) *error = "episode embedding dimension does not match adapter";
        return false;
    }

    if (budget != nullptr && adapter.use_fast_weights) {
        const uint64_t n = episode.support_size();
        BudgetUsage delta;
        delta.forward_calls = n;
        delta.backward_calls = n;
        delta.gradient_steps = n;
        delta.parameter_updates = n;
        if (!budget->can_afford(delta)) {
            if (error) *error = "few-shot budget exhausted preparing episode adapter";
            return false;
        }
    }

    PrototypeMemory prototypes;
    if (!prototypes.build_from_support(episode, error)) return false;

    FastWeightState fast_head;
    FastWeightConfig fast_cfg = adapter.fast_weights_config;
    if (adapter.use_fast_weights) {
        fast_cfg.input_dim = adapter.embedding_dim;
        fast_cfg.output_dim = episode.ways;
        fast_head = init_fast_weights(fast_cfg, error);
        if (fast_head.weights.empty()) return false;
        for (const auto& ex : episode.support) {
            const int32_t local = local_class_index(episode.class_ids, ex.class_id);
            if (local < 0) {
                if (error) *error = "support example class id is not in episode class ids";
                return false;
            }
            std::vector<float> target(episode.ways, 0.0f);
            target[static_cast<std::size_t>(local)] = 1.0f;
            if (!fast_weight_step(fast_head, ex.embedding, target, fast_cfg, budget, error)) {
                return false;
            }
        }
    }

    adapter.prototypes = std::move(prototypes);
    adapter.fast_head = std::move(fast_head);
    adapter.fast_weights_config = fast_cfg;
    ++adapter.episodes_prepared;
    return true;
}

bool classify_with_adapter(const FewShotAdapter& adapter,
                           const std::vector<float>& query_embedding,
                           ClassificationResult& out,
                           BudgetTracker* budget,
                           std::string* error) {
    if (!adapter.valid()) {
        if (error) *error = "few-shot adapter is invalid";
        return false;
    }
    if (query_embedding.size() != adapter.embedding_dim) {
        if (error) *error = "query embedding dimension does not match adapter";
        return false;
    }
    if (budget != nullptr) {
        BudgetUsage delta;
        delta.forward_calls = 1;
        delta.compute_units = static_cast<double>(adapter.prototypes.size()) *
                              static_cast<double>(adapter.embedding_dim);
        if (!budget->can_afford(delta)) {
            if (error) *error = "few-shot budget exhausted classifying query";
            return false;
        }
        std::string local;
        bool ok = budget->charge_forward(1, &local) &&
                  budget->charge_compute(delta.compute_units, &local);
        if (!ok) {
            if (error) *error = local;
            return false;
        }
    }
    return classify_prototype(query_embedding, adapter.prototypes, adapter.classifier, out,
                              error);
}

bool classify_episode(const FewShotAdapter& adapter,
                      const Episode& episode,
                      EpisodePredictions& out,
                      BudgetTracker* budget,
                      std::string* error) {
    out = EpisodePredictions{};
    if (episode.query.empty()) {
        if (error) *error = "episode has no query examples";
        return false;
    }
    out.results.reserve(episode.query.size());
    out.true_class_ids.reserve(episode.query.size());
    out.correct.reserve(episode.query.size());
    double nll_sum = 0.0;
    std::size_t correct_count = 0;

    for (const auto& ex : episode.query) {
        if (ex.embedding.empty()) {
            if (error) *error = "episode query example is missing its embedding";
            out = EpisodePredictions{};
            return false;
        }
        ClassificationResult r;
        if (!classify_with_adapter(adapter, ex.embedding, r, budget, error)) {
            out = EpisodePredictions{};
            return false;
        }
        const bool is_correct = r.predicted_class_id == ex.class_id;
        if (is_correct) ++correct_count;
        double p_true = 0.0;
        for (std::size_t i = 0; i < r.class_ids.size(); ++i) {
            if (r.class_ids[i] == ex.class_id) {
                p_true = static_cast<double>(r.probabilities[i]);
                break;
            }
        }
        const double floor_p = 1.0e-12;
        if (p_true < floor_p) p_true = floor_p;
        nll_sum += -std::log(p_true);
        out.results.push_back(std::move(r));
        out.true_class_ids.push_back(ex.class_id);
        out.correct.push_back(is_correct);
    }
    out.accuracy = static_cast<double>(correct_count) / static_cast<double>(episode.query.size());
    out.mean_nll = nll_sum / static_cast<double>(episode.query.size());
    return true;
}

}  // namespace qwan::train::fewshot
