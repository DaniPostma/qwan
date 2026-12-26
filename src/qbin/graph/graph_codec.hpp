#pragma once

#include "attributes.hpp"
#include "graph_ir.hpp"
#include "op_registry.hpp"

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace qbin {
namespace graph {

constexpr uint32_t kGraphSectionMeta = 48;
constexpr uint32_t kGraphSectionNodes = 49;
constexpr uint32_t kGraphSectionEdges = 50;
constexpr uint32_t kGraphSectionAttrs = 51;
constexpr uint32_t kGraphSectionAttrData = 52;

constexpr uint32_t kGraphPayloadVersion = 1;
constexpr uint32_t kGraphFormatVersion = 1;
constexpr uint16_t kGraphBundleVersionMajor = 2;
constexpr uint16_t kGraphBundleVersionMinor = 0;
constexpr size_t kGraphBundleHeaderSize = 192;
constexpr size_t kGraphAttrDataHeaderSize = 128;

// CRC32C (Castagnoli, reflected poly 0x82F63B78) and CRC32 (IEEE, reflected
// poly 0xEDB88320) as specified by qbin v2 section 5.
uint32_t crc32c(ByteSpan data);
uint32_t crc32c(const uint8_t* data, size_t size);
uint32_t crc32_ieee(ByteSpan data);
uint32_t crc32_ieee(const uint8_t* data, size_t size);

struct GraphSectionPayload {
  uint32_t id = 0;
  uint32_t payload_version = kGraphPayloadVersion;
  std::vector<uint8_t> bytes;
  uint32_t crc32c = 0;
  uint32_t crc32 = 0;
};

// Sections are ordered [48 GraphMeta, 49 GraphNodes, 50 GraphEdges,
// 51 GraphAttrs, 52 GraphAttrData].
using EncodedGraphSections = std::array<GraphSectionPayload, 5>;

bool encode_graph_sections(const Graph& graph, const OpRegistry& registry,
                           EncodedGraphSections& out,
                           std::string* error = nullptr);

bool encode_graph_bundle(const Graph& graph, const OpRegistry& registry,
                         std::vector<uint8_t>& out,
                         std::string* error = nullptr);

inline bool encode_graph(const Graph& graph, const OpRegistry& registry,
                         std::vector<uint8_t>& out,
                         std::string* error = nullptr) {
  return encode_graph_bundle(graph, registry, out, error);
}

// On-disk fixed records. They are written little-endian with explicit field
// serialization; these structs document the field order/size and can be used
// as zero-copy descriptors on little-endian hosts.
struct GraphMetaDisk {
  uint32_t format_version;
  uint32_t flags;
  uint32_t node_count;
  uint32_t edge_count;
  uint32_t attr_count;
  uint32_t attr_data_size;
  uint32_t op_count;
  uint32_t subgraph_count;
};
static_assert(sizeof(GraphMetaDisk) == 32, "GraphMeta size");

struct NodeRecordDisk {
  uint32_t id;
  uint32_t op_id;
  uint32_t name_off;
  uint32_t name_len;
  uint32_t input_edge_off;
  uint32_t input_edge_count;
  uint32_t output_off;
  uint32_t output_count;
  uint32_t attr_first;
  uint32_t attr_count;
  uint32_t flags;
  uint32_t reserved0;
  uint32_t reserved1;
  uint32_t reserved2;
};
static_assert(sizeof(NodeRecordDisk) == 56, "GraphNode record size");

struct EdgeRecordDisk {
  uint32_t id;
  uint32_t src_node;
  uint32_t src_port;
  uint32_t dst_node;
  uint32_t dst_port;
  uint32_t flags;
};
static_assert(sizeof(EdgeRecordDisk) == 24, "GraphEdge record size");

struct AttrRecordDisk {
  uint32_t owner_node;
  uint32_t name_off;
  uint32_t name_len;
  uint32_t type;
  uint32_t elem_count;
  uint32_t data_off;
  uint32_t data_len;
  uint32_t flags;
  uint32_t reserved0;
  uint32_t reserved1;
};
static_assert(sizeof(AttrRecordDisk) == 40, "GraphAttr record size");

struct SubgraphRecordDisk {
  uint32_t id;
  uint32_t node;
  uint32_t entry;
  uint32_t flags;
  uint32_t name_off;
  uint32_t name_len;
};
static_assert(sizeof(SubgraphRecordDisk) == 24, "Subgraph record size");

// Zero-copy view over the five graph section payloads (IDs 48..52 in order).
// All subviews point into the caller's bytes; nothing is copied.
struct GraphSectionsView {
  GraphMetaDisk meta{};
  ByteSpan meta_bytes;
  ByteSpan node_bytes;
  ByteSpan edge_bytes;
  ByteSpan attr_bytes;
  ByteSpan attr_data_bytes;

  ByteSpan aux;
  ByteSpan attr_blobs;
  ByteSpan string_offsets;
  ByteSpan string_data;
  ByteSpan op_table;
  ByteSpan subgraph_table;

  uint32_t string_count = 0;
  uint32_t attr_blob_start = 0;
  uint32_t graph_input_offset = 0;
  uint32_t graph_input_count = 0;
  uint32_t graph_output_offset = 0;
  uint32_t graph_output_count = 0;

  uint32_t node_count() const { return meta.node_count; }
  uint32_t edge_count() const { return meta.edge_count; }
  uint32_t attr_count() const { return meta.attr_count; }

  static bool parse(const std::array<ByteSpan, 5>& sections,
                    GraphSectionsView& out, std::string* error = nullptr);

  bool node_record(size_t index, NodeRecordDisk& out) const;
  bool edge_record(size_t index, EdgeRecordDisk& out) const;
  bool attr_record(size_t index, AttrRecordDisk& out) const;
  bool subgraph_count(uint32_t& out) const;
  bool subgraph_record(size_t index, SubgraphRecordDisk& out) const;

  bool string_span(uint32_t off, uint32_t len, ByteSpan& out) const;
  bool string_in_pool(uint32_t off, uint32_t len) const;
  bool node_name(size_t index, ByteSpan& out) const;
  bool attr_raw_span(const AttrRecordDisk& rec, ByteSpan& out) const;
  bool attr_string_span(const AttrRecordDisk& rec, ByteSpan& out) const;

  // Zero-copy typed array views. Only succeed on little-endian hosts when the
  // underlying bytes satisfy alignment and the attribute type matches.
  bool attr_i64_view(size_t attr_index, const int64_t*& data,
                     size_t& count) const;
  bool attr_f64_view(size_t attr_index, const double*& data,
                     size_t& count) const;
};

// Zero-copy view over a self-contained deterministic graph bundle.
struct GraphBundleView {
  ByteSpan raw;
  uint16_t version_major = 0;
  uint16_t version_minor = 0;
  uint32_t flags = 0;
  uint32_t total_size = 0;
  std::array<ByteSpan, 5> sections;
  std::array<uint32_t, 5> section_crc32c{};
  GraphSectionsView parsed;

  static bool parse(ByteSpan input, GraphBundleView& out,
                    std::string* error = nullptr);
  bool validate(std::string* error = nullptr) const;
};

bool decode_graph_sections(const std::array<ByteSpan, 5>& sections,
                           Graph& out_graph, OpRegistry& out_registry,
                           std::string* error = nullptr);

bool decode_graph_bundle(ByteSpan input, Graph& out_graph,
                         OpRegistry& out_registry,
                         std::string* error = nullptr);

inline bool decode_graph(const std::vector<uint8_t>& bytes, Graph& out_graph,
                         OpRegistry& out_registry,
                         std::string* error = nullptr) {
  return decode_graph_bundle(byte_span(bytes.data(), bytes.size()), out_graph,
                             out_registry, error);
}

}  // namespace graph
}  // namespace qbin
