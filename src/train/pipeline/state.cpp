#include "state.hpp"

#include "util.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <limits>
#include <locale>
#include <sstream>

namespace qwan::train::pipeline {

namespace {

constexpr const char* kStateHeader = "qwan.train.pipeline.state.v1";

std::string crc_hex8(uint32_t crc) {
    const char* digits = "0123456789abcdef";
    std::string out(8, '0');
    for (int i = 0; i < 8; ++i) {
        out[static_cast<std::size_t>(i)] = digits[(crc >> (28 - 4 * i)) & 0xFu];
    }
    return out;
}

bool parse_u64_strict(const std::string& token, uint64_t* out) {
    if (token.empty()) return false;
    for (char c : token) {
        if (c < '0' || c > '9') return false;
    }
    try {
        std::size_t pos = 0;
        const unsigned long long v = std::stoull(token, &pos, 10);
        if (pos != token.size()) return false;
        if (out) *out = static_cast<uint64_t>(v);
        return true;
    } catch (...) {
        return false;
    }
}

bool parse_i64_strict(const std::string& token, int64_t* out) {
    if (token.empty()) return false;
    std::size_t start = 0;
    bool neg = false;
    if (token[0] == '-') {
        neg = true;
        start = 1;
    } else if (token[0] == '+') {
        start = 1;
    }
    if (start >= token.size()) return false;
    for (std::size_t i = start; i < token.size(); ++i) {
        if (token[i] < '0' || token[i] > '9') return false;
    }
    try {
        std::size_t pos = 0;
        const long long v = std::stoll(token, &pos, 10);
        if (pos != token.size()) return false;
        (void)neg;
        if (out) *out = static_cast<int64_t>(v);
        return true;
    } catch (...) {
        return false;
    }
}

bool parse_double_strict(const std::string& token, double* out) {
    return parse_double_token(token, out);
}

std::string join_lines(const std::vector<std::string>& lines) {
    std::string out;
    for (std::size_t i = 0; i < lines.size(); ++i) {
        if (i > 0) out.push_back('\n');
        out += lines[i];
    }
    return out;
}

std::vector<std::string> split_lines_plain(const std::string& text) {
    std::vector<std::string> out;
    std::size_t start = 0;
    while (start <= text.size()) {
        const std::size_t pos = text.find('\n', start);
        if (pos == std::string::npos) {
            out.push_back(text.substr(start));
            break;
        }
        out.push_back(text.substr(start, pos - start));
        start = pos + 1;
    }
    return out;
}

std::string budget_line(const char* key, const Budget& b) {
    std::ostringstream oss;
    oss << key << ' ' << b.wall_ms << ' ' << b.max_steps << ' '
        << b.memory_bytes << ' ' << b.bandwidth_bytes << ' ' << b.max_tokens;
    return oss.str();
}

bool parse_budget_tokens(const std::vector<std::string>& t, Budget* out) {
    if (t.size() != 6) return false;
    uint64_t v[5] = {0, 0, 0, 0, 0};
    for (int i = 0; i < 5; ++i) {
        if (!parse_u64_strict(t[static_cast<std::size_t>(i + 1)], &v[i])) return false;
    }
    if (out) {
        out->wall_ms = v[0];
        out->max_steps = v[1];
        out->memory_bytes = v[2];
        out->bandwidth_bytes = v[3];
        out->max_tokens = v[4];
    }
    return true;
}

void append_score_line(std::ostringstream& oss, const char* key,
                       const StrategyScore& s) {
    oss << key << ' ' << static_cast<uint32_t>(s.strategy) << ' ' << s.score << ' '
        << format_double(s.confidence) << ' ' << s.components.task_fit << ' '
        << s.components.corpus_fit << ' ' << s.components.supervision_fit << ' '
        << s.components.budget_fit << ' ' << s.components.hardware_fit << ' '
        << s.components.data_efficiency << ' '
        << encode_token(join_lines(s.rationale)) << '\n';
}

bool parse_score_line(const std::vector<std::string>& t, StrategyScore* out,
                      std::string* error) {
    if (t.size() != 11) {
        if (error) *error = "malformed plan score record";
        return false;
    }
    uint64_t strategy_raw = 0, score_raw = 0;
    double confidence = 0.0;
    int64_t comps[6] = {0, 0, 0, 0, 0, 0};
    if (!parse_u64_strict(t[1], &strategy_raw) || strategy_raw >= kStrategyCount ||
        !parse_u64_strict(t[2], &score_raw) || score_raw > 100000 ||
        !parse_double_strict(t[3], &confidence)) {
        if (error) *error = "invalid plan score numeric field";
        return false;
    }
    for (int i = 0; i < 6; ++i) {
        if (!parse_i64_strict(t[static_cast<std::size_t>(i + 4)], &comps[i])) {
            if (error) *error = "invalid plan score component";
            return false;
        }
    }
    std::string reasons_raw;
    if (!decode_token(t[10], &reasons_raw)) {
        if (error) *error = "invalid plan score rationale encoding";
        return false;
    }
    StrategyScore s;
    s.strategy = static_cast<Strategy>(strategy_raw);
    s.score = static_cast<int32_t>(score_raw);
    s.confidence = confidence;
    s.components.task_fit = static_cast<int32_t>(comps[0]);
    s.components.corpus_fit = static_cast<int32_t>(comps[1]);
    s.components.supervision_fit = static_cast<int32_t>(comps[2]);
    s.components.budget_fit = static_cast<int32_t>(comps[3]);
    s.components.hardware_fit = static_cast<int32_t>(comps[4]);
    s.components.data_efficiency = static_cast<int32_t>(comps[5]);
    if (!reasons_raw.empty()) s.rationale = split_lines_plain(reasons_raw);
    if (out) *out = s;
    return true;
}

}  // namespace

PipelineState::PipelineState() {
    for (uint32_t i = 0; i < kExecutableStageCount; ++i) {
        stages[i].stage = static_cast<Stage>(i);
        stages[i].state = StageRunState::Pending;
    }
}

StageRecord& PipelineState::stage(Stage s) {
    const std::size_t idx = static_cast<std::size_t>(s);
    return stages[idx < kExecutableStageCount ? idx : kExecutableStageCount - 1];
}

const StageRecord& PipelineState::stage(Stage s) const {
    const std::size_t idx = static_cast<std::size_t>(s);
    return stages[idx < kExecutableStageCount ? idx : kExecutableStageCount - 1];
}

void PipelineState::reset_for_resume() {
    for (StageRecord& st : stages) {
        if (st.state != StageRunState::Done) {
            st.state = StageRunState::Pending;
            st.detail.clear();
        }
    }
    cancelled = false;
    last_error.clear();
    completed = false;
}

void PipelineState::merge_metrics(const std::map<std::string, double>& more) {
    for (const auto& kv : more) {
        if (!kv.first.empty() && std::isfinite(kv.second)) {
            metrics[kv.first] = kv.second;
        }
    }
}

std::string PipelineState::serialize() const {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << kStateHeader << '\n';
    oss << "run_id " << encode_token(run_id) << '\n';
    oss << "revision " << revision << '\n';
    oss << "input_signature " << input_signature << '\n';
    oss << "flags " << (completed ? 1 : 0) << ' ' << (cancelled ? 1 : 0) << ' '
        << current_step << ' ' << current_epoch << ' ' << encode_token(last_error)
        << '\n';

    // Strategy plan.
    oss << "plan " << static_cast<uint32_t>(plan.task) << ' '
        << static_cast<uint32_t>(plan.strategy) << ' '
        << (plan.forced ? 1 : 0) << ' ' << plan.estimated_steps << ' '
        << format_double(plan.estimated_tokens_per_sec) << ' '
        << format_double(plan.estimated_wall_ms) << ' '
        << encode_token(plan.rationale) << '\n';
    oss << "plan_score_count " << plan.ranking.size() << '\n';
    for (const StrategyScore& s : plan.ranking) {
        append_score_line(oss, "plan_score", s);
    }
    append_score_line(oss, "plan_chosen", plan.chosen);
    oss << "hyper_adapter " << plan.hyper.adapter.rank << ' '
        << format_double(plan.hyper.adapter.alpha) << ' '
        << format_double(plan.hyper.adapter.learning_rate) << ' '
        << format_double(plan.hyper.adapter.weight_decay) << ' '
        << plan.hyper.adapter.batch_size << ' ' << plan.hyper.adapter.seq_len << ' '
        << plan.hyper.adapter.grad_accum_steps << ' '
        << plan.hyper.adapter.warmup_steps << ' '
        << plan.hyper.adapter.quant_bits << '\n';
    oss << "hyper_fastweight " << plan.hyper.fast_weight.memory_slots << ' '
        << plan.hyper.fast_weight.key_dim << ' '
        << format_double(plan.hyper.fast_weight.learning_rate) << ' '
        << format_double(plan.hyper.fast_weight.decay) << ' '
        << format_double(plan.hyper.fast_weight.l2) << ' '
        << plan.hyper.fast_weight.chunk_tokens << '\n';
    oss << "hyper_distill " << format_double(plan.hyper.distill.temperature) << ' '
        << format_double(plan.hyper.distill.kd_weight) << ' '
        << format_double(plan.hyper.distill.hard_weight) << ' '
        << format_double(plan.hyper.distill.hint_weight) << ' '
        << format_double(plan.hyper.distill.learning_rate) << ' '
        << plan.hyper.distill.teacher_cache_items << ' '
        << plan.hyper.distill.quant_bits << '\n';
    oss << "hyper_retrieval " << plan.hyper.retrieval.chunk_tokens << ' '
        << plan.hyper.retrieval.top_k << ' '
        << format_double(plan.hyper.retrieval.bm25_k1) << ' '
        << format_double(plan.hyper.retrieval.bm25_b) << ' '
        << plan.hyper.retrieval.min_term_len << ' '
        << plan.hyper.retrieval.max_terms_per_chunk << ' '
        << (plan.hyper.retrieval.include_title ? 1 : 0) << '\n';
    oss << "hyper_onepass " << plan.hyper.one_pass.chunk_tokens << ' '
        << plan.hyper.one_pass.window << ' '
        << plan.hyper.one_pass.feature_dim << ' '
        << format_double(plan.hyper.one_pass.learning_rate) << ' '
        << format_double(plan.hyper.one_pass.weight_decay) << ' '
        << plan.hyper.one_pass.objective << ' '
        << plan.hyper.one_pass.max_terms_per_chunk << '\n';

    oss << budget_line("budget_requested", plan.requested_budget) << '\n';
    oss << budget_line("budget_effective", plan.effective_budget) << '\n';
    oss << "budget_plan_totals " << plan.budget_plan.total_wall_ms << ' '
        << plan.budget_plan.total_steps << ' '
        << plan.budget_plan.total_memory_bytes << ' '
        << plan.budget_plan.total_bandwidth_bytes << ' '
        << plan.budget_plan.total_tokens << '\n';
    for (uint32_t i = 0; i < kExecutableStageCount; ++i) {
        const StageAllocation& a = plan.budget_plan.stages[i];
        oss << "budget_plan_stage " << i << ' ' << a.wall_ms << ' ' << a.steps
            << ' ' << a.memory_bytes << ' ' << a.bandwidth_bytes << ' '
            << a.tokens << '\n';
    }

    oss << "usage " << usage.elapsed_ms << ' ' << usage.steps << ' '
        << usage.memory_peak_bytes << ' ' << usage.bandwidth_bytes << ' '
        << usage.tokens << '\n';
    oss << "corpus " << corpus.documents << ' ' << corpus.bytes << ' '
        << corpus.tokens << ' ' << corpus.characters << ' '
        << corpus.labeled_documents << ' ' << corpus.queries << ' '
        << corpus.vocabulary_estimate << ' ' << corpus.languages << ' '
        << corpus.sources << ' ' << corpus.truncated_documents << '\n';

    for (uint32_t i = 0; i < kExecutableStageCount; ++i) {
        const StageRecord& st = stages[i];
        oss << "stage " << i << ' ' << static_cast<uint32_t>(st.state) << ' '
            << st.elapsed_ms << ' ' << st.steps << ' ' << st.tokens << ' '
            << st.bandwidth_bytes << ' ' << st.memory_peak_bytes << ' '
            << encode_token(st.detail) << '\n';
    }
    for (const auto& kv : metrics) {
        oss << "metric " << encode_token(kv.first) << ' '
            << format_double(kv.second) << '\n';
    }
    for (const ArtifactRecord& a : artifacts) {
        oss << "artifact " << encode_token(a.kind) << ' ' << encode_token(a.name)
            << ' ' << encode_token(a.path) << ' ' << a.bytes << ' ' << a.crc32c
            << ' ' << a.payload_bytes << ' ' << a.payload_crc32c << '\n';
    }
    for (const PipelineDocument& d : documents) {
        oss << "document " << encode_token(d.id) << ' ' << encode_token(d.title)
            << ' ' << encode_token(d.source) << ' ' << encode_token(d.text) << '\n';
    }
    for (const PipelineChunk& c : chunks) {
        oss << "chunk " << encode_token(c.id) << ' ' << encode_token(c.doc_id)
            << ' ' << c.token_count << ' ' << encode_token(c.text) << '\n';
    }
    oss << "payload_qbin " << encode_bytes_token(qbin_payload) << '\n';
    oss << "payload_adapter " << encode_bytes_token(adapter_payload) << '\n';
    oss << "payload_checkpoint " << encode_bytes_token(checkpoint_payload) << '\n';
    oss << "payload_retrieval " << encode_bytes_token(retrieval_payload) << '\n';
    oss << "manifest_path " << encode_token(manifest_path) << '\n';
    oss << "end\n";
    const std::string body = oss.str();
    return body + "crc32c " + crc_hex8(crc32c(body)) + "\n";
}

bool PipelineState::parse(const std::string& text, PipelineState* out,
                          std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (text.empty()) return fail("empty state text");
    std::string trimmed = text;
    if (!trimmed.empty() && trimmed.back() == '\n') trimmed.pop_back();
    const std::size_t crc_line_pos = trimmed.rfind('\n');
    if (crc_line_pos == std::string::npos) return fail("state missing checksum line");
    const std::string body = trimmed.substr(0, crc_line_pos + 1);
    const std::string crc_line = trimmed.substr(crc_line_pos + 1);
    const std::vector<std::string> crc_tok = split_tokens_ws(crc_line);
    if (crc_tok.size() != 2 || crc_tok[0] != "crc32c" || crc_tok[1].size() != 8) {
        return fail("malformed state checksum line");
    }
    std::vector<uint8_t> crc_bytes;
    if (!hex_decode(crc_tok[1], crc_bytes) || crc_bytes.size() != 4) {
        return fail("malformed state checksum hex");
    }
    const uint32_t stored_crc = static_cast<uint32_t>(crc_bytes[0]) |
                                (static_cast<uint32_t>(crc_bytes[1]) << 8) |
                                (static_cast<uint32_t>(crc_bytes[2]) << 16) |
                                (static_cast<uint32_t>(crc_bytes[3]) << 24);
    if (stored_crc != crc32c(body)) return fail("state checksum mismatch");

    PipelineState next;
    bool saw_header = false;
    bool saw_end = false;
    uint64_t declared_score_count = 0;
    bool saw_score_count = false;
    int64_t planned_stage_mask = 0;
    bool saw_plan = false;
    bool saw_usage = false;
    std::vector<std::string> lines = split_lines_keep_empty(body);
    for (std::size_t line_idx = 0; line_idx < lines.size(); ++line_idx) {
        const std::string& line = lines[line_idx];
        if (line.empty()) continue;
        if (saw_end) return fail("state has content after end marker");
        if (!saw_header) {
            if (line != kStateHeader) return fail("invalid state header");
            saw_header = true;
            continue;
        }
        const std::vector<std::string> t = split_tokens_ws(line);
        if (t.empty()) continue;
        const std::string& key = t[0];
        if (key == "end") {
            if (t.size() != 1) return fail("malformed end marker");
            saw_end = true;
            continue;
        }
        auto need_fields = [&](std::size_t n) -> bool {
            if (t.size() != n) {
                if (error) *error = "state record '" + key + "' line " +
                                    std::to_string(line_idx + 1) +
                                    " has wrong field count";
                return false;
            }
            return true;
        };
        if (key == "run_id") {
            if (!need_fields(2) || !decode_token(t[1], &next.run_id)) {
                return fail("invalid run_id record");
            }
        } else if (key == "revision") {
            if (!need_fields(2) || !parse_u64_strict(t[1], &next.revision)) {
                return fail("invalid revision record");
            }
        } else if (key == "input_signature") {
            if (!need_fields(2) || !parse_u64_strict(t[1], &next.input_signature)) {
                return fail("invalid input_signature record");
            }
        } else if (key == "flags") {
            uint64_t completed = 0, cancelled = 0;
            if (!need_fields(6) || !parse_u64_strict(t[1], &completed) ||
                !parse_u64_strict(t[2], &cancelled) ||
                !parse_u64_strict(t[3], &next.current_step) ||
                !parse_u64_strict(t[4], &next.current_epoch) ||
                !decode_token(t[5], &next.last_error) ||
                (completed != 0 && completed != 1) ||
                (cancelled != 0 && cancelled != 1)) {
                return fail("invalid flags record");
            }
            next.completed = completed == 1;
            next.cancelled = cancelled == 1;
        } else if (key == "plan") {
            if (!need_fields(8)) return false;
            uint64_t task_raw = 0, strategy_raw = 0, forced = 0;
            if (!parse_u64_strict(t[1], &task_raw) || task_raw > 7 ||
                !parse_u64_strict(t[2], &strategy_raw) ||
                strategy_raw >= kStrategyCount ||
                !parse_u64_strict(t[3], &forced) || forced > 1 ||
                !parse_u64_strict(t[4], &next.plan.estimated_steps) ||
                !parse_double_strict(t[5], &next.plan.estimated_tokens_per_sec) ||
                !parse_double_strict(t[6], &next.plan.estimated_wall_ms) ||
                !decode_token(t[7], &next.plan.rationale)) {
                return fail("invalid plan record");
            }
            next.plan.task = static_cast<TaskKind>(task_raw);
            next.plan.strategy = static_cast<Strategy>(strategy_raw);
            next.plan.forced = forced == 1;
            saw_plan = true;
        } else if (key == "plan_score_count") {
            if (!need_fields(2) || !parse_u64_strict(t[1], &declared_score_count) ||
                declared_score_count > kStrategyCount) {
                return fail("invalid plan_score_count record");
            }
            saw_score_count = true;
        } else if (key == "plan_score") {
            StrategyScore s;
            std::string err;
            if (!parse_score_line(t, &s, &err)) return fail(err);
            next.plan.ranking.push_back(std::move(s));
        } else if (key == "plan_chosen") {
            StrategyScore s;
            std::string err;
            if (!parse_score_line(t, &s, &err)) return fail(err);
            next.plan.chosen = s;
        } else if (key == "hyper_adapter") {
            if (!need_fields(10)) return false;
            AdapterHyper& h = next.plan.hyper.adapter;
            uint64_t rank = 0, batch = 0, seq = 0, grad = 0, warm = 0, quant = 0;
            if (!parse_u64_strict(t[1], &rank) ||
                !parse_double_strict(t[2], &h.alpha) ||
                !parse_double_strict(t[3], &h.learning_rate) ||
                !parse_double_strict(t[4], &h.weight_decay) ||
                !parse_u64_strict(t[5], &batch) ||
                !parse_u64_strict(t[6], &seq) ||
                !parse_u64_strict(t[7], &grad) ||
                !parse_u64_strict(t[8], &warm) ||
                !parse_u64_strict(t[9], &quant)) {
                return fail("invalid hyper_adapter record");
            }
            h.rank = static_cast<uint32_t>(rank);
            h.batch_size = static_cast<uint32_t>(batch);
            h.seq_len = static_cast<uint32_t>(seq);
            h.grad_accum_steps = static_cast<uint32_t>(grad);
            h.warmup_steps = static_cast<uint32_t>(warm);
            h.quant_bits = static_cast<uint32_t>(quant);
        } else if (key == "hyper_fastweight") {
            if (!need_fields(7)) return false;
            FastWeightHyper& h = next.plan.hyper.fast_weight;
            uint64_t slots = 0, key_dim = 0, chunk = 0;
            if (!parse_u64_strict(t[1], &slots) ||
                !parse_u64_strict(t[2], &key_dim) ||
                !parse_double_strict(t[3], &h.learning_rate) ||
                !parse_double_strict(t[4], &h.decay) ||
                !parse_double_strict(t[5], &h.l2) ||
                !parse_u64_strict(t[6], &chunk)) {
                return fail("invalid hyper_fastweight record");
            }
            h.memory_slots = static_cast<uint32_t>(slots);
            h.key_dim = static_cast<uint32_t>(key_dim);
            h.chunk_tokens = static_cast<uint32_t>(chunk);
        } else if (key == "hyper_distill") {
            if (!need_fields(8)) return false;
            DistillHyper& h = next.plan.hyper.distill;
            uint64_t cache = 0, quant = 0;
            if (!parse_double_strict(t[1], &h.temperature) ||
                !parse_double_strict(t[2], &h.kd_weight) ||
                !parse_double_strict(t[3], &h.hard_weight) ||
                !parse_double_strict(t[4], &h.hint_weight) ||
                !parse_double_strict(t[5], &h.learning_rate) ||
                !parse_u64_strict(t[6], &cache) ||
                !parse_u64_strict(t[7], &quant)) {
                return fail("invalid hyper_distill record");
            }
            h.teacher_cache_items = static_cast<uint32_t>(cache);
            h.quant_bits = static_cast<uint32_t>(quant);
        } else if (key == "hyper_retrieval") {
            if (!need_fields(8)) return false;
            RetrievalHyper& h = next.plan.hyper.retrieval;
            uint64_t chunk = 0, topk = 0, minlen = 0, maxterms = 0, title = 0;
            if (!parse_u64_strict(t[1], &chunk) ||
                !parse_u64_strict(t[2], &topk) ||
                !parse_double_strict(t[3], &h.bm25_k1) ||
                !parse_double_strict(t[4], &h.bm25_b) ||
                !parse_u64_strict(t[5], &minlen) ||
                !parse_u64_strict(t[6], &maxterms) ||
                !parse_u64_strict(t[7], &title) || title > 1) {
                return fail("invalid hyper_retrieval record");
            }
            h.chunk_tokens = static_cast<uint32_t>(chunk);
            h.top_k = static_cast<uint32_t>(topk);
            h.min_term_len = static_cast<uint32_t>(minlen);
            h.max_terms_per_chunk = static_cast<uint32_t>(maxterms);
            h.include_title = title == 1;
        } else if (key == "hyper_onepass") {
            if (!need_fields(8)) return false;
            OnePassHyper& h = next.plan.hyper.one_pass;
            uint64_t chunk = 0, window = 0, feature = 0, objective = 0, maxterms = 0;
            if (!parse_u64_strict(t[1], &chunk) ||
                !parse_u64_strict(t[2], &window) ||
                !parse_u64_strict(t[3], &feature) ||
                !parse_double_strict(t[4], &h.learning_rate) ||
                !parse_double_strict(t[5], &h.weight_decay) ||
                !parse_u64_strict(t[6], &objective) ||
                !parse_u64_strict(t[7], &maxterms)) {
                return fail("invalid hyper_onepass record");
            }
            h.chunk_tokens = static_cast<uint32_t>(chunk);
            h.window = static_cast<uint32_t>(window);
            h.feature_dim = static_cast<uint32_t>(feature);
            h.objective = static_cast<uint32_t>(objective);
            h.max_terms_per_chunk = static_cast<uint32_t>(maxterms);
        } else if (key == "budget_requested") {
            if (!parse_budget_tokens(t, &next.plan.requested_budget)) {
                return fail("invalid budget_requested record");
            }
        } else if (key == "budget_effective") {
            if (!parse_budget_tokens(t, &next.plan.effective_budget)) {
                return fail("invalid budget_effective record");
            }
        } else if (key == "budget_plan_totals") {
            if (!need_fields(6) ||
                !parse_u64_strict(t[1], &next.plan.budget_plan.total_wall_ms) ||
                !parse_u64_strict(t[2], &next.plan.budget_plan.total_steps) ||
                !parse_u64_strict(t[3], &next.plan.budget_plan.total_memory_bytes) ||
                !parse_u64_strict(t[4], &next.plan.budget_plan.total_bandwidth_bytes) ||
                !parse_u64_strict(t[5], &next.plan.budget_plan.total_tokens)) {
                return fail("invalid budget_plan_totals record");
            }
        } else if (key == "budget_plan_stage") {
            if (!need_fields(7)) return false;
            uint64_t idx = 0;
            StageAllocation a;
            if (!parse_u64_strict(t[1], &idx) || idx >= kExecutableStageCount ||
                !parse_u64_strict(t[2], &a.wall_ms) ||
                !parse_u64_strict(t[3], &a.steps) ||
                !parse_u64_strict(t[4], &a.memory_bytes) ||
                !parse_u64_strict(t[5], &a.bandwidth_bytes) ||
                !parse_u64_strict(t[6], &a.tokens)) {
                return fail("invalid budget_plan_stage record");
            }
            next.plan.budget_plan.stages[idx] = a;
            planned_stage_mask |= (static_cast<int64_t>(1) << idx);
        } else if (key == "usage") {
            if (!need_fields(6) ||
                !parse_u64_strict(t[1], &next.usage.elapsed_ms) ||
                !parse_u64_strict(t[2], &next.usage.steps) ||
                !parse_u64_strict(t[3], &next.usage.memory_peak_bytes) ||
                !parse_u64_strict(t[4], &next.usage.bandwidth_bytes) ||
                !parse_u64_strict(t[5], &next.usage.tokens)) {
                return fail("invalid usage record");
            }
            saw_usage = true;
        } else if (key == "stage") {
            uint64_t idx = 0, state_raw = 0;
            StageRecord st;
            if (!need_fields(9) || !parse_u64_strict(t[1], &idx) ||
                idx >= kExecutableStageCount || !parse_u64_strict(t[2], &state_raw) ||
                state_raw > static_cast<uint64_t>(StageRunState::Cancelled) ||
                !parse_u64_strict(t[3], &st.elapsed_ms) ||
                !parse_u64_strict(t[4], &st.steps) ||
                !parse_u64_strict(t[5], &st.tokens) ||
                !parse_u64_strict(t[6], &st.bandwidth_bytes) ||
                !parse_u64_strict(t[7], &st.memory_peak_bytes) ||
                !decode_token(t[8], &st.detail)) {
                return fail("invalid stage record");
            }
            st.stage = static_cast<Stage>(idx);
            st.state = static_cast<StageRunState>(state_raw);
            next.stages[idx] = st;
        } else if (key == "metric") {
            double value = 0.0;
            std::string name;
            if (!need_fields(3) || !decode_token(t[1], &name) ||
                !parse_double_strict(t[2], &value)) {
                return fail("invalid metric record");
            }
            next.metrics[name] = value;
        } else if (key == "artifact") {
            ArtifactRecord a;
            uint64_t bytes = 0, crc = 0, payload_bytes = 0, payload_crc = 0;
            if (!need_fields(8) || !decode_token(t[1], &a.kind) ||
                !decode_token(t[2], &a.name) || !decode_token(t[3], &a.path) ||
                !parse_u64_strict(t[4], &bytes) ||
                !parse_u64_strict(t[5], &crc) ||
                !parse_u64_strict(t[6], &payload_bytes) ||
                !parse_u64_strict(t[7], &payload_crc)) {
                return fail("invalid artifact record");
            }
            a.bytes = bytes;
            a.crc32c = static_cast<uint32_t>(crc);
            a.payload_bytes = payload_bytes;
            a.payload_crc32c = static_cast<uint32_t>(payload_crc);
            next.artifacts.push_back(std::move(a));
        } else if (key == "document") {
            PipelineDocument d;
            if (!need_fields(5) || !decode_token(t[1], &d.id) ||
                !decode_token(t[2], &d.title) ||
                !decode_token(t[3], &d.source) ||
                !decode_token(t[4], &d.text)) {
                return fail("invalid document record");
            }
            next.documents.push_back(std::move(d));
        } else if (key == "chunk") {
            PipelineChunk c;
            if (!need_fields(5) || !decode_token(t[1], &c.id) ||
                !decode_token(t[2], &c.doc_id) ||
                !parse_u64_strict(t[3], &c.token_count) ||
                !decode_token(t[4], &c.text)) {
                return fail("invalid chunk record");
            }
            next.chunks.push_back(std::move(c));
        } else if (key == "corpus") {
            if (!need_fields(11) ||
                !parse_u64_strict(t[1], &next.corpus.documents) ||
                !parse_u64_strict(t[2], &next.corpus.bytes) ||
                !parse_u64_strict(t[3], &next.corpus.tokens) ||
                !parse_u64_strict(t[4], &next.corpus.characters) ||
                !parse_u64_strict(t[5], &next.corpus.labeled_documents) ||
                !parse_u64_strict(t[6], &next.corpus.queries) ||
                !parse_u64_strict(t[7], &next.corpus.vocabulary_estimate) ||
                !parse_u64_strict(t[8], &next.corpus.languages) ||
                !parse_u64_strict(t[9], &next.corpus.sources) ||
                !parse_u64_strict(t[10], &next.corpus.truncated_documents)) {
                return fail("invalid corpus record");
            }
        } else if (key == "payload_qbin" || key == "payload_adapter" ||
                   key == "payload_checkpoint" || key == "payload_retrieval") {
            std::vector<uint8_t>* target = nullptr;
            if (key == "payload_qbin") target = &next.qbin_payload;
            else if (key == "payload_adapter") target = &next.adapter_payload;
            else if (key == "payload_checkpoint") target = &next.checkpoint_payload;
            else target = &next.retrieval_payload;
            if (!need_fields(2) || !decode_bytes_token(t[1], target)) {
                return fail("invalid " + key + " record");
            }
        } else if (key == "manifest_path") {
            if (!need_fields(2) || !decode_token(t[1], &next.manifest_path)) {
                return fail("invalid manifest_path record");
            }
        } else {
            return fail("unknown state record '" + key + "'");
        }
    }
    if (!saw_header) return fail("state missing header");
    if (!saw_end) return fail("state missing end marker");
    if (!saw_plan) return fail("state missing strategy plan");
    if (!saw_score_count) return fail("state missing plan_score_count");
    if (next.plan.ranking.size() != static_cast<std::size_t>(declared_score_count)) {
        return fail("state plan score count mismatch");
    }
    if (planned_stage_mask != (static_cast<int64_t>(1) << kExecutableStageCount) - 1) {
        return fail("state missing per-stage budget allocations");
    }
    if (!saw_usage) return fail("state missing usage record");
    if (next.run_id.empty()) return fail("state run_id is empty");
    if (out) *out = std::move(next);
    if (error) error->clear();
    return true;
}

Error PipelineState::save(const std::string& path) const {
    std::string err;
    if (!atomic_write_file(path, serialize(), &err)) {
        return Error(StatusCode::IoError, err);
    }
    return Error();
}

Error PipelineState::load(const std::string& path, PipelineState* out) {
    if (out == nullptr) {
        return Error(StatusCode::InvalidArgument, "state output pointer is null");
    }
    std::string text;
    std::string err;
    if (!read_file_text(path, text, &err)) {
        return Error(StatusCode::IoError, err);
    }
    if (!parse(text, out, &err)) {
        return Error(StatusCode::StateError, err);
    }
    return Error();
}

}  // namespace qwan::train::pipeline
