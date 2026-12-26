#include "strategy.hpp"

#include "util.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <locale>
#include <sstream>

namespace qwan::train::pipeline {

namespace {

int32_t clamp_score(int64_t value) {
    if (value < 0) return 0;
    if (value > 1000) return 1000;
    return static_cast<int32_t>(value);
}

int32_t sat_component(int64_t value) {
    if (value < -100) return -100;
    if (value > 100) return 100;
    return static_cast<int32_t>(value);
}

std::string signed_num(int32_t v) {
    return (v >= 0 ? "+" : "") + std::to_string(v);
}

uint32_t clamp_u32(uint64_t v, uint32_t lo, uint32_t hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return static_cast<uint32_t>(v);
}

}  // namespace

TaskKind StrategyPlanner::infer_task(const TaskProfile& task, const CorpusStats& corpus) {
    if (task.kind != TaskKind::Auto) return task.kind;
    if (task.require_citations || task.has_queries || corpus.queries > 0) {
        return TaskKind::RetrievalQA;
    }
    if (task.has_labels || corpus.labeled_documents > 0) {
        return TaskKind::Classification;
    }
    if (task.has_teacher) return TaskKind::Generation;
    if (task.streaming_corpus) return TaskKind::Generation;
    return TaskKind::Generation;
}

bool StrategyPlanner::validate_request(const StrategyRequest& request, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (!std::isfinite(request.task.labeled_fraction) ||
        request.task.labeled_fraction < 0.0 || request.task.labeled_fraction > 1.0) {
        return fail("task.labeled_fraction must be in [0, 1]");
    }
    if (!std::isfinite(request.task.quality_target) || request.task.quality_target < 0.0) {
        return fail("task.quality_target must be finite and >= 0");
    }
    if (!request.hardware.validate(error)) return false;
    if (request.has_forced_strategy &&
        static_cast<uint32_t>(request.forced_strategy) >= kStrategyCount) {
        return fail("forced strategy is out of range");
    }
    if (request.corpus.documents > 0 && request.corpus.tokens == 0 &&
        request.corpus.bytes == 0) {
        // Allowed: caller supplied only a document count; treat as tiny corpus.
    }
    if (error) error->clear();
    return true;
}

StrategyScore StrategyPlanner::score(Strategy strategy, const StrategyRequest& request) {
    StrategyScore out;
    out.strategy = strategy;
    const TaskKind task = infer_task(request.task, request.corpus);
    const CorpusStats& c = request.corpus;
    const HardwareProfile& hw = request.hardware;
    const Budget& b = request.budget;
    const double wall_s = static_cast<double>(b.wall_ms) / 1000.0;
    const uint64_t tokens = c.tokens > 0 ? c.tokens : c.bytes / 4;
    const double doc_scale = static_cast<double>(std::max<uint64_t>(1, c.documents));

    int32_t task_fit = 0;
    switch (strategy) {
        case Strategy::Adapter:
            switch (task) {
                case TaskKind::Classification: task_fit = 34; break;
                case TaskKind::Generation: task_fit = 27; break;
                case TaskKind::Summarization: task_fit = 22; break;
                case TaskKind::Code: task_fit = 28; break;
                case TaskKind::RetrievalQA: task_fit = 6; break;
                case TaskKind::ToolUse: task_fit = 14; break;
                case TaskKind::Embedding: task_fit = 18; break;
                case TaskKind::Auto: task_fit = 18; break;
            }
            break;
        case Strategy::FastWeight:
            switch (task) {
                case TaskKind::Classification: task_fit = 30; break;
                case TaskKind::Generation: task_fit = 20; break;
                case TaskKind::Summarization: task_fit = 15; break;
                case TaskKind::Code: task_fit = 15; break;
                case TaskKind::RetrievalQA: task_fit = 16; break;
                case TaskKind::ToolUse: task_fit = 27; break;
                case TaskKind::Embedding: task_fit = 20; break;
                case TaskKind::Auto: task_fit = 18; break;
            }
            break;
        case Strategy::Distill:
            switch (task) {
                case TaskKind::Classification: task_fit = 24; break;
                case TaskKind::Generation: task_fit = 32; break;
                case TaskKind::Summarization: task_fit = 29; break;
                case TaskKind::Code: task_fit = 25; break;
                case TaskKind::RetrievalQA: task_fit = 8; break;
                case TaskKind::ToolUse: task_fit = 9; break;
                case TaskKind::Embedding: task_fit = 22; break;
                case TaskKind::Auto: task_fit = 18; break;
            }
            break;
        case Strategy::Retrieval:
            switch (task) {
                case TaskKind::Classification: task_fit = 12; break;
                case TaskKind::Generation: task_fit = 10; break;
                case TaskKind::Summarization: task_fit = 20; break;
                case TaskKind::Code: task_fit = 14; break;
                case TaskKind::RetrievalQA: task_fit = 44; break;
                case TaskKind::ToolUse: task_fit = 17; break;
                case TaskKind::Embedding: task_fit = 8; break;
                case TaskKind::Auto: task_fit = 16; break;
            }
            break;
        case Strategy::OnePass:
            switch (task) {
                case TaskKind::Classification: task_fit = 25; break;
                case TaskKind::Generation: task_fit = 26; break;
                case TaskKind::Summarization: task_fit = 23; break;
                case TaskKind::Code: task_fit = 22; break;
                case TaskKind::RetrievalQA: task_fit = 18; break;
                case TaskKind::ToolUse: task_fit = 15; break;
                case TaskKind::Embedding: task_fit = 13; break;
                case TaskKind::Auto: task_fit = 18; break;
            }
            break;
    }

    int32_t corpus_fit = 0;
    int32_t supervision_fit = 0;
    int32_t budget_fit = 0;
    int32_t hardware_fit = 0;
    int32_t data_efficiency = 0;

    // Corpus scale and structure.
    const bool tiny = (c.documents > 0 && c.documents < 100) || (tokens > 0 && tokens < 50000);
    const bool large = (c.documents >= 5000) || (tokens >= 2000000);
    const bool empty = (c.documents == 0 && tokens == 0);
    const double avg_tokens = c.documents > 0
                                  ? static_cast<double>(tokens) / doc_scale
                                  : 0.0;

    if (strategy == Strategy::Adapter) {
        corpus_fit += tiny ? -18 : 6;
        corpus_fit += large ? 14 : 0;
        corpus_fit += empty ? -10 : 0;
        if (request.task.streaming_corpus) corpus_fit -= 18;
        if (avg_tokens > 1024.0) corpus_fit += 4;
    } else if (strategy == Strategy::FastWeight) {
        corpus_fit += tiny ? 16 : 4;
        corpus_fit += large ? -5 : 0;
        corpus_fit += empty ? 4 : 0;
        if (request.task.streaming_corpus) corpus_fit += 10;
        if (avg_tokens > 1024.0) corpus_fit -= 3;
    } else if (strategy == Strategy::Distill) {
        corpus_fit += tiny ? -18 : 7;
        corpus_fit += large ? 16 : 0;
        corpus_fit += empty ? -10 : 0;
        if (request.task.streaming_corpus) corpus_fit -= 15;
        if (avg_tokens > 1024.0) corpus_fit += 8;
    } else if (strategy == Strategy::Retrieval) {
        corpus_fit += tiny ? 12 : 5;
        corpus_fit += large ? 7 : 0;
        corpus_fit += empty ? 3 : 0;
        if (request.task.streaming_corpus) corpus_fit -= 6;
        if (avg_tokens > 1024.0) corpus_fit += 9;
        if (c.documents == 0 && c.bytes > 0) corpus_fit += 4;
    } else {  // OnePass
        corpus_fit += tiny ? 13 : 5;
        corpus_fit += large ? 10 : 0;
        corpus_fit += empty ? 2 : 0;
        if (request.task.streaming_corpus) corpus_fit += 22;
        if (avg_tokens > 1024.0) corpus_fit += 8;
    }

    // Task semantics flags.
    if (request.task.require_citations) {
        if (strategy == Strategy::Retrieval) corpus_fit += 45;
        else if (strategy == Strategy::OnePass) corpus_fit += 6;
        else corpus_fit -= 10;
    }
    if (request.task.has_queries || c.queries > 0) {
        if (strategy == Strategy::Retrieval) corpus_fit += 18;
        else if (strategy == Strategy::OnePass) corpus_fit += 4;
    }

    // Supervision signals.
    if (request.task.has_teacher) {
        if (strategy == Strategy::Distill) supervision_fit += 55;
        else if (strategy == Strategy::Adapter) supervision_fit += 6;
        else if (strategy == Strategy::OnePass) supervision_fit += 4;
        else supervision_fit -= 12;
    }
    const bool has_label_signal = request.task.has_labels || c.labeled_documents > 0;
    if (has_label_signal) {
        if (strategy == Strategy::Adapter) supervision_fit += 24;
        else if (strategy == Strategy::FastWeight) supervision_fit += 20;
        else if (strategy == Strategy::Distill) supervision_fit += 15;
        else if (strategy == Strategy::OnePass) supervision_fit += 10;
        else supervision_fit -= 8;
    }
    double labeled_fraction = request.task.labeled_fraction;
    if (labeled_fraction <= 0.0 && c.documents > 0) {
        labeled_fraction = static_cast<double>(c.labeled_documents) /
                           static_cast<double>(c.documents);
    }
    if (labeled_fraction > 0.0 && labeled_fraction < 0.05) {
        if (strategy == Strategy::FastWeight || strategy == Strategy::OnePass ||
            strategy == Strategy::Retrieval) {
            supervision_fit += 15;
        } else if (strategy == Strategy::Adapter || strategy == Strategy::Distill) {
            supervision_fit -= 12;
        }
    }
    if (request.task.online_updates) {
        if (strategy == Strategy::FastWeight) supervision_fit += 35;
        else if (strategy == Strategy::OnePass) supervision_fit += 10;
        else if (strategy == Strategy::Retrieval) supervision_fit += 5;
        else supervision_fit -= 10;
    }
    if (request.task.base_model_params > 0) {
        if (strategy == Strategy::Adapter) supervision_fit += 25;
        else if (strategy == Strategy::Distill) supervision_fit += 15;
        else if (strategy == Strategy::Retrieval) supervision_fit += 5;
        else if (strategy == Strategy::FastWeight) supervision_fit -= 5;
        else supervision_fit -= 4;
    } else {
        if (strategy == Strategy::FastWeight || strategy == Strategy::OnePass) {
            supervision_fit += 15;
        } else if (strategy == Strategy::Adapter) {
            supervision_fit -= 20;
        } else if (strategy == Strategy::Distill) {
            supervision_fit -= 25;
        }
    }
    if (request.task.quality_target > 0.0) {
        if (strategy == Strategy::Adapter || strategy == Strategy::Distill) {
            supervision_fit += 8;
        }
    }

    // Budget fit: short wall-clock runs favour index / lightweight updates.
    if (wall_s > 0.0 && wall_s < 10.0) {
        if (strategy == Strategy::Retrieval) budget_fit += 25;
        else if (strategy == Strategy::FastWeight) budget_fit += 20;
        else if (strategy == Strategy::OnePass) budget_fit += 12;
        else if (strategy == Strategy::Adapter) budget_fit -= 15;
        else budget_fit -= 22;
    } else if (wall_s >= 300.0) {
        if (strategy == Strategy::Adapter || strategy == Strategy::Distill) budget_fit += 12;
        else if (strategy == Strategy::OnePass) budget_fit += 8;
        else if (strategy == Strategy::FastWeight) budget_fit -= 5;
    }
    const uint64_t usable_mem = hw.usable_memory_bytes();
    if (usable_mem < 2ull * 1024ull * 1024ull * 1024ull) {
        if (strategy == Strategy::Retrieval) budget_fit += 18;
        else if (strategy == Strategy::FastWeight) budget_fit += 14;
        else if (strategy == Strategy::OnePass) budget_fit += 4;
        else if (strategy == Strategy::Distill) budget_fit -= 15;
        else budget_fit -= 8;
    }
    if (b.max_tokens > 0 && b.max_tokens < 4096 && strategy != Strategy::Retrieval) {
        if (strategy == Strategy::FastWeight || strategy == Strategy::OnePass) {
            budget_fit += 8;
        } else {
            budget_fit -= 6;
        }
    }

    // Hardware fit.
    if (hw.accelerator_count > 0) {
        if (strategy == Strategy::Adapter || strategy == Strategy::Distill) hardware_fit += 14;
        else if (strategy == Strategy::OnePass) hardware_fit += 8;
        else if (strategy == Strategy::FastWeight) hardware_fit += 4;
        else hardware_fit -= 4;
    } else {
        if (strategy == Strategy::Retrieval) hardware_fit += 12;
        else if (strategy == Strategy::FastWeight) hardware_fit += 8;
        else if (strategy == Strategy::Adapter) hardware_fit -= 8;
        else if (strategy == Strategy::Distill) hardware_fit -= 10;
    }
    if (hw.cpu_threads >= 16 && strategy == Strategy::Retrieval) hardware_fit += 5;
    if (hw.memory_bytes >= 32ull * 1024ull * 1024ull * 1024ull &&
        (strategy == Strategy::Adapter || strategy == Strategy::Distill)) {
        hardware_fit += 5;
    }

    // Intrinsic data/energy efficiency of each strategy.
    switch (strategy) {
        case Strategy::Adapter: data_efficiency = -4; break;
        case Strategy::FastWeight: data_efficiency = 12; break;
        case Strategy::Distill: data_efficiency = -8; break;
        case Strategy::Retrieval: data_efficiency = 18; break;
        case Strategy::OnePass: data_efficiency = 10; break;
    }

    out.components.task_fit = sat_component(task_fit);
    out.components.corpus_fit = sat_component(corpus_fit);
    out.components.supervision_fit = sat_component(supervision_fit);
    out.components.budget_fit = sat_component(budget_fit);
    out.components.hardware_fit = sat_component(hardware_fit);
    out.components.data_efficiency = data_efficiency;

    const int64_t total = 340 + out.components.task_fit +
                          out.components.corpus_fit +
                          out.components.supervision_fit +
                          out.components.budget_fit +
                          out.components.hardware_fit +
                          out.components.data_efficiency;
    out.score = clamp_score(total);

    out.rationale.push_back("task_fit " + signed_num(out.components.task_fit));
    out.rationale.push_back("corpus_fit " + signed_num(out.components.corpus_fit));
    out.rationale.push_back("supervision_fit " +
                            signed_num(out.components.supervision_fit));
    out.rationale.push_back("budget_fit " + signed_num(out.components.budget_fit));
    out.rationale.push_back("hardware_fit " + signed_num(out.components.hardware_fit));
    out.rationale.push_back("data_efficiency " +
                            signed_num(out.components.data_efficiency));
    return out;
}

StrategyHyperparameters StrategyPlanner::derive_hyperparameters(Strategy strategy,
                                                                TaskKind task,
                                                                const CorpusStats& corpus,
                                                                const Budget& effective) {
    StrategyHyperparameters h;
    const uint64_t tokens = corpus.tokens > 0 ? corpus.tokens : corpus.bytes / 4;
    const uint64_t steps = effective.max_steps;

    // Adapter defaults scale rank with corpus size and available steps.
    if (tokens >= 2000000 && steps >= 200) {
        h.adapter.rank = 16;
    } else if (tokens >= 200000 && steps >= 50) {
        h.adapter.rank = 8;
    } else {
        h.adapter.rank = 4;
    }
    h.adapter.alpha = static_cast<double>(h.adapter.rank * 2);
    h.adapter.learning_rate = steps < 50 ? 0.0001 : 0.0002;
    h.adapter.weight_decay = tokens < 100000 ? 0.02 : 0.01;
    h.adapter.batch_size = tokens >= 500000 ? 16 : 8;
    h.adapter.seq_len = (task == TaskKind::Code || task == TaskKind::Summarization) ? 1024 : 512;
    h.adapter.grad_accum_steps = (tokens >= 500000 && steps < 100) ? 2 : 1;
    h.adapter.warmup_steps = clamp_u32(steps / 10, 1, 50);
    h.adapter.quant_bits = 8;

    // Fast-weight memory slots: power-of-two-ish deterministic sizing.
    uint64_t slots = 64;
    if (corpus.documents > 0) {
        uint64_t scaled = 1;
        while (scaled < corpus.documents && scaled < 4096) scaled <<= 1;
        slots = std::max<uint64_t>(64, std::min<uint64_t>(4096, scaled));
    } else if (tokens > 0) {
        slots = tokens >= 100000 ? 512 : 128;
    }
    h.fast_weight.memory_slots = static_cast<uint32_t>(slots);
    h.fast_weight.key_dim = task == TaskKind::Code ? 128 : 64;
    h.fast_weight.learning_rate = effective.max_steps < 20 ? 0.1 : 0.05;
    h.fast_weight.decay = 0.99;
    h.fast_weight.l2 = 0.0001;
    h.fast_weight.chunk_tokens = 256;

    // Distillation defaults.
    h.distill.temperature = 2.0;
    h.distill.kd_weight = 1.0;
    h.distill.hard_weight = task == TaskKind::Classification ? 0.5 : 0.0;
    h.distill.hint_weight = 1.0;
    h.distill.learning_rate = 0.0001;
    h.distill.teacher_cache_items = 1024;
    h.distill.quant_bits = 8;

    // Retrieval defaults.
    h.retrieval.chunk_tokens =
        (corpus.documents > 0 && corpus.avg_tokens_per_document() > 1024.0) ? 512 : 256;
    h.retrieval.top_k = task == TaskKind::RetrievalQA ? 8 : 5;
    h.retrieval.bm25_k1 = 1.2;
    h.retrieval.bm25_b = 0.75;
    h.retrieval.min_term_len = 2;
    h.retrieval.max_terms_per_chunk = 128;
    h.retrieval.include_title = true;

    // One-pass defaults.
    h.one_pass.chunk_tokens = h.retrieval.chunk_tokens;
    h.one_pass.window = 128;
    h.one_pass.feature_dim = tokens >= 500000 ? 512 : 256;
    h.one_pass.learning_rate = 0.01;
    h.one_pass.weight_decay = 0.0001;
    if (task == TaskKind::Classification || task == TaskKind::RetrievalQA ||
        task == TaskKind::ToolUse) {
        h.one_pass.objective = 2;
    } else if (task == TaskKind::Code || task == TaskKind::Summarization) {
        h.one_pass.objective = 0;
    } else {
        h.one_pass.objective = 1;
    }
    h.one_pass.max_terms_per_chunk = 64;

    (void)strategy;
    return h;
}

std::string StrategyPlanner::describe_score(const StrategyScore& score) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << to_string(score.strategy) << "=" << score.score
        << " (conf " << json_number(score.confidence) << "; ";
    for (std::size_t i = 0; i < score.rationale.size(); ++i) {
        if (i > 0) oss << ", ";
        oss << score.rationale[i];
    }
    oss << ")";
    return oss.str();
}

bool StrategyPlanner::plan(const StrategyRequest& request, StrategyPlan* out,
                           std::string* error) {
    if (out == nullptr) {
        if (error) *error = "output strategy plan is null";
        return false;
    }
    *out = StrategyPlan{};
    if (!validate_request(request, error)) return false;

    const TaskKind task = infer_task(request.task, request.corpus);
    out->task = task;
    out->requested_budget = request.budget;

    std::vector<StrategyScore> scores;
    scores.reserve(kStrategyCount);
    for (uint32_t i = 0; i < kStrategyCount; ++i) {
        scores.push_back(score(static_cast<Strategy>(i), request));
    }
    std::sort(scores.begin(), scores.end(),
              [](const StrategyScore& a, const StrategyScore& b) {
                  if (a.score != b.score) return a.score > b.score;
                  return static_cast<uint32_t>(a.strategy) <
                         static_cast<uint32_t>(b.strategy);
              });

    const int32_t best = scores.front().score;
    const int32_t second = scores.size() > 1 ? scores[1].score : 0;
    const double confidence = best > 0
                                  ? std::max(0.0, std::min(1.0, static_cast<double>(best - second) /
                                                                   static_cast<double>(best)))
                                  : 0.0;
    for (StrategyScore& s : scores) {
        s.confidence = confidence;
    }

    Strategy chosen = scores.front().strategy;
    bool forced = false;
    if (request.has_forced_strategy) {
        chosen = request.forced_strategy;
        forced = true;
    }
    out->strategy = chosen;
    out->forced = forced;
    out->ranking = scores;
    for (const StrategyScore& s : scores) {
        if (s.strategy == chosen) {
            out->chosen = s;
            break;
        }
    }
    if (forced) {
        out->chosen.rationale.push_back("forced by caller override");
    }

    out->effective_budget = BudgetAllocator::resolve(request.budget, request.hardware,
                                                     request.corpus, chosen);
    if (!BudgetAllocator::validate(
            BudgetAllocator::allocate(out->effective_budget, request.corpus,
                                      request.hardware, chosen),
            out->effective_budget, error)) {
        return false;
    }
    out->budget_plan = BudgetAllocator::allocate(out->effective_budget,
                                                 request.corpus, request.hardware,
                                                 chosen);
    out->estimated_steps = out->effective_budget.max_steps;
    out->estimated_tokens_per_sec = request.hardware.estimated_tokens_per_sec(chosen);
    out->estimated_wall_ms = static_cast<double>(out->effective_budget.wall_ms);
    out->hyper = derive_hyperparameters(chosen, task, request.corpus,
                                        out->effective_budget);

    std::ostringstream rationale;
    rationale.imbue(std::locale::classic());
    rationale << "selected " << to_string(chosen) << " for task " << to_string(task)
              << " (score " << out->chosen.score << ", confidence "
              << json_number(out->chosen.confidence) << ")";
    if (forced) rationale << " [override]";
    rationale << "; ranking: ";
    for (std::size_t i = 0; i < scores.size(); ++i) {
        if (i > 0) rationale << " > ";
        rationale << to_string(scores[i].strategy) << ":" << scores[i].score;
    }
    rationale << "; budget wall=" << out->effective_budget.wall_ms
              << "ms steps=" << out->effective_budget.max_steps
              << " tokens=" << out->effective_budget.max_tokens;
    out->rationale = rationale.str();

    if (error) error->clear();
    return true;
}

}  // namespace qwan::train::pipeline
