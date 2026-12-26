#pragma once

#include "types.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::distill {

// ---------------------------------------------------------------------------
// Distill-to-qbin pipeline hook
//
// A DistillArtifact captures the distilled student parameters plus the
// distillation configuration, metadata, budget accounting and summary. It is
// serialized deterministically as a QDIS v1 payload (CRC32C protected), then
// handed to a QbinDistillHook. The default hook wraps the payload in a valid
// qbin v2 container using optional extension section 256 (kind 1 Metadata,
// flags BLOB, payload_version 1), so integrators can read it back or replace
// the hook with a compiler-backend emitter that builds full model sections.
// ---------------------------------------------------------------------------

struct DistillArtifact {
    DistillationConfig config;
    std::vector<Parameter> parameters;
    std::map<std::string, std::string> metadata;
    BudgetSnapshot budget;
    DistillSummary summary;
    uint32_t quant_bits = 32;  // 32, 8 or 4 (advisory for downstream emitter)
    std::string teacher_fingerprint;

    bool validate(std::string* error = nullptr) const;
};

constexpr uint32_t kDistillQbinSectionId = 256;

// Deterministic QDIS v1 artifact serialization (does not include gradients).
bool serialize_distill_artifact(const DistillArtifact& artifact,
                                std::vector<uint8_t>& out,
                                std::string* error = nullptr);
bool deserialize_distill_artifact(const std::vector<uint8_t>& bytes,
                                  DistillArtifact& out,
                                  std::string* error = nullptr);

class QbinDistillHook {
public:
    virtual ~QbinDistillHook() = default;
    virtual bool emit(const DistillArtifact& artifact,
                      std::vector<uint8_t>& out, std::string* error) = 0;
};

using QbinDistillCallback =
    std::function<bool(const DistillArtifact&, std::vector<uint8_t>&, std::string*)>;

// Default hook: valid qbin v2 image containing optional extension section 256
// whose payload is the QDIS artifact. Header/footer/directory CRCs follow
// docs/spec/qbin-v2.md; deterministic build flags are set and created_unix=0.
bool emit_distill_qbin_v2(const DistillArtifact& artifact,
                          std::vector<uint8_t>& out,
                          std::string* error = nullptr);

// Parses a qbin image produced by emit_distill_qbin_v2 (or any file holding a
// section 256 QDIS payload) back into an artifact.
bool read_distill_qbin_v2(const std::vector<uint8_t>& qbin,
                          DistillArtifact& out,
                          std::string* error = nullptr);

// Hook that delegates to a user callback (e.g. compiler backend integration).
class CallbackQbinDistillHook : public QbinDistillHook {
public:
    explicit CallbackQbinDistillHook(QbinDistillCallback cb) : cb_(std::move(cb)) {}
    bool emit(const DistillArtifact& artifact, std::vector<uint8_t>& out,
              std::string* error) override;

private:
    QbinDistillCallback cb_;
};

class DistillToQbinPipeline {
public:
    DistillToQbinPipeline() = default;

    void set_hook(QbinDistillHook* hook) { hook_ = hook; }
    void set_callback(QbinDistillCallback cb) { hook_.reset(); callback_ = std::move(cb); }

    bool emit(const DistillArtifact& artifact, std::vector<uint8_t>& out,
              std::string* error = nullptr) const;
    bool emit_to_file(const DistillArtifact& artifact, const std::string& path,
                      std::string* error = nullptr) const;

private:
    QbinDistillHook* hook_ = nullptr;
    QbinDistillCallback callback_;
};

}  // namespace qwan::train::distill
