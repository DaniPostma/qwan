#include "stream_v3.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace qbin {
namespace tensors {
namespace v3 {

namespace {

bool multiple_of_64(uint64_t v) noexcept { return (v % 64) == 0; }

bool valid_chunk_bound(uint64_t v) noexcept {
    return v >= 64 && v <= kStreamMaxChunkBytes && multiple_of_64(v);
}

V3Status find_descriptor(const std::vector<TensorDescV3>& descriptors,
                         uint32_t tensor_id,
                         const TensorDescV3*& out) {
    for (const auto& d : descriptors) {
        if (d.tensor_id == tensor_id) {
            out = &d;
            return V3Status::ok();
        }
    }
    out = nullptr;
    return V3Status::error("bad_streaming_plan", "stream references unknown tensor_id");
}

uint32_t crc_streaming_payload(const uint8_t* payload, size_t size) noexcept {
    // CRC32C over the payload with plan_crc32c (bytes 32..35) treated as zero.
    if (!payload || size < 4) return crc32c(payload, size);
    const size_t zero_off = 32;
    if (size <= zero_off) return crc32c(payload, size);
    uint32_t crc = crc32c(payload, zero_off);
    const uint8_t zeros[4] = {0, 0, 0, 0};
    crc = crc32c_update(crc, zeros, 4);
    if (size > zero_off + 4)
        crc = crc32c_update(crc, payload + zero_off + 4, size - zero_off - 4);
    return crc;
}

bool stream_tuple_less(uint32_t p1, uint64_t o1, uint32_t t1,
                       uint32_t p2, uint64_t o2, uint32_t t2) noexcept {
    if (p1 != p2) return p1 < p2;
    if (o1 != o2) return o1 < o2;
    return t1 < t2;
}

}  // namespace

// ---------------------------------------------------------------------------
// Section 152 record codecs
// ---------------------------------------------------------------------------

void encode_streaming_plan_header(const StreamingPlanHeaderV3& h, uint8_t* rec) noexcept {
    std::memset(rec, 0, kStreamingPlanHeaderSize);
    wr32(rec + 0, kMagicStreaming);
    wr16(rec + 4, h.version);
    wr16(rec + 6, h.flags);
    wr32(rec + 8, h.entry_count);
    wr32(rec + 12, h.tensor_count);
    wr64(rec + 16, h.max_memory_bytes);
    wr32(rec + 24, h.max_inflight_chunks);
    wr32(rec + 28, h.queue_depth);
    wr32(rec + 32, h.plan_crc32c);
    // 36..39 reserved0, 40..47 reserved1 zero.
}

bool decode_streaming_plan_header(const uint8_t* rec, StreamingPlanHeaderV3& h) noexcept {
    if (!rec) return false;
    if (rd32(rec + 0) != kMagicStreaming) return false;
    if (rd32(rec + 36) != 0 || rd64(rec + 40) != 0) return false;
    h = StreamingPlanHeaderV3();
    h.version = rd16(rec + 4);
    h.flags = rd16(rec + 6);
    h.entry_count = rd32(rec + 8);
    h.tensor_count = rd32(rec + 12);
    h.max_memory_bytes = rd64(rec + 16);
    h.max_inflight_chunks = rd32(rec + 24);
    h.queue_depth = rd32(rec + 28);
    h.plan_crc32c = rd32(rec + 32);
    return true;
}

void encode_stream_entry(const StreamEntryRecV3& e, uint8_t* rec) noexcept {
    std::memset(rec, 0, kStreamEntrySize);
    wr64(rec + 0, e.stream_order);
    wr32(rec + 8, e.tensor_id);
    wr32(rec + 12, e.priority);
    wr32(rec + 16, e.chunk_bytes);
    wr32(rec + 20, e.queue_depth);
    wr32(rec + 24, e.layer_id);
    wr32(rec + 28, e.expert_id);
    wr32(rec + 32, e.flags);
    wr64(rec + 40, e.estimated_bytes);
    wr32(rec + 48, e.bandwidth_class);
    wr64(rec + 56, e.data_offset);
    wr64(rec + 64, e.data_size);
    wr32(rec + 72, e.min_chunk_bytes);
    wr32(rec + 76, e.max_chunk_bytes);
    // 36..39 reserved0, 52..55 reserved1, 80..95 reserved2/3 zero.
}

bool decode_stream_entry(const uint8_t* rec, StreamEntryRecV3& e) noexcept {
    if (!rec) return false;
    if (rd32(rec + 36) != 0 || rd32(rec + 52) != 0 || rd64(rec + 80) != 0 ||
        rd64(rec + 88) != 0)
        return false;
    e = StreamEntryRecV3();
    e.stream_order = rd64(rec + 0);
    e.tensor_id = rd32(rec + 8);
    e.priority = rd32(rec + 12);
    e.chunk_bytes = rd32(rec + 16);
    e.queue_depth = rd32(rec + 20);
    e.layer_id = rd32(rec + 24);
    e.expert_id = rd32(rec + 28);
    e.flags = rd32(rec + 32);
    e.estimated_bytes = rd64(rec + 40);
    e.bandwidth_class = rd32(rec + 48);
    e.data_offset = rd64(rec + 56);
    e.data_size = rd64(rec + 64);
    e.min_chunk_bytes = rd32(rec + 72);
    e.max_chunk_bytes = rd32(rec + 76);
    return true;
}

// ---------------------------------------------------------------------------
// Streaming plan validation / encoding / synthesis
// ---------------------------------------------------------------------------

V3Status resolve_stream_chunk_spec(const TensorDescV3& desc,
                                   const StreamEntryRecV3* entry,
                                   const StreamingPlanHeaderV3& header,
                                   StreamChunkSpecV3& out) {
    if (header.max_inflight_chunks == 0 || header.queue_depth == 0)
        return V3Status::error("bad_streaming_plan", "invalid header queue/inflight depth");
    uint64_t min_b = entry && entry->min_chunk_bytes != 0
                         ? entry->min_chunk_bytes
                         : (desc.min_chunk_bytes != 0 ? desc.min_chunk_bytes
                                                      : kStreamDefaultMinChunk);
    uint64_t max_b = entry && entry->max_chunk_bytes != 0
                         ? entry->max_chunk_bytes
                         : (desc.max_chunk_bytes != 0 ? desc.max_chunk_bytes
                                                      : kStreamDefaultMaxChunk);
    if (!valid_chunk_bound(min_b) || !valid_chunk_bound(max_b) || min_b > max_b)
        return V3Status::error("bad_streaming_plan", "invalid effective chunk bounds");
    uint64_t chunk = 0;
    if (entry && entry->chunk_bytes != 0) {
        chunk = entry->chunk_bytes;
        if (!valid_chunk_bound(chunk) || chunk < min_b || chunk > max_b)
            return V3Status::error("bad_streaming_plan", "chunk_bytes outside min/max bounds");
    } else {
        chunk = desc.min_chunk_bytes != 0 ? desc.min_chunk_bytes : kStreamDefaultMinChunk;
        if (chunk < min_b) chunk = min_b;
        if (chunk > max_b) chunk = max_b;
    }
    if (!valid_chunk_bound(chunk))
        return V3Status::error("bad_streaming_plan", "effective chunk bytes out of range");
    uint64_t q = entry && entry->queue_depth != 0 ? entry->queue_depth : header.queue_depth;
    if (q == 0) return V3Status::error("bad_streaming_plan", "effective queue depth is zero");
    const uint64_t eff_q = std::min<uint64_t>(q, header.max_inflight_chunks);
    if (eff_q == 0 || eff_q > 0xFFFFFFFFull)
        return V3Status::error("bad_streaming_plan", "effective queue depth overflow");
    out.min_chunk_bytes = min_b;
    out.max_chunk_bytes = max_b;
    out.chunk_bytes = chunk;
    out.queue_depth = static_cast<uint32_t>(eff_q);
    return V3Status::ok();
}

V3Status validate_streaming_plan(const StreamingPlanV3& plan,
                                 const std::vector<TensorDescV3>& descriptors,
                                 const uint8_t* payload,
                                 size_t payload_size,
                                 const std::vector<BandwidthHintRecV3>* hints) {
    const StreamingPlanHeaderV3& h = plan.header;
    if (h.version != kStreamingVersion)
        return V3Status::error("unsupported_feature", "unsupported streaming plan version");
    if ((h.flags & ~stream_plan_flag::kKnownMask) != 0)
        return V3Status::error("bad_streaming_plan", "streaming plan flags contain reserved bits");
    if (h.entry_count != plan.entries.size())
        return V3Status::error("bad_streaming_plan", "streaming entry_count mismatch");
    if (h.entry_count > (1u << 24))
        return V3Status::error("limit_exceeded", "streaming entries exceed 2^24");
    if (h.max_memory_bytes < 64 || h.max_memory_bytes > kStreamMaxMemoryBytes)
        return V3Status::error("bad_streaming_plan", "max_memory_bytes out of range");
    if (h.max_inflight_chunks == 0 || h.queue_depth == 0)
        return V3Status::error("bad_streaming_plan", "inflight/queue depth must be > 0");

    uint64_t expected_size = kStreamingPlanHeaderSize;
    if (!checked_mul(plan.entries.size(), kStreamEntrySize, expected_size) ||
        !checked_add(kStreamingPlanHeaderSize, expected_size, expected_size))
        return V3Status::error("overflow", "streaming plan size overflow");
    if (expected_size > (1ull << 46))
        return V3Status::error("limit_exceeded", "streaming plan section exceeds limit");

    if (payload) {
        if (payload_size != expected_size)
            return V3Status::error("bad_streaming_plan", "streaming plan payload size mismatch");
        const uint32_t actual_crc = crc_streaming_payload(payload, payload_size);
        if (actual_crc != h.plan_crc32c)
            return V3Status::error("bad_streaming_plan", "streaming plan CRC32C mismatch");
    }

    if (plan.entries.empty() && h.tensor_count != 0)
        return V3Status::error("bad_streaming_plan", "empty streaming plan tensor_count must be 0");

    std::unordered_set<uint64_t> orders;
    orders.reserve(plan.entries.size() < 1024 ? plan.entries.size() : 1024);
    std::unordered_map<uint32_t, std::vector<std::pair<uint64_t, uint64_t>>> ranges;
    std::unordered_set<uint32_t> covered_tensors;
    uint64_t largest_chunk = 0;
    uint64_t required_initial = 0;
    bool have_prev = false;
    uint32_t prev_priority = 0;
    uint64_t prev_order = 0;
    uint32_t prev_tensor = 0;
    for (size_t i = 0; i < plan.entries.size(); ++i) {
        const StreamEntryRecV3& e = plan.entries[i];
        if ((e.flags & ~stream_entry_flag::kKnownMask) != 0)
            return V3Status::error("bad_streaming_plan", "stream entry flags contain reserved bits");
        if (!orders.insert(e.stream_order).second)
            return V3Status::error("bad_streaming_plan", "duplicate stream_order");
        if (have_prev && !stream_tuple_less(prev_priority, prev_order, prev_tensor,
                                            e.priority, e.stream_order, e.tensor_id))
            return V3Status::error("bad_streaming_plan",
                                   "stream entries not sorted ascending (priority, order, tensor)");
        prev_priority = e.priority;
        prev_order = e.stream_order;
        prev_tensor = e.tensor_id;
        have_prev = true;
        if (e.bandwidth_class > 31)
            return V3Status::error("bad_streaming_plan", "bandwidth_class exceeds 31");
        if (hints && e.bandwidth_class != 0) {
            bool found = false;
            for (const auto& hint : *hints) {
                if (hint.bandwidth_class == e.bandwidth_class) {
                    found = true;
                    break;
                }
            }
            if (!found)
                return V3Status::error("bad_bandwidth_hints",
                                       "stream entry references unknown bandwidth class");
        }
        if (e.min_chunk_bytes != 0 && !valid_chunk_bound(e.min_chunk_bytes))
            return V3Status::error("bad_streaming_plan", "invalid entry min_chunk_bytes");
        if (e.max_chunk_bytes != 0 && !valid_chunk_bound(e.max_chunk_bytes))
            return V3Status::error("bad_streaming_plan", "invalid entry max_chunk_bytes");
        if (e.min_chunk_bytes != 0 && e.max_chunk_bytes != 0 &&
            e.min_chunk_bytes > e.max_chunk_bytes)
            return V3Status::error("bad_streaming_plan", "entry min_chunk_bytes exceeds max");
        if (e.chunk_bytes != 0 && !valid_chunk_bound(e.chunk_bytes))
            return V3Status::error("bad_streaming_plan", "invalid entry chunk_bytes");

        const TensorDescV3* desc = nullptr;
        V3Status st = find_descriptor(descriptors, e.tensor_id, desc);
        if (!st) return st;
        StreamChunkSpecV3 spec;
        st = resolve_stream_chunk_spec(*desc, &e, h, spec);
        if (!st) return st;
        if (spec.chunk_bytes > largest_chunk) largest_chunk = spec.chunk_bytes;

        uint64_t rel_off = 0;
        uint64_t covered = 0;
        if (e.data_size == 0) {
            if (e.data_offset != 0)
                return V3Status::error("bad_streaming_plan",
                                       "whole-tensor stream entry requires data_offset == 0");
            covered = desc->data_size;
        } else {
            if (!multiple_of_64(e.data_offset))
                return V3Status::error("bad_streaming_plan",
                                       "partial stream entry data_offset must be 64-byte aligned");
            if (!checked_add(e.data_offset, e.data_size, rel_off))
                return V3Status::error("overflow", "stream entry range overflow");
            if (rel_off > desc->data_size)
                return V3Status::error("bad_streaming_plan",
                                       "stream entry range exceeds tensor data_size");
            rel_off = e.data_offset;
            covered = e.data_size;
        }
        if (covered == 0)
            return V3Status::error("bad_streaming_plan", "stream entry covers zero bytes");
        if (e.data_size == 0) rel_off = 0;
        uint64_t rel_end = 0;
        if (!checked_add(rel_off, covered, rel_end))
            return V3Status::error("overflow", "stream entry range overflow");
        auto& list = ranges[e.tensor_id];
        for (const auto& r : list) {
            if (rel_off < r.second && r.first < rel_end)
                return V3Status::error("bad_streaming_plan",
                                       "overlapping stream entries for one tensor");
        }
        list.emplace_back(rel_off, rel_end);
        covered_tensors.insert(e.tensor_id);
        if ((e.flags & stream_entry_flag::kRequiredFirstToken) != 0) {
            uint64_t initial = std::min<uint64_t>(spec.chunk_bytes, covered);
            if (!checked_add(required_initial, initial, required_initial))
                return V3Status::error("overflow", "required first-token byte overflow");
        }
    }

    if (covered_tensors.size() != h.tensor_count)
        return V3Status::error("bad_streaming_plan", "tensor_count does not match entries");
    if (h.tensor_count > (1u << 24))
        return V3Status::error("limit_exceeded", "streaming distinct tensors exceed 2^24");
    if (!plan.entries.empty() && h.tensor_count == 0)
        return V3Status::error("bad_streaming_plan", "non-empty plan has zero tensor_count");
    if (largest_chunk > h.max_memory_bytes)
        return V3Status::error("bad_streaming_plan",
                               "max_memory_bytes smaller than largest effective chunk");
    if (required_initial > h.max_memory_bytes)
        return V3Status::error("bad_streaming_plan",
                               "required first-token entries exceed max_memory_bytes");
    return V3Status::ok();
}

V3Status encode_streaming_plan(const StreamingPlanV3& plan,
                               const std::vector<TensorDescV3>& descriptors,
                               std::vector<uint8_t>& payload,
                               bool compute_crc) {
    StreamingPlanV3 p = plan;
    p.header.entry_count = static_cast<uint32_t>(p.entries.size());
    std::unordered_set<uint32_t> distinct;
    for (const auto& e : p.entries) distinct.insert(e.tensor_id);
    p.header.tensor_count = static_cast<uint32_t>(distinct.size());
    p.header.plan_crc32c = 0;
    if (p.entries.size() > (1u << 24))
        return V3Status::error("limit_exceeded", "streaming entries exceed 2^24");
    V3Status st = validate_streaming_plan(p, descriptors);
    if (!st) return st;
    uint64_t total = kStreamingPlanHeaderSize;
    if (!checked_mul(p.entries.size(), kStreamEntrySize, total) ||
        !checked_add(kStreamingPlanHeaderSize, total, total) ||
        total > std::numeric_limits<size_t>::max())
        return V3Status::error("overflow", "streaming plan payload size overflow");
    payload.assign(static_cast<size_t>(total), 0);
    encode_streaming_plan_header(p.header, payload.data());
    uint8_t* table = payload.data() + kStreamingPlanHeaderSize;
    for (size_t i = 0; i < p.entries.size(); ++i)
        encode_stream_entry(p.entries[i], table + i * kStreamEntrySize);
    if (compute_crc) {
        const uint32_t crc = crc_streaming_payload(payload.data(), payload.size());
        wr32(payload.data() + 32, crc);
    }
    return V3Status::ok();
}

V3Status decode_streaming_plan(const uint8_t* payload, size_t size,
                               uint64_t entry_count,
                               const std::vector<TensorDescV3>& descriptors,
                               StreamingPlanV3& plan,
                               const std::vector<BandwidthHintRecV3>* hints,
                               bool verify_crc) {
    plan = StreamingPlanV3();
    if (!payload || size < kStreamingPlanHeaderSize)
        return V3Status::error("bad_streaming_plan", "streaming plan payload truncated");
    uint64_t expected = kStreamingPlanHeaderSize;
    if (!checked_mul(entry_count, kStreamEntrySize, expected) ||
        !checked_add(kStreamingPlanHeaderSize, expected, expected))
        return V3Status::error("overflow", "streaming plan size overflow");
    if (expected != size)
        return V3Status::error("bad_streaming_plan", "streaming plan payload size mismatch");
    StreamingPlanHeaderV3 h;
    if (!decode_streaming_plan_header(payload, h))
        return V3Status::error("bad_streaming_plan", "invalid streaming plan header magic/reserved");
    if (h.entry_count != entry_count)
        return V3Status::error("bad_streaming_plan", "streaming header entry_count mismatch");
    if (h.version != kStreamingVersion)
        return V3Status::error("unsupported_feature", "unsupported streaming plan version");
    plan.header = h;
    plan.entries.reserve(static_cast<size_t>(entry_count));
    for (uint64_t i = 0; i < entry_count; ++i) {
        StreamEntryRecV3 e;
        if (!decode_stream_entry(payload + kStreamingPlanHeaderSize +
                                     static_cast<size_t>(i) * kStreamEntrySize,
                                 e))
            return V3Status::error("bad_streaming_plan", "stream entry reserved fields nonzero");
        plan.entries.push_back(e);
    }
    V3Status st = validate_streaming_plan(plan, descriptors, verify_crc ? payload : nullptr,
                                          verify_crc ? size : 0, hints);
    if (!st) return st;
    return V3Status::ok();
}

V3Status synthesize_streaming_plan(const std::vector<TensorDescV3>& descriptors,
                                  const StreamingSynthesisOptions& options,
                                  StreamingPlanV3& out) {
    out = StreamingPlanV3();
    if (options.max_memory_bytes < 64 ||
        options.max_memory_bytes > kStreamMaxMemoryBytes)
        return V3Status::error("bad_streaming_plan", "synthesis max_memory_bytes out of range");
    if (options.max_inflight_chunks == 0 || options.queue_depth == 0)
        return V3Status::error("bad_streaming_plan", "synthesis queue depth must be > 0");
    if ((options.header_flags & ~stream_plan_flag::kKnownMask) != 0)
        return V3Status::error("bad_streaming_plan", "synthesis flags contain reserved bits");
    out.header.version = kStreamingVersion;
    out.header.flags = options.header_flags;
    out.header.max_memory_bytes = options.max_memory_bytes;
    out.header.max_inflight_chunks = options.max_inflight_chunks;
    out.header.queue_depth = options.queue_depth;
    for (const auto& d : descriptors) {
        if (d.data_size == 0) continue;
        if (d.bandwidth_class > 31)
            return V3Status::error("bad_bandwidth_hints", "descriptor bandwidth_class exceeds 31");
        StreamEntryRecV3 e;
        e.stream_order = d.stream_order;
        e.tensor_id = d.tensor_id;
        e.priority = d.prefetch_priority;
        e.bandwidth_class = d.bandwidth_class;
        e.layer_id = d.moe_layer_id;
        e.expert_id = d.expert_id;
        out.entries.push_back(e);
    }
    std::sort(out.entries.begin(), out.entries.end(),
              [](const StreamEntryRecV3& a, const StreamEntryRecV3& b) {
                  return stream_tuple_less(a.priority, a.stream_order, a.tensor_id,
                                           b.priority, b.stream_order, b.tensor_id);
              });
    out.header.entry_count = static_cast<uint32_t>(out.entries.size());
    out.header.tensor_count = out.header.entry_count;
    // Serialized plan records require unique stream_order; if descriptors use
    // default/duplicate orders, renumber while preserving the sorted order.
    std::unordered_set<uint64_t> seen;
    bool dup = false;
    for (const auto& e : out.entries)
        if (!seen.insert(e.stream_order).second) {
            dup = true;
            break;
        }
    if (dup) {
        for (size_t i = 0; i < out.entries.size(); ++i)
            out.entries[i].stream_order = static_cast<uint64_t>(i);
    }
    out.header.plan_crc32c = 0;
    V3Status st = validate_streaming_plan(out, descriptors);
    if (!st) return st;
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Section 153: BandwidthHints
// ---------------------------------------------------------------------------

void encode_bandwidth_header(const BandwidthHeaderV3& h, uint8_t* rec) noexcept {
    std::memset(rec, 0, kBandwidthHeaderSize);
    wr32(rec + 0, kMagicBandwidth);
    wr16(rec + 4, h.version);
    wr16(rec + 6, h.flags);
    wr32(rec + 8, h.hint_count);
    // 12..15 reserved0 zero.
    wr64(rec + 16, h.measured_unix);
    wr64(rec + 24, h.host_mem_bytes_per_sec);
    wr64(rec + 32, h.device_mem_bytes_per_sec);
    // 40..47 reserved1 zero.
}

bool decode_bandwidth_header(const uint8_t* rec, BandwidthHeaderV3& h) noexcept {
    if (!rec) return false;
    if (rd32(rec + 0) != kMagicBandwidth) return false;
    if (rd32(rec + 12) != 0 || rd64(rec + 40) != 0) return false;
    h = BandwidthHeaderV3();
    h.version = rd16(rec + 4);
    h.flags = rd16(rec + 6);
    h.hint_count = rd32(rec + 8);
    h.measured_unix = rd64(rec + 16);
    h.host_mem_bytes_per_sec = rd64(rec + 24);
    h.device_mem_bytes_per_sec = rd64(rec + 32);
    return true;
}

void encode_bandwidth_hint(const BandwidthHintRecV3& r, uint8_t* rec) noexcept {
    std::memset(rec, 0, kBandwidthHintSize);
    wr32(rec + 0, r.bandwidth_class);
    wr32(rec + 4, r.flags);
    wr64(rec + 8, r.bytes_per_sec);
    wr32(rec + 16, r.latency_ns);
    wr32(rec + 20, r.alignment);
    wr64(rec + 24, r.read_bytes_per_sec);
    wr64(rec + 32, r.write_bytes_per_sec);
    // 40..47 reserved0 zero.
}

bool decode_bandwidth_hint(const uint8_t* rec, BandwidthHintRecV3& r) noexcept {
    if (!rec) return false;
    if (rd64(rec + 40) != 0) return false;
    r = BandwidthHintRecV3();
    r.bandwidth_class = rd32(rec + 0);
    r.flags = rd32(rec + 4);
    r.bytes_per_sec = rd64(rec + 8);
    r.latency_ns = rd32(rec + 16);
    r.alignment = rd32(rec + 20);
    r.read_bytes_per_sec = rd64(rec + 24);
    r.write_bytes_per_sec = rd64(rec + 32);
    return true;
}

V3Status validate_bandwidth_hints(const BandwidthHeaderV3& header,
                                  const std::vector<BandwidthHintRecV3>& hints) {
    if (header.version != kStreamingVersion)
        return V3Status::error("unsupported_feature", "unsupported bandwidth hints version");
    if ((header.flags & ~bandwidth_flag::kHeaderKnownMask) != 0)
        return V3Status::error("bad_bandwidth_hints", "bandwidth header flags reserved bits");
    if (header.hint_count != hints.size())
        return V3Status::error("bad_bandwidth_hints", "bandwidth hint_count mismatch");
    if (hints.size() > 31)
        return V3Status::error("limit_exceeded", "too many bandwidth hint records");
    uint32_t prev_class = 0;
    for (size_t i = 0; i < hints.size(); ++i) {
        const BandwidthHintRecV3& r = hints[i];
        if (r.bandwidth_class == 0 || r.bandwidth_class > 31)
            return V3Status::error("bad_bandwidth_hints", "bandwidth_class must be 1..31");
        if (i > 0 && r.bandwidth_class <= prev_class)
            return V3Status::error("bad_bandwidth_hints",
                                   "bandwidth records not sorted/unique by class");
        prev_class = r.bandwidth_class;
        if ((r.flags & ~bandwidth_flag::kRecordKnownMask) != 0)
            return V3Status::error("bad_bandwidth_hints", "bandwidth record flags reserved bits");
        if (r.bytes_per_sec == 0)
            return V3Status::error("bad_bandwidth_hints", "bytes_per_sec must be > 0");
        if (r.alignment != 0 &&
            (!is_power_of_two(r.alignment) || r.alignment < 64 || r.alignment > kMaxAlignment))
            return V3Status::error("bad_bandwidth_hints", "invalid bandwidth alignment");
    }
    if (header.host_mem_bytes_per_sec > 0xFFFFFFFFFFFFFFFFull)
        return V3Status::error("bad_bandwidth_hints", "host rate overflow");
    return V3Status::ok();
}

V3Status encode_bandwidth_hints(const BandwidthHeaderV3& header,
                                const std::vector<BandwidthHintRecV3>& hints,
                                std::vector<uint8_t>& payload) {
    BandwidthHeaderV3 h = header;
    h.hint_count = static_cast<uint32_t>(hints.size());
    V3Status st = validate_bandwidth_hints(h, hints);
    if (!st) return st;
    uint64_t total = kBandwidthHeaderSize;
    if (!checked_mul(hints.size(), kBandwidthHintSize, total) ||
        !checked_add(kBandwidthHeaderSize, total, total) ||
        total > std::numeric_limits<size_t>::max())
        return V3Status::error("overflow", "bandwidth hints payload size overflow");
    payload.assign(static_cast<size_t>(total), 0);
    encode_bandwidth_header(h, payload.data());
    for (size_t i = 0; i < hints.size(); ++i)
        encode_bandwidth_hint(hints[i], payload.data() + kBandwidthHeaderSize +
                                                   i * kBandwidthHintSize);
    return V3Status::ok();
}

V3Status decode_bandwidth_hints(const uint8_t* payload, size_t size,
                                uint64_t hint_count,
                                BandwidthHeaderV3& header,
                                std::vector<BandwidthHintRecV3>& hints) {
    hints.clear();
    if (!payload || size < kBandwidthHeaderSize)
        return V3Status::error("bad_bandwidth_hints", "bandwidth hints payload truncated");
    if (hint_count > 31)
        return V3Status::error("limit_exceeded", "too many bandwidth hints");
    uint64_t expected = kBandwidthHeaderSize;
    if (!checked_mul(hint_count, kBandwidthHintSize, expected) ||
        !checked_add(kBandwidthHeaderSize, expected, expected))
        return V3Status::error("overflow", "bandwidth hints size overflow");
    if (expected != size)
        return V3Status::error("bad_bandwidth_hints", "bandwidth hints payload size mismatch");
    BandwidthHeaderV3 h;
    if (!decode_bandwidth_header(payload, h))
        return V3Status::error("bad_bandwidth_hints", "bad bandwidth header magic/reserved");
    if (h.version != kStreamingVersion)
        return V3Status::error("unsupported_feature", "unsupported bandwidth hints version");
    if (h.hint_count != hint_count)
        return V3Status::error("bad_bandwidth_hints", "bandwidth header hint_count mismatch");
    hints.reserve(static_cast<size_t>(hint_count));
    for (uint64_t i = 0; i < hint_count; ++i) {
        BandwidthHintRecV3 r;
        if (!decode_bandwidth_hint(payload + kBandwidthHeaderSize +
                                       static_cast<size_t>(i) * kBandwidthHintSize,
                                   r))
            return V3Status::error("bad_bandwidth_hints", "bandwidth record reserved nonzero");
        hints.push_back(r);
    }
    V3Status st = validate_bandwidth_hints(h, hints);
    if (!st) return st;
    header = h;
    return V3Status::ok();
}

bool lookup_bandwidth_class(const std::vector<BandwidthHintRecV3>& hints,
                            uint32_t class_id,
                            BandwidthClassInfoV3& out) noexcept {
    out = BandwidthClassInfoV3();
    if (class_id == 0) {
        out.bandwidth_class = 0;
        return true;
    }
    if (class_id > 31) return false;
    for (const auto& r : hints) {
        if (r.bandwidth_class == class_id) {
            out.bandwidth_class = r.bandwidth_class;
            out.flags = r.flags;
            out.read_bytes_per_sec = r.read_bytes_per_sec != 0 ? r.read_bytes_per_sec
                                                               : r.bytes_per_sec;
            out.write_bytes_per_sec = r.write_bytes_per_sec != 0 ? r.write_bytes_per_sec
                                                                 : r.bytes_per_sec;
            out.latency_ns = r.latency_ns;
            out.alignment = r.alignment;
            return true;
        }
    }
    return false;
}

double bandwidth_transfer_time_ns(uint64_t bytes, uint64_t bytes_per_sec,
                                  uint32_t latency_ns) noexcept {
    if (bytes_per_sec == 0) return 0.0;
    const long double secs = static_cast<long double>(bytes) /
                             static_cast<long double>(bytes_per_sec);
    return static_cast<double>(static_cast<long double>(latency_ns) +
                               secs * 1000000000.0L);
}

// ---------------------------------------------------------------------------
// Section 154: TensorLayout
// ---------------------------------------------------------------------------

void encode_tensor_layout_header(const TensorLayoutHeaderV3& h, uint8_t* rec) noexcept {
    std::memset(rec, 0, kTensorLayoutHeaderSize);
    wr32(rec + 0, kMagicLayout);
    wr16(rec + 4, h.version);
    wr16(rec + 6, h.flags);
    wr32(rec + 8, h.chunk_count);
    wr32(rec + 12, h.tensor_count);
    wr32(rec + 16, h.storage_section);
    // 20..23 reserved0, 24..31 reserved1 zero.
}

bool decode_tensor_layout_header(const uint8_t* rec, TensorLayoutHeaderV3& h) noexcept {
    if (!rec) return false;
    if (rd32(rec + 0) != kMagicLayout) return false;
    if (rd32(rec + 20) != 0 || rd64(rec + 24) != 0) return false;
    h = TensorLayoutHeaderV3();
    h.version = rd16(rec + 4);
    h.flags = rd16(rec + 6);
    h.chunk_count = rd32(rec + 8);
    h.tensor_count = rd32(rec + 12);
    h.storage_section = rd32(rec + 16);
    return true;
}

void encode_layout_chunk(const LayoutChunkRecV3& c, uint8_t* rec) noexcept {
    std::memset(rec, 0, kLayoutChunkSize);
    wr32(rec + 0, c.tensor_id);
    wr32(rec + 4, c.chunk_index);
    wr32(rec + 8, c.layer_id);
    wr32(rec + 12, c.expert_id);
    wr32(rec + 16, c.section_id);
    wr64(rec + 24, c.data_offset);
    wr64(rec + 32, c.data_size);
    wr64(rec + 40, c.tensor_offset);
    wr32(rec + 48, c.crc32c);
    wr32(rec + 52, c.flags);
    // 20..23 reserved0, 56..63 reserved1 zero.
}

bool decode_layout_chunk(const uint8_t* rec, LayoutChunkRecV3& c) noexcept {
    if (!rec) return false;
    if (rd32(rec + 20) != 0 || rd64(rec + 56) != 0) return false;
    c = LayoutChunkRecV3();
    c.tensor_id = rd32(rec + 0);
    c.chunk_index = rd32(rec + 4);
    c.layer_id = rd32(rec + 8);
    c.expert_id = rd32(rec + 12);
    c.section_id = rd32(rec + 16);
    c.data_offset = rd64(rec + 24);
    c.data_size = rd64(rec + 32);
    c.tensor_offset = rd64(rec + 40);
    c.crc32c = rd32(rec + 48);
    c.flags = rd32(rec + 52);
    return true;
}

V3Status validate_tensor_layout(const TensorLayoutHeaderV3& header,
                                const std::vector<LayoutChunkRecV3>& chunks,
                                const std::vector<TensorDescV3>& descriptors,
                                const uint8_t* storage_data,
                                uint64_t storage_size,
                                bool deep_crc) {
    if (header.version != kStreamingVersion)
        return V3Status::error("unsupported_feature", "unsupported tensor layout version");
    if ((header.flags & ~layout_flag::kHeaderKnownMask) != 0)
        return V3Status::error("bad_layout", "layout header flags contain reserved bits");
    if (header.chunk_count != chunks.size())
        return V3Status::error("bad_layout", "layout chunk_count mismatch");
    if (chunks.size() > (1ull << 26))
        return V3Status::error("limit_exceeded", "layout chunks exceed 2^26");
    if (header.storage_section == 0)
        return V3Status::error("bad_layout", "layout storage_section is zero");
    if (storage_size > 0 && !storage_data)
        return V3Status::error("bad_layout", "layout storage bytes unavailable");
    const bool duplicate_flag = (header.flags & layout_flag::kDuplicatePayload) != 0;
    uint64_t total_chunk_bytes = 0;
    for (const auto& c : chunks) {
        if (!checked_add(total_chunk_bytes, c.data_size, total_chunk_bytes))
            return V3Status::error("overflow", "layout total chunk bytes overflow");
    }

    std::unordered_map<uint32_t, std::vector<const LayoutChunkRecV3*>> by_tensor;
    by_tensor.reserve(chunks.size() < 1024 ? chunks.size() : 1024);
    bool have_prev = false;
    uint32_t prev_tid = 0, prev_idx = 0;
    for (size_t i = 0; i < chunks.size(); ++i) {
        const LayoutChunkRecV3& c = chunks[i];
        if ((c.flags & ~layout_flag::kRecordKnownMask) != 0)
            return V3Status::error("bad_layout", "layout chunk flags contain reserved bits");
        if (c.section_id != header.storage_section)
            return V3Status::error("bad_layout", "layout chunk section_id mismatch");
        if (!multiple_of_64(c.data_offset))
            return V3Status::error("bad_layout", "layout chunk data_offset not 64-byte aligned");
        if (c.data_size == 0)
            return V3Status::error("bad_layout", "layout chunk data_size must be > 0");
        if (have_prev && (c.tensor_id < prev_tid ||
                          (c.tensor_id == prev_tid && c.chunk_index <= prev_idx)))
            return V3Status::error("bad_layout", "layout chunks not sorted/unique");
        prev_tid = c.tensor_id;
        prev_idx = c.chunk_index;
        have_prev = true;
        uint64_t end = 0;
        if (!checked_add(c.data_offset, c.data_size, end))
            return V3Status::error("overflow", "layout chunk range overflow");
        if (storage_size > 0 && end > storage_size)
            return V3Status::error("bad_layout", "layout chunk exceeds storage section");
        if (storage_size > 0 && deep_crc) {
            if (crc32c(storage_data + c.data_offset, static_cast<size_t>(c.data_size)) !=
                c.crc32c)
                return V3Status::error("bad_integrity", "layout chunk CRC32C mismatch");
        }
        by_tensor[c.tensor_id].push_back(&c);
    }

    // All layout chunk storage ranges must be non-overlapping.
    std::vector<std::pair<uint64_t, uint64_t>> ranges;
    ranges.reserve(chunks.size());
    for (const auto& c : chunks) {
        uint64_t end = 0;
        if (!checked_add(c.data_offset, c.data_size, end))
            return V3Status::error("overflow", "layout chunk range overflow");
        ranges.emplace_back(c.data_offset, end);
    }
    std::sort(ranges.begin(), ranges.end());
    for (size_t i = 1; i < ranges.size(); ++i) {
        if (ranges[i].first < ranges[i - 1].second)
            return V3Status::error("bad_layout", "layout chunk storage ranges overlap");
    }

    if (by_tensor.size() != header.tensor_count)
        return V3Status::error("bad_layout", "layout tensor_count does not match chunks");
    for (const auto& kv : by_tensor) {
        const TensorDescV3* desc = nullptr;
        V3Status st = find_descriptor(descriptors, kv.first, desc);
        if (!st) return V3Status::error("bad_layout", "layout references unknown tensor");
        if (desc->data_size == 0)
            return V3Status::error("bad_layout", "layout covers tensor with zero data_size");
        const auto& vec = kv.second;
        if (vec.size() > (1u << 24))
            return V3Status::error("limit_exceeded", "layout chunks per tensor exceed 2^24");
        uint64_t expected_off = 0;
        uint64_t sum = 0;
        for (size_t i = 0; i < vec.size(); ++i) {
            const LayoutChunkRecV3& c = *vec[i];
            if (c.chunk_index != i)
                return V3Status::error("bad_layout", "layout chunk_index not contiguous from 0");
            if (c.tensor_offset != expected_off)
                return V3Status::error("bad_layout", "layout tensor_offset not contiguous");
            const bool last = (i + 1 == vec.size());
            const bool has_last = (c.flags & layout_flag::kLastChunk) != 0;
            if (last != has_last)
                return V3Status::error("bad_layout", "layout last_chunk flag mismatch");
            if (!checked_add(expected_off, c.data_size, expected_off) ||
                !checked_add(sum, c.data_size, sum))
                return V3Status::error("overflow", "layout tensor byte sum overflow");
        }
        if (sum != desc->data_size || expected_off != desc->data_size)
            return V3Status::error("bad_layout",
                                   "layout chunks do not partition tensor data_size");
        const bool differs = header.storage_section != desc->data_section;
        if (differs != duplicate_flag)
            return V3Status::error("bad_layout", "layout duplicate_payload flag inconsistent");
        if (!differs) {
            uint64_t t_begin = desc->data_offset;
            uint64_t t_end = 0;
            if (!checked_add(t_begin, desc->data_size, t_end))
                return V3Status::error("overflow", "tensor data range overflow");
            for (const auto* c : vec) {
                uint64_t c_end = 0;
                if (!checked_add(c->data_offset, c->data_size, c_end) ||
                    c->data_offset < t_begin || c_end > t_end)
                    return V3Status::error("bad_layout",
                                           "layout chunk outside in-place tensor range");
            }
        }
    }
    (void)total_chunk_bytes;
    return V3Status::ok();
}

V3Status encode_tensor_layout(const TensorLayoutHeaderV3& header,
                              const std::vector<LayoutChunkRecV3>& chunks,
                              std::vector<uint8_t>& payload) {
    if (header.version != kStreamingVersion)
        return V3Status::error("unsupported_feature", "unsupported tensor layout version");
    if ((header.flags & ~layout_flag::kHeaderKnownMask) != 0)
        return V3Status::error("bad_layout", "layout header flags contain reserved bits");
    if (chunks.size() > (1ull << 26))
        return V3Status::error("limit_exceeded", "layout chunks exceed 2^26");
    uint64_t total = kTensorLayoutHeaderSize;
    if (!checked_mul(chunks.size(), kLayoutChunkSize, total) ||
        !checked_add(kTensorLayoutHeaderSize, total, total) ||
        total > std::numeric_limits<size_t>::max())
        return V3Status::error("overflow", "layout payload size overflow");
    TensorLayoutHeaderV3 h = header;
    h.chunk_count = static_cast<uint32_t>(chunks.size());
    std::unordered_set<uint32_t> distinct;
    for (const auto& c : chunks) distinct.insert(c.tensor_id);
    h.tensor_count = static_cast<uint32_t>(distinct.size());
    payload.assign(static_cast<size_t>(total), 0);
    encode_tensor_layout_header(h, payload.data());
    for (size_t i = 0; i < chunks.size(); ++i)
        encode_layout_chunk(chunks[i], payload.data() + kTensorLayoutHeaderSize +
                                           i * kLayoutChunkSize);
    return V3Status::ok();
}

V3Status decode_tensor_layout(const uint8_t* payload, size_t size,
                              uint64_t chunk_count,
                              TensorLayoutHeaderV3& header,
                              std::vector<LayoutChunkRecV3>& chunks) {
    chunks.clear();
    if (!payload || size < kTensorLayoutHeaderSize)
        return V3Status::error("bad_layout", "tensor layout payload truncated");
    if (chunk_count > (1ull << 26))
        return V3Status::error("limit_exceeded", "layout chunks exceed 2^26");
    uint64_t expected = kTensorLayoutHeaderSize;
    if (!checked_mul(chunk_count, kLayoutChunkSize, expected) ||
        !checked_add(kTensorLayoutHeaderSize, expected, expected))
        return V3Status::error("overflow", "layout size overflow");
    if (expected != size)
        return V3Status::error("bad_layout", "tensor layout payload size mismatch");
    TensorLayoutHeaderV3 h;
    if (!decode_tensor_layout_header(payload, h))
        return V3Status::error("bad_layout", "bad tensor layout header magic/reserved");
    if (h.version != kStreamingVersion)
        return V3Status::error("unsupported_feature", "unsupported tensor layout version");
    if (h.chunk_count != chunk_count)
        return V3Status::error("bad_layout", "tensor layout chunk_count mismatch");
    chunks.reserve(static_cast<size_t>(chunk_count));
    for (uint64_t i = 0; i < chunk_count; ++i) {
        LayoutChunkRecV3 c;
        if (!decode_layout_chunk(payload + kTensorLayoutHeaderSize +
                                     static_cast<size_t>(i) * kLayoutChunkSize,
                                 c))
            return V3Status::error("bad_layout", "layout chunk reserved fields nonzero");
        chunks.push_back(c);
    }
    header = h;
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Bandwidth accounting
// ---------------------------------------------------------------------------

V3Status summarize_stream_bandwidth(const StreamingPlanV3& plan,
                                    const std::vector<TensorDescV3>& descriptors,
                                    const std::vector<BandwidthHintRecV3>& hints,
                                    BandwidthAccountingV3& out) {
    out = BandwidthAccountingV3();
    V3Status st = validate_streaming_plan(plan, descriptors);
    if (!st) return st;
    const StreamingPlanHeaderV3& h = plan.header;
    for (const auto& e : plan.entries) {
        const TensorDescV3* desc = nullptr;
        st = find_descriptor(descriptors, e.tensor_id, desc);
        if (!st) return st;
        StreamChunkSpecV3 spec;
        st = resolve_stream_chunk_spec(*desc, &e, h, spec);
        if (!st) return st;
        const uint64_t covered = e.data_size != 0 ? e.data_size : desc->data_size;
        const uint64_t chunks = covered == 0
                                    ? 0
                                    : covered / spec.chunk_bytes +
                                          ((covered % spec.chunk_bytes) != 0 ? 1 : 0);
        const uint32_t cls = e.bandwidth_class <= 31 ? e.bandwidth_class : 0;
        BandwidthClassAccountingV3& acc = out.classes[cls];
        uint64_t new_bytes = 0;
        if (!checked_add(acc.bytes, covered, new_bytes) ||
            !checked_add(out.total_bytes, covered, out.total_bytes))
            return V3Status::error("overflow", "bandwidth accounting byte overflow");
        acc.bytes = new_bytes;
        acc.chunks += chunks;
        out.total_chunks += chunks;
        BandwidthClassInfoV3 info;
        const bool known = lookup_bandwidth_class(hints, cls, info) &&
                           info.read_bytes_per_sec > 0;
        if (known) {
            acc.rate_known = true;
            const double ns = bandwidth_transfer_time_ns(covered, info.read_bytes_per_sec,
                                                        info.latency_ns);
            const uint64_t ns_u = ns > 0.0 ? static_cast<uint64_t>(ns) : 0;
            acc.transfer_ns += ns_u;
            if (ns_u > out.max_transfer_ns) out.max_transfer_ns = ns_u;
        }
    }
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// StreamingWeightReader
// ---------------------------------------------------------------------------

V3Status StreamingWeightReader::bind(const std::vector<TensorDescV3>& descriptors,
                                     StreamSectionLookup lookup, void* ctx,
                                     const StreamingPlanV3* plan,
                                     const StreamingSynthesisOptions& options) {
    if (!lookup)
        return V3Status::error("bad_streaming_plan", "stream reader requires section lookup");
    descriptors_ = descriptors;
    lookup_ = lookup;
    ctx_ = ctx;
    cursors_.clear();
    active_.clear();
    resident_bytes_ = 0;
    next_token_ = 1;
    next_entry_ = 0;
    finished_ = false;

    if (plan) {
        plan_ = *plan;
        V3Status st = validate_streaming_plan(plan_, descriptors_, nullptr, 0, nullptr);
        if (!st) return st;
    } else {
        V3Status st = synthesize_streaming_plan(descriptors, options, plan_);
        if (!st) return st;
    }
    cursors_.resize(plan_.entries.size());
    for (size_t i = 0; i < plan_.entries.size(); ++i) {
        const StreamEntryRecV3& e = plan_.entries[i];
        const TensorDescV3* desc = nullptr;
        V3Status st = find_descriptor(descriptors_, e.tensor_id, desc);
        if (!st) return st;
        EntryCursor& c = cursors_[i];
        if (e.data_size == 0) {
            c.range_base = desc->data_offset;
            c.range_size = desc->data_size;
        } else {
            uint64_t abs = 0;
            if (!checked_add(desc->data_offset, e.data_offset, abs))
                return V3Status::error("overflow", "stream entry range overflow");
            c.range_base = abs;
            c.range_size = e.data_size;
        }
        StreamChunkSpecV3 spec;
        st = resolve_stream_chunk_spec(*desc, &e, plan_.header, spec);
        if (!st) return st;
        c.chunk_bytes = spec.chunk_bytes;
        c.min_chunk = spec.min_chunk_bytes;
        c.max_chunk = spec.max_chunk_bytes;
        c.effective_queue = spec.queue_depth;
        c.next_offset = 0;
        c.next_chunk_index = 0;
        c.active_chunks = 0;
        c.done = false;
        c.skipped = false;
        // Validate section availability and range bounds eagerly.
        const uint8_t* section_data = nullptr;
        uint64_t section_size = 0;
        if (!lookup_(ctx_, desc->data_section, section_data, section_size) ||
            (!section_data && section_size > 0))
            return V3Status::error("bad_streaming_plan", "stream tensor section unavailable");
        uint64_t end = 0;
        if (!checked_add(c.range_base, c.range_size, end) || end > section_size)
            return V3Status::error("bad_streaming_plan", "stream range exceeds section bounds");
    }
    return V3Status::ok();
}

StreamPollResultV3 StreamingWeightReader::next(ChunkWindowV3& out) {
    out = ChunkWindowV3();
    StreamPollResultV3 res;
    if (!lookup_) {
        res.state = StreamPollState::kEnd;
        res.status = V3Status::error("bad_request", "streaming reader not bound");
        return res;
    }
    while (next_entry_ < plan_.entries.size()) {
        const size_t entry_idx = next_entry_;
        const StreamEntryRecV3& e = plan_.entries[entry_idx];
        EntryCursor& c = cursors_[entry_idx];
        if (c.skipped || c.done) {
            ++next_entry_;
            continue;
        }
        if (c.next_offset >= c.range_size) {
            c.done = true;
            ++next_entry_;
            continue;
        }
        const uint64_t remaining = c.range_size - c.next_offset;
        const uint64_t chunk_size = std::min<uint64_t>(c.chunk_bytes, remaining);
        uint32_t active_for_tensor = 0;
        for (const auto& a : active_)
            if (a.tensor_id == e.tensor_id) ++active_for_tensor;
        if (active_for_tensor >= c.effective_queue ||
            resident_bytes_ + chunk_size > plan_.header.max_memory_bytes) {
            res.state = StreamPollState::kWouldBlock;
            res.status = V3Status::ok();
            return res;
        }
        const TensorDescV3* desc = nullptr;
        V3Status st = find_descriptor(descriptors_, e.tensor_id, desc);
        if (!st) {
            res.state = StreamPollState::kEnd;
            res.status = st;
            return res;
        }
        const uint8_t* section_data = nullptr;
        uint64_t section_size = 0;
        if (!lookup_(ctx_, desc->data_section, section_data, section_size)) {
            res.state = StreamPollState::kEnd;
            res.status = V3Status::error("bad_section_bounds", "tensor data section unavailable");
            return res;
        }
        const uint64_t section_off = c.range_base + c.next_offset;
        uint64_t end = 0;
        if (!checked_add(section_off, chunk_size, end) || end > section_size ||
            (!section_data && chunk_size > 0)) {
            res.state = StreamPollState::kEnd;
            res.status = V3Status::error("bad_section_bounds", "stream chunk out of bounds");
            return res;
        }
        const uint64_t tensor_off = section_off - desc->data_offset;
        out.token = next_token_++;
        out.tensor_id = e.tensor_id;
        out.entry_index = static_cast<uint32_t>(entry_idx);
        out.chunk_index = c.next_chunk_index;
        out.stream_order = e.stream_order;
        out.priority = e.priority;
        out.tensor_offset = tensor_off;
        out.section_offset = section_off;
        out.data = section_data + section_off;
        out.size = chunk_size;
        out.flags = e.flags;
        out.bandwidth_class = e.bandwidth_class;
        out.queue_depth = c.effective_queue;
        out.required_first_token = (e.flags & stream_entry_flag::kRequiredFirstToken) != 0;

        ActiveChunk ac;
        ac.token = out.token;
        ac.entry_index = static_cast<uint32_t>(entry_idx);
        ac.tensor_id = e.tensor_id;
        ac.bytes = chunk_size;
        active_.push_back(ac);
        resident_bytes_ += chunk_size;
        ++c.active_chunks;
        c.next_offset += chunk_size;
        ++c.next_chunk_index;
        if (c.next_offset >= c.range_size) {
            c.done = true;
            ++next_entry_;
        }
        res.state = StreamPollState::kChunk;
        res.status = V3Status::ok();
        return res;
    }
    finished_ = true;
    res.state = StreamPollState::kEnd;
    res.status = V3Status::ok();
    return res;
}

V3Status StreamingWeightReader::release(const ChunkWindowV3& window) {
    for (size_t i = 0; i < active_.size(); ++i) {
        if (active_[i].token == window.token) {
            const ActiveChunk ac = active_[i];
            active_.erase(active_.begin() + static_cast<long>(i));
            if (ac.bytes <= resident_bytes_)
                resident_bytes_ -= ac.bytes;
            else
                resident_bytes_ = 0;
            if (ac.entry_index < cursors_.size() && cursors_[ac.entry_index].active_chunks > 0)
                --cursors_[ac.entry_index].active_chunks;
            return V3Status::ok();
        }
    }
    return V3Status::error("bad_streaming_plan", "release of unknown chunk token");
}

V3Status StreamingWeightReader::skip_skippable_entry(uint32_t entry_index) {
    if (entry_index >= plan_.entries.size())
        return V3Status::error("bad_streaming_plan", "skip entry index out of range");
    if (entry_index < next_entry_)
        return V3Status::error("bad_streaming_plan", "skip entry already passed");
    const StreamEntryRecV3& e = plan_.entries[entry_index];
    if ((e.flags & stream_entry_flag::kSkippable) == 0)
        return V3Status::error("bad_streaming_plan", "entry is not marked SKIPPABLE");
    EntryCursor& c = cursors_[entry_index];
    if (c.next_offset != 0 || c.active_chunks != 0)
        return V3Status::error("bad_streaming_plan", "skip entry already started");
    c.skipped = true;
    return V3Status::ok();
}

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
