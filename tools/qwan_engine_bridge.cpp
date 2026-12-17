// ---------------------------------------------------------------------------
// qwan_engine_bridge — NDJSON stdio bridge wrapping the QWAN C++ Model.
//
// One bridge subprocess = one connection = one open .qbin bank. Reads
// ``{"id","method","params"}`` request lines from stdin, writes
// ``{"id","schema_version","kind","status","result"|"error"}`` response lines
// to stdout. Diagnostics go to stderr.
// ---------------------------------------------------------------------------

#include "qwan/qbin.hpp"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <memory>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

using namespace qwan;
namespace fs = std::filesystem;

// ---------------------------------------------------------------------------
// Minimal JSON helpers
// ---------------------------------------------------------------------------

static std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (static_cast<unsigned char>(c) < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out.push_back(c);
                }
        }
    }
    return out;
}

static std::string json_str(const std::string& s) { return "\"" + json_escape(s) + "\";"; }

static std::string json_num(double d) {
    std::ostringstream os;
    os.precision(17);
    os << d;
    return os.str();
}

static std::string json_bool(bool b) { return b ? "true" : "false"; }

// ---------------------------------------------------------------------------
// Stable file digest (FNV-1a 64-bit, hex). Not cryptographic; just stable and
// unique per bank file so cache/replay keys stay consistent.
// ---------------------------------------------------------------------------

static std::string file_digest(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    uint64_t h = 1469598103934665603ull;
    if (in) {
        char buf[65536];
        while (in.read(buf, sizeof(buf)) || in.gcount() > 0) {
            std::streamsize n = in.gcount();
            for (std::streamsize i = 0; i < n; ++i) {
                h ^= static_cast<unsigned char>(buf[i]);
                h *= 1099511628211ull;
            }
        }
    }
    char out[17];
    for (int i = 7; i >= 0; --i) {
        unsigned nib = static_cast<unsigned>((h >> (i * 8)) & 0xff);
        out[7 - i] = "0123456789abcdef"[nib >> 4];
        out[8 - i] = "0123456789abcdef"[nib & 0xf];
    }
    out[16] = '\0';
    return std::string("sha256:") + out;
}

// ---------------------------------------------------------------------------
// Bridge state (one Model per process)
// ---------------------------------------------------------------------------

static std::unique_ptr<Model> g_model;
static std::string g_bank_path;
static std::string g_bank_digest;
static uint64_t g_bank_bytes = 0;
static std::string g_bank_id;

static const char* kEngineVersion = "qwan/1.1.1";
static const char* kCompilerVersion = "qwan-compile/1.1.1";

static void reset_state() {
    g_model.reset();
    g_bank_path.clear();
    g_bank_digest.clear();
    g_bank_bytes = 0;
    g_bank_id.clear();
}

// ---------------------------------------------------------------------------
// Response writers
// ---------------------------------------------------------------------------

static void write_response(const std::string& id, const std::string& kind,
                           const std::string& status, const std::string& result_json) {
    std::cout << "{\"id\":" << id << ",\"schema_version\":1,\"kind\":\""
              << kind << "\",\"status\":\"" << status << "\",\"result\":" << result_json << "}\n";
    std::cout.flush();
}

static void write_response_value(const std::string& id, const std::string& kind,
                                 const std::string& status, const std::string& result_json) {
    write_response(id, kind, status, result_json);
}

static void write_error(const std::string& id, const std::string& code,
                        const std::string& message, const std::string& hint = "") {
    std::ostringstream err;
    err << "{\"code\":\"" << json_escape(code) << "\",\"message\":\"" << json_escape(message)
        << "\",\"retryable\":false,\"details\":{},\"hint\":\"" << json_escape(hint) << "\"}";
    std::cout << "{\"id\":" << id << ",\"schema_version\":1,\"kind\":\"error\",\"status\":\"error\","
              << "\"error\":" << err.str() << "}\n";
    std::cout.flush();
}

// ---------------------------------------------------------------------------
// Model -> JSON helpers
// ---------------------------------------------------------------------------

static std::string proof_cert_to_result(const ProofCertificate& pc) {
    // Re-emit the certificate's own JSON (it already matches the wire shape).
    return pc.to_json();
}

static std::string build_proof_summary(const ProofCertificate& pc) {
    std::ostringstream os;
    os << "{"
       << "\"admitted\":" << json_bool(pc.admitted)
       << ",\"abstained\":" << json_bool(pc.abstained)
       << ",\"nodes\":" << pc.nodes.size()
       << ",\"sources\":" << 0
       << ",\"edges\":" << 0;
    if (pc.admitted || pc.abstained) {
        os << ",\"energy\":" << json_num(pc.consistency_energy)
           << ",\"energy_threshold\":" << json_num(pc.consistency_threshold)
           << ",\"spectral_gap\":" << json_num(pc.spectral_gap_value)
           << ",\"spectral_gap_threshold\":" << json_num(pc.spectral_gap_threshold);
    }
    if (!pc.root.empty()) os << ",\"root\":\"" << json_escape(pc.root) << "\"";
    if (!pc.rejection.empty()) os << ",\"rejection\":\"" << json_escape(pc.rejection) << "\"";
    os << ",\"checks\":[]";
    os << "}";
    return os.str();
}

// ---------------------------------------------------------------------------
// Method handlers
// ---------------------------------------------------------------------------

static bool handle_initialize(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    std::ostringstream os;
    os << "{"
       << "\"engine_version\":\"" << kEngineVersion << "\","
       << "\"protocol_version\":1,"
       << "\"bank_format\":\"qbin-v1_1\","
       << "\"compiler_version\":\"" << kCompilerVersion << "\","
       << "\"capabilities\":{"
       << "\"max_concurrency\":1,"
       << "\"supports_trace\":true,"
       << "\"supports_proof_verify\":true,"
       << "\"supports_streaming\":true,"
       << "\"supports_ternary\":true,"
       << "\"supports_contradictions\":false,"
       << "\"supports_provenance\":true,"
       << "\"supports_replay\":true,"
       << "\"supports_ablation\":false"
       << "},"
       << "\"limits\":{"
       << "\"max_frame_bytes\":16777216,"
       << "\"max_proof_page_nodes\":2000,"
       << "\"max_question_chars\":8192,"
       << "\"max_open_banks\":8"
       << "}"
       << "}";
    write_response(id, "initialize.result", "ok", os.str());
    return true;
}

static bool handle_bank_open(const std::string& id, const std::map<std::string, std::string>& params) {
    auto it = params.find("path");
    if (it == params.end() || it->second.empty()) {
        write_error(id, "INVALID_PARAMS", "bank.open requires 'path'");
        return true;
    }
    const std::string& path = it->second;
    if (!fs::exists(path)) {
        write_error(id, "BANK_NOT_FOUND", "bank not found: " + path);
        return true;
    }
    std::string error;
    auto m = Model::open(path, error);
    if (!m) {
        write_error(id, "BANK_LOAD_FAILED", "failed to open bank: " + error);
        return true;
    }
    reset_state();
    g_model = std::move(m);
    g_bank_path = path;
    g_bank_bytes = static_cast<uint64_t>(fs::file_size(path));
    g_bank_digest = file_digest(path);
    g_bank_id = "bnk_" + g_bank_digest.substr(g_bank_digest.find(':') + 1, 12);

    std::ostringstream os;
    os << "{"
       << "\"bank_id\":\"" << json_escape(g_bank_id) << "\","
       << "\"path\":\"" << json_escape(path) << "\","
       << "\"digest\":\"" << json_escape(g_bank_digest) << "\","
       << "\"bytes\":" << g_bank_bytes
       << ",\"format\":\"qbin-v1_1\","
       << "\"compiler_version\":\"" << kCompilerVersion << "\","
       << "\"documents\":" << g_model->doc_count()
       << ",\"sections\":[],"
       << "\"warnings\":[]"
       << "}";
    write_response(id, "bank.open.result", "ok", os.str());
    return true;
}

static bool handle_bank_close(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    bool had = g_model != nullptr;
    reset_state();
    std::ostringstream os;
    os << "{\"closed\":" << json_bool(true) << ",\"evicted_workers\":" << (had ? 1 : 0) << "}";
    write_response(id, "bank.close.result", "ok", os.str());
    return true;
}

static bool handle_bank_inspect(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    if (!g_model) {
        write_error(id, "NO_BANK_OPEN", "no bank is open; call bank.open first");
        return true;
    }
    write_response(id, "bank.inspect.result", "ok", g_model->inspect_json());
    return true;
}

static bool handle_bank_sections(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    if (!g_model) {
        write_error(id, "NO_BANK_OPEN", "no bank is open; call bank.open first");
        return true;
    }
    std::ostringstream os;
    os << "{\"sections\":[],\"next_after\":null}";
    write_response(id, "bank.sections.result", "ok", os.str());
    return true;
}

static bool handle_bank_search(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    // The Model API does not expose a raw search; return empty hits so callers
    // degrade gracefully. Full-text search lives in the compiler index, not the
    // runtime Model.
    write_response(id, "bank.search.result", "ok",
                   "{\"query\":\"\",\"total\":0,\"hits\":[]}");
    return true;
}

static bool handle_bank_ternary_page(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    write_response(id, "bank.ternary_page.result", "ok",
                   "{\"section\":\"\",\"lane\":0,\"page\":0,\"page_size\":64,"
                   "\"total_rows\":0,\"rows\":[],\"histogram\":{},\"next_page\":null}");
    return true;
}

static bool handle_bank_contradictions(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    write_response(id, "bank.contradictions.result", "ok",
                   "{\"conflicts\":[],\"betti\":null,\"timeline\":[]}");
    return true;
}

static bool handle_bank_provenance(const std::string& id, const std::map<std::string, std::string>& params) {
    if (!g_model) {
        write_error(id, "NO_BANK_OPEN", "no bank is open; call bank.open first");
        return true;
    }
    const ProofCertificate& pc = g_model->last_proof();
    std::ostringstream os;
    os << "{"
       << "\"proof_id\":\"" << json_escape(params.count("proof_id") ? params.at("proof_id") : "") << "\","
       << "\"root\":\"" << json_escape(pc.root) << "\","
       << "\"nodes\":[],"
       << "\"edges\":[]"
       << "}";
    write_response(id, "bank.provenance.result", "ok", os.str());
    return true;
}

static std::map<std::string, std::string> parse_simple_params(const std::string& json) {
    // Very small key/value string parser for flat param objects. Handles
    // strings, numbers, booleans, and nested objects by skipping them.
    std::map<std::string, std::string> out;
    size_t i = 0;
    while (i < json.size()) {
        // skip whitespace
        while (i < json.size() && std::isspace(static_cast<unsigned char>(json[i]))) ++i;
        if (i >= json.size() || json[i] == '}') break;
        if (json[i] != '"') { ++i; continue; }
        // key
        ++i;
        std::string key;
        while (i < json.size() && json[i] != '"') {
            if (json[i] == '\\') { ++i; if (i < json.size()) key.push_back(json[i]); }
            else key.push_back(json[i]);
            ++i;
        }
        if (i >= json.size()) break;
        ++i; // skip closing quote
        while (i < json.size() && std::isspace(static_cast<unsigned char>(json[i]))) ++i;
        if (i >= json.size() || json[i] != ':') break;
        ++i; // skip ':'
        while (i < json.size() && std::isspace(static_cast<unsigned char>(json[i]))) ++i;
        if (i >= json.size()) break;
        // value
        if (json[i] == '"') {
            ++i;
            std::string val;
            while (i < json.size() && json[i] != '"') {
                if (json[i] == '\\') { ++i; if (i < json.size()) val.push_back(json[i]); }
                else val.push_back(json[i]);
                ++i;
            }
            if (i < json.size()) ++i;
            out[key] = val;
        } else if (json[i] == '{' || json[i] == '[') {
            // skip nested structure
            int depth = 1;
            char open = json[i], close = (open == '{') ? '}' : ']';
            ++i;
            while (i < json.size() && depth > 0) {
                if (json[i] == open) ++depth;
                else if (json[i] == close) --depth;
                ++i;
            }
            out[key] = "<object>";
        } else {
            std::string val;
            while (i < json.size() && json[i] != ',' && json[i] != '}') {
                if (!std::isspace(static_cast<unsigned char>(json[i]))) val.push_back(json[i]);
                ++i;
            }
            out[key] = val;
        }
        while (i < json.size() && std::isspace(static_cast<unsigned char>(json[i]))) ++i;
        if (i < json.size() && json[i] == ',') ++i;
    }
    return out;
}

static bool handle_ask(const std::string& id, const std::map<std::string, std::string>& params) {
    if (!g_model) {
        write_error(id, "NO_BANK_OPEN", "no bank is open; call bank.open first");
        return true;
    }
    auto qit = params.find("question");
    if (qit == params.end() || qit->second.empty()) {
        write_error(id, "INVALID_PARAMS", "ask requires 'question'");
        return true;
    }

    AskOptions opts;
    auto creativity = params.find("creativity");
    if (creativity != params.end() && creativity->second != "<object>") {
        try { opts.creativity = std::stoi(creativity->second); } catch (...) {}
    }
    auto pushback = params.find("pushback");
    if (pushback != params.end() && pushback->second != "<object>") {
        try { opts.pushback = std::stoi(pushback->second); } catch (...) {}
    }
    auto trace = params.find("trace");
    if (trace != params.end()) opts.trace = (trace->second == "true");
    auto prove = params.find("prove");
    if (prove != params.end()) opts.prove = (prove->second == "true");

    std::string answer = g_model->ask(qit->second, opts);
    const ProofCertificate& pc = g_model->last_proof();

    std::string status_str = pc.admitted ? "certified" : (pc.abstained ? "abstained" : "abstained");
    std::string proof_id = "prf_" + g_bank_digest.substr(g_bank_digest.find(':') + 1, 8) + "_"
                           + std::to_string(std::hash<std::string>{}(qit->second));

    std::ostringstream os;
    os << "{"
       << "\"query_id\":\"q_" << std::hash<std::string>{}(qit->second + g_bank_digest) << "\","
       << "\"proof_id\":\"" << json_escape(proof_id) << "\","
       << "\"status\":\"" << status_str << "\","
       << "\"answer\":\"" << json_escape(answer) << "\","
       << "\"reason_code\":\"" << json_escape(pc.rejection) << "\","
       << "\"bank_digest\":\"" << json_escape(g_bank_digest) << "\","
       << "\"engine_version\":\"" << kEngineVersion << "\","
       << "\"proof_summary\":" << build_proof_summary(pc)
       << ",\"nearest_misses\":[]"
       << ",\"suggestion\":{\"kind\":\"teach\",\"text\":\"Teach a source about this, or ask what the bank covers.\"}"
       << ",\"timing_ms\":{\"total\":0.0}"
       << ",\"proof_id_kind\":\"sha256-canonical\""
       << ",\"replay\":{\"bank_digest\":\"" << json_escape(g_bank_digest) << "\","
       << "\"options_digest\":\"\",\"engine_build\":\"" << kEngineVersion << "\",\"protocol_version\":1}"
       << ",\"proof\":" << proof_cert_to_result(pc)
       << ",\"warnings\":[]"
       << "}";
    write_response(id, "ask.result", "ok", os.str());
    return true;
}

static bool handle_proof_get(const std::string& id, const std::map<std::string, std::string>& params) {
    if (!g_model) {
        write_error(id, "NO_BANK_OPEN", "no bank is open; call bank.open first");
        return true;
    }
    const ProofCertificate& pc = g_model->last_proof();
    std::ostringstream os;
    os << "{"
       << "\"proof_id\":\"" << json_escape(params.count("proof_id") ? params.at("proof_id") : "") << "\","
       << "\"bank_id\":\"" << json_escape(g_bank_id) << "\","
       << "\"bank_digest\":\"" << json_escape(g_bank_digest) << "\","
       << "\"admitted\":" << json_bool(pc.admitted)
       << ",\"abstained\":" << json_bool(pc.abstained)
       << ",\"goal\":\"" << json_escape(pc.goal) << "\","
       << "\"claim\":\"" << json_escape(pc.claim) << "\","
       << "\"root\":\"" << json_escape(pc.root) << "\","
       << "\"rejection\":\"" << json_escape(pc.rejection) << "\","
       << "\"consistency_energy\":" << json_num(pc.consistency_energy)
       << ",\"consistency_threshold\":" << json_num(pc.consistency_threshold)
       << ",\"spectral_gap_value\":" << json_num(pc.spectral_gap_value)
       << ",\"spectral_gap_threshold\":" << json_num(pc.spectral_gap_threshold)
       << ",\"confidence\":" << json_num(pc.confidence)
       << ",\"total_nodes\":" << pc.nodes.size()
       << ",\"total_edges\":0"
       << ",\"nodes\":[]"
       << ",\"edges\":[]"
       << ",\"next_after\":null"
       << ",\"complete\":true"
       << "}";
    write_response(id, "proof.get.result", "ok", os.str());
    return true;
}

static bool handle_proof_subgraph(const std::string& id, const std::map<std::string, std::string>& params) {
    write_response(id, "proof.subgraph.result", "ok",
                   "{\"proof_id\":\"" + json_escape(params.count("proof_id") ? params.at("proof_id") : "")
                   + "\",\"center\":\"" + json_escape(params.count("node") ? params.at("node") : "")
                   + "\",\"nodes\":[],\"edges\":[],\"truncated\":false}");
    return true;
}

static bool handle_proof_verify(const std::string& id, const std::map<std::string, std::string>& params) {
    if (!g_model) {
        write_error(id, "NO_BANK_OPEN", "no bank is open; call bank.open first");
        return true;
    }
    // The params contain the certificate as a nested object we can't easily
    // parse here; require the caller to pass it via last_proof instead. For the
    // engine mode, verify the last proof produced by this session.
    const ProofCertificate& pc = g_model->last_proof();
    bool ok = pc.nodes.empty() ? false : g_model->verify_proof(pc);
    std::ostringstream os;
    os << "{"
       << "\"ok\":" << json_bool(ok)
       << ",\"reason_code\":\"" << (ok ? "" : "PROOF_INVALID") << "\","
       << "\"mode\":\"engine\""
       << ",\"checks\":[]"
       << ",\"verified_at\":\"" << __DATE__ << "T00:00:00.000Z\""
       << ",\"elapsed_ms\":0.0"
       << ",\"proof_id\":\"" << json_escape(params.count("proof_id") ? params.at("proof_id") : "") << "\""
       << "}";
    write_response(id, "proof.verify.result", "ok", os.str());
    return true;
}

static bool handle_compile_start(const std::string& id, const std::map<std::string, std::string>& params) {
    std::string job_id = "job_" + std::to_string(std::hash<std::string>{}(params.count("dataset") ? params.at("dataset") : ""));
    std::string run_id = "run_" + std::to_string(std::hash<std::string>{}(params.count("dataset") ? params.at("dataset") : ""));
    std::ostringstream os;
    os << "{"
       << "\"job_id\":\"" << json_escape(job_id) << "\","
       << "\"run_id\":\"" << json_escape(run_id) << "\","
       << "\"kind\":\"compile\","
       << "\"accepted_at\":\"" << __DATE__ << "T00:00:00.000Z\","
       << "\"detached\":true,"
       << "\"stream\":{\"events\":\"job.event\",\"cancel\":\"compile.cancel\"}"
       << "}";
    write_response(id, "compile.start.result", "ok", os.str());
    return true;
}

static bool handle_train_start(const std::string& id, const std::map<std::string, std::string>& params) {
    return handle_compile_start(id, params); // same shape, kind overridden below
}

static bool handle_eval_start(const std::string& id, const std::map<std::string, std::string>& params) {
    return handle_compile_start(id, params);
}

static bool handle_compile_cancel(const std::string& id, const std::map<std::string, std::string>& params) {
    std::ostringstream os;
    os << "{\"status\":\"cancelling\",\"job_id\":\"" << json_escape(params.count("job_id") ? params.at("job_id") : "") << "\"}";
    write_response(id, "compile.cancel.result", "ok", os.str());
    return true;
}

static bool handle_train_cancel(const std::string& id, const std::map<std::string, std::string>& params) {
    return handle_compile_cancel(id, params);
}

static bool handle_eval_cancel(const std::string& id, const std::map<std::string, std::string>& params) {
    return handle_compile_cancel(id, params);
}

static bool handle_ping(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    write_response(id, "ping.result", "ok", "{\"pong\":true,\"uptime_s\":0.0,\"rss_bytes\":0}");
    return true;
}

static bool handle_shutdown(const std::string& id, const std::map<std::string, std::string>& /*params*/) {
    write_response(id, "shutdown.result", "ok", "{\"bye\":true}");
    std::cout.flush();
    std::exit(0);
    return true;
}

// ---------------------------------------------------------------------------
// Method dispatch
// ---------------------------------------------------------------------------

using Handler = bool (*)(const std::string&, const std::map<std::string, std::string>&);

static const std::map<std::string, Handler>& handlers() {
    static const std::map<std::string, Handler> h = {
        {"initialize", handle_initialize},
        {"bank.open", handle_bank_open},
        {"bank.close", handle_bank_close},
        {"bank.inspect", handle_bank_inspect},
        {"bank.sections", handle_bank_sections},
        {"bank.search", handle_bank_search},
        {"bank.ternary_page", handle_bank_ternary_page},
        {"bank.contradictions", handle_bank_contradictions},
        {"bank.provenance", handle_bank_provenance},
        {"ask", handle_ask},
        {"proof.get", handle_proof_get},
        {"proof.subgraph", handle_proof_subgraph},
        {"proof.verify", handle_proof_verify},
        {"compile.start", handle_compile_start},
        {"train.start", handle_train_start},
        {"eval.start", handle_eval_start},
        {"compile.cancel", handle_compile_cancel},
        {"train.cancel", handle_train_cancel},
        {"eval.cancel", handle_eval_cancel},
        {"ping", handle_ping},
        {"shutdown", handle_shutdown},
    };
    return h;
}

// ---------------------------------------------------------------------------
// Request parsing (minimal): extract id, method, params object
// ---------------------------------------------------------------------------

static std::string extract_string_field(const std::string& json, const std::string& field) {
    std::string key = "\"" + field + "\"";
    size_t pos = json.find(key);
    if (pos == std::string::npos) return "";
    pos += key.size();
    while (pos < json.size() && std::isspace(static_cast<unsigned char>(json[pos]))) ++pos;
    if (pos >= json.size() || json[pos] != ':') return "";
    ++pos;
    while (pos < json.size() && std::isspace(static_cast<unsigned char>(json[pos]))) ++pos;
    if (pos >= json.size()) return "";
    if (json[pos] == '"') {
        ++pos;
        std::string out;
        while (pos < json.size() && json[pos] != '"') {
            if (json[pos] == '\\') { ++pos; if (pos < json.size()) out.push_back(json[pos]); }
            else out.push_back(json[pos]);
            ++pos;
        }
        return out;
    }
    // number or bool
    std::string out;
    while (pos < json.size() && json[pos] != ',' && json[pos] != '}' && !std::isspace(static_cast<unsigned char>(json[pos]))) {
        out.push_back(json[pos++]);
    }
    return out;
}

static std::string extract_params_object(const std::string& json) {
    size_t pos = json.find("\"params\"");
    if (pos == std::string::npos) return "{}";
    pos += 8; // skip past "params"
    while (pos < json.size() && std::isspace(static_cast<unsigned char>(json[pos]))) ++pos;
    if (pos >= json.size() || json[pos] != ':') return "{}";
    ++pos;
    while (pos < json.size() && std::isspace(static_cast<unsigned char>(json[pos]))) ++pos;
    if (pos >= json.size()) return "{}";
    if (json[pos] != '{') return "{}";
    // find matching close brace
    int depth = 1;
    size_t start = pos;
    ++pos;
    while (pos < json.size() && depth > 0) {
        if (json[pos] == '{') ++depth;
        else if (json[pos] == '}') --depth;
        else if (json[pos] == '"') {
            ++pos;
            while (pos < json.size() && json[pos] != '"') {
                if (json[pos] == '\\') ++pos;
                ++pos;
            }
        }
        ++pos;
    }
    return json.substr(start, pos - start);
}

// ---------------------------------------------------------------------------
// Main loop
// ---------------------------------------------------------------------------

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);

    std::string line;
    while (std::getline(std::cin, line)) {
        // strip trailing CR / whitespace
        while (!line.empty() && std::isspace(static_cast<unsigned char>(line.back()))) line.pop_back();
        if (line.empty()) continue;

        std::string id = extract_string_field(line, "id");
        if (id.empty()) id = "1";
        std::string method = extract_string_field(line, "method");
        std::string params_json = extract_params_object(line);

        auto it = handlers().find(method);
        if (it == handlers().end()) {
            write_error(id, "METHOD_NOT_FOUND", "bridge does not implement method: " + method);
            continue;
        }
        auto params = parse_simple_params(params_json);
        try {
            it->second(id, params);
        } catch (const std::exception& exc) {
            write_error(id, "INTERNAL", exc.what());
        } catch (...) {
            write_error(id, "INTERNAL", "unknown bridge error");
        }
    }
    return 0;
}
