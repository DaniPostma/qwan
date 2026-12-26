#include "trace.hpp"
#include "formatter.hpp"

#include <cstring>
#include <sstream>

namespace qwan::reasoning::cot {

const char* trace_stop_reason_name(StopReason reason) {
    return stop_reason_name(reason);
}

void TraceRecord::add_event(uint64_t tick, std::string kind, uint32_t step_id,
                            std::string detail) {
    TraceEvent ev;
    ev.tick = tick;
    ev.kind = std::move(kind);
    ev.step_id = step_id;
    ev.detail = std::move(detail);
    events.push_back(std::move(ev));
}

std::string TraceRecord::finalize_id() {
    if (!trace_id.empty()) {
        return trace_id;
    }
    std::ostringstream os;
    os << request_id << '|' << model_id << '|' << mode_name(mode) << '|' << seed << '|'
       << static_cast<uint32_t>(stop_reason) << '|' << prompt_digest << '|'
       << compressed.digest << '|' << answer;
    auto d = digest128(os.str());
    trace_id = hex_u64_pair(d.first, d.second);
    return trace_id;
}

std::size_t TraceRecord::estimated_bytes() const {
    std::size_t bytes = 256 + answer.size() + summary.size() + public_output.size() +
                        prompt.size() + compressed.summary.size() +
                        compressed.final_answer.size();
    for (const ThoughtStep& step : thought.steps) {
        bytes += 128 + step.title.size() + step.content.size() + step.tool_name.size() +
                 step.tags.size();
    }
    for (const CompressedStep& step : compressed.steps) {
        bytes += 64 + step.title.size() + step.excerpt.size();
    }
    for (const TraceEvent& ev : events) {
        bytes += 32 + ev.kind.size() + ev.detail.size();
    }
    for (const auto& kv : metadata) {
        bytes += 16 + kv.first.size() + kv.second.size();
    }
    return bytes;
}

std::string TraceRecord::to_json() const {
    std::ostringstream os;
    os << "{";
    os << "\"format_version\":" << format_version << ",";
    os << "\"trace_id\":\"" << MonologueFormatter::json_escape(trace_id) << "\",";
    os << "\"request_id\":\"" << MonologueFormatter::json_escape(request_id) << "\",";
    os << "\"model_id\":\"" << MonologueFormatter::json_escape(model_id) << "\",";
    os << "\"prompt_digest\":\"" << MonologueFormatter::json_escape(prompt_digest) << "\",";
    os << "\"mode\":\"" << mode_name(mode) << "\",";
    os << "\"style\":\"" << reasoning_style_name(style) << "\",";
    os << "\"verbosity\":\"" << verbosity_name(verbosity) << "\",";
    os << "\"seed\":" << seed << ",";
    os << "\"stop_reason\":\"" << stop_reason_name(stop_reason) << "\",";
    os << "\"elapsed_ms\":" << elapsed_ms << ",";
    os << "\"steps\":" << steps << ",";
    os << "\"tokens\":" << tokens << ",";
    os << "\"chars\":" << chars << ",";
    os << "\"confidence\":" << confidence << ",";
    os << "\"cache_hit\":" << (cache_hit ? "true" : "false") << ",";
    os << "\"truncated\":" << (truncated ? "true" : "false") << ",";
    os << "\"distilled\":" << (distilled ? "true" : "false") << ",";
    os << "\"verified\":" << (verified ? "true" : "false") << ",";
    os << "\"answer\":\"" << MonologueFormatter::json_escape(answer) << "\",";
    os << "\"summary\":\"" << MonologueFormatter::json_escape(summary) << "\",";
    os << "\"public_output\":\"" << MonologueFormatter::json_escape(public_output) << "\",";
    os << "\"prompt\":\"" << MonologueFormatter::json_escape(prompt) << "\",";
    os << "\"compressed\":" << compressed.to_json() << ",";
    os << "\"thought_steps\":[";
    for (std::size_t i = 0; i < thought.steps.size(); ++i) {
        if (i) os << ",";
        os << thought_step_to_json(thought.steps[i]);
    }
    os << "],";
    os << "\"events\":[";
    for (std::size_t i = 0; i < events.size(); ++i) {
        if (i) os << ",";
        os << "{\"tick\":" << events[i].tick
           << ",\"kind\":\"" << MonologueFormatter::json_escape(events[i].kind) << "\""
           << ",\"step_id\":" << events[i].step_id
           << ",\"detail\":\"" << MonologueFormatter::json_escape(events[i].detail) << "\"}";
    }
    os << "],";
    os << "\"metadata\":{";
    bool first = true;
    for (const auto& kv : metadata) {
        if (!first) os << ",";
        first = false;
        os << "\"" << MonologueFormatter::json_escape(kv.first) << "\":\""
           << MonologueFormatter::json_escape(kv.second) << "\"";
    }
    os << "}}";
    return os.str();
}

std::string TraceRecord::to_text() const {
    std::ostringstream os;
    os << "trace_id: " << trace_id << "\n";
    os << "mode: " << mode_name(mode) << " style: " << reasoning_style_name(style)
       << " seed: " << seed << "\n";
    os << "stop: " << stop_reason_name(stop_reason) << " steps: " << steps
       << " tokens: " << tokens << " elapsed_ms: " << elapsed_ms << "\n";
    os << "confidence: " << confidence << "\n";
    os << "summary: " << summary << "\n";
    os << "answer: " << answer << "\n";
    if (!compressed.summary.empty() && compressed.summary != summary) {
        os << "compressed: " << compressed.summary << "\n";
    }
    return os.str();
}

namespace {

class ByteWriter {
public:
    std::vector<uint8_t> bytes;

    void u8(uint8_t v) { bytes.push_back(v); }
    void u32(uint32_t v) {
        for (int i = 0; i < 4; ++i) bytes.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFF));
    }
    void u64(uint64_t v) {
        for (int i = 0; i < 8; ++i) bytes.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFF));
    }
    void f64(double v) {
        uint64_t bits = 0;
        std::memcpy(&bits, &v, sizeof(bits));
        u64(bits);
    }
    void str(const std::string& s) {
        u32(static_cast<uint32_t>(s.size()));
        bytes.insert(bytes.end(), s.begin(), s.end());
    }
};

class ByteReader {
public:
    ByteReader(const uint8_t* data, std::size_t size) : data_(data), size_(size) {}

    bool ok() const { return ok_; }
    std::size_t remaining() const { return size_ - pos_; }
    uint8_t u8() {
        if (pos_ >= size_) { ok_ = false; return 0; }
        return data_[pos_++];
    }
    uint32_t u32() {
        if (remaining() < 4) { ok_ = false; return 0; }
        uint32_t v = 0;
        for (int i = 0; i < 4; ++i) v |= static_cast<uint32_t>(data_[pos_++]) << (8 * i);
        return v;
    }
    uint64_t u64() {
        if (remaining() < 8) { ok_ = false; return 0; }
        uint64_t v = 0;
        for (int i = 0; i < 8; ++i) v |= static_cast<uint64_t>(data_[pos_++]) << (8 * i);
        return v;
    }
    double f64() {
        uint64_t bits = u64();
        double v = 0.0;
        std::memcpy(&v, &bits, sizeof(v));
        return v;
    }
    std::string str() {
        uint32_t len = u32();
        if (!ok_ || len > remaining()) {
            ok_ = false;
            return std::string();
        }
        std::string s(reinterpret_cast<const char*>(data_ + pos_), len);
        pos_ += len;
        return s;
    }

private:
    const uint8_t* data_ = nullptr;
    std::size_t size_ = 0;
    std::size_t pos_ = 0;
    bool ok_ = true;
};

void write_bool(ByteWriter& w, bool v) { w.u8(v ? 1 : 0); }
bool read_bool(ByteReader& r) { return r.u8() != 0; }

}  // namespace

bool serialize_trace(const TraceRecord& record, std::vector<uint8_t>& out) {
    ByteWriter payload;
    payload.u32(record.format_version);
    payload.str(record.trace_id);
    payload.str(record.request_id);
    payload.str(record.model_id);
    payload.str(record.prompt_digest);
    payload.u32(static_cast<uint32_t>(record.mode));
    payload.u32(static_cast<uint32_t>(record.style));
    payload.u32(static_cast<uint32_t>(record.verbosity));
    payload.u64(record.seed);
    payload.u32(static_cast<uint32_t>(record.stop_reason));
    payload.u64(record.elapsed_ms);
    payload.u32(record.steps);
    payload.u32(record.tokens);
    payload.u32(record.chars);
    payload.f64(record.confidence);
    write_bool(payload, record.cache_hit);
    write_bool(payload, record.truncated);
    write_bool(payload, record.distilled);
    write_bool(payload, record.verified);
    payload.str(record.answer);
    payload.str(record.summary);
    payload.str(record.public_output);
    payload.str(record.prompt);

    payload.str(record.thought.final_answer);
    payload.str(record.thought.mode_name);
    payload.str(record.thought.prompt_digest);
    payload.u32(static_cast<uint32_t>(record.thought.steps.size()));
    for (const ThoughtStep& step : record.thought.steps) {
        payload.u32(step.id);
        payload.u32(step.parent);
        payload.u32(step.branch);
        payload.u32(step.depth);
        payload.u32(step.ordinal);
        payload.u32(static_cast<uint32_t>(step.kind));
        payload.str(step.title);
        payload.str(step.content);
        payload.str(step.tool_name);
        payload.str(step.tags);
        payload.f64(step.confidence);
        payload.u32(step.tokens);
        payload.u32(step.chars);
        payload.u64(step.seed);
        write_bool(payload, step.hidden);
    }
    payload.u32(static_cast<uint32_t>(record.thought.metadata.size()));
    for (const auto& kv : record.thought.metadata) {
        payload.str(kv.first);
        payload.str(kv.second);
    }

    payload.str(record.compressed.digest);
    payload.str(record.compressed.summary);
    payload.str(record.compressed.final_answer);
    payload.str(record.compressed.mode);
    payload.u32(record.compressed.original_steps);
    payload.u32(record.compressed.kept_steps);
    payload.u32(record.compressed.duplicates_merged);
    payload.u32(record.compressed.original_chars);
    payload.u32(record.compressed.compressed_chars);
    payload.u32(record.compressed.compressed_tokens);
    payload.f64(record.compressed.compression_ratio);
    payload.f64(record.compressed.average_confidence);
    payload.f64(record.compressed.best_confidence);
    payload.u32(static_cast<uint32_t>(record.compressed.steps.size()));
    for (const CompressedStep& step : record.compressed.steps) {
        payload.u32(step.source_id);
        payload.u32(step.original_ordinal);
        payload.u32(step.branch);
        payload.u32(static_cast<uint32_t>(step.kind));
        payload.str(step.title);
        payload.str(step.excerpt);
        payload.f64(step.confidence);
        write_bool(payload, step.protected_step);
    }

    payload.u32(static_cast<uint32_t>(record.events.size()));
    for (const TraceEvent& ev : record.events) {
        payload.u64(ev.tick);
        payload.str(ev.kind);
        payload.u32(ev.step_id);
        payload.str(ev.detail);
    }
    payload.u32(static_cast<uint32_t>(record.metadata.size()));
    for (const auto& kv : record.metadata) {
        payload.str(kv.first);
        payload.str(kv.second);
    }

    out.clear();
    out.push_back('Q');
    out.push_back('C');
    out.push_back('O');
    out.push_back('T');
    ByteWriter header;
    header.u32(1);
    header.u32(static_cast<uint32_t>(payload.bytes.size()));
    out.insert(out.end(), header.bytes.begin(), header.bytes.end());
    out.insert(out.end(), payload.bytes.begin(), payload.bytes.end());
    uint64_t checksum = fnv1a64(payload.bytes.data(), payload.bytes.size());
    ByteWriter tail;
    tail.u64(checksum);
    out.insert(out.end(), tail.bytes.begin(), tail.bytes.end());
    return true;
}

bool deserialize_trace(const uint8_t* data, std::size_t size, TraceRecord& out,
                       std::string* error) {
    auto fail = [&](const std::string& message) {
        if (error) *error = message;
        return false;
    };
    if (!data || size < 4 + 8 + 8) {
        return fail("trace truncated");
    }
    if (data[0] != 'Q' || data[1] != 'C' || data[2] != 'O' || data[3] != 'T') {
        return fail("bad trace magic");
    }
    ByteReader header(data + 4, 8);
    uint32_t version = header.u32();
    uint32_t payload_size = header.u32();
    if (!header.ok() || version != 1) {
        return fail("unsupported trace version");
    }
    if (static_cast<std::size_t>(payload_size) + 20 != size) {
        return fail("trace size mismatch");
    }
    const uint8_t* payload = data + 12;
    ByteReader tail(payload + payload_size, 8);
    uint64_t expected = tail.u64();
    uint64_t actual = fnv1a64(payload, payload_size);
    if (expected != actual) {
        return fail("trace checksum mismatch");
    }

    ByteReader r(payload, payload_size);
    TraceRecord rec;
    rec.format_version = r.u32();
    rec.trace_id = r.str();
    rec.request_id = r.str();
    rec.model_id = r.str();
    rec.prompt_digest = r.str();
    rec.mode = static_cast<Mode>(r.u32());
    rec.style = static_cast<ReasoningStyle>(r.u32());
    rec.verbosity = static_cast<Verbosity>(r.u32());
    rec.seed = r.u64();
    rec.stop_reason = static_cast<StopReason>(r.u32());
    rec.elapsed_ms = r.u64();
    rec.steps = r.u32();
    rec.tokens = r.u32();
    rec.chars = r.u32();
    rec.confidence = r.f64();
    rec.cache_hit = read_bool(r);
    rec.truncated = read_bool(r);
    rec.distilled = read_bool(r);
    rec.verified = read_bool(r);
    rec.answer = r.str();
    rec.summary = r.str();
    rec.public_output = r.str();
    rec.prompt = r.str();

    rec.thought.final_answer = r.str();
    rec.thought.mode_name = r.str();
    rec.thought.prompt_digest = r.str();
    uint32_t step_count = r.u32();
    if (!r.ok() || step_count > 1000000) return fail("bad trace step count");
    rec.thought.steps.reserve(step_count);
    for (uint32_t i = 0; i < step_count; ++i) {
        ThoughtStep step;
        step.id = r.u32();
        step.parent = r.u32();
        step.branch = r.u32();
        step.depth = r.u32();
        step.ordinal = r.u32();
        step.kind = static_cast<ThoughtKind>(r.u32());
        step.title = r.str();
        step.content = r.str();
        step.tool_name = r.str();
        step.tags = r.str();
        step.confidence = r.f64();
        step.tokens = r.u32();
        step.chars = r.u32();
        step.seed = r.u64();
        step.hidden = read_bool(r);
        if (!r.ok()) return fail("truncated thought step");
        rec.thought.steps.push_back(std::move(step));
    }
    uint32_t thought_meta = r.u32();
    if (!r.ok() || thought_meta > 100000) return fail("bad thought metadata");
    for (uint32_t i = 0; i < thought_meta; ++i) {
        std::string key = r.str();
        std::string value = r.str();
        if (!r.ok()) return fail("truncated thought metadata");
        rec.thought.metadata[std::move(key)] = std::move(value);
    }

    rec.compressed.digest = r.str();
    rec.compressed.summary = r.str();
    rec.compressed.final_answer = r.str();
    rec.compressed.mode = r.str();
    rec.compressed.original_steps = r.u32();
    rec.compressed.kept_steps = r.u32();
    rec.compressed.duplicates_merged = r.u32();
    rec.compressed.original_chars = r.u32();
    rec.compressed.compressed_chars = r.u32();
    rec.compressed.compressed_tokens = r.u32();
    rec.compressed.compression_ratio = r.f64();
    rec.compressed.average_confidence = r.f64();
    rec.compressed.best_confidence = r.f64();
    uint32_t compressed_count = r.u32();
    if (!r.ok() || compressed_count > 1000000) return fail("bad compressed count");
    rec.compressed.steps.reserve(compressed_count);
    for (uint32_t i = 0; i < compressed_count; ++i) {
        CompressedStep step;
        step.source_id = r.u32();
        step.original_ordinal = r.u32();
        step.branch = r.u32();
        step.kind = static_cast<ThoughtKind>(r.u32());
        step.title = r.str();
        step.excerpt = r.str();
        step.confidence = r.f64();
        step.protected_step = read_bool(r);
        if (!r.ok()) return fail("truncated compressed step");
        rec.compressed.steps.push_back(std::move(step));
    }

    uint32_t event_count = r.u32();
    if (!r.ok() || event_count > 1000000) return fail("bad trace event count");
    rec.events.reserve(event_count);
    for (uint32_t i = 0; i < event_count; ++i) {
        TraceEvent ev;
        ev.tick = r.u64();
        ev.kind = r.str();
        ev.step_id = r.u32();
        ev.detail = r.str();
        if (!r.ok()) return fail("truncated trace event");
        rec.events.push_back(std::move(ev));
    }
    uint32_t meta_count = r.u32();
    if (!r.ok() || meta_count > 100000) return fail("bad trace metadata count");
    for (uint32_t i = 0; i < meta_count; ++i) {
        std::string key = r.str();
        std::string value = r.str();
        if (!r.ok()) return fail("truncated trace metadata");
        rec.metadata[std::move(key)] = std::move(value);
    }
    if (!r.ok() || r.remaining() != 0) {
        return fail("trailing trace bytes");
    }
    out = std::move(rec);
    return true;
}

bool deserialize_trace(const std::vector<uint8_t>& bytes, TraceRecord& out,
                       std::string* error) {
    return deserialize_trace(bytes.data(), bytes.size(), out, error);
}

}  // namespace qwan::reasoning::cot
