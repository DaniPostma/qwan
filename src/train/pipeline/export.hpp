#pragma once

// QWAN Run 3 A33 — deterministic artifact envelopes, retrieval index and
// shipping/export stage.
//
// Built-in exports are self-describing deterministic envelopes carrying
// canonical JSON metadata (or caller supplied payload bytes). Sibling Run 3
// codecs can inject native qbin v3 / adapter / fast-weight bytes through
// ShipHooks or via the Adapt stage payload outputs; the exporter wraps and
// verifies those bytes without needing a compile-time dependency on them.

#include "strategy.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::pipeline {

// ---------------------------------------------------------------------------
// Retrieval index (BM25 over deterministic ASCII-lower tokenization)
// ---------------------------------------------------------------------------

struct IndexDocument {
    std::string id;
    std::string title;
    std::string text;
};

struct IndexPosting {
    uint32_t doc_id = 0;
    uint32_t tf = 0;
};

struct IndexDocInfo {
    std::string id;
    std::string title;
    uint32_t length = 0;  // indexed token count (title + text)
    uint32_t terms = 0;   // unique indexed terms
    uint64_t bytes = 0;   // title + text byte size
};

struct SearchHit {
    uint32_t doc_id = 0;
    std::string id;
    double score = 0.0;
};

class RetrievalIndex {
public:
    bool build(const std::vector<IndexDocument>& documents,
               const RetrievalHyper& hyper = RetrievalHyper{},
               std::string* error = nullptr);

    std::vector<SearchHit> search(const std::string& query,
                                  uint32_t top_k = 0) const;

    std::vector<uint8_t> serialize() const;
    bool deserialize(const std::vector<uint8_t>& bytes,
                     std::string* error = nullptr);

    uint64_t document_count() const { return docs_.size(); }
    uint64_t term_count() const { return postings_.size(); }
    uint64_t total_tokens() const { return total_tokens_; }
    const RetrievalHyper& hyper() const { return hyper_; }
    const std::vector<IndexDocInfo>& documents() const { return docs_; }

private:
    RetrievalHyper hyper_;
    std::vector<IndexDocInfo> docs_;
    std::map<std::string, std::vector<IndexPosting>> postings_;
    uint64_t total_tokens_ = 0;
};

// ---------------------------------------------------------------------------
// Artifact envelope
// ---------------------------------------------------------------------------

enum class ArtifactKind : uint8_t {
    Qbin = 0,
    Adapter = 1,
    Checkpoint = 2,
    RetrievalIndex = 3,
    Manifest = 4,
};

const char* to_string(ArtifactKind kind);
bool parse_artifact_kind(const std::string& text, ArtifactKind* out);

struct DecodedArtifact {
    uint32_t version = 0;
    ArtifactKind kind = ArtifactKind::Qbin;
    std::vector<uint8_t> payload;
    uint32_t payload_crc32c = 0;
};

class ArtifactCodec {
public:
    static constexpr uint32_t kVersion = 1;

    static std::vector<uint8_t> encode(ArtifactKind kind,
                                       const std::vector<uint8_t>& payload);
    static std::vector<uint8_t> encode_text(ArtifactKind kind,
                                            const std::string& payload);
    static bool decode(const std::vector<uint8_t>& bytes,
                       DecodedArtifact* out, std::string* error = nullptr);

    static std::string kind_filename(ArtifactKind kind);
    static std::string envelope_magic();
};

// ---------------------------------------------------------------------------
// Shipping
// ---------------------------------------------------------------------------

struct ShipConfig {
    std::string output_dir;
    bool ship_qbin = true;
    bool ship_adapter = true;
    bool ship_checkpoint = true;
    bool ship_retrieval_index = true;
    bool ship_manifest = true;
    bool include_training_metadata = true;
};

struct ShipInput {
    std::string run_id;
    const StrategyPlan* plan = nullptr;
    const BudgetUsage* usage = nullptr;
    const CorpusStats* corpus = nullptr;
    std::vector<IndexDocument> documents;        // raw document fallback for index
    std::vector<IndexDocument> index_documents;  // preferred chunk/document units
    std::map<std::string, double> metrics;
    std::vector<uint8_t> qbin_payload;
    std::vector<uint8_t> adapter_payload;
    std::vector<uint8_t> checkpoint_payload;
    std::vector<uint8_t> retrieval_index_payload;
    uint64_t step = 0;
    uint64_t epoch = 0;
    std::string checkpoint_id;
};

struct ShipHooks {
    // Each hook receives ShipInput and returns raw payload bytes to be wrapped
    // in the deterministic artifact envelope; empty hook => built-in payload.
    std::function<bool(const ShipInput&, std::vector<uint8_t>*, std::string*)> qbin;
    std::function<bool(const ShipInput&, std::vector<uint8_t>*, std::string*)> adapter;
    std::function<bool(const ShipInput&, std::vector<uint8_t>*, std::string*)> checkpoint;
    std::function<bool(const ShipInput&, std::vector<uint8_t>*, std::string*)> retrieval_index;
};

struct ShippedArtifact {
    std::string name;
    std::string path;
    ArtifactKind kind = ArtifactKind::Qbin;
    uint64_t bytes = 0;            // encoded file size
    uint32_t crc32c = 0;           // CRC32C of encoded file bytes
    uint64_t payload_bytes = 0;    // raw payload size
    uint32_t payload_crc32c = 0;   // CRC32C of raw payload
};

struct ShipResult {
    bool ok = false;
    std::string output_dir;
    std::string manifest_path;
    std::vector<ShippedArtifact> artifacts;
    std::string manifest_json;
};

class Exporter {
public:
    static Error ship(const ShipConfig& config, const ShipInput& input,
                      const ShipHooks& hooks, ShipResult* result);

    static bool load_artifact(const std::string& path, DecodedArtifact* out,
                              std::string* error = nullptr);

    // Deterministic canonical payload builders exposed for tests/tools.
    static std::string build_qbin_metadata(const ShipInput& input);
    static std::string build_adapter_metadata(const ShipInput& input);
    static std::string build_checkpoint_metadata(const ShipInput& input);
    static std::string build_manifest_json(const ShipConfig& config,
                                           const ShipInput& input,
                                           const std::vector<ShippedArtifact>& artifacts);
};

}  // namespace qwan::train::pipeline
