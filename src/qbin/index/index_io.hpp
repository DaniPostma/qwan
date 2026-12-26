// QWAN Qbin v2 index layer — self-contained index section serialization.
//
// serialize_index() emits one self-contained little-endian payload intended for
// the qbin Index section group (IDs 64..70, kind 6). The payload contains its
// own 128-byte header, embedded magic/version, payload CRC32C, header CRC32C,
// sub-table CRC32C and per-document/per-posting-block checksums, so it can also
// be stored/transported as a single opaque section blob.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "inverted_index.hpp"
#include "types.hpp"

namespace qbin {
namespace index {

// Read-only view over a qbin Index section payload (mapping or buffer).
struct QbinIndexView {
    const uint8_t* data = nullptr;
    size_t size = 0;
};

// Serializes the index. Throws IndexException on internal inconsistency.
std::vector<uint8_t> serialize_index(const InvertedIndex& index);

// Non-throwing serializer: returns false and fills err on failure.
bool serialize_index(const InvertedIndex& index, std::vector<uint8_t>& out, IndexError* err);

// Parses and fully validates a serialized index payload. Throws IndexException
// on malformed input or checksum mismatch.
InvertedIndex load_index_from_bytes(const uint8_t* data, size_t size);
InvertedIndex load_index_from_bytes(const std::vector<uint8_t>& bytes);
InvertedIndex load_index_from_file(const std::string& path);
InvertedIndex load_from_qbin_view(QbinIndexView view);

// Non-throwing variants: return false and fill err on failure.
bool load_index_from_bytes(const uint8_t* data, size_t size, InvertedIndex& out,
                           IndexError* err);
bool load_from_qbin_view(QbinIndexView view, InvertedIndex& out, IndexError* err);

// Validates structure and checksums without retaining the index.
bool validate_index_bytes(const uint8_t* data, size_t size, IndexError* err = nullptr);

// Convenience: builds an index from raw documents and serializes it in one go.
std::vector<uint8_t> build_index_bytes_from_raw(const std::vector<Document>& documents,
                                                AnalyzerConfig cfg = {});

}  // namespace index
}  // namespace qbin
