// QWAN Binary v3 (qbin) serialization for the hybrid ingestion index.
//
// Standard sections 2 (Strings), 5 (SectionGraph) and 64..70 (v2 index
// layouts, payload_version 1) make the lexical document index readable by
// qbin-v3 consumers. Optional experimental extension sections 256..261
// (kind 19) carry chunk records, embeddings, metadata and the hybrid manifest
// needed for exact HybridIndex snapshots. All operations are deterministic
// and report errors through Status; no exceptions are thrown to callers.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "common.hpp"
#include "hybrid_index.hpp"

namespace qwan::ingest {

struct SectionBlob {
    uint32_t id = 0;
    uint16_t kind = 0;
    uint16_t flags = 0;
    uint64_t count = 0;
    uint32_t payload_version = 1;
    uint32_t alignment = 64;
    std::vector<uint8_t> payload;
};

struct HybridManifest {
    uint32_t format_version = kFormatVersion;
    uint32_t embedding_dimension = 0;
    uint32_t encoder_kind = 0;
    uint64_t encoder_seed = 0;
    float k1 = 0.0f;
    float b = 0.0f;
    float lexical_weight = 0.0f;
    float neural_weight = 0.0f;
    uint32_t fusion_mode = 0;
    uint32_t rrf_k = 0;
    uint32_t chunk_max_chars = 0;
    uint32_t chunk_overlap_chars = 0;
    AnalyzerConfig analyzer;
    uint32_t posting_block_size = 0;

    uint64_t max_documents = 0;
    uint64_t max_chunks = 0;
    uint64_t max_tokens = 0;
    uint64_t max_index_bytes = 0;

    uint64_t generation = 0;
    uint64_t state_hash = 0;
    uint32_t doc_count = 0;
    uint32_t chunk_count = 0;
    uint32_t term_count = 0;
    uint32_t posting_count = 0;

    uint32_t chunk_table_crc32c = 0;
    uint32_t embedding_header_crc32c = 0;
    uint32_t doc_meta_table_crc32c = 0;
    uint32_t doc_meta_data_crc32c = 0;
};

class QbinCodec {
   public:
    // Converts a HybridIndex into a canonical, qbin-v3-compatible bundle.
    static Status hybrid_index_to_sections(const HybridIndex& index,
                                           std::vector<SectionBlob>& out_sections);

    // Validates a bundle and reconstructs a HybridIndex. The manifest state
    // hash must match the restored index exactly.
    static Status hybrid_index_from_sections(const std::vector<SectionBlob>& sections,
                                             HybridIndex& out_index);

    // qbin v3 container helpers. encode validates the section graph and
    // container invariants before emitting bytes; decode verifies header,
    // footer, directory, checksums, padding, string pool and section graph.
    static Status encode_qbin_v3_bytes(const std::vector<SectionBlob>& sections,
                                       std::vector<uint8_t>& out_bytes);
    static Status decode_qbin_v3_bytes(const std::vector<uint8_t>& bytes,
                                       std::vector<SectionBlob>& out_sections);

    // Atomic file save (sibling temporary file + rename).
    static Status write_qbin_v3_file(const std::string& path,
                                     const std::vector<SectionBlob>& sections);
    static Status read_qbin_v3_file(const std::string& path,
                                    std::vector<SectionBlob>& out_sections);

    static Status export_sections(const HybridIndex& index,
                                  std::vector<SectionBlob>& out_sections);
    static Status import_sections(const std::vector<SectionBlob>& sections,
                                  HybridIndex& out_index);

    static Status save_snapshot(const HybridIndex& index, const std::string& path);
    static Status load_snapshot(const std::string& path, HybridIndex& out_index);
    static Status save_snapshot_bytes(const HybridIndex& index,
                                      std::vector<uint8_t>& out_bytes);
    static Status load_snapshot_bytes(const std::vector<uint8_t>& bytes,
                                      HybridIndex& out_index);

    static Status parse_manifest(const SectionBlob& manifest_section,
                                 HybridManifest& out_manifest);
    static uint16_t expected_kind(uint32_t section_id) noexcept;
    static uint64_t feature_bits_for_sections(const std::vector<SectionBlob>& sections) noexcept;
};

}  // namespace qwan::ingest
