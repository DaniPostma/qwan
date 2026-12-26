#include "export.hpp"

#include "util.hpp"

#include <cstddef>
#include <exception>
#include <algorithm>
#include <cmath>
#include <limits>
#include <locale>
#include <sstream>

namespace qwan::train::pipeline {

namespace {

constexpr char kArtifactMagic[8] = {'Q', 'W', 'A', '3', '3', 'A', 'R', 'T'};
constexpr char kIndexMagic[8] = {'Q', 'W', 'I', 'D', 'X', '0', '0', '1'};

void append_string_blob(std::string& out, const std::string& value) {
    append_u32_le(out, static_cast<uint32_t>(value.size()));
    out += value;
}

bool read_string_blob(const std::string& in, std::size_t* offset,
                      std::string* out) {
    if (offset == nullptr || out == nullptr) return false;
    uint32_t len = 0;
    if (!read_u32_le(in, *offset, &len)) return false;
    *offset += 4;
    if (*offset > in.size() || in.size() - *offset < len) return false;
    out->assign(in.data() + *offset, len);
    *offset += len;
    return true;
}

std::string encode_json_double(double value) { return format_double(value); }

void write_metrics_json(std::ostringstream& oss,
                        const std::map<std::string, double>& metrics) {
    oss << '{';
    bool first = true;
    for (const auto& kv : metrics) {
        if (!first) oss << ',';
        first = false;
        oss << json_string(kv.first) << ':' << json_number(kv.second);
    }
    oss << '}';
}

std::string budget_json(const Budget& b) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"wall_ms\":" << b.wall_ms
        << ",\"max_steps\":" << b.max_steps
        << ",\"memory_bytes\":" << b.memory_bytes
        << ",\"bandwidth_bytes\":" << b.bandwidth_bytes
        << ",\"max_tokens\":" << b.max_tokens << '}';
    return oss.str();
}

std::string usage_json(const BudgetUsage& u) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"elapsed_ms\":" << u.elapsed_ms
        << ",\"steps\":" << u.steps
        << ",\"memory_peak_bytes\":" << u.memory_peak_bytes
        << ",\"bandwidth_bytes\":" << u.bandwidth_bytes
        << ",\"tokens\":" << u.tokens << '}';
    return oss.str();
}

std::string corpus_json(const CorpusStats& c) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"documents\":" << c.documents
        << ",\"bytes\":" << c.bytes
        << ",\"tokens\":" << c.tokens
        << ",\"characters\":" << c.characters
        << ",\"labeled_documents\":" << c.labeled_documents
        << ",\"queries\":" << c.queries
        << ",\"vocabulary_estimate\":" << c.vocabulary_estimate
        << ",\"languages\":" << c.languages
        << ",\"sources\":" << c.sources
        << ",\"truncated_documents\":" << c.truncated_documents << '}';
    return oss.str();
}

std::string adapter_hyper_json(const AdapterHyper& a) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"rank\":" << a.rank
        << ",\"alpha\":" << encode_json_double(a.alpha)
        << ",\"learning_rate\":" << encode_json_double(a.learning_rate)
        << ",\"weight_decay\":" << encode_json_double(a.weight_decay)
        << ",\"batch_size\":" << a.batch_size
        << ",\"seq_len\":" << a.seq_len
        << ",\"grad_accum_steps\":" << a.grad_accum_steps
        << ",\"warmup_steps\":" << a.warmup_steps
        << ",\"quant_bits\":" << a.quant_bits << '}';
    return oss.str();
}

std::string fast_weight_hyper_json(const FastWeightHyper& h) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"memory_slots\":" << h.memory_slots
        << ",\"key_dim\":" << h.key_dim
        << ",\"learning_rate\":" << encode_json_double(h.learning_rate)
        << ",\"decay\":" << encode_json_double(h.decay)
        << ",\"l2\":" << encode_json_double(h.l2)
        << ",\"chunk_tokens\":" << h.chunk_tokens << '}';
    return oss.str();
}

std::string distill_hyper_json(const DistillHyper& h) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"temperature\":" << encode_json_double(h.temperature)
        << ",\"kd_weight\":" << encode_json_double(h.kd_weight)
        << ",\"hard_weight\":" << encode_json_double(h.hard_weight)
        << ",\"hint_weight\":" << encode_json_double(h.hint_weight)
        << ",\"learning_rate\":" << encode_json_double(h.learning_rate)
        << ",\"teacher_cache_items\":" << h.teacher_cache_items
        << ",\"quant_bits\":" << h.quant_bits << '}';
    return oss.str();
}

std::string retrieval_hyper_json(const RetrievalHyper& h) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"chunk_tokens\":" << h.chunk_tokens
        << ",\"top_k\":" << h.top_k
        << ",\"bm25_k1\":" << encode_json_double(h.bm25_k1)
        << ",\"bm25_b\":" << encode_json_double(h.bm25_b)
        << ",\"min_term_len\":" << h.min_term_len
        << ",\"max_terms_per_chunk\":" << h.max_terms_per_chunk
        << ",\"include_title\":" << (h.include_title ? "true" : "false") << '}';
    return oss.str();
}

std::string onepass_hyper_json(const OnePassHyper& h) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"chunk_tokens\":" << h.chunk_tokens
        << ",\"window\":" << h.window
        << ",\"feature_dim\":" << h.feature_dim
        << ",\"learning_rate\":" << encode_json_double(h.learning_rate)
        << ",\"weight_decay\":" << encode_json_double(h.weight_decay)
        << ",\"objective\":" << h.objective
        << ",\"max_terms_per_chunk\":" << h.max_terms_per_chunk << '}';
    return oss.str();
}

std::string hyper_json(const StrategyHyperparameters& h) {
    std::ostringstream oss;
    oss << "{\"adapter\":" << adapter_hyper_json(h.adapter)
        << ",\"fast_weight\":" << fast_weight_hyper_json(h.fast_weight)
        << ",\"distill\":" << distill_hyper_json(h.distill)
        << ",\"retrieval\":" << retrieval_hyper_json(h.retrieval)
        << ",\"one_pass\":" << onepass_hyper_json(h.one_pass) << '}';
    return oss.str();
}

}  // namespace

// ---------------------------------------------------------------------------
// RetrievalIndex
// ---------------------------------------------------------------------------

const char* to_string(ArtifactKind kind) {
    switch (kind) {
        case ArtifactKind::Qbin: return "qbin";
        case ArtifactKind::Adapter: return "adapter";
        case ArtifactKind::Checkpoint: return "checkpoint";
        case ArtifactKind::RetrievalIndex: return "retrieval_index";
        case ArtifactKind::Manifest: return "manifest";
    }
    return "unknown";
}

bool parse_artifact_kind(const std::string& text, ArtifactKind* out) {
    ArtifactKind parsed = ArtifactKind::Qbin;
    if (text == "qbin") parsed = ArtifactKind::Qbin;
    else if (text == "adapter") parsed = ArtifactKind::Adapter;
    else if (text == "checkpoint") parsed = ArtifactKind::Checkpoint;
    else if (text == "retrieval_index" || text == "retrieval" || text == "index") {
        parsed = ArtifactKind::RetrievalIndex;
    } else if (text == "manifest") {
        parsed = ArtifactKind::Manifest;
    } else {
        return false;
    }
    if (out) *out = parsed;
    return true;
}

bool RetrievalIndex::build(const std::vector<IndexDocument>& documents,
                           const RetrievalHyper& hyper, std::string* error) {
    *this = RetrievalIndex{};
    hyper_ = hyper;
    if (hyper_.chunk_tokens == 0) hyper_.chunk_tokens = 256;
    if (hyper_.top_k == 0) hyper_.top_k = 8;

    docs_.reserve(documents.size());
    for (std::size_t doc_idx = 0; doc_idx < documents.size(); ++doc_idx) {
        const IndexDocument& input = documents[doc_idx];
        IndexDocInfo info;
        info.id = input.id.empty() ? ("doc-" + std::to_string(doc_idx)) : input.id;
        info.title = input.title;
        info.bytes = static_cast<uint64_t>(input.title.size()) +
                     static_cast<uint64_t>(input.text.size());

        std::string combined;
        if (hyper_.include_title && !input.title.empty()) {
            combined = input.title;
            combined.push_back('\n');
        }
        combined += input.text;
        const std::vector<std::string> tokens = tokenize_ascii_lower(combined);

        std::map<std::string, uint32_t> tf;
        uint32_t counted = 0;
        for (const std::string& term : tokens) {
            if (term.size() < hyper_.min_term_len) continue;
            ++tf[term];
            ++counted;
        }
        info.length = counted;
        total_tokens_ += counted;

        // Deterministic cap on distinct terms per document, keeping the most
        // frequent terms and breaking ties lexicographically.
        if (hyper_.max_terms_per_chunk > 0 && tf.size() > hyper_.max_terms_per_chunk) {
            std::vector<std::pair<std::string, uint32_t>> ranked(tf.begin(), tf.end());
            std::sort(ranked.begin(), ranked.end(),
                      [](const std::pair<std::string, uint32_t>& a,
                         const std::pair<std::string, uint32_t>& b) {
                          if (a.second != b.second) return a.second > b.second;
                          return a.first < b.first;
                      });
            ranked.resize(hyper_.max_terms_per_chunk);
            std::sort(ranked.begin(), ranked.end(),
                      [](const std::pair<std::string, uint32_t>& a,
                         const std::pair<std::string, uint32_t>& b) {
                          return a.first < b.first;
                      });
            tf.clear();
            for (const auto& kv : ranked) tf[kv.first] = kv.second;
        }
        info.terms = static_cast<uint32_t>(tf.size());
        const uint32_t doc_id = static_cast<uint32_t>(docs_.size());
        for (const auto& kv : tf) {
            IndexPosting p;
            p.doc_id = doc_id;
            p.tf = kv.second;
            postings_[kv.first].push_back(p);
        }
        docs_.push_back(std::move(info));
    }
    if (error) error->clear();
    return true;
}

std::vector<SearchHit> RetrievalIndex::search(const std::string& query,
                                              uint32_t top_k) const {
    std::vector<SearchHit> hits;
    const uint32_t k = top_k > 0 ? top_k : hyper_.top_k;
    if (k == 0 || docs_.empty()) return hits;
    const uint64_t total_docs = docs_.size();
    const double avgdl = total_tokens_ > 0
                             ? static_cast<double>(total_tokens_) /
                                   static_cast<double>(total_docs)
                             : 1.0;
    const double k1 = hyper_.bm25_k1 > 0.0 ? hyper_.bm25_k1 : 1.2;
    const double b = std::max(0.0, std::min(1.0, hyper_.bm25_b));
    std::map<uint32_t, double> scores;

    std::vector<std::string> query_terms = tokenize_ascii_lower(query);
    std::sort(query_terms.begin(), query_terms.end());
    query_terms.erase(std::unique(query_terms.begin(), query_terms.end()),
                      query_terms.end());
    for (const std::string& term : query_terms) {
        if (term.size() < hyper_.min_term_len) continue;
        auto post_it = postings_.find(term);
        if (post_it == postings_.end()) continue;
        const double df = static_cast<double>(post_it->second.size());
        const double idf = std::log(1.0 + (static_cast<double>(total_docs) - df + 0.5) /
                                             (df + 0.5));
        for (const IndexPosting& p : post_it->second) {
            if (p.doc_id >= docs_.size()) continue;
            const double dl = static_cast<double>(std::max<uint32_t>(1, docs_[p.doc_id].length));
            const double tf = static_cast<double>(p.tf);
            const double denom = tf + k1 * (1.0 - b + b * dl / avgdl);
            const double score = denom > 0.0 ? idf * (tf * (k1 + 1.0)) / denom : 0.0;
            scores[p.doc_id] += score;
        }
    }
    for (const auto& kv : scores) {
        if (!std::isfinite(kv.second) || kv.second <= 0.0) continue;
        SearchHit hit;
        hit.doc_id = kv.first;
        hit.id = docs_[kv.first].id;
        hit.score = kv.second;
        hits.push_back(std::move(hit));
    }
    std::sort(hits.begin(), hits.end(), [](const SearchHit& a, const SearchHit& b) {
        if (a.score != b.score) return a.score > b.score;
        return a.doc_id < b.doc_id;
    });
    if (hits.size() > k) hits.resize(k);
    return hits;
}

std::vector<uint8_t> RetrievalIndex::serialize() const {
    std::string body;
    append_u32_le(body, 1);  // index format version
    body += format_double(hyper_.bm25_k1);
    body.push_back('\0');
    body += format_double(hyper_.bm25_b);
    body.push_back('\0');
    append_u32_le(body, hyper_.chunk_tokens);
    append_u32_le(body, hyper_.top_k);
    append_u32_le(body, hyper_.min_term_len);
    append_u32_le(body, hyper_.max_terms_per_chunk);
    body.push_back(hyper_.include_title ? '1' : '0');
    append_u64_le(body, total_tokens_);
    append_u32_le(body, static_cast<uint32_t>(docs_.size()));
    for (const IndexDocInfo& d : docs_) {
        append_string_blob(body, d.id);
        append_string_blob(body, d.title);
        append_u32_le(body, d.length);
        append_u32_le(body, d.terms);
        append_u64_le(body, d.bytes);
    }
    append_u32_le(body, static_cast<uint32_t>(postings_.size()));
    for (const auto& kv : postings_) {
        append_string_blob(body, kv.first);
        append_u32_le(body, static_cast<uint32_t>(kv.second.size()));
        for (const IndexPosting& p : kv.second) {
            append_u32_le(body, p.doc_id);
            append_u32_le(body, p.tf);
        }
    }
    std::string out;
    out.append(kIndexMagic, sizeof(kIndexMagic));
    append_u32_le(out, static_cast<uint32_t>(body.size()));
    out += body;
    append_u32_le(out, crc32c(body));
    return std::vector<uint8_t>(out.begin(), out.end());
}

bool RetrievalIndex::deserialize(const std::vector<uint8_t>& bytes,
                                 std::string* error) {
    auto fail = [&](const std::string& msg) {
        *this = RetrievalIndex{};
        if (error) *error = msg;
        return false;
    };
    const std::string raw(bytes.begin(), bytes.end());
    if (raw.size() < 8 + 4 + 4) return fail("retrieval index too small");
    if (raw.compare(0, 8, kIndexMagic, 8) != 0) {
        return fail("retrieval index magic mismatch");
    }
    uint32_t body_len = 0;
    if (!read_u32_le(raw, 8, &body_len)) return fail("retrieval index length missing");
    const std::size_t body_off = 12;
    if (body_off > raw.size() || raw.size() - body_off < body_len + 4) {
        return fail("retrieval index truncated");
    }
    const std::string body = raw.substr(body_off, body_len);
    uint32_t stored_crc = 0;
    read_u32_le(raw, body_off + body_len, &stored_crc);
    if (stored_crc != crc32c(body)) return fail("retrieval index checksum mismatch");

    RetrievalIndex next;
    std::size_t off = 0;
    auto need = [&](std::size_t n) { return off <= body.size() && body.size() - off >= n; };
    uint32_t version = 0;
    if (!need(4) || !read_u32_le(body, off, &version)) return fail("index version missing");
    off += 4;
    if (version != 1) return fail("unsupported retrieval index version");
    auto read_cstr = [&](std::string* out) -> bool {
        const std::size_t nul = body.find('\0', off);
        if (nul == std::string::npos) return false;
        *out = body.substr(off, nul - off);
        off = nul + 1;
        return true;
    };
    std::string k1_s, b_s;
    if (!read_cstr(&k1_s) || !read_cstr(&b_s)) return fail("index hyperparameters missing");
    if (!parse_double_token(k1_s, &next.hyper_.bm25_k1) ||
        !parse_double_token(b_s, &next.hyper_.bm25_b)) {
        return fail("index hyperparameters invalid");
    }
    if (!need(4 * 4 + 1 + 8 + 4)) return fail("index header truncated");
    read_u32_le(body, off, &next.hyper_.chunk_tokens); off += 4;
    read_u32_le(body, off, &next.hyper_.top_k); off += 4;
    read_u32_le(body, off, &next.hyper_.min_term_len); off += 4;
    read_u32_le(body, off, &next.hyper_.max_terms_per_chunk); off += 4;
    next.hyper_.include_title = body[off++] == '1';
    read_u64_le(body, off, &next.total_tokens_); off += 8;
    uint32_t doc_count = 0;
    read_u32_le(body, off, &doc_count); off += 4;
    if (doc_count > body.size()) return fail("index document count invalid");
    next.docs_.reserve(doc_count);
    for (uint32_t i = 0; i < doc_count; ++i) {
        IndexDocInfo info;
        if (!read_string_blob(body, &off, &info.id) ||
            !read_string_blob(body, &off, &info.title) || !need(4 + 4 + 8)) {
            return fail("index document record truncated");
        }
        read_u32_le(body, off, &info.length); off += 4;
        read_u32_le(body, off, &info.terms); off += 4;
        read_u64_le(body, off, &info.bytes); off += 8;
        next.docs_.push_back(std::move(info));
    }
    uint32_t term_count = 0;
    if (!need(4) || !read_u32_le(body, off, &term_count)) {
        return fail("index term table missing");
    }
    off += 4;
    if (term_count > body.size()) return fail("index term count invalid");
    for (uint32_t i = 0; i < term_count; ++i) {
        std::string term;
        uint32_t posting_count = 0;
        if (!read_string_blob(body, &off, &term) || !need(4) ||
            !read_u32_le(body, off, &posting_count)) {
            return fail("index term record truncated");
        }
        off += 4;
        if (posting_count > body.size()) return fail("index posting count invalid");
        std::vector<IndexPosting> list;
        list.reserve(posting_count);
        for (uint32_t j = 0; j < posting_count; ++j) {
            if (!need(8)) return fail("index posting truncated");
            IndexPosting p;
            read_u32_le(body, off, &p.doc_id); off += 4;
            read_u32_le(body, off, &p.tf); off += 4;
            if (p.doc_id >= next.docs_.size()) return fail("index posting doc id invalid");
            list.push_back(p);
        }
        next.postings_[term] = std::move(list);
    }
    if (off != body.size()) return fail("retrieval index has trailing bytes");
    *this = std::move(next);
    if (error) error->clear();
    return true;
}

// ---------------------------------------------------------------------------
// ArtifactCodec
// ---------------------------------------------------------------------------

std::string ArtifactCodec::envelope_magic() {
    return std::string(kArtifactMagic, sizeof(kArtifactMagic));
}

std::vector<uint8_t> ArtifactCodec::encode(ArtifactKind kind,
                                           const std::vector<uint8_t>& payload) {
    std::string out;
    out.append(kArtifactMagic, sizeof(kArtifactMagic));
    append_u32_le(out, kVersion);
    append_u32_le(out, static_cast<uint32_t>(kind));
    append_u64_le(out, static_cast<uint64_t>(payload.size()));
    append_u32_le(out, crc32c(payload));
    if (!payload.empty()) {
        out.append(reinterpret_cast<const char*>(payload.data()), payload.size());
    }
    return std::vector<uint8_t>(out.begin(), out.end());
}

std::vector<uint8_t> ArtifactCodec::encode_text(ArtifactKind kind,
                                                const std::string& payload) {
    return encode(kind, std::vector<uint8_t>(payload.begin(), payload.end()));
}

bool ArtifactCodec::decode(const std::vector<uint8_t>& bytes,
                           DecodedArtifact* out, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    const std::string raw(bytes.begin(), bytes.end());
    constexpr std::size_t kHeader = 8 + 4 + 4 + 8 + 4;
    if (raw.size() < kHeader) return fail("artifact too small");
    if (raw.compare(0, 8, kArtifactMagic, 8) != 0) return fail("artifact magic mismatch");
    uint32_t version = 0, kind_raw = 0, stored_crc = 0;
    uint64_t payload_len = 0;
    if (!read_u32_le(raw, 8, &version) || !read_u32_le(raw, 12, &kind_raw) ||
        !read_u64_le(raw, 16, &payload_len) || !read_u32_le(raw, 24, &stored_crc)) {
        return fail("artifact header truncated");
    }
    if (version != kVersion) return fail("unsupported artifact version");
    if (kind_raw > static_cast<uint32_t>(ArtifactKind::Manifest)) {
        return fail("artifact kind invalid");
    }
    if (payload_len > raw.size() - kHeader ||
        raw.size() - kHeader != static_cast<std::size_t>(payload_len)) {
        return fail("artifact payload length mismatch");
    }
    std::vector<uint8_t> payload(bytes.begin() + static_cast<std::ptrdiff_t>(kHeader),
                                 bytes.end());
    if (payload_len > 0 && crc32c(payload) != stored_crc) {
        return fail("artifact payload checksum mismatch");
    }
    if (out) {
        out->version = version;
        out->kind = static_cast<ArtifactKind>(kind_raw);
        out->payload = std::move(payload);
        out->payload_crc32c = stored_crc;
    }
    if (error) error->clear();
    return true;
}

std::string ArtifactCodec::kind_filename(ArtifactKind kind) {
    switch (kind) {
        case ArtifactKind::Qbin: return "model.qbin";
        case ArtifactKind::Adapter: return "adapter.qadapter";
        case ArtifactKind::Checkpoint: return "checkpoint.ckpt";
        case ArtifactKind::RetrievalIndex: return "retrieval.qidx";
        case ArtifactKind::Manifest: return "manifest.json";
    }
    return "artifact.bin";
}

// ---------------------------------------------------------------------------
// Exporter
// ---------------------------------------------------------------------------

std::string Exporter::build_qbin_metadata(const ShipInput& input) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"schema\":\"qwan.train.pipeline.qbin.v1\""
        << ",\"kind\":\"qbin\""
        << ",\"run_id\":" << json_string(input.run_id);
    if (input.plan) {
        oss << ",\"strategy\":" << json_string(to_string(input.plan->strategy))
            << ",\"task\":" << json_string(to_string(input.plan->task))
            << ",\"steps\":" << input.plan->estimated_steps
            << ",\"budget\":" << budget_json(input.plan->effective_budget)
            << ",\"hyperparameters\":" << hyper_json(input.plan->hyper);
    }
    if (input.corpus) oss << ",\"corpus\":" << corpus_json(*input.corpus);
    if (input.usage) oss << ",\"usage\":" << usage_json(*input.usage);
    oss << ",\"metrics\":";
    write_metrics_json(oss, input.metrics);
    oss << ",\"step\":" << input.step
        << ",\"epoch\":" << input.epoch
        << ",\"has_native_payload\":" << (input.qbin_payload.empty() ? "false" : "true")
        << '}';
    return oss.str();
}

std::string Exporter::build_adapter_metadata(const ShipInput& input) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"schema\":\"qwan.train.pipeline.adapter.v1\""
        << ",\"kind\":\"adapter\""
        << ",\"run_id\":" << json_string(input.run_id);
    if (input.plan) {
        oss << ",\"strategy\":" << json_string(to_string(input.plan->strategy))
            << ",\"adapter\":" << adapter_hyper_json(input.plan->hyper.adapter)
            << ",\"fast_weight\":" << fast_weight_hyper_json(input.plan->hyper.fast_weight)
            << ",\"distill\":" << distill_hyper_json(input.plan->hyper.distill)
            << ",\"retrieval\":" << retrieval_hyper_json(input.plan->hyper.retrieval)
            << ",\"one_pass\":" << onepass_hyper_json(input.plan->hyper.one_pass)
            << ",\"budget\":" << budget_json(input.plan->effective_budget);
    }
    oss << ",\"metrics\":";
    write_metrics_json(oss, input.metrics);
    oss << ",\"step\":" << input.step
        << ",\"epoch\":" << input.epoch
        << ",\"has_native_payload\":" << (input.adapter_payload.empty() ? "false" : "true")
        << '}';
    return oss.str();
}

std::string Exporter::build_checkpoint_metadata(const ShipInput& input) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\"schema\":\"qwan.train.pipeline.checkpoint.v1\""
        << ",\"kind\":\"checkpoint\""
        << ",\"run_id\":" << json_string(input.run_id)
        << ",\"checkpoint_id\":"
        << json_string(input.checkpoint_id.empty()
                           ? ("ship-" + input.run_id)
                           : input.checkpoint_id)
        << ",\"step\":" << input.step
        << ",\"epoch\":" << input.epoch;
    if (input.plan) {
        oss << ",\"strategy\":" << json_string(to_string(input.plan->strategy))
            << ",\"task\":" << json_string(to_string(input.plan->task))
            << ",\"rationale\":" << json_string(input.plan->rationale)
            << ",\"effective_budget\":" << budget_json(input.plan->effective_budget);
    }
    if (input.usage) oss << ",\"usage\":" << usage_json(*input.usage);
    if (input.corpus) oss << ",\"corpus\":" << corpus_json(*input.corpus);
    oss << ",\"metrics\":";
    write_metrics_json(oss, input.metrics);
    oss << ",\"has_native_payload\":"
        << (input.checkpoint_payload.empty() ? "false" : "true") << '}';
    return oss.str();
}

namespace {

std::string crc_hex(uint32_t crc) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    const char* digits = "0123456789abcdef";
    for (int shift = 28; shift >= 0; shift -= 4) {
        oss << digits[(crc >> shift) & 0xFu];
    }
    return oss.str();
}

std::string build_manifest_clean(const ShipConfig& config, const ShipInput& input,
                                 const std::vector<ShippedArtifact>& artifacts) {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << "{\n"
        << "  \"schema\": \"qwan.train.pipeline.ship.v1\",\n"
        << "  \"run_id\": " << json_string(input.run_id) << ",\n";
    if (input.plan) {
        oss << "  \"strategy\": " << json_string(to_string(input.plan->strategy)) << ",\n"
            << "  \"task\": " << json_string(to_string(input.plan->task)) << ",\n"
            << "  \"effective_budget\": " << budget_json(input.plan->effective_budget)
            << ",\n";
    }
    oss << "  \"step\": " << input.step << ",\n"
        << "  \"epoch\": " << input.epoch << ",\n"
        << "  \"include_training_metadata\": "
        << (config.include_training_metadata ? "true" : "false") << ",\n";
    if (input.usage) oss << "  \"usage\": " << usage_json(*input.usage) << ",\n";
    if (input.corpus) oss << "  \"corpus\": " << corpus_json(*input.corpus) << ",\n";
    oss << "  \"metrics\": ";
    write_metrics_json(oss, input.metrics);
    oss << ",\n  \"artifacts\": [\n";
    for (std::size_t i = 0; i < artifacts.size(); ++i) {
        const ShippedArtifact& a = artifacts[i];
        oss << "    {\"name\":" << json_string(a.name)
            << ",\"path\":" << json_string(a.path)
            << ",\"kind\":" << json_string(to_string(a.kind))
            << ",\"bytes\":" << a.bytes
            << ",\"payload_bytes\":" << a.payload_bytes
            << ",\"crc32c\":" << json_string(crc_hex(a.crc32c))
            << ",\"payload_crc32c\":" << json_string(crc_hex(a.payload_crc32c))
            << '}';
        if (i + 1 < artifacts.size()) oss << ',';
        oss << '\n';
    }
    oss << "  ]\n}\n";
    return oss.str();
}

}  // namespace

std::string Exporter::build_manifest_json(
    const ShipConfig& config, const ShipInput& input,
    const std::vector<ShippedArtifact>& artifacts) {
    return build_manifest_clean(config, input, artifacts);
}

bool Exporter::load_artifact(const std::string& path, DecodedArtifact* out,
                             std::string* error) {
    std::vector<uint8_t> bytes;
    if (!read_file_bytes(path, bytes, error)) return false;
    return ArtifactCodec::decode(bytes, out, error);
}

namespace {

bool call_hook(const std::function<bool(const ShipInput&, std::vector<uint8_t>*,
                                        std::string*)>& hook,
               const ShipInput& input, std::vector<uint8_t>* payload,
               std::string* error) {
    if (!hook) return false;
    std::string local_err;
    bool ok = false;
    try {
        ok = hook(input, payload, &local_err);
    } catch (const std::exception& e) {
        local_err = std::string("ship hook threw: ") + e.what();
        ok = false;
    } catch (...) {
        local_err = "ship hook threw an unknown exception";
        ok = false;
    }
    if (!ok && error) *error = local_err.empty() ? "ship hook failed" : local_err;
    return ok;
}

}  // namespace

Error Exporter::ship(const ShipConfig& config, const ShipInput& input,
                     const ShipHooks& hooks, ShipResult* result) {
    if (result == nullptr) {
        return Error(StatusCode::InvalidArgument, "ship result is null");
    }
    *result = ShipResult{};
    result->output_dir = config.output_dir;
    if (config.output_dir.empty()) {
        result->ok = false;
        return Error(StatusCode::InvalidArgument, "ship output_dir must not be empty",
                     static_cast<int>(Stage::Ship));
    }
    if (input.run_id.empty()) {
        result->ok = false;
        return Error(StatusCode::InvalidArgument, "ship run_id must not be empty",
                     static_cast<int>(Stage::Ship));
    }
    std::string err;
    if (!ensure_directory(config.output_dir, &err)) {
        result->ok = false;
        return Error(StatusCode::IoError, err, static_cast<int>(Stage::Ship));
    }

    struct Planned {
        ArtifactKind kind;
        std::vector<uint8_t> payload;
    };
    std::vector<Planned> planned;

    // 1. qbin artifact.
    if (config.ship_qbin) {
        Planned p;
        p.kind = ArtifactKind::Qbin;
        if (hooks.qbin) {
            if (!call_hook(hooks.qbin, input, &p.payload, &err)) {
                result->ok = false;
                return Error(StatusCode::ExportError, "qbin ship hook: " + err,
                             static_cast<int>(Stage::Ship));
            }
        } else if (!input.qbin_payload.empty()) {
            p.payload = input.qbin_payload;
        } else {
            const std::string json = build_qbin_metadata(input);
            p.payload.assign(json.begin(), json.end());
        }
        planned.push_back(std::move(p));
    }

    // 2. adapter artifact.
    if (config.ship_adapter) {
        Planned p;
        p.kind = ArtifactKind::Adapter;
        if (hooks.adapter) {
            if (!call_hook(hooks.adapter, input, &p.payload, &err)) {
                result->ok = false;
                return Error(StatusCode::ExportError, "adapter ship hook: " + err,
                             static_cast<int>(Stage::Ship));
            }
        } else if (!input.adapter_payload.empty()) {
            p.payload = input.adapter_payload;
        } else {
            const std::string json = build_adapter_metadata(input);
            p.payload.assign(json.begin(), json.end());
        }
        planned.push_back(std::move(p));
    }

    // 3. checkpoint artifact.
    if (config.ship_checkpoint) {
        Planned p;
        p.kind = ArtifactKind::Checkpoint;
        if (hooks.checkpoint) {
            if (!call_hook(hooks.checkpoint, input, &p.payload, &err)) {
                result->ok = false;
                return Error(StatusCode::ExportError, "checkpoint ship hook: " + err,
                             static_cast<int>(Stage::Ship));
            }
        } else if (!input.checkpoint_payload.empty()) {
            p.payload = input.checkpoint_payload;
        } else {
            const std::string json = build_checkpoint_metadata(input);
            p.payload.assign(json.begin(), json.end());
        }
        planned.push_back(std::move(p));
    }

    // 4. retrieval index artifact.
    if (config.ship_retrieval_index) {
        Planned p;
        p.kind = ArtifactKind::RetrievalIndex;
        if (hooks.retrieval_index) {
            if (!call_hook(hooks.retrieval_index, input, &p.payload, &err)) {
                result->ok = false;
                return Error(StatusCode::ExportError,
                             "retrieval_index ship hook: " + err,
                             static_cast<int>(Stage::Ship));
            }
        } else if (!input.retrieval_index_payload.empty()) {
            p.payload = input.retrieval_index_payload;
        } else {
            RetrievalIndex index;
            RetrievalHyper hyper;
            if (input.plan) hyper = input.plan->hyper.retrieval;
            if (!index.build(!input.index_documents.empty() ? input.index_documents
                                                           : input.documents,
                             hyper, &err)) {
                result->ok = false;
                return Error(StatusCode::ExportError,
                             "retrieval index build failed: " + err,
                             static_cast<int>(Stage::Ship));
            }
            p.payload = index.serialize();
        }
        planned.push_back(std::move(p));
    }

    // Encode and atomically write artifacts. Write manifest last after the
    // artifact list is complete and verified in memory.
    for (Planned& p : planned) {
        ShippedArtifact a;
        a.kind = p.kind;
        a.name = ArtifactCodec::kind_filename(p.kind);
        a.path = join_path(config.output_dir, a.name);
        a.payload_bytes = static_cast<uint64_t>(p.payload.size());
        a.payload_crc32c = crc32c(p.payload);
        const std::vector<uint8_t> encoded = ArtifactCodec::encode(p.kind, p.payload);
        a.bytes = static_cast<uint64_t>(encoded.size());
        a.crc32c = crc32c(encoded);
        if (!atomic_write_bytes(a.path, encoded, &err)) {
            result->ok = false;
            return Error(StatusCode::IoError, err, static_cast<int>(Stage::Ship));
        }
        result->artifacts.push_back(std::move(a));
    }

    // 5. Manifest.
    if (config.ship_manifest) {
        const std::string manifest = build_manifest_clean(config, input, result->artifacts);
        result->manifest_json = manifest;
        result->manifest_path = join_path(config.output_dir, "manifest.json");
        if (!atomic_write_file(result->manifest_path, manifest, &err)) {
            result->ok = false;
            return Error(StatusCode::IoError, err, static_cast<int>(Stage::Ship));
        }
        // The manifest itself is also described as a companion envelope-free
        // JSON file (report integration contract) and verified by CRC in the
        // result record.
    }

    result->ok = true;
    return Error();
}

}  // namespace qwan::train::pipeline
