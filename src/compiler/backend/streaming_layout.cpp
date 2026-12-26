#include "streaming_layout.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <map>
#include <set>
#include <string>
#include <tuple>
#include <utility>

#include "checksum.hpp"
#include "graph_serializer.hpp"

namespace qwan {
namespace compiler {
namespace backend {

namespace {

constexpr std::uint64_t kDefaultBytesPerSec = 25000000000ull;

bool align64Range(std::uint64_t value, std::uint64_t& out) {
    return alignUpChecked(value, kQbinV3MinAlignment, out);
}

bool multipleOf64(std::uint32_t v) { return v == 0 || (v % 64u) == 0; }

struct Range {
    std::uint64_t start = 0;
    std::uint64_t end = 0;
};

bool rangesOverlap(const Range& a, const Range& b) {
    return a.start < b.end && b.start < a.end;
}

void appendStreamEntry(std::vector<std::uint8_t>& p, const V3StreamEntry& e,
                       std::uint32_t header_queue_depth) {
    detail::appendU64(p, e.stream_order);
    detail::appendU32(p, e.tensor_id);
    detail::appendU32(p, e.priority);
    detail::appendU32(p, e.chunk_bytes);
    detail::appendU32(p, e.queue_depth == 0 ? header_queue_depth : e.queue_depth);
    detail::appendU32(p, e.layer_id);
    detail::appendU32(p, e.expert_id);
    detail::appendU32(p, e.flags);
    detail::appendU32(p, 0);
    detail::appendU64(p, e.estimated_bytes);
    detail::appendU32(p, e.bandwidth_class);
    detail::appendU32(p, 0);
    detail::appendU64(p, e.data_offset);
    detail::appendU64(p, e.data_size);
    detail::appendU32(p, e.min_chunk_bytes);
    detail::appendU32(p, e.max_chunk_bytes);
    detail::appendU64(p, 0);
    detail::appendU64(p, 0);
}

bool validateStreamFlags(std::uint32_t flags) {
    return (flags & ~0x7Fu) == 0;
}

} // namespace

bool emitV3StreamingPlan(const std::vector<PlacedV3Tensor>& tensors,
                         const std::vector<V3StreamEntry>& explicit_entries,
                         const V3StreamingConfig& config,
                         bool synthesize,
                         Diagnostics& diagnostics,
                         StreamingEmissionOutput& out) {
    out = StreamingEmissionOutput();
    if (explicit_entries.empty() && !synthesize) return true;
    if ((config.flags & ~0x0Fu) != 0) {
        diagnostics.error("bad_streaming_plan",
                          "StreamingPlan reserved flags set", 152);
        return false;
    }
    std::vector<V3StreamEntry> entries = explicit_entries;
    if (entries.empty()) {
        // Synthesize one entry per tensor that has resident bytes in a
        // tensor data section.
        std::vector<const PlacedV3Tensor*> ordered;
        for (const PlacedV3Tensor& t : tensors) {
            if (t.data_size == 0 || t.data_section == 0) continue;
            ordered.push_back(&t);
        }
        std::sort(ordered.begin(), ordered.end(),
                  [](const PlacedV3Tensor* a, const PlacedV3Tensor* b) {
                      if (a->prefetch_priority != b->prefetch_priority)
                          return a->prefetch_priority < b->prefetch_priority;
                      const std::uint64_t ao = a->stream_order == UINT64_MAX
                                                   ? a->tensor_id
                                                   : a->stream_order;
                      const std::uint64_t bo = b->stream_order == UINT64_MAX
                                                   ? b->tensor_id
                                                   : b->stream_order;
                      if (ao != bo) return ao < bo;
                      return a->tensor_id < b->tensor_id;
                  });
        std::uint64_t order = 0;
        for (const PlacedV3Tensor* t : ordered) {
            V3StreamEntry e;
            e.stream_order = order++;
            e.tensor_id = t->tensor_id;
            e.priority = t->prefetch_priority;
            e.chunk_bytes = 0;
            e.queue_depth = 0;
            e.layer_id = t->moe_layer_id;
            e.expert_id = t->expert_id;
            e.flags = 0;
            e.estimated_bytes = t->data_size;
            e.bandwidth_class = t->bandwidth_class;
            e.data_offset = 0;
            e.data_size = 0;
            e.min_chunk_bytes = t->min_chunk_bytes;
            e.max_chunk_bytes = t->max_chunk_bytes;
            entries.push_back(e);
        }
        if (entries.empty()) {
            // Empty plan is valid only when there are no streamed tensors;
            // still omit the section when not requested.
            return true;
        }
    }

    // Validate and canonicalize explicit entries.
    std::set<std::uint64_t> orders;
    for (V3StreamEntry& e : entries) {
        if (e.tensor_id >= tensors.size()) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry tensor_id out of range", 152);
            return false;
        }
        const PlacedV3Tensor& t = tensors[e.tensor_id];
        if (!validateStreamFlags(e.flags)) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry reserved flags set", 152);
            return false;
        }
        if (e.stream_order == UINT64_MAX) {
            e.stream_order = 0;
        }
        if (!orders.insert(e.stream_order).second) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry stream_order must be unique", 152);
            return false;
        }
        if (!multipleOf64(e.chunk_bytes) ||
            !multipleOf64(e.min_chunk_bytes) ||
            !multipleOf64(e.max_chunk_bytes)) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry chunk sizes must be multiples of 64",
                              152);
            return false;
        }
        const std::uint32_t min_c = e.min_chunk_bytes != 0
            ? e.min_chunk_bytes
            : (t.min_chunk_bytes != 0 ? t.min_chunk_bytes : 65536u);
        const std::uint32_t max_c = e.max_chunk_bytes != 0
            ? e.max_chunk_bytes
            : (t.max_chunk_bytes != 0 ? t.max_chunk_bytes : 4194304u);
        if (min_c < 64u || max_c < min_c || max_c > (1u << 30)) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry effective chunk bounds invalid",
                              152);
            return false;
        }
        const std::uint32_t effective_chunk =
            e.chunk_bytes != 0 ? e.chunk_bytes : min_c;
        if (effective_chunk < min_c || effective_chunk > max_c ||
            effective_chunk > (1u << 30)) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry chunk_bytes outside min/max", 152);
            return false;
        }
        if (e.data_size != 0) {
            if (e.data_offset % 64u != 0 ||
                e.data_offset > t.data_size ||
                e.data_size > t.data_size - e.data_offset) {
                diagnostics.error("bad_streaming_plan",
                                  "StreamEntry partial range invalid", 152);
                return false;
            }
            if (t.data_offset + e.data_offset > kQbinV3MaxSectionSize) {
                diagnostics.error("bad_streaming_plan",
                                  "StreamEntry range overflow", 152);
                return false;
            }
        } else if (e.data_offset != 0) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry whole-tensor entry must use data_offset 0",
                              152);
            return false;
        }
        if (e.queue_depth > 0 && e.queue_depth > (1u << 20)) {
            diagnostics.error("limit_exceeded",
                              "StreamEntry queue_depth too large", 152);
            return false;
        }
        if (e.bandwidth_class > 31) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry bandwidth_class out of range", 152);
            return false;
        }
        if (t.data_section == 0 && t.data_size == 0) {
            diagnostics.error("bad_streaming_plan",
                              "StreamEntry targets tensor with no data", 152);
            return false;
        }
    }

    std::sort(entries.begin(), entries.end(),
              [](const V3StreamEntry& a, const V3StreamEntry& b) {
                  return std::tie(a.priority, a.stream_order, a.tensor_id) <
                         std::tie(b.priority, b.stream_order, b.tensor_id);
              });
    // Partial ranges for the same tensor must be disjoint.
    for (std::size_t i = 0; i < entries.size(); ++i) {
        for (std::size_t j = i + 1; j < entries.size(); ++j) {
            if (entries[i].tensor_id != entries[j].tensor_id) continue;
            const PlacedV3Tensor& t = tensors[entries[i].tensor_id];
            const Range ra{entries[i].data_offset,
                           entries[i].data_size == 0
                               ? t.data_size
                               : entries[i].data_offset + entries[i].data_size};
            const Range rb{entries[j].data_offset,
                           entries[j].data_size == 0
                               ? t.data_size
                               : entries[j].data_offset + entries[j].data_size};
            if (rangesOverlap(ra, rb)) {
                diagnostics.error("bad_streaming_plan",
                                  "StreamEntry ranges overlap for a tensor",
                                  152);
                return false;
            }
        }
    }
    std::set<std::uint32_t> distinct;
    for (const V3StreamEntry& e : entries) distinct.insert(e.tensor_id);

    const std::uint32_t header_queue = config.queue_depth != 0
        ? config.queue_depth : 1u;
    const std::uint32_t max_inflight = config.max_inflight_chunks != 0
        ? config.max_inflight_chunks : header_queue;
    if (header_queue > (1u << 20) || max_inflight > (1u << 20)) {
        diagnostics.error("limit_exceeded",
                          "StreamingPlan queue/inflight count too large", 152);
        return false;
    }
    std::uint64_t max_mem = config.max_memory_bytes;
    if (max_mem == 0) {
        max_mem = 64ull * 1024ull * 1024ull;
    }
    if (max_mem < 64 || max_mem > (1ull << 46)) {
        diagnostics.error("bad_streaming_plan",
                          "StreamingPlan max_memory_bytes out of range", 152);
        return false;
    }
    std::uint64_t largest_chunk = 0;
    std::uint64_t required_first = 0;
    for (const V3StreamEntry& e : entries) {
        const PlacedV3Tensor& t = tensors[e.tensor_id];
        const std::uint32_t min_c = e.min_chunk_bytes != 0
            ? e.min_chunk_bytes
            : (t.min_chunk_bytes != 0 ? t.min_chunk_bytes : 65536u);
        const std::uint32_t max_c = e.max_chunk_bytes != 0
            ? e.max_chunk_bytes
            : (t.max_chunk_bytes != 0 ? t.max_chunk_bytes : 4194304u);
        std::uint32_t chunk = e.chunk_bytes != 0 ? e.chunk_bytes : min_c;
        if (chunk < min_c) chunk = min_c;
        if (chunk > max_c) chunk = max_c;
        if (chunk > largest_chunk) largest_chunk = chunk;
        if ((e.flags & 1u) != 0) {
            const std::uint64_t sz = e.data_size != 0 ? e.data_size : t.data_size;
            if (required_first > UINT64_MAX - sz) {
                diagnostics.error("overflow",
                                  "required_first_token bytes overflow", 152);
                return false;
            }
            required_first += sz;
        }
    }
    if (largest_chunk > max_mem) {
        diagnostics.error("bad_streaming_plan",
                          "StreamingPlan max_memory_bytes smaller than chunk",
                          152);
        return false;
    }
    if (required_first > max_mem) {
        diagnostics.error("bad_streaming_plan",
                          "required_first_token entries exceed max_memory_bytes",
                          152);
        return false;
    }

    std::vector<std::uint8_t> payload;
    payload.reserve(kV3StreamingPlanHeaderSize +
                    entries.size() * kV3StreamEntryRecSize);
    payload.insert(payload.end(), {'Q', 'S', 'P', 'L'});
    detail::appendU16(payload, 1);
    detail::appendU16(payload, config.flags);
    detail::appendU32(payload, static_cast<std::uint32_t>(entries.size()));
    detail::appendU32(payload, static_cast<std::uint32_t>(distinct.size()));
    detail::appendU64(payload, max_mem);
    detail::appendU32(payload, max_inflight);
    detail::appendU32(payload, header_queue);
    detail::appendU32(payload, 0); // plan_crc32c placeholder at offset 32
    detail::appendU32(payload, 0);
    detail::appendU64(payload, 0);
    for (const V3StreamEntry& e : entries) {
        appendStreamEntry(payload, e, header_queue);
    }
    if (payload.size() != kV3StreamingPlanHeaderSize +
                              entries.size() * kV3StreamEntryRecSize) {
        diagnostics.error("internal", "StreamingPlan size mismatch", 152);
        return false;
    }
    const std::uint32_t plan_crc = crc32c(payload.data(), payload.size());
    detail::writeU32(payload, 32, plan_crc);

    out.emitted = true;
    out.payload = std::move(payload);
    out.entry_count = static_cast<std::uint32_t>(entries.size());
    out.tensor_count = static_cast<std::uint32_t>(distinct.size());
    out.max_memory_bytes = max_mem;
    out.max_inflight_chunks = max_inflight;
    out.queue_depth = header_queue;
    out.plan_crc32c = plan_crc;
    return true;
}

bool emitV3BandwidthHints(const std::vector<PlacedV3Tensor>& tensors,
                          const std::vector<V3StreamEntry>& stream_entries,
                          const std::vector<V3BandwidthHint>& explicit_hints,
                          const V3BandwidthConfig& config,
                          bool synthesize,
                          Diagnostics& diagnostics,
                          BandwidthEmissionOutput& out) {
    out = BandwidthEmissionOutput();
    if (explicit_hints.empty() && !synthesize) return true;
    if ((config.flags & ~0x0003u) != 0) {
        diagnostics.error("bad_bandwidth_hints",
                          "BandwidthHeader reserved flags set", 153);
        return false;
    }
    std::vector<V3BandwidthHint> hints = explicit_hints;
    if (hints.empty()) {
        std::set<std::uint32_t> classes;
        for (const PlacedV3Tensor& t : tensors)
            if (t.bandwidth_class >= 1 && t.bandwidth_class <= 31)
                classes.insert(t.bandwidth_class);
        for (const V3StreamEntry& e : stream_entries)
            if (e.bandwidth_class >= 1 && e.bandwidth_class <= 31)
                classes.insert(e.bandwidth_class);
        if (classes.empty()) classes.insert(1);
        for (std::uint32_t c : classes) {
            V3BandwidthHint h;
            h.class_id = c;
            h.flags = (config.host_mem_bytes_per_sec != 0)
                ? 1u : ((config.device_mem_bytes_per_sec != 0) ? 2u : 1u);
            const std::uint64_t base = config.host_mem_bytes_per_sec != 0
                ? config.host_mem_bytes_per_sec
                : (config.device_mem_bytes_per_sec != 0
                       ? config.device_mem_bytes_per_sec
                       : kDefaultBytesPerSec);
            h.bytes_per_sec = base;
            h.latency_ns = 0;
            h.alignment = 64;
            h.read_bytes_per_sec = 0;
            h.write_bytes_per_sec = 0;
            hints.push_back(h);
        }
    }
    std::sort(hints.begin(), hints.end(),
              [](const V3BandwidthHint& a, const V3BandwidthHint& b) {
                  return a.class_id < b.class_id;
              });
    std::set<std::uint32_t> seen;
    for (V3BandwidthHint& h : hints) {
        if (h.class_id < 1 || h.class_id > 31) {
            diagnostics.error("bad_bandwidth_hints",
                              "BandwidthHint class_id must be 1..31", 153);
            return false;
        }
        if (!seen.insert(h.class_id).second) {
            diagnostics.error("bad_bandwidth_hints",
                              "duplicate BandwidthHint class_id", 153);
            return false;
        }
        if ((h.flags & ~0x000Fu) != 0) {
            diagnostics.error("bad_bandwidth_hints",
                              "BandwidthHint reserved flags set", 153);
            return false;
        }
        if (h.bytes_per_sec == 0) h.bytes_per_sec = kDefaultBytesPerSec;
        if (h.alignment != 0 &&
            (!isPowerOfTwo64(h.alignment) ||
             h.alignment < kQbinV3MinAlignment ||
             h.alignment > kQbinV3MaxAlignment)) {
            diagnostics.error("bad_bandwidth_hints",
                              "BandwidthHint alignment invalid", 153);
            return false;
        }
    }
    std::vector<std::uint8_t> payload;
    payload.reserve(kV3BandwidthHeaderSize +
                    hints.size() * kV3BandwidthHintRecSize);
    payload.insert(payload.end(), {'Q', 'B', 'W', 'H'});
    detail::appendU16(payload, 1);
    detail::appendU16(payload, config.flags);
    detail::appendU32(payload, static_cast<std::uint32_t>(hints.size()));
    detail::appendU32(payload, 0);
    detail::appendU64(payload, config.measured_unix);
    detail::appendU64(payload, config.host_mem_bytes_per_sec);
    detail::appendU64(payload, config.device_mem_bytes_per_sec);
    detail::appendU64(payload, 0);
    for (const V3BandwidthHint& h : hints) {
        detail::appendU32(payload, h.class_id);
        detail::appendU32(payload, h.flags);
        detail::appendU64(payload, h.bytes_per_sec);
        detail::appendU32(payload, h.latency_ns);
        detail::appendU32(payload, h.alignment);
        detail::appendU64(payload, h.read_bytes_per_sec);
        detail::appendU64(payload, h.write_bytes_per_sec);
        detail::appendU64(payload, 0);
    }
    if (payload.size() != kV3BandwidthHeaderSize +
                              hints.size() * kV3BandwidthHintRecSize) {
        diagnostics.error("internal", "BandwidthHints size mismatch", 153);
        return false;
    }
    out.emitted = true;
    out.payload = std::move(payload);
    out.hint_count = static_cast<std::uint32_t>(hints.size());
    for (const V3BandwidthHint& h : hints) {
        if (h.class_id <= 31) out.class_present[h.class_id] = true;
    }
    return true;
}

bool emitV3TensorLayout(const std::vector<PlacedV3Tensor>& tensors,
                        const std::vector<std::uint8_t>& tensor_data_payload,
                        const std::vector<V3TensorLayoutChunk>& explicit_chunks,
                        const V3LayoutConfig& config,
                        bool synthesize,
                        Diagnostics& diagnostics,
                        LayoutEmissionOutput& out) {
    out = LayoutEmissionOutput();
    if ((config.flags & ~0x0007u) != 0) {
        diagnostics.error("bad_layout",
                          "TensorLayout reserved flags set", 154);
        return false;
    }
    std::uint32_t storage_section = config.storage_section == 0
        ? kV3SecTensorData : config.storage_section;
    std::vector<V3TensorLayoutChunk> chunks = explicit_chunks;
    const bool synthesized = chunks.empty();
    if (synthesized) {
        if (!synthesize) return true;
        for (const PlacedV3Tensor& t : tensors) {
            if (t.data_size == 0 || t.data_section != storage_section) continue;
            if (t.moe_layer_id != UINT32_MAX || t.expert_id != UINT32_MAX) {
                // layer/expert hints carried through
            }
            const std::uint64_t chunk_size = 1024ull * 1024ull;
            std::uint64_t off = 0;
            std::uint32_t ci = 0;
            while (off < t.data_size) {
                std::uint64_t sz = std::min<std::uint64_t>(
                    chunk_size, t.data_size - off);
                V3TensorLayoutChunk c;
                c.tensor_id = t.tensor_id;
                c.chunk_index = ci++;
                c.layer_id = t.moe_layer_id;
                c.expert_id = t.expert_id;
                c.section_id = storage_section;
                c.data_offset = t.data_offset + off;
                c.data_size = sz;
                c.tensor_offset = off;
                c.flags = (off + sz == t.data_size) ? 1u : 0u;
                if (storage_section == kV3SecTensorData &&
                    c.data_offset <= tensor_data_payload.size() &&
                    sz <= tensor_data_payload.size() - c.data_offset) {
                    c.crc32c = crc32c(tensor_data_payload.data() + c.data_offset,
                                      static_cast<std::size_t>(sz));
                }
                chunks.push_back(c);
                off += sz;
            }
        }
        if (chunks.empty()) return true;
    }
    std::sort(chunks.begin(), chunks.end(),
              [](const V3TensorLayoutChunk& a, const V3TensorLayoutChunk& b) {
                  if (a.tensor_id != b.tensor_id)
                      return a.tensor_id < b.tensor_id;
                  return a.chunk_index < b.chunk_index;
              });
    std::set<std::uint32_t> distinct;
    std::size_t i = 0;
    std::vector<Range> occupied;
    while (i < chunks.size()) {
        const std::uint32_t tid = chunks[i].tensor_id;
        if (tid >= tensors.size()) {
            diagnostics.error("bad_layout", "LayoutChunk tensor_id invalid",
                              154);
            return false;
        }
        const PlacedV3Tensor& t = tensors[tid];
        distinct.insert(tid);
        std::uint64_t expect_tensor_off = 0;
        std::uint32_t expect_index = 0;
        std::size_t j = i;
        const std::uint64_t total_chunks_for_tensor = [&]() {
            std::size_t k = i;
            while (k < chunks.size() && chunks[k].tensor_id == tid) ++k;
            return k - i;
        }();
        while (j < chunks.size() && chunks[j].tensor_id == tid) {
            V3TensorLayoutChunk& c = chunks[j];
            if (c.chunk_index != expect_index++) {
                diagnostics.error("bad_layout",
                                  "LayoutChunk chunk_index not contiguous", 154);
                return false;
            }
            if (c.section_id == 0) c.section_id = storage_section;
            if (c.section_id != storage_section) {
                diagnostics.error("bad_layout",
                                  "LayoutChunk section_id != storage_section",
                                  154);
                return false;
            }
            if (c.data_offset % 64u != 0) {
                diagnostics.error("bad_layout",
                                  "LayoutChunk data_offset not aligned", 154);
                return false;
            }
            if (c.data_size == 0 ||
                c.data_offset > kQbinV3MaxSectionSize ||
                c.data_size > kQbinV3MaxSectionSize - c.data_offset) {
                diagnostics.error("bad_layout",
                                  "LayoutChunk data range invalid", 154);
                return false;
            }
            if (c.tensor_offset != expect_tensor_off) {
                diagnostics.error("bad_layout",
                                  "LayoutChunk tensor_offset not contiguous",
                                  154);
                return false;
            }
            const bool last = (j - i + 1 == total_chunks_for_tensor);
            if (last != ((c.flags & 1u) != 0)) {
                diagnostics.error("bad_layout",
                                  "LayoutChunk last_chunk flag mismatch", 154);
                return false;
            }
            if ((c.flags & ~1u) != 0) {
                diagnostics.error("bad_layout",
                                  "LayoutChunk reserved flags set", 154);
                return false;
            }
            if (c.tensor_offset + c.data_size > t.data_size) {
                diagnostics.error("bad_layout",
                                  "LayoutChunk exceeds tensor data size", 154);
                return false;
            }
            if (storage_section == t.data_section) {
                if ((config.flags & 4u) != 0) {
                    diagnostics.error("bad_layout",
                        "duplicate_payload must be 0 for in-place layout", 154);
                    return false;
                }
                if (c.data_offset != t.data_offset + c.tensor_offset) {
                    diagnostics.error("bad_layout",
                        "in-place layout chunk offset does not match tensor",
                        154);
                    return false;
                }
                if (storage_section == kV3SecTensorData &&
                    c.data_offset <= tensor_data_payload.size() &&
                    c.data_size <= tensor_data_payload.size() - c.data_offset) {
                    const std::uint32_t actual = crc32c(
                        tensor_data_payload.data() + c.data_offset,
                        static_cast<std::size_t>(c.data_size));
                    if (c.crc32c != 0 && c.crc32c != actual) {
                        diagnostics.error("bad_layout",
                                          "LayoutChunk crc32c mismatch", 154);
                        return false;
                    }
                    c.crc32c = actual;
                } else if (c.crc32c == 0) {
                    diagnostics.error("bad_layout",
                                      "LayoutChunk crc32c required", 154);
                    return false;
                }
            } else {
                if ((config.flags & 4u) == 0) {
                    diagnostics.error("bad_layout",
                        "duplicate_payload must be set for copied layout", 154);
                    return false;
                }
                if (c.crc32c == 0) {
                    diagnostics.error("bad_layout",
                        "LayoutChunk crc32c required for copied layout", 154);
                    return false;
                }
            }
            occupied.push_back(Range{c.data_offset,
                                     c.data_offset + c.data_size});
            expect_tensor_off += c.data_size;
            ++j;
        }
        if (expect_tensor_off != t.data_size) {
            diagnostics.error("bad_layout",
                              "LayoutChunk partition does not cover tensor",
                              154);
            return false;
        }
        i = j;
    }
    // Check chunk ranges non-overlapping in storage_section.
    std::sort(occupied.begin(), occupied.end(),
              [](const Range& a, const Range& b) {
                  if (a.start != b.start) return a.start < b.start;
                  return a.end < b.end;
              });
    for (std::size_t k = 1; k < occupied.size(); ++k) {
        if (rangesOverlap(occupied[k - 1], occupied[k])) {
            diagnostics.error("bad_layout",
                              "LayoutChunk storage ranges overlap", 154);
            return false;
        }
    }

    std::vector<std::uint8_t> payload;
    payload.reserve(kV3TensorLayoutHeaderSize +
                    chunks.size() * kV3LayoutChunkRecSize);
    payload.insert(payload.end(), {'Q', 'T', 'L', 'H'});
    detail::appendU16(payload, 1);
    detail::appendU16(payload, config.flags);
    detail::appendU32(payload, static_cast<std::uint32_t>(chunks.size()));
    detail::appendU32(payload, static_cast<std::uint32_t>(distinct.size()));
    detail::appendU32(payload, storage_section);
    detail::appendU32(payload, 0);
    detail::appendU64(payload, 0);
    for (const V3TensorLayoutChunk& c : chunks) {
        detail::appendU32(payload, c.tensor_id);
        detail::appendU32(payload, c.chunk_index);
        detail::appendU32(payload, c.layer_id);
        detail::appendU32(payload, c.expert_id);
        detail::appendU32(payload, c.section_id);
        detail::appendU32(payload, 0);
        detail::appendU64(payload, c.data_offset);
        detail::appendU64(payload, c.data_size);
        detail::appendU64(payload, c.tensor_offset);
        detail::appendU32(payload, c.crc32c);
        detail::appendU32(payload, c.flags);
        detail::appendU64(payload, 0);
    }
    if (payload.size() != kV3TensorLayoutHeaderSize +
                              chunks.size() * kV3LayoutChunkRecSize) {
        diagnostics.error("internal", "TensorLayout size mismatch", 154);
        return false;
    }
    out.emitted = true;
    out.payload = std::move(payload);
    out.chunk_count = static_cast<std::uint32_t>(chunks.size());
    out.tensor_count = static_cast<std::uint32_t>(distinct.size());
    out.storage_section = storage_section;
    return true;
}

V3BandwidthBudget computeV3BandwidthBudget(const V3EmitterModel& model,
                                           const std::vector<PlacedV3Tensor>& placed) {
    V3BandwidthBudget b;
    std::map<std::uint32_t, V3LayerBudget> layer_map;
    std::uint32_t experts_per_layer = model.moe.experts_per_layer;
    std::uint32_t top_k = model.moe.top_k;
    if (experts_per_layer == 0 && !model.moe.layers.empty()) {
        std::uint32_t mx = 0;
        for (const V3MoELayer& l : model.moe.layers)
            if (l.expert_count > mx) mx = l.expert_count;
        experts_per_layer = mx;
    }
    std::uint32_t layer_count = model.has_model_config
        ? model.model_config.num_layers
        : (model.moe.layer_count != 0 ? model.moe.layer_count : 0);
    std::uint64_t kv_heads = model.has_model_config
        ? model.model_config.num_kv_heads : 0;
    std::uint64_t head_dim = model.has_model_config
        ? model.model_config.head_dim : 0;
    // KV cache per generated token at context C is C * 2 * H_kv * D_head *
    // (b_kv/8). The compile-time report uses the f16 KV baseline and C=0
    // (weight-dominated decode); callers can scale kv_bytes_per_token by C.
    b.kv_bytes_per_token = layer_count * 2ull * kv_heads * head_dim * 2ull;
    for (const PlacedV3Tensor& t : placed) {
        std::uint64_t rbytes = (t.data_size + t.scales_size + t.zero_points_size);
        b.total_weight_bytes += rbytes;
        b.total_params += t.elem_count;
        bool active = true;
        if (model.moe.enabled && experts_per_layer > 0 &&
            (t.storage_flags & kV3TensorFlagMoEWeight) != 0) {
            const std::uint32_t k = std::min(top_k, experts_per_layer);
            if ((t.storage_flags & kV3TensorFlagSparseView) == 0) {
                // Scale expert weight bytes by routed top_k fraction; shared
                // experts stay fully active.
                if (t.expert_id != UINT32_MAX && k < experts_per_layer) {
                    rbytes = rbytes * k / experts_per_layer;
                    active = false;
                }
            }
        }
        if (active) b.active_params += t.elem_count;
        b.weight_bytes_per_token += rbytes;
        const std::uint32_t bc = t.bandwidth_class <= 31 ? t.bandwidth_class : 0;
        b.weight_bytes_per_token_by_class[bc] += rbytes;
        b.total_bytes_per_token_by_class[bc] += rbytes;
        if ((t.storage_flags & kV3TensorFlagMoEWeight) != 0 &&
            t.expert_id == UINT32_MAX) {
            b.shared_bytes_per_token += rbytes;
        }
        const std::uint32_t lid = t.moe_layer_id;
        if (lid != UINT32_MAX) {
            V3LayerBudget& lb = layer_map[lid];
            lb.layer_id = lid;
            lb.weight_bytes_per_token += rbytes;
        }
    }
    b.total_bytes_per_token =
        b.weight_bytes_per_token + b.kv_bytes_per_token + b.head_bytes_per_token;
    // Assign KV traffic across layers evenly for per-layer reporting.
    if (layer_count > 0) {
        const std::uint64_t kv_per_layer = b.kv_bytes_per_token / layer_count;
        for (std::uint32_t lid = 0; lid < layer_count; ++lid) {
            V3LayerBudget& lb = layer_map[lid];
            lb.layer_id = lid;
            lb.kv_bytes_per_token = kv_per_layer;
        }
    }
    for (auto& kv : layer_map) {
        V3LayerBudget& lb = kv.second;
        lb.total_bytes_per_token =
            lb.weight_bytes_per_token + lb.kv_bytes_per_token;
        b.layers.push_back(lb);
    }
    std::sort(b.layers.begin(), b.layers.end(),
              [](const V3LayerBudget& a, const V3LayerBudget& b2) {
                  return a.layer_id < b2.layer_id;
              });
    for (int c = 0; c < 32; ++c) {
        // Distribute non-weight traffic to the default class 0 only.
        if (c == 0)
            b.total_bytes_per_token_by_class[c] +=
                b.kv_bytes_per_token + b.head_bytes_per_token;
    }
    return b;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
