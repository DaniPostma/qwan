#include "adapter.hpp"

#include "../checksum.hpp"

#include <cmath>
#include <cstddef>
#include <cstring>
#include <exception>
#include <fstream>
#include <iterator>
#include <limits>
#include <utility>

namespace qwan::train::onepass {

namespace {

bool all_finite(const std::vector<float>& v) {
    for (float x : v) {
        if (!std::isfinite(static_cast<double>(x))) return false;
    }
    return true;
}

void append_u8(std::vector<uint8_t>& out, uint8_t v) { out.push_back(v); }

void append_u16(std::vector<uint8_t>& out, uint16_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}

void append_u32(std::vector<uint8_t>& out, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        out.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
    }
}

void append_u64(std::vector<uint8_t>& out, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        out.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
    }
}

void append_f32(std::vector<uint8_t>& out, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    append_u32(out, bits);
}

void append_f64(std::vector<uint8_t>& out, double v) {
    uint64_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    append_u64(out, bits);
}

void append_string(std::vector<uint8_t>& out, const std::string& s) {
    append_u32(out, static_cast<uint32_t>(s.size()));
    out.insert(out.end(), s.begin(), s.end());
}

void append_floats(std::vector<uint8_t>& out, const std::vector<float>& v) {
    append_u32(out, static_cast<uint32_t>(v.size()));
    for (float x : v) {
        append_f32(out, x);
    }
}

class Reader {
public:
    Reader(const uint8_t* data, std::size_t size) : data_(data), size_(size) {}

    bool read_u8(uint8_t& out) {
        if (size_ - pos_ < 1) return false;
        out = data_[pos_++];
        return true;
    }
    bool read_u16(uint16_t& out) {
        if (size_ - pos_ < 2) return false;
        out = static_cast<uint16_t>(data_[pos_]) |
              static_cast<uint16_t>(static_cast<uint16_t>(data_[pos_ + 1]) << 8);
        pos_ += 2;
        return true;
    }
    bool read_u32(uint32_t& out) {
        if (size_ - pos_ < 4) return false;
        out = 0;
        for (int i = 0; i < 4; ++i) {
            out |= static_cast<uint32_t>(data_[pos_ + static_cast<std::size_t>(i)]) << (8 * i);
        }
        pos_ += 4;
        return true;
    }
    bool read_u64(uint64_t& out) {
        if (size_ - pos_ < 8) return false;
        out = 0;
        for (int i = 0; i < 8; ++i) {
            out |= static_cast<uint64_t>(data_[pos_ + static_cast<std::size_t>(i)]) << (8 * i);
        }
        pos_ += 8;
        return true;
    }
    bool read_f32(float& out) {
        uint32_t bits = 0;
        if (!read_u32(bits)) return false;
        std::memcpy(&out, &bits, sizeof(out));
        return true;
    }
    bool read_f64(double& out) {
        uint64_t bits = 0;
        if (!read_u64(bits)) return false;
        std::memcpy(&out, &bits, sizeof(out));
        return true;
    }
    bool read_string(std::string& out, std::size_t max_len = 16u * 1024u * 1024u) {
        uint32_t len = 0;
        if (!read_u32(len)) return false;
        if (static_cast<std::size_t>(len) > max_len) return false;
        if (size_ - pos_ < static_cast<std::size_t>(len)) return false;
        out.assign(reinterpret_cast<const char*>(data_ + pos_), static_cast<std::size_t>(len));
        pos_ += static_cast<std::size_t>(len);
        return true;
    }
    bool read_floats(std::vector<float>& out) {
        uint32_t count = 0;
        if (!read_u32(count)) return false;
        if (static_cast<std::size_t>(count) > (size_ - pos_) / 4) return false;
        if (static_cast<std::size_t>(count) > 100000000u) return false;
        out.resize(static_cast<std::size_t>(count));
        for (uint32_t i = 0; i < count; ++i) {
            if (!read_f32(out[static_cast<std::size_t>(i)])) return false;
        }
        return true;
    }
    std::size_t remaining() const { return size_ - pos_; }
    std::size_t position() const { return pos_; }

private:
    const uint8_t* data_ = nullptr;
    std::size_t size_ = 0;
    std::size_t pos_ = 0;
};

bool read_file_bytes(const std::string& path, std::vector<uint8_t>& out, std::string* error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        if (error) *error = "onepass: cannot open file for reading: " + path;
        return false;
    }
    out.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
    if (in.bad()) {
        if (error) *error = "onepass: failed reading file: " + path;
        return false;
    }
    return true;
}

}  // namespace

bool FastWeightCodec::validate(const CompiledKnowledge& knowledge, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (knowledge.format_version != 1) {
        return fail("onepass: unsupported compiled knowledge format_version");
    }
    if (knowledge.objective != OnePassObjective::NextToken &&
        knowledge.objective != OnePassObjective::MaskedLM &&
        knowledge.objective != OnePassObjective::KnowledgePrediction) {
        return fail("onepass: unknown compiled objective");
    }
    if (knowledge.vocab_size == 0 || knowledge.embedding_dim == 0) {
        return fail("onepass: compiled knowledge vocab_size/embedding_dim must be >= 1");
    }
    const uint64_t v = static_cast<uint64_t>(knowledge.vocab_size);
    const uint64_t d = static_cast<uint64_t>(knowledge.embedding_dim);
    if (v > (std::numeric_limits<uint32_t>::max)() / 16u ||
        d > (std::numeric_limits<uint32_t>::max)() / 16u) {
        return fail("onepass: compiled knowledge dimensions are too large");
    }
    if (static_cast<uint64_t>(knowledge.embed.size()) != v * d) {
        return fail("onepass: compiled embed size mismatch");
    }
    if (static_cast<uint64_t>(knowledge.proj.size()) != d * v) {
        return fail("onepass: compiled proj size mismatch");
    }
    if (static_cast<uint64_t>(knowledge.bias.size()) != v) {
        return fail("onepass: compiled bias size mismatch");
    }
    if (!all_finite(knowledge.embed) || !all_finite(knowledge.proj) ||
        !all_finite(knowledge.bias)) {
        return fail("onepass: compiled knowledge contains non-finite weights");
    }
    if (!std::isfinite(knowledge.loss) || !std::isfinite(knowledge.perplexity) ||
        !std::isfinite(knowledge.keyword_retention) || !std::isfinite(knowledge.accuracy) ||
        !std::isfinite(knowledge.quality_score)) {
        return fail("onepass: compiled knowledge contains non-finite metrics");
    }
    if (error) error->clear();
    return true;
}

bool FastWeightCodec::serialize(const CompiledKnowledge& knowledge, std::vector<uint8_t>& out,
                                std::string* error) {
    if (!validate(knowledge, error)) {
        return false;
    }
    out.clear();
    out.insert(out.end(), kMagic, kMagic + 8);
    append_u32(out, kContainerVersion);
    append_u32(out, knowledge.format_version);
    append_u32(out, static_cast<uint32_t>(knowledge.objective));
    append_u32(out, knowledge.vocab_size);
    append_u32(out, knowledge.embedding_dim);
    append_u32(out, knowledge.context_window);
    append_u8(out, knowledge.early_stopped ? 1u : 0u);
    append_u8(out, knowledge.budget_exhausted ? 1u : 0u);
    append_u16(out, 0);
    append_u64(out, knowledge.seed);
    append_u64(out, knowledge.optimizer_steps);
    append_u64(out, knowledge.tokens_processed);
    append_u64(out, knowledge.documents);
    append_u64(out, knowledge.chunks_trained);
    append_f64(out, knowledge.loss);
    append_f64(out, knowledge.perplexity);
    append_f64(out, knowledge.keyword_retention);
    append_f64(out, knowledge.accuracy);
    append_f64(out, knowledge.quality_score);
    append_string(out, knowledge.stop_reason);
    append_u32(out, static_cast<uint32_t>(knowledge.metadata.size()));
    for (const auto& kv : knowledge.metadata) {
        append_string(out, kv.first);
        append_string(out, kv.second);
    }
    append_floats(out, knowledge.embed);
    append_floats(out, knowledge.proj);
    append_floats(out, knowledge.bias);
    const uint32_t crc = crc32c(out.data(), out.size());
    append_u32(out, crc);
    if (error) error->clear();
    return true;
}

bool FastWeightCodec::deserialize(const std::vector<uint8_t>& bytes, CompiledKnowledge& out,
                                  std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    // Header minimum: magic + version + a few fields + crc.
    if (bytes.size() < 8 + 4 + 4 + 4 + 4 + 4 + 4 + 2 + 2 + 5 * 8 + 5 * 8 + 4 + 4) {
        return fail("onepass: fast-weight blob is truncated");
    }
    if (std::memcmp(bytes.data(), kMagic, 8) != 0) {
        return fail("onepass: fast-weight blob has bad magic");
    }
    const uint32_t stored_crc =
        static_cast<uint32_t>(bytes[bytes.size() - 4]) |
        (static_cast<uint32_t>(bytes[bytes.size() - 3]) << 8) |
        (static_cast<uint32_t>(bytes[bytes.size() - 2]) << 16) |
        (static_cast<uint32_t>(bytes[bytes.size() - 1]) << 24);
    const uint32_t computed = crc32c(bytes.data(), bytes.size() - 4);
    if (stored_crc != computed) {
        return fail("onepass: fast-weight blob checksum mismatch");
    }
    Reader reader(bytes.data() + 8, bytes.size() - 8 - 4);
    uint32_t version = 0;
    if (!reader.read_u32(version) || version != kContainerVersion) {
        return fail("onepass: unsupported fast-weight container version");
    }
    CompiledKnowledge k;
    uint32_t objective = 0;
    uint8_t early = 0;
    uint8_t exhausted = 0;
    uint16_t reserved = 0;
    if (!reader.read_u32(k.format_version) || !reader.read_u32(objective) ||
        !reader.read_u32(k.vocab_size) || !reader.read_u32(k.embedding_dim) ||
        !reader.read_u32(k.context_window) || !reader.read_u8(early) ||
        !reader.read_u8(exhausted) || !reader.read_u16(reserved) ||
        !reader.read_u64(k.seed) || !reader.read_u64(k.optimizer_steps) ||
        !reader.read_u64(k.tokens_processed) || !reader.read_u64(k.documents) ||
        !reader.read_u64(k.chunks_trained) || !reader.read_f64(k.loss) ||
        !reader.read_f64(k.perplexity) || !reader.read_f64(k.keyword_retention) ||
        !reader.read_f64(k.accuracy) || !reader.read_f64(k.quality_score)) {
        return fail("onepass: fast-weight blob header is truncated");
    }
    if (objective > static_cast<uint32_t>(OnePassObjective::KnowledgePrediction)) {
        return fail("onepass: fast-weight blob has unknown objective");
    }
    if (reserved != 0) {
        return fail("onepass: fast-weight blob reserved field is non-zero");
    }
    k.objective = static_cast<OnePassObjective>(objective);
    k.early_stopped = early != 0;
    k.budget_exhausted = exhausted != 0;
    if (!reader.read_string(k.stop_reason)) {
        return fail("onepass: fast-weight blob stop_reason is invalid");
    }
    uint32_t meta_count = 0;
    if (!reader.read_u32(meta_count) || meta_count > 4096) {
        return fail("onepass: fast-weight blob metadata count is invalid");
    }
    for (uint32_t i = 0; i < meta_count; ++i) {
        std::string key;
        std::string value;
        if (!reader.read_string(key) || !reader.read_string(value)) {
            return fail("onepass: fast-weight blob metadata is truncated");
        }
        k.metadata.emplace(std::move(key), std::move(value));
    }
    if (!reader.read_floats(k.embed) || !reader.read_floats(k.proj) ||
        !reader.read_floats(k.bias)) {
        return fail("onepass: fast-weight blob weight payload is truncated");
    }
    if (reader.remaining() != 0) {
        return fail("onepass: fast-weight blob has trailing bytes");
    }
    if (!validate(k, error)) {
        return false;
    }
    out = std::move(k);
    if (error) error->clear();
    return true;
}

bool FastWeightCodec::save_file(const std::string& path, const CompiledKnowledge& knowledge,
                                std::string* error) {
    std::vector<uint8_t> bytes;
    if (!serialize(knowledge, bytes, error)) {
        return false;
    }
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) *error = "onepass: cannot open file for writing: " + path;
        return false;
    }
    out.write(reinterpret_cast<const char*>(bytes.data()),
              static_cast<std::streamsize>(bytes.size()));
    if (!out) {
        if (error) *error = "onepass: failed writing fast-weight file: " + path;
        return false;
    }
    if (error) error->clear();
    return true;
}

bool FastWeightCodec::load_file(const std::string& path, CompiledKnowledge& out,
                                std::string* error) {
    std::vector<uint8_t> bytes;
    if (!read_file_bytes(path, bytes, error)) {
        return false;
    }
    return deserialize(bytes, out, error);
}

bool FastWeightAdapter::supports(const CompiledKnowledge& knowledge) const {
    return FastWeightCodec::validate(knowledge, nullptr);
}

bool FastWeightAdapter::compile(const CompiledKnowledge& knowledge, AdapterOutput& out,
                                std::string* error) {
    if (!FastWeightCodec::serialize(knowledge, out.artifact, error)) {
        return false;
    }
    out.adapter_name = name();
    out.media_type = "application/vnd.qwan.fastweights";
    out.metadata = knowledge.metadata;
    out.metadata["adapter"] = name();
    out.metadata["vocab_size"] = std::to_string(knowledge.vocab_size);
    out.metadata["embedding_dim"] = std::to_string(knowledge.embedding_dim);
    out.metadata["objective"] = std::to_string(static_cast<uint32_t>(knowledge.objective));
    out.metadata["quality_score"] = std::to_string(knowledge.quality_score);
    if (error) error->clear();
    return true;
}

CallbackAdapter::CallbackAdapter(std::string adapter_name, Callback callback)
    : name_(std::move(adapter_name)), callback_(std::move(callback)) {}

bool CallbackAdapter::compile(const CompiledKnowledge& knowledge, AdapterOutput& out,
                              std::string* error) {
    if (!callback_) {
        if (error) *error = "onepass: callback adapter has no callback";
        return false;
    }
    try {
        if (!callback_(knowledge, out, error)) {
            if (error && error->empty()) {
                *error = "onepass: callback adapter rejected compiled knowledge";
            }
            return false;
        }
    } catch (const std::exception& ex) {
        if (error) *error = std::string("onepass: callback adapter threw: ") + ex.what();
        return false;
    }
    if (out.adapter_name.empty()) {
        out.adapter_name = name_;
    }
    if (error) error->clear();
    return true;
}

bool compile_to_adapter(const CompiledKnowledge& knowledge, KnowledgeAdapter& adapter,
                        AdapterOutput& out, std::string* error) {
    if (!adapter.supports(knowledge)) {
        if (error) *error = "onepass: adapter '" + adapter.name() + "' does not support payload";
        return false;
    }
    out = AdapterOutput{};
    if (!adapter.compile(knowledge, out, error)) {
        return false;
    }
    if (out.adapter_name.empty()) {
        out.adapter_name = adapter.name();
    }
    if (error) error->clear();
    return true;
}

}  // namespace qwan::train::onepass
