#include "training_loop.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <locale>
#include <numeric>
#include <sstream>
#include <stdexcept>

namespace qwan::train {

namespace {

bool finite_d(double v) { return std::isfinite(v) != 0; }

void set_err(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
}

std::string format_double(double v) {
    if (std::isnan(v)) return "nan";
    if (std::isinf(v)) return v > 0.0 ? "inf" : "-inf";
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << std::setprecision(17) << v;
    return oss.str();
}

bool parse_double_str(const std::string& s, double& out) {
    if (s == "inf") {
        out = std::numeric_limits<double>::infinity();
        return true;
    }
    if (s == "-inf") {
        out = -std::numeric_limits<double>::infinity();
        return true;
    }
    if (s == "nan") {
        out = std::numeric_limits<double>::quiet_NaN();
        return true;
    }
    std::istringstream iss(s);
    iss.imbue(std::locale::classic());
    double v = 0.0;
    if (!(iss >> v)) return false;
    std::string rest;
    if (iss >> rest) return false;
    out = v;
    return true;
}

bool parse_u64_str(const std::string& s, uint64_t& out) {
    std::istringstream iss(s);
    iss.imbue(std::locale::classic());
    uint64_t v = 0;
    if (!(iss >> v)) return false;
    std::string rest;
    if (iss >> rest) return false;
    out = v;
    return true;
}

TrainerConfig normalize_trainer_config(TrainerConfig cfg) {
    if (cfg.objective == ObjectiveKind::MLM) {
        const uint32_t v = cfg.vocab_size != 0 ? cfg.vocab_size : cfg.mlm.vocab_size;
        if (cfg.vocab_size == 0) cfg.vocab_size = v;
        if (cfg.mlm.vocab_size == 0) cfg.mlm.vocab_size = v;
    } else if (cfg.objective == ObjectiveKind::Causal) {
        const uint32_t v = cfg.vocab_size != 0 ? cfg.vocab_size : cfg.causal.vocab_size;
        if (cfg.vocab_size == 0) cfg.vocab_size = v;
        if (cfg.causal.vocab_size == 0) cfg.causal.vocab_size = v;
    }
    return cfg;
}

}  // namespace

bool validate_trainer_config(const TrainerConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.objective != ObjectiveKind::MLM && cfg.objective != ObjectiveKind::Causal) {
        return fail("trainer: unknown objective");
    }
    if (cfg.batch_size == 0) {
        return fail("trainer: batch_size must be >= 1");
    }
    if (cfg.log_every == 0) {
        return fail("trainer: log_every must be >= 1");
    }
    if (!finite_d(cfg.early_stop_min_delta) || cfg.early_stop_min_delta < 0.0) {
        return fail("trainer: early_stop_min_delta must be finite and >= 0");
    }
    const uint32_t obj_vocab = (cfg.objective == ObjectiveKind::MLM)
                                   ? cfg.mlm.vocab_size
                                   : cfg.causal.vocab_size;
    uint32_t vocab = cfg.vocab_size;
    if (vocab == 0) vocab = obj_vocab;
    if (vocab == 0) {
        return fail("trainer: vocab_size must be >= 1");
    }
    if (cfg.vocab_size != 0 && obj_vocab != 0 && cfg.vocab_size != obj_vocab) {
        return fail("trainer: vocab_size does not match objective config");
    }
    if (cfg.objective == ObjectiveKind::MLM) {
        MLMConfig m = cfg.mlm;
        m.vocab_size = vocab;
        std::string err;
        if (!validate_mlm_config(m, &err)) {
            if (error) *error = "trainer: " + err;
            return false;
        }
    } else {
        CausalConfig c = cfg.causal;
        c.vocab_size = vocab;
        std::string err;
        if (!validate_causal_config(c, &err)) {
            if (error) *error = "trainer: " + err;
            return false;
        }
    }
    std::string err;
    if (!validate_optimizer_config(cfg.optimizer, &err)) {
        if (error) *error = "trainer: " + err;
        return false;
    }
    if (!validate_lr_schedule(cfg.schedule, &err)) {
        if (error) *error = "trainer: " + err;
        return false;
    }
    if (!validate_grad_accum_config(cfg.grad_accum, &err)) {
        if (error) *error = "trainer: " + err;
        return false;
    }
    if (error) error->clear();
    return true;
}

Trainer::Trainer(TrainerConfig config, ModelHooks hooks, std::vector<Parameter>& parameters)
    : config_(normalize_trainer_config(std::move(config))),
      hooks_(std::move(hooks)),
      params_(&parameters),
      optimizer_(config_.optimizer),
      scheduler_(config_.schedule),
      accumulator_(config_.grad_accum) {
    std::string err;
    if (!validate_trainer_config(config_, &err)) {
        throw std::invalid_argument(err);
    }
    for (Parameter& p : *params_) {
        if (!p.ensure_grad_sized()) {
            throw std::invalid_argument("trainer: parameter gradient size mismatch");
        }
    }
    accumulator_.bind(*params_);
    last_step_lr_ = scheduler_.value_at(optimizer_.step_count());
}

void Trainer::set_train_data(std::vector<std::vector<int32_t>> sequences) {
    train_data_ = std::move(sequences);
}

void Trainer::set_eval_data(std::vector<std::vector<int32_t>> sequences) {
    eval_data_ = std::move(sequences);
}

void Trainer::set_logger(std::function<void(const LogRecord&)> logger) {
    logger_ = std::move(logger);
}

void Trainer::set_checkpoint_hooks(CheckpointHooks hooks) {
    checkpoint_hooks_ = std::move(hooks);
}

void Trainer::set_mode(bool training) const {
    if (hooks_.set_mode) {
        hooks_.set_mode(training);
    }
}

void Trainer::zero_all_grads() {
    for (Parameter& p : *params_) {
        std::fill(p.grad.begin(), p.grad.end(), 0.0f);
    }
}

void Trainer::clear_pending() {
    pending_nll_sum_ = 0.0;
    pending_micro_loss_sum_ = 0.0;
    pending_tokens_ = 0;
    pending_micro_count_ = 0;
}

TokenBatch Trainer::collate_subset(const std::vector<std::vector<int32_t>>& subset,
                                   uint64_t seed, uint64_t step) const {
    if (config_.objective == ObjectiveKind::MLM) {
        return collate_mlm_batch(subset, config_.mlm, seed, step, config_.max_seq_len);
    }
    return collate_causal_batch(subset, config_.causal, config_.max_seq_len);
}

bool Trainer::has_checkpoint_sink() const {
    return !config_.checkpoint_path.empty() || static_cast<bool>(checkpoint_hooks_.save);
}

void Trainer::emit_record(const LogRecord& rec, bool force) {
    if (config_.keep_history) {
        log_history_.push_back(rec);
    }
    bool do_log = rec.is_eval || force;
    if (!do_log && config_.log_every > 0) {
        do_log = (rec.step % config_.log_every) == 0;
    }
    if (do_log && logger_) {
        logger_(rec);
    }
}

void Trainer::emit_pending_train_record() {
    const double mean =
        pending_tokens_ > 0
            ? pending_nll_sum_ / static_cast<double>(pending_tokens_)
            : (pending_micro_count_ > 0
                   ? pending_micro_loss_sum_ / static_cast<double>(pending_micro_count_)
                   : 0.0);
    last_train_loss_ = mean;
    LogRecord rec;
    rec.step = optimizer_.step_count();
    rec.epoch = current_epoch_;
    rec.loss = mean;
    rec.eval_loss = 0.0;
    rec.lr = last_step_lr_;
    rec.valid_tokens = pending_tokens_;
    rec.is_eval = false;
    emit_record(rec, false);
    clear_pending();
}

bool Trainer::finalize_and_step_internal(bool force, std::string* error) {
    try {
        if (!accumulator_.finalize(*params_, force)) {
            set_err(error, "trainer: no accumulated gradient to finalize");
            return false;
        }
        const float lr = scheduler_.value_at(optimizer_.step_count());
        optimizer_.set_lr(lr);
        optimizer_.step(*params_);
        last_step_lr_ = lr;
    } catch (const std::exception& e) {
        set_err(error, e.what());
        return false;
    }
    return true;
}

Trainer::MicrobatchResult Trainer::train_microbatch(const TokenBatch& batch,
                                                    std::string* error) {
    if (error) error->clear();
    MicrobatchResult res;
    if (!hooks_.forward || !hooks_.backward) {
        set_err(error, "trainer: forward/backward hook not set");
        return res;
    }
    const std::size_t rows =
        static_cast<std::size_t>(batch.batch_size) * static_cast<std::size_t>(batch.seq_len);
    if (batch.input_ids.size() != rows || batch.labels.size() != rows ||
        batch.attention_mask.size() != rows) {
        set_err(error, "trainer: malformed token batch");
        return res;
    }
    if (rows == 0) {
        return res;
    }
    const std::size_t vocab = static_cast<std::size_t>(config_.vocab_size);
    zero_all_grads();
    std::vector<float> logits;
    try {
        if (!hooks_.forward(batch, logits)) {
            set_err(error, "trainer: forward hook failed");
            return res;
        }
    } catch (const std::exception& e) {
        set_err(error, e.what());
        return res;
    }
    if (logits.size() != rows * vocab) {
        set_err(error, "trainer: logits shape does not match batch*vocab");
        return res;
    }
    std::vector<float> grad_logits(logits.size(), 0.0f);
    const int32_t ignore = (config_.objective == ObjectiveKind::MLM)
                               ? config_.mlm.ignore_index
                               : config_.causal.ignore_index;
    CrossEntropyResult ce;
    try {
        ce = cross_entropy_loss_grad(logits.data(), rows, vocab, batch.labels.data(), ignore,
                                     grad_logits.data(), false);
    } catch (const std::exception& e) {
        set_err(error, e.what());
        return res;
    }
    try {
        if (!hooks_.backward(grad_logits)) {
            set_err(error, "trainer: backward hook failed");
            return res;
        }
    } catch (const std::exception& e) {
        set_err(error, e.what());
        return res;
    }
    try {
        accumulator_.accumulate_all(*params_, 1.0f);
    } catch (const std::exception& e) {
        set_err(error, e.what());
        return res;
    }
    res.loss = ce.loss;
    res.valid_tokens = ce.valid_tokens;
    pending_nll_sum_ += ce.loss * static_cast<double>(ce.valid_tokens);
    pending_tokens_ += ce.valid_tokens;
    pending_micro_loss_sum_ += ce.loss;
    pending_micro_count_ += 1;

    if (accumulator_.at_step_boundary()) {
        if (!finalize_and_step_internal(false, error)) {
            return res;
        }
        res.stepped = true;
        emit_pending_train_record();
        if (config_.checkpoint_every_steps > 0 && has_checkpoint_sink() &&
            (optimizer_.step_count() % config_.checkpoint_every_steps) == 0) {
            if (!save_checkpoint(config_.checkpoint_path, error)) {
                return res;
            }
        }
    }
    return res;
}

bool Trainer::flush_gradients(bool* stepped, std::string* error) {
    if (stepped) *stepped = false;
    if (error) error->clear();
    if (accumulator_.micro_steps() == 0) {
        return true;
    }
    if (!finalize_and_step_internal(true, error)) {
        return false;
    }
    if (stepped) *stepped = true;
    emit_pending_train_record();
    if (config_.checkpoint_every_steps > 0 && has_checkpoint_sink() &&
        (optimizer_.step_count() % config_.checkpoint_every_steps) == 0) {
        if (!save_checkpoint(config_.checkpoint_path, error)) {
            return false;
        }
    }
    return true;
}

bool Trainer::train_epoch(uint32_t epoch, EpochStats* out_stats, std::string* error) {
    std::string local_err;
    std::string* err = error ? error : &local_err;
    err->clear();
    EpochStats stats;
    stats.epoch = epoch;
    if (train_data_.empty()) {
        set_err(err, "trainer: no training data");
        if (out_stats) *out_stats = stats;
        return false;
    }
    current_epoch_ = epoch;
    in_epoch_ = true;
    clear_pending();
    try {
        set_mode(true);
    } catch (const std::exception& e) {
        set_err(err, e.what());
        in_epoch_ = false;
        if (out_stats) *out_stats = stats;
        return false;
    }

    const std::size_t n = train_data_.size();
    std::vector<std::size_t> order(n);
    std::iota(order.begin(), order.end(), 0);
    const uint64_t epoch_seed = SplitMix64::mix(
        SplitMix64::mix(config_.seed, 0x53485546ULL),
        static_cast<uint64_t>(epoch) * 0x9E3779B97F4A7C15ULL);
    if (config_.shuffle) {
        shuffle_indices(order, epoch_seed);
    }
    double epoch_nll = 0.0;
    double micro_loss_sum = 0.0;
    uint64_t micro_count = 0;
    uint64_t batch_index = 0;
    bool ok = true;

    for (std::size_t start = 0; start < n && ok; start += config_.batch_size) {
        const std::size_t end = std::min<std::size_t>(start + config_.batch_size, n);
        if (config_.drop_last && (end - start) < config_.batch_size) {
            break;
        }
        std::vector<std::vector<int32_t>> subset;
        subset.reserve(end - start);
        for (std::size_t i = start; i < end; ++i) {
            subset.push_back(train_data_[order[i]]);
        }
        TokenBatch batch;
        try {
            const uint64_t batch_seed =
                SplitMix64::mix(epoch_seed, static_cast<uint64_t>(batch_index));
            batch = collate_subset(subset, batch_seed, batch_index);
        } catch (const std::exception& e) {
            set_err(err, e.what());
            ok = false;
            break;
        }
        ++batch_index;
        if (batch.seq_len == 0) {
            continue;
        }
        const MicrobatchResult mr = train_microbatch(batch, err);
        if (!err->empty()) {
            ok = false;
            break;
        }
        stats.micro_batches += 1;
        stats.valid_tokens += mr.valid_tokens;
        epoch_nll += mr.loss * static_cast<double>(mr.valid_tokens);
        micro_loss_sum += mr.loss;
        micro_count += 1;
        if (mr.stepped) {
            stats.steps += 1;
        }
    }

    if (ok && accumulator_.micro_steps() > 0) {
        bool stepped = false;
        if (!flush_gradients(&stepped, err)) {
            ok = false;
        } else if (stepped) {
            stats.steps += 1;
        }
    }
    in_epoch_ = false;
    try {
        set_mode(false);
    } catch (const std::exception& e) {
        if (ok) {
            set_err(err, e.what());
            ok = false;
        }
    }
    if (stats.valid_tokens > 0) {
        stats.mean_loss = epoch_nll / static_cast<double>(stats.valid_tokens);
    } else if (micro_count > 0) {
        stats.mean_loss = micro_loss_sum / static_cast<double>(micro_count);
    }
    if (out_stats) *out_stats = stats;
    return ok;
}

bool Trainer::evaluate(double* out_loss, std::string* error) {
    if (error) error->clear();
    if (out_loss) *out_loss = 0.0;
    if (eval_data_.empty()) {
        set_err(error, "trainer: no evaluation data");
        return false;
    }
    if (!hooks_.forward) {
        set_err(error, "trainer: forward hook not set");
        return false;
    }
    const std::size_t vocab = static_cast<std::size_t>(config_.vocab_size);
    const int32_t ignore = (config_.objective == ObjectiveKind::MLM)
                               ? config_.mlm.ignore_index
                               : config_.causal.ignore_index;
    double total_nll = 0.0;
    double micro_loss_sum = 0.0;
    uint64_t total_tokens = 0;
    uint64_t micro_count = 0;
    uint64_t batch_index = 0;
    const uint64_t eval_seed = SplitMix64::mix(config_.seed, 0x4556414CULL);
    try {
        set_mode(false);
        const std::size_t n = eval_data_.size();
        for (std::size_t start = 0; start < n; start += config_.batch_size) {
            const std::size_t end = std::min<std::size_t>(start + config_.batch_size, n);
            std::vector<std::vector<int32_t>> subset;
            subset.reserve(end - start);
            for (std::size_t i = start; i < end; ++i) {
                subset.push_back(eval_data_[i]);
            }
            const TokenBatch batch =
                collate_subset(subset, eval_seed, batch_index++);
            if (batch.seq_len == 0) {
                continue;
            }
            const std::size_t rows = static_cast<std::size_t>(batch.batch_size) *
                                     static_cast<std::size_t>(batch.seq_len);
            std::vector<float> logits;
            if (!hooks_.forward(batch, logits)) {
                set_err(error, "trainer: forward hook failed during evaluation");
                return false;
            }
            if (logits.size() != rows * vocab) {
                set_err(error, "trainer: eval logits shape mismatch");
                return false;
            }
            const CrossEntropyResult ce = cross_entropy_loss_grad(
                logits.data(), rows, vocab, batch.labels.data(), ignore, nullptr, false);
            total_nll += ce.loss * static_cast<double>(ce.valid_tokens);
            total_tokens += ce.valid_tokens;
            micro_loss_sum += ce.loss;
            micro_count += 1;
        }
    } catch (const std::exception& e) {
        set_err(error, e.what());
        return false;
    }
    double loss = 0.0;
    if (total_tokens > 0) {
        loss = total_nll / static_cast<double>(total_tokens);
    } else if (micro_count > 0) {
        loss = micro_loss_sum / static_cast<double>(micro_count);
    }
    last_eval_loss_ = loss;
    LogRecord rec;
    rec.step = optimizer_.step_count();
    rec.epoch = current_epoch_;
    rec.loss = loss;
    rec.eval_loss = loss;
    rec.lr = last_step_lr_;
    rec.valid_tokens = total_tokens;
    rec.is_eval = true;
    emit_record(rec, true);
    if (out_loss) *out_loss = loss;
    return true;
}

bool Trainer::train(std::string* error) {
    if (error) error->clear();
    if (!hooks_.forward || !hooks_.backward) {
        set_err(error, "trainer: forward/backward hook not set");
        return false;
    }
    if (train_data_.empty()) {
        set_err(error, "trainer: no training data");
        return false;
    }
    while (next_epoch_ < static_cast<uint64_t>(config_.max_epochs) && !early_stopped_) {
        const uint32_t epoch = static_cast<uint32_t>(next_epoch_);
        EpochStats st;
        if (!train_epoch(epoch, &st, error)) {
            return false;
        }
        if (config_.evaluate_each_epoch && !eval_data_.empty()) {
            double ev = 0.0;
            if (!evaluate(&ev, error)) {
                return false;
            }
            st.eval_loss = ev;
            st.has_eval = true;
            if (!has_best_eval_ || ev < best_eval_loss_ - config_.early_stop_min_delta) {
                best_eval_loss_ = ev;
                has_best_eval_ = true;
                early_stop_wait_ = 0;
            } else {
                early_stop_wait_ += 1;
                if (config_.early_stop_patience > 0 &&
                    early_stop_wait_ >= config_.early_stop_patience) {
                    early_stopped_ = true;
                    st.early_stopped = true;
                }
            }
        }
        history_.push_back(st);
        ++next_epoch_;
        if (config_.checkpoint_every_epochs > 0 && has_checkpoint_sink() &&
            (next_epoch_ % config_.checkpoint_every_epochs) == 0) {
            if (!save_checkpoint(config_.checkpoint_path, error)) {
                return false;
            }
        }
        if (st.early_stopped) {
            if (has_checkpoint_sink()) {
                if (!save_checkpoint(config_.checkpoint_path, error)) {
                    return false;
                }
            }
            break;
        }
    }
    return true;
}

void Trainer::reset_early_stopping() {
    early_stopped_ = false;
    early_stop_wait_ = 0;
    best_eval_loss_ = 0.0;
    has_best_eval_ = false;
}

CheckpointState Trainer::export_checkpoint() const {
    CheckpointState s;
    const uint64_t epoch_to_save =
        in_epoch_ ? static_cast<uint64_t>(current_epoch_) : next_epoch_;
    s.step = optimizer_.step_count();
    s.epoch = epoch_to_save;
    s.optimizer = optimizer_.config();
    s.optimizer_states = optimizer_.snapshot_state();
    s.schedule = scheduler_.config();
    s.parameters.reserve(params_->size());
    for (const Parameter& p : *params_) {
        Parameter cp;
        cp.name = p.name;
        cp.values = p.values;
        s.parameters.push_back(std::move(cp));
    }
    s.metadata["checkpoint.kind"] = "trainer";
    s.metadata["trainer.seed"] = std::to_string(config_.seed);
    s.metadata["trainer.step"] = std::to_string(s.step);
    s.metadata["trainer.next_epoch"] = std::to_string(epoch_to_save);
    s.metadata["trainer.objective"] =
        (config_.objective == ObjectiveKind::MLM) ? "mlm" : "causal";
    s.metadata["trainer.early_stopped"] = early_stopped_ ? "1" : "0";
    s.metadata["trainer.early_stop_wait"] = std::to_string(early_stop_wait_);
    s.metadata["trainer.best_eval_loss"] =
        has_best_eval_ ? format_double(best_eval_loss_) : "none";
    s.metadata["grad_accum.rng_state"] = std::to_string(accumulator_.rng_state());
    s.metadata["grad_accum.noise_draws"] = std::to_string(accumulator_.noise_draws());
    return s;
}

bool Trainer::import_checkpoint(const CheckpointState& state, std::string* error) {
    if (error) error->clear();
    try {
        std::string err;
        if (!validate_optimizer_config(state.optimizer, &err)) {
            set_err(error, "trainer checkpoint: " + err);
            return false;
        }
        if (!validate_lr_schedule(state.schedule, &err)) {
            set_err(error, "trainer checkpoint: " + err);
            return false;
        }
        std::vector<Parameter>& ps = *params_;
        if (state.parameters.size() != ps.size()) {
            set_err(error, "trainer checkpoint: parameter count mismatch");
            return false;
        }
        for (std::size_t i = 0; i < ps.size(); ++i) {
            const Parameter& cp = state.parameters[i];
            if (cp.values.size() != ps[i].values.size()) {
                set_err(error, "trainer checkpoint: parameter size mismatch");
                return false;
            }
            if (!cp.name.empty() && !ps[i].name.empty() && cp.name != ps[i].name) {
                set_err(error, "trainer checkpoint: parameter name mismatch");
                return false;
            }
        }
        if (state.optimizer_states.size() != ps.size()) {
            set_err(error, "trainer checkpoint: optimizer state count mismatch");
            return false;
        }
        for (std::size_t i = 0; i < ps.size(); ++i) {
            const OptimizerParamState& os = state.optimizer_states[i];
            if (os.size != ps[i].values.size()) {
                set_err(error, "trainer checkpoint: optimizer state size mismatch");
                return false;
            }
            if (!os.name.empty() && !ps[i].name.empty() && os.name != ps[i].name) {
                set_err(error, "trainer checkpoint: optimizer state name mismatch");
                return false;
            }
            if (os.m.size() != 0 && os.m.size() != os.size) {
                set_err(error, "trainer checkpoint: optimizer m size mismatch");
                return false;
            }
            if (os.v.size() != 0 && os.v.size() != os.size) {
                set_err(error, "trainer checkpoint: optimizer v size mismatch");
                return false;
            }
        }

        uint64_t next_epoch = state.epoch;
        auto it = state.metadata.find("trainer.next_epoch");
        if (it != state.metadata.end()) {
            uint64_t parsed = 0;
            if (!parse_u64_str(it->second, parsed)) {
                set_err(error, "trainer checkpoint: malformed next_epoch metadata");
                return false;
            }
            next_epoch = parsed;
        }
        bool early_stopped = false;
        it = state.metadata.find("trainer.early_stopped");
        if (it != state.metadata.end()) {
            early_stopped = (it->second == "1");
        }
        uint64_t wait = 0;
        it = state.metadata.find("trainer.early_stop_wait");
        if (it != state.metadata.end()) {
            if (!parse_u64_str(it->second, wait)) {
                set_err(error, "trainer checkpoint: malformed early_stop_wait metadata");
                return false;
            }
        }
        bool has_best = false;
        double best = 0.0;
        it = state.metadata.find("trainer.best_eval_loss");
        if (it != state.metadata.end() && it->second != "none") {
            if (!parse_double_str(it->second, best) || std::isnan(best)) {
                set_err(error, "trainer checkpoint: malformed best_eval_loss metadata");
                return false;
            }
            has_best = true;
        }
        uint64_t rng_state = 0;
        bool has_rng_state = false;
        it = state.metadata.find("grad_accum.rng_state");
        if (it != state.metadata.end()) {
            if (!parse_u64_str(it->second, rng_state)) {
                set_err(error, "trainer checkpoint: malformed grad_accum.rng_state metadata");
                return false;
            }
            has_rng_state = true;
        }
        uint64_t noise_draws = 0;
        bool has_noise_draws = false;
        it = state.metadata.find("grad_accum.noise_draws");
        if (it != state.metadata.end()) {
            if (!parse_u64_str(it->second, noise_draws)) {
                set_err(error, "trainer checkpoint: malformed grad_accum.noise_draws metadata");
                return false;
            }
            has_noise_draws = true;
        }

        optimizer_.set_config(state.optimizer);
        if (!optimizer_.restore_state(state.optimizer_states, &err)) {
            set_err(error, "trainer checkpoint: " + err);
            return false;
        }
        optimizer_.set_step_count(state.step);
        scheduler_.set_config(state.schedule);
        for (std::size_t i = 0; i < ps.size(); ++i) {
            ps[i].values = state.parameters[i].values;
            ps[i].grad.assign(ps[i].values.size(), 0.0f);
        }
        accumulator_.bind(ps);
        accumulator_.zero();
        if (has_rng_state) accumulator_.set_rng_state(rng_state);
        if (has_noise_draws) accumulator_.set_noise_draws(noise_draws);
        next_epoch_ = next_epoch;
        current_epoch_ = (next_epoch <= 0xFFFFFFFFULL)
                             ? static_cast<uint32_t>(next_epoch)
                             : 0xFFFFFFFFu;
        in_epoch_ = false;
        early_stopped_ = early_stopped;
        early_stop_wait_ =
            (wait <= 0xFFFFFFFFULL) ? static_cast<uint32_t>(wait) : 0xFFFFFFFFu;
        best_eval_loss_ = best;
        has_best_eval_ = has_best;
        last_train_loss_ = 0.0;
        last_eval_loss_ = 0.0;
        last_step_lr_ = scheduler_.value_at(optimizer_.step_count());
        clear_pending();
        history_.clear();
        log_history_.clear();
    } catch (const std::exception& e) {
        set_err(error, e.what());
        return false;
    }
    if (error) error->clear();
    return true;
}

bool Trainer::save_checkpoint(const std::string& path, std::string* error) {
    const CheckpointState st = export_checkpoint();
    if (checkpoint_hooks_.save) {
        try {
            if (!checkpoint_hooks_.save(st, path, error)) {
                if (error && error->empty()) {
                    *error = "trainer: checkpoint save hook failed";
                }
                return false;
            }
        } catch (const std::exception& e) {
            set_err(error, e.what());
            return false;
        }
        if (error) error->clear();
        return true;
    }
    return CheckpointBridge::save_file(path, st, error);
}

bool Trainer::resume_from_checkpoint(const std::string& path, std::string* error) {
    CheckpointState st;
    if (checkpoint_hooks_.load) {
        try {
            if (!checkpoint_hooks_.load(st, path, error)) {
                if (error && error->empty()) {
                    *error = "trainer: checkpoint load hook failed";
                }
                return false;
            }
        } catch (const std::exception& e) {
            set_err(error, e.what());
            return false;
        }
    } else {
        if (!CheckpointBridge::load_file(path, st, error)) {
            return false;
        }
    }
    return import_checkpoint(st, error);
}

}  // namespace qwan::train
