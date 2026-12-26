#include "pipeline.hpp"

#include "../self_supervised.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <exception>
#include <fstream>
#include <iterator>
#include <utility>

namespace qwan::train::onepass {

namespace {

bool finite_d(double v) { return std::isfinite(v) != 0; }

void set_err(std::string* error, const std::string& msg) {
    if (error) *error = msg;
}

const char* objective_name(OnePassObjective objective) {
    switch (objective) {
        case OnePassObjective::NextToken:
            return "next_token";
        case OnePassObjective::MaskedLM:
            return "masked_lm";
        case OnePassObjective::KnowledgePrediction:
            return "knowledge_prediction";
    }
    return "unknown";
}

const char* curriculum_name(CurriculumStrategy strategy) {
    switch (strategy) {
        case CurriculumStrategy::Sequential:
            return "sequential";
        case CurriculumStrategy::DifficultyAscending:
            return "difficulty_ascending";
        case CurriculumStrategy::WeightedRandom:
            return "weighted_random";
    }
    return "unknown";
}

bool validate_curriculum_config(const CurriculumConfig& cfg, std::string* error) {
    if (cfg.stages == 0) {
        set_err(error, "onepass: curriculum stages must be >= 1");
        return false;
    }
    if (cfg.strategy != CurriculumStrategy::Sequential &&
        cfg.strategy != CurriculumStrategy::DifficultyAscending &&
        cfg.strategy != CurriculumStrategy::WeightedRandom) {
        set_err(error, "onepass: unknown curriculum strategy");
        return false;
    }
    if (error) error->clear();
    return true;
}

bool validate_budget_config(const BudgetConfig& cfg, std::string* error) {
    if (!finite_d(cfg.max_seconds) || cfg.max_seconds < 0.0) {
        set_err(error, "onepass: budget max_seconds must be finite and >= 0");
        return false;
    }
    if (error) error->clear();
    return true;
}

bool validate_early_stop_config(const EarlyStopConfig& cfg, std::string* error) {
    if (!finite_d(cfg.min_delta) || cfg.min_delta < 0.0) {
        set_err(error, "onepass: early_stop min_delta must be finite and >= 0");
        return false;
    }
    if (error) error->clear();
    return true;
}

bool read_text_file(const std::string& path, std::string& out, std::string* error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        set_err(error, "onepass: cannot open file for reading: " + path);
        return false;
    }
    out.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
    if (in.bad()) {
        set_err(error, "onepass: failed reading file: " + path);
        return false;
    }
    if (error) error->clear();
    return true;
}

// Deterministically selects up to eval_max_chunks trained chunks and builds
// their prediction rows for evaluation.
bool gather_eval_rows(const std::vector<TokenChunk>& ordered,
                      const std::vector<std::size_t>& trained, const OnePassConfig& cfg,
                      const std::vector<int32_t>& stop_ids, uint64_t sample_seed,
                      std::vector<PredictionRow>& rows, std::string* error) {
    rows.clear();
    if (trained.empty()) {
        if (error) error->clear();
        return true;
    }
    std::vector<std::size_t> chosen = trained;
    const uint32_t max_chunks = cfg.early_stop.eval_max_chunks;
    if (max_chunks > 0 && chosen.size() > static_cast<std::size_t>(max_chunks)) {
        shuffle_indices(chosen, sample_seed);
        chosen.resize(static_cast<std::size_t>(max_chunks));
    }
    for (std::size_t idx : chosen) {
        if (idx >= ordered.size()) {
            set_err(error, "onepass: internal evaluation chunk index out of range");
            return false;
        }
        std::vector<PredictionRow> chunk_rows =
            build_prediction_rows(ordered[idx], cfg.objective, cfg.objective_cfg, cfg.vocab_size,
                                  cfg.pad_token_id, cfg.mask_token_id, cfg.seed, stop_ids);
        for (PredictionRow& row : chunk_rows) {
            rows.push_back(std::move(row));
        }
    }
    if (error) error->clear();
    return true;
}

}  // namespace

// ---------------------------------------------------------------------------
// BudgetTracker
// ---------------------------------------------------------------------------

BudgetTracker::BudgetTracker(const BudgetConfig& cfg, std::function<double()> clock)
    : cfg_(cfg), clock_(std::move(clock)) {
    if (!clock_) {
        clock_ = []() {
            return std::chrono::duration<double>(
                       std::chrono::steady_clock::now().time_since_epoch())
                .count();
        };
    }
}

void BudgetTracker::start() {
    start_time_ = clock_();
    started_ = true;
}

double BudgetTracker::elapsed() const {
    if (!started_) {
        return 0.0;
    }
    const double now = clock_();
    const double dt = now - start_time_;
    return dt > 0.0 ? dt : 0.0;
}

void BudgetTracker::add_document(uint64_t n) { documents_ += n; }
void BudgetTracker::add_chunk(uint64_t n) { chunks_ += n; }
void BudgetTracker::add_micro_batch(uint64_t n) { micro_batches_ += n; }
void BudgetTracker::add_rows(uint64_t n) { rows_ += n; }
void BudgetTracker::add_tokens(uint64_t n) { tokens_ += n; }
void BudgetTracker::set_steps(uint64_t steps) { steps_ = steps; }

bool BudgetTracker::time_exhausted() const {
    return cfg_.max_seconds > 0.0 && elapsed() >= cfg_.max_seconds;
}

bool BudgetTracker::steps_exhausted() const {
    return cfg_.max_steps > 0 && steps_ >= cfg_.max_steps;
}

bool BudgetTracker::micro_batches_exhausted() const {
    return cfg_.max_micro_batches > 0 && micro_batches_ >= cfg_.max_micro_batches;
}

bool BudgetTracker::tokens_exhausted() const {
    return cfg_.max_tokens > 0 && tokens_ >= cfg_.max_tokens;
}

bool BudgetTracker::documents_exhausted() const {
    return cfg_.max_documents > 0 && documents_ >= cfg_.max_documents;
}

std::string BudgetTracker::exhaustion_reason() const {
    if (time_exhausted()) return "time_budget";
    if (steps_exhausted()) return "step_budget";
    if (micro_batches_exhausted()) return "micro_batch_budget";
    if (tokens_exhausted()) return "token_budget";
    if (documents_exhausted()) return "document_budget";
    return std::string();
}

BudgetState BudgetTracker::snapshot() const {
    BudgetState s;
    s.steps = steps_;
    s.micro_batches = micro_batches_;
    s.tokens = tokens_;
    s.rows = rows_;
    s.documents = documents_;
    s.chunks = chunks_;
    s.elapsed_seconds = elapsed();
    s.time_exhausted = time_exhausted();
    s.steps_exhausted = steps_exhausted();
    s.tokens_exhausted = tokens_exhausted();
    s.micro_batches_exhausted = micro_batches_exhausted();
    s.documents_exhausted = documents_exhausted();
    return s;
}

// ---------------------------------------------------------------------------
// OnePassKnowledgeCompiler
// ---------------------------------------------------------------------------

OnePassKnowledgeCompiler::OnePassKnowledgeCompiler(OnePassConfig config)
    : cfg_(std::move(config)),
      default_tokenizer_(cfg_.vocab_size, 4) {}

bool OnePassKnowledgeCompiler::validate_config(std::string* error) const {
    auto fail = [&](const std::string& msg) {
        set_err(error, msg);
        return false;
    };
    if (cfg_.vocab_size == 0) {
        return fail("onepass: vocab_size must be >= 1");
    }
    if (!cfg_.tokenizer && cfg_.vocab_size <= 4) {
        return fail("onepass: default tokenizer requires vocab_size > 4 (ids 0..3 reserved)");
    }
    if (cfg_.pad_token_id < 0 ||
        static_cast<uint32_t>(cfg_.pad_token_id) >= cfg_.vocab_size) {
        return fail("onepass: pad_token_id out of range");
    }
    if (cfg_.mask_token_id < 0 ||
        static_cast<uint32_t>(cfg_.mask_token_id) >= cfg_.vocab_size) {
        return fail("onepass: mask_token_id out of range");
    }
    if (cfg_.pad_token_id == cfg_.mask_token_id) {
        return fail("onepass: pad_token_id and mask_token_id must differ");
    }
    if (cfg_.ignore_index >= 0 &&
        static_cast<uint32_t>(cfg_.ignore_index) < cfg_.vocab_size) {
        return fail("onepass: ignore_index collides with a vocab id");
    }
    if (cfg_.quality_top_k == 0) {
        return fail("onepass: quality_top_k must be >= 1");
    }
    std::string err;
    if (!validate_chunking_config(cfg_.chunking, &err)) {
        return fail(err);
    }
    if (!validate_objective_config(cfg_.objective, cfg_.objective_cfg, &err)) {
        return fail(err);
    }
    if (cfg_.model.vocab_size != 0 && cfg_.model.vocab_size != cfg_.vocab_size) {
        return fail("onepass: model.vocab_size must be 0 or equal to vocab_size");
    }
    FastModelConfig model_cfg = cfg_.model;
    model_cfg.vocab_size = cfg_.vocab_size;
    if (!validate_fast_model_config(model_cfg, &err)) {
        return fail(err);
    }
    if (!validate_curriculum_config(cfg_.curriculum, &err)) {
        return fail(err);
    }
    if (!validate_early_stop_config(cfg_.early_stop, &err)) {
        return fail(err);
    }
    if (!validate_budget_config(cfg_.budget, &err)) {
        return fail(err);
    }
    if (!validate_quality_weights(cfg_.quality, &err)) {
        return fail(err);
    }
    if (!validate_grad_accum_config(cfg_.grad_accum, &err)) {
        return fail("onepass: " + err);
    }
    if (!validate_optimizer_config(cfg_.optimizer, &err)) {
        return fail("onepass: " + err);
    }
    if (!validate_lr_schedule(cfg_.schedule, &err)) {
        return fail("onepass: " + err);
    }
    if (error) error->clear();
    return true;
}

bool OnePassKnowledgeCompiler::tokenize_document(const CorpusDocument& doc,
                                                 std::vector<int32_t>& tokens,
                                                 std::string* error) {
    if (!doc.tokens.empty()) {
        tokens = doc.tokens;
    } else if (cfg_.tokenizer) {
        try {
            tokens = cfg_.tokenizer(doc.text);
        } catch (const std::exception& ex) {
            set_err(error, std::string("onepass: tokenizer hook threw: ") + ex.what());
            return false;
        }
    } else {
        tokens = default_tokenizer_.tokenize(doc.text);
    }
    for (int32_t id : tokens) {
        if (id < 0 || static_cast<uint32_t>(id) >= cfg_.vocab_size) {
            set_err(error, "onepass: token id out of vocab range");
            return false;
        }
    }
    if (error) error->clear();
    return true;
}

std::vector<int32_t> OnePassKnowledgeCompiler::stopword_ids() const {
    if (cfg_.tokenizer) {
        return {};
    }
    return default_tokenizer_.stopword_ids();
}

bool OnePassKnowledgeCompiler::add_document(CorpusDocument document, std::string* error) {
    if (!finite_d(document.weight) || document.weight <= 0.0 || document.weight > 1.0e30) {
        set_err(error, "onepass: document weight must be finite, > 0 and <= 1e30");
        return false;
    }
    if (document.id.empty()) {
        document.id = "doc-" + std::to_string(document_count_);
    }
    if (cfg_.budget.max_documents > 0 && document_count_ >= cfg_.budget.max_documents) {
        if (error) error->clear();
        return true;
    }
    std::vector<int32_t> tokens;
    if (!tokenize_document(document, tokens, error)) {
        return false;
    }
    std::vector<TokenChunk> new_chunks = chunk_tokens(tokens, document_count_, document.weight,
                                                      cfg_.chunking, error);
    if (error && !error->empty()) {
        return false;
    }
    ++document_count_;
    try {
        if (cfg_.on_document) {
            cfg_.on_document(document);
        }
        for (const TokenChunk& chunk : new_chunks) {
            if (cfg_.on_chunk) {
                cfg_.on_chunk(chunk);
            }
            chunks_.push_back(chunk);
        }
    } catch (const std::exception& ex) {
        set_err(error, std::string("onepass: ingestion hook threw: ") + ex.what());
        return false;
    }
    if (error) error->clear();
    return true;
}

bool OnePassKnowledgeCompiler::add_text(const std::string& id, const std::string& text,
                                        double weight, std::string* error) {
    CorpusDocument doc;
    doc.id = id;
    doc.text = text;
    doc.weight = weight;
    return add_document(std::move(doc), error);
}

bool OnePassKnowledgeCompiler::add_tokens(const std::string& id, std::vector<int32_t> tokens,
                                          double weight, std::string* error) {
    CorpusDocument doc;
    doc.id = id;
    doc.tokens = std::move(tokens);
    doc.weight = weight;
    return add_document(std::move(doc), error);
}

bool OnePassKnowledgeCompiler::add_file(const std::string& path, double weight,
                                        std::string* error) {
    std::string text;
    if (!read_text_file(path, text, error)) {
        return false;
    }
    return add_text(path, text, weight, error);
}

bool OnePassKnowledgeCompiler::add_corpus(const CorpusSource& source, std::string* error) {
    if (!source) {
        set_err(error, "onepass: corpus source callback is empty");
        return false;
    }
    try {
        for (;;) {
            if (cfg_.budget.max_documents > 0 && document_count_ >= cfg_.budget.max_documents) {
                break;
            }
            CorpusDocument doc;
            if (!source(doc)) {
                break;
            }
            if (!add_document(std::move(doc), error)) {
                return false;
            }
        }
    } catch (const std::exception& ex) {
        set_err(error, std::string("onepass: corpus source threw: ") + ex.what());
        return false;
    }
    if (error) error->clear();
    return true;
}

void OnePassKnowledgeCompiler::clear_documents() {
    chunks_.clear();
    document_count_ = 0;
    result_ = OnePassResult{};
}

bool OnePassKnowledgeCompiler::train(std::string* error) {
    result_ = OnePassResult{};
    result_.seed = cfg_.seed;
    result_.vocab_size = cfg_.vocab_size;
    result_.objective = cfg_.objective;
    if (!validate_config(error)) {
        return false;
    }
    if (chunks_.empty()) {
        set_err(error, "onepass: no chunks ingested; add a document, file or corpus first");
        return false;
    }
    try {
        std::vector<TokenChunk> ordered = chunks_;
        if (!order_chunks_for_training(ordered, cfg_.curriculum, cfg_.seed, error)) {
            return false;
        }
        FastModelConfig model_cfg = cfg_.model;
        model_cfg.vocab_size = cfg_.vocab_size;
        FastWeightModel model;
        if (!model.initialize(model_cfg, error)) {
            return false;
        }
        Optimizer optimizer(cfg_.optimizer);
        LRScheduler scheduler(cfg_.schedule);
        GradAccumulator accumulator(cfg_.grad_accum);
        BudgetTracker budget(cfg_.budget, cfg_.clock);
        budget.start();
        const std::vector<int32_t> stop_ids = stopword_ids();
        PlateauDetector plateau(cfg_.early_stop);

        std::vector<std::size_t> trained;
        std::vector<std::vector<float>> best_values;
        bool has_best = false;
        bool early_stopped = false;
        bool budget_hit = false;
        std::string stop_reason = "completed";
        double train_loss_sum = 0.0;
        uint64_t train_valid_tokens = 0;
        result_.chunks_available = ordered.size();

        for (std::size_t ci = 0; ci < ordered.size(); ++ci) {
            if (early_stopped) {
                break;
            }
            if (budget.time_exhausted() || budget.steps_exhausted() ||
                budget.micro_batches_exhausted() || budget.tokens_exhausted() ||
                budget.documents_exhausted()) {
                budget_hit = true;
                stop_reason = budget.exhaustion_reason();
                if (stop_reason.empty()) {
                    stop_reason = "budget_exhausted";
                }
                break;
            }
            const TokenChunk& chunk = ordered[ci];
            std::vector<PredictionRow> rows =
                build_prediction_rows(chunk, cfg_.objective, cfg_.objective_cfg, cfg_.vocab_size,
                                      cfg_.pad_token_id, cfg_.mask_token_id, cfg_.seed, stop_ids);
            if (cfg_.budget.max_tokens > 0) {
                const uint64_t used = budget.tokens();
                if (used >= cfg_.budget.max_tokens) {
                    budget_hit = true;
                    stop_reason = "token_budget";
                    break;
                }
                const uint64_t remaining = cfg_.budget.max_tokens - used;
                if (rows.size() > remaining) {
                    rows.resize(static_cast<std::size_t>(remaining));
                }
            }
            if (rows.empty()) {
                continue;
            }
            const float weight_scale = static_cast<float>(chunk.weight);
            if (!std::isfinite(static_cast<double>(weight_scale)) || weight_scale <= 0.0f) {
                set_err(error, "onepass: document weight overflows float scale");
                return false;
            }
            double loss = 0.0;
            uint64_t valid_rows = 0;
            if (!model.loss_and_grad(rows, false, &loss, &valid_rows, error)) {
                return false;
            }
            if (valid_rows == 0) {
                continue;
            }
            try {
                accumulator.accumulate_all(model.parameters(), weight_scale);
            } catch (const std::exception& ex) {
                set_err(error, std::string("onepass: gradient accumulation failed: ") + ex.what());
                return false;
            }
            budget.add_micro_batch();
            budget.add_rows(valid_rows);
            budget.add_tokens(valid_rows);
            budget.add_chunk();
            result_.micro_batches += 1;
            result_.rows_processed += valid_rows;
            result_.tokens_processed += valid_rows;
            result_.chunks_trained += 1;
            trained.push_back(ci);
            train_loss_sum += loss * static_cast<double>(valid_rows);
            train_valid_tokens += valid_rows;

            if (cfg_.on_progress) {
                ProgressInfo info;
                info.step = optimizer.step_count();
                info.chunk_number = ci + 1;
                info.chunks_total = ordered.size();
                info.curriculum_stage = chunk.curriculum_stage;
                info.is_eval = false;
                info.budget_exhausted = false;
                info.loss = loss;
                info.budget = budget.snapshot();
                cfg_.on_progress(info);
            }

            if (accumulator.at_step_boundary()) {
                if (!accumulator.finalize(model.parameters(), false)) {
                    set_err(error, "onepass: gradient accumulation finalize failed");
                    return false;
                }
                optimizer.set_lr(scheduler.value_at(optimizer.step_count()));
                optimizer.step(model.parameters());
                result_.optimizer_steps = optimizer.step_count();
                budget.set_steps(optimizer.step_count());
                if (!model.all_finite()) {
                    set_err(error, "onepass: non-finite parameters after optimizer step");
                    return false;
                }
                const bool do_eval =
                    cfg_.early_stop.enabled && cfg_.early_stop.eval_every_steps > 0 &&
                    (optimizer.step_count() % cfg_.early_stop.eval_every_steps) == 0;
                if (do_eval) {
                    std::vector<PredictionRow> eval_rows;
                    const uint64_t eval_seed = SplitMix64::mix(
                        cfg_.seed, SplitMix64::mix(optimizer.step_count(), 0x4556414CULL));
                    if (!gather_eval_rows(ordered, trained, cfg_, stop_ids, eval_seed, eval_rows,
                                          error)) {
                        return false;
                    }
                    std::string eval_err;
                    EvaluationMetrics metrics =
                        evaluate_predictions(model, eval_rows, cfg_.quality_top_k, cfg_.quality,
                                             &eval_err);
                    if (!eval_err.empty()) {
                        set_err(error, eval_err);
                        return false;
                    }
                    EvalPoint point;
                    point.step = optimizer.step_count();
                    point.chunks_trained = result_.chunks_trained;
                    point.tokens = result_.tokens_processed;
                    point.metrics = metrics;
                    result_.eval_history.push_back(point);
                    if (cfg_.on_progress) {
                        ProgressInfo info;
                        info.step = optimizer.step_count();
                        info.chunk_number = ci + 1;
                        info.chunks_total = ordered.size();
                        info.curriculum_stage = chunk.curriculum_stage;
                        info.is_eval = true;
                        info.budget_exhausted = false;
                        info.loss = metrics.loss;
                        info.metrics = metrics;
                        info.budget = budget.snapshot();
                        cfg_.on_progress(info);
                    }
                    const bool plateau_hit = plateau.update(metrics.loss);
                    if (plateau.wait() == 0) {
                        has_best = true;
                        best_values.clear();
                        for (const Parameter& p : model.parameters()) {
                            best_values.push_back(p.values);
                        }
                    }
                    if (plateau_hit) {
                        early_stopped = true;
                        stop_reason = "plateau";
                        break;
                    }
                }
            }
        }

        // Flush a trailing partial gradient accumulation unless stopping due
        // to early stop, time or explicit step budget.
        if (accumulator.micro_steps() > 0) {
            const bool can_flush = !early_stopped && !budget.time_exhausted() &&
                                   !budget.steps_exhausted();
            if (can_flush) {
                if (!accumulator.finalize(model.parameters(), true)) {
                    set_err(error, "onepass: final gradient finalize failed");
                    return false;
                }
                optimizer.set_lr(scheduler.value_at(optimizer.step_count()));
                optimizer.step(model.parameters());
                result_.optimizer_steps = optimizer.step_count();
                budget.set_steps(optimizer.step_count());
                if (!model.all_finite()) {
                    set_err(error, "onepass: non-finite parameters after final optimizer step");
                    return false;
                }
            } else {
                accumulator.zero();
            }
        }

        if (trained.empty()) {
            set_err(error, "onepass: no valid prediction rows were produced from the corpus");
            return false;
        }

        if (cfg_.early_stop.restore_best && has_best && !best_values.empty()) {
            const std::vector<Parameter>& params = model.parameters();
            if (params.size() == best_values.size()) {
                for (std::size_t i = 0; i < params.size(); ++i) {
                    if (best_values[i].size() == params[i].values.size()) {
                        model.parameters()[i].values = best_values[i];
                    }
                }
                model.zero_grads();
            }
        }

        std::vector<PredictionRow> final_rows;
        const uint64_t final_seed = SplitMix64::mix(cfg_.seed, 0x46494E414CULL);
        if (!gather_eval_rows(ordered, trained, cfg_, stop_ids, final_seed, final_rows, error)) {
            return false;
        }
        std::string final_eval_err;
        EvaluationMetrics final_metrics =
            evaluate_predictions(model, final_rows, cfg_.quality_top_k, cfg_.quality,
                                 &final_eval_err);
        if (!final_eval_err.empty()) {
            set_err(error, final_eval_err);
            return false;
        }
        EvalPoint final_point;
        final_point.step = optimizer.step_count();
        final_point.chunks_trained = result_.chunks_trained;
        final_point.tokens = result_.tokens_processed;
        final_point.metrics = final_metrics;
        result_.eval_history.push_back(final_point);

        if (!model.all_finite()) {
            set_err(error, "onepass: non-finite parameters in final model");
            return false;
        }

        result_.early_stopped = early_stopped;
        result_.budget_exhausted = budget_hit;
        result_.stop_reason = stop_reason;
        result_.documents_seen = document_count_;
        result_.optimizer_steps = optimizer.step_count();
        result_.elapsed_seconds = budget.elapsed();
        result_.mean_train_loss =
            train_valid_tokens > 0 ? train_loss_sum / static_cast<double>(train_valid_tokens) : 0.0;
        result_.final_metrics = final_metrics;
        result_.embedding_dim = model_cfg.embedding_dim;
        result_.objective = cfg_.objective;

        CompiledKnowledge knowledge;
        knowledge.format_version = 1;
        knowledge.objective = cfg_.objective;
        knowledge.vocab_size = cfg_.vocab_size;
        knowledge.embedding_dim = model_cfg.embedding_dim;
        knowledge.context_window = cfg_.objective_cfg.context_window;
        knowledge.seed = cfg_.seed;
        knowledge.optimizer_steps = result_.optimizer_steps;
        knowledge.tokens_processed = result_.tokens_processed;
        knowledge.documents = document_count_;
        knowledge.chunks_trained = result_.chunks_trained;
        knowledge.loss = final_metrics.loss;
        knowledge.perplexity = final_metrics.perplexity;
        knowledge.keyword_retention = final_metrics.keyword_retention;
        knowledge.accuracy = final_metrics.accuracy;
        knowledge.quality_score = final_metrics.quality_score;
        knowledge.early_stopped = early_stopped;
        knowledge.budget_exhausted = budget_hit;
        knowledge.stop_reason = stop_reason;
        const std::vector<Parameter>& params = model.parameters();
        knowledge.embed = params[0].values;
        knowledge.proj = params[1].values;
        knowledge.bias = params[2].values;
        knowledge.metadata["algorithm"] = "onepass-context-linear";
        knowledge.metadata["format"] = "qwan-fastweights-v1";
        knowledge.metadata["objective"] = objective_name(cfg_.objective);
        knowledge.metadata["curriculum"] = curriculum_name(cfg_.curriculum.strategy);
        knowledge.metadata["seed"] = std::to_string(cfg_.seed);
        knowledge.metadata["embedding_dim"] = std::to_string(model_cfg.embedding_dim);
        knowledge.metadata["context_window"] =
            std::to_string(cfg_.objective_cfg.context_window);
        knowledge.metadata["accumulation_steps"] =
            std::to_string(cfg_.grad_accum.accumulation_steps);
        knowledge.metadata["quality_top_k"] = std::to_string(cfg_.quality_top_k);
        knowledge.metadata["eval_count"] = std::to_string(result_.eval_history.size());
        knowledge.metadata["early_stopped"] = early_stopped ? "1" : "0";
        knowledge.metadata["budget_exhausted"] = budget_hit ? "1" : "0";
        knowledge.metadata["stop_reason"] = stop_reason;
        knowledge.metadata["mean_train_loss"] = std::to_string(result_.mean_train_loss);

        if (!FastWeightCodec::validate(knowledge, error)) {
            return false;
        }
        result_.knowledge = std::move(knowledge);
        result_.ok = true;
        result_.error.clear();
        if (error) error->clear();
        return true;
    } catch (const std::exception& ex) {
        set_err(error, std::string("onepass: training failed: ") + ex.what());
        result_.ok = false;
        result_.error = error ? *error : std::string("onepass: training failed");
        return false;
    }
}

bool OnePassKnowledgeCompiler::compile_to(KnowledgeAdapter& adapter, AdapterOutput& out,
                                          std::string* error) const {
    if (!result_.ok) {
        set_err(error, "onepass: no successful compilation to hand to adapter");
        return false;
    }
    return compile_to_adapter(result_.knowledge, adapter, out, error);
}

// ---------------------------------------------------------------------------
// One-call APIs
// ---------------------------------------------------------------------------

namespace {

bool run_compiler(OnePassKnowledgeCompiler& compiler, OnePassResult* out_result,
                  std::string* error) {
    if (!compiler.train(error)) {
        if (out_result) {
            *out_result = compiler.result();
            if (out_result->error.empty() && error) {
                out_result->error = *error;
            }
            out_result->ok = false;
        }
        return false;
    }
    if (out_result) {
        *out_result = compiler.result();
    }
    if (error) error->clear();
    return true;
}

}  // namespace

bool train_on_document(const std::string& text, const OnePassConfig& cfg,
                       OnePassResult* out_result, std::string* error) {
    OnePassKnowledgeCompiler compiler(cfg);
    if (!compiler.add_text("document", text, 1.0, error)) {
        if (out_result) {
            *out_result = compiler.result();
            out_result->ok = false;
            out_result->error = error ? *error : std::string("onepass: ingestion failed");
        }
        return false;
    }
    return run_compiler(compiler, out_result, error);
}

bool train_on_file(const std::string& path, const OnePassConfig& cfg, OnePassResult* out_result,
                   std::string* error) {
    OnePassKnowledgeCompiler compiler(cfg);
    if (!compiler.add_file(path, 1.0, error)) {
        if (out_result) {
            *out_result = compiler.result();
            out_result->ok = false;
            out_result->error = error ? *error : std::string("onepass: file ingestion failed");
        }
        return false;
    }
    return run_compiler(compiler, out_result, error);
}

bool train_on_this_file(const std::string& path, const OnePassConfig& cfg,
                        OnePassResult* out_result, std::string* error) {
    return train_on_file(path, cfg, out_result, error);
}

bool train_on_corpus(const std::vector<std::string>& documents, const OnePassConfig& cfg,
                     OnePassResult* out_result, std::string* error) {
    OnePassKnowledgeCompiler compiler(cfg);
    for (std::size_t i = 0; i < documents.size(); ++i) {
        if (!compiler.add_text("doc-" + std::to_string(i), documents[i], 1.0, error)) {
            if (out_result) {
                *out_result = compiler.result();
                out_result->ok = false;
                out_result->error = error ? *error : std::string("onepass: ingestion failed");
            }
            return false;
        }
    }
    return run_compiler(compiler, out_result, error);
}

bool train_on_files(const std::vector<std::string>& paths, const OnePassConfig& cfg,
                    OnePassResult* out_result, std::string* error) {
    OnePassKnowledgeCompiler compiler(cfg);
    for (const std::string& path : paths) {
        if (!compiler.add_file(path, 1.0, error)) {
            if (out_result) {
                *out_result = compiler.result();
                out_result->ok = false;
                out_result->error = error ? *error : std::string("onepass: file ingestion failed");
            }
            return false;
        }
    }
    return run_compiler(compiler, out_result, error);
}

bool train_on_corpus_source(const CorpusSource& source, const OnePassConfig& cfg,
                            OnePassResult* out_result, std::string* error) {
    OnePassKnowledgeCompiler compiler(cfg);
    if (!compiler.add_corpus(source, error)) {
        if (out_result) {
            *out_result = compiler.result();
            out_result->ok = false;
            out_result->error = error ? *error : std::string("onepass: corpus ingestion failed");
        }
        return false;
    }
    return run_compiler(compiler, out_result, error);
}

}  // namespace qwan::train::onepass
