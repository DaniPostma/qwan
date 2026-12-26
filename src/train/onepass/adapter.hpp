#pragma once

// A12 (Run 3) — Compiled-knowledge adapters and deterministic fast-weight
// container.
//
// KnowledgeAdapter is the A11-style pluggable compile/delivery seam: a
// compiled result is handed to an adapter that materializes a concrete
// artifact (fast-weight blob, runtime adapter payload, or caller callback).
// FastWeightCodec writes a self-describing little-endian blob guarded by
// CRC32C, so equal training inputs produce byte-identical artifacts.

#include "types.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::onepass {

struct AdapterOutput {
    std::string adapter_name;
    std::string media_type;
    std::vector<uint8_t> artifact;
    std::map<std::string, std::string> metadata;
};

class KnowledgeAdapter {
public:
    virtual ~KnowledgeAdapter() = default;

    virtual std::string name() const = 0;

    // Whether this adapter can consume the compiled payload (shape/objective
    // checks). Default accepts everything.
    virtual bool supports(const CompiledKnowledge& knowledge) const {
        (void)knowledge;
        return true;
    }

    // Materializes the compiled knowledge into `out`. Returns false and fills
    // `error` when compilation/delivery fails.
    virtual bool compile(const CompiledKnowledge& knowledge, AdapterOutput& out,
                         std::string* error) = 0;
};

// Serialization codec for CompiledKnowledge ("fast weights").
class FastWeightCodec {
public:
    static constexpr uint8_t kMagic[8] = {'Q', 'W', 'F', 'P', 0, 0, 0, 1};
    static constexpr uint32_t kContainerVersion = 1;

    static bool validate(const CompiledKnowledge& knowledge, std::string* error = nullptr);
    static bool serialize(const CompiledKnowledge& knowledge, std::vector<uint8_t>& out,
                          std::string* error = nullptr);
    static bool deserialize(const std::vector<uint8_t>& bytes, CompiledKnowledge& out,
                            std::string* error = nullptr);
    static bool save_file(const std::string& path, const CompiledKnowledge& knowledge,
                          std::string* error = nullptr);
    static bool load_file(const std::string& path, CompiledKnowledge& out,
                          std::string* error = nullptr);
};

// Adapter that emits the FastWeightCodec artifact.
class FastWeightAdapter : public KnowledgeAdapter {
public:
    std::string name() const override { return "fast-weights"; }
    bool supports(const CompiledKnowledge& knowledge) const override;
    bool compile(const CompiledKnowledge& knowledge, AdapterOutput& out,
                 std::string* error) override;
};

// Adapter that forwards the compiled payload to a caller-supplied callback.
class CallbackAdapter : public KnowledgeAdapter {
public:
    using Callback = std::function<bool(const CompiledKnowledge&, AdapterOutput&, std::string*)>;

    CallbackAdapter(std::string adapter_name, Callback callback);

    std::string name() const override { return name_; }
    bool compile(const CompiledKnowledge& knowledge, AdapterOutput& out,
                 std::string* error) override;

private:
    std::string name_;
    Callback callback_;
};

// Convenience: checks supports(), calls compile(), and stamps adapter_name
// into the output when the adapter did not set one.
bool compile_to_adapter(const CompiledKnowledge& knowledge, KnowledgeAdapter& adapter,
                        AdapterOutput& out, std::string* error = nullptr);

}  // namespace qwan::train::onepass
