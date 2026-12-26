// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 trace section codecs and recorder (sections 104-106).

#include "trace_format.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <utility>

namespace qbin {
namespace v3 {

namespace {

bool trace_captures_tensors(const TraceConfigRec& config) {
  return config.mode == trace_mode::kTensors ||
         config.mode == trace_mode::kFull ||
         (config.flags & trace_flags::kCaptureTensors) != 0;
}

bool validate_event_tensor_ref(const TraceEventRec& rec,
                               const TraceConfigRec& config,
                               const TraceTensorValidator* validator,
                               std::string* error) {
  if (rec.data_size == 0 || rec.tensor_id == kUint32Max) return true;
  if (!trace_captures_tensors(config)) return true;
  if (validator != nullptr && *validator) {
    if (!(*validator)(rec.tensor_id)) {
      return set_error(error, "bad_trace",
                       "trace event references unknown tensor_id");
    }
  }
  return true;
}

}  // namespace

bool serialize_trace_config(const TraceConfigRec& rec,
                            std::vector<uint8_t>& out, std::string* error) {
  if (!validate_trace_config(rec, error)) return false;
  ByteWriter w(kTraceConfigRecSize);
  w.bytes(reinterpret_cast<const uint8_t*>("QTRC"), 4);
  w.u16(kTraceConfigVersion);
  w.u16(rec.flags);
  w.u32(rec.event_count);
  w.u32(rec.schema_hash);
  w.u32(rec.mode);
  w.u32(rec.max_events);
  w.u64(rec.start_unix_ns);
  w.u64(rec.end_unix_ns);
  w.u64(rec.data_size);
  w.u64(0);
  w.u64(0);
  out = w.take();
  return true;
}

bool validate_trace_config(const TraceConfigRec& rec, std::string* error) {
  if ((rec.flags & ~trace_flags::kKnownMask) != 0) {
    return set_error(error, "bad_trace", "trace config reserved flag bits set");
  }
  if (rec.event_count > (1u << 24)) {
    return set_error(error, "limit_exceeded", "trace event_count exceeds 2^24");
  }
  if (rec.mode > trace_mode::kMax) {
    return set_error(error, "bad_trace", "invalid trace mode");
  }
  if (rec.max_events != 0 && rec.max_events < rec.event_count) {
    return set_error(error, "bad_trace",
                     "trace max_events must be 0 or >= event_count");
  }
  if (rec.end_unix_ns < rec.start_unix_ns) {
    return set_error(error, "bad_trace", "trace end_unix_ns < start_unix_ns");
  }
  return true;
}

bool parse_trace_config(ByteView in, TraceConfigRec& out,
                        std::string* error) {
  if (in.size != kTraceConfigRecSize) {
    return set_error(error, "bad_trace", "trace config must be exactly 64 bytes");
  }
  if (std::memcmp(in.data, "QTRC", 4) != 0) {
    return set_error(error, "bad_magic", "trace config magic is not QTRC");
  }
  if (load_u16(in.data + 4) != kTraceConfigVersion) {
    return set_error(error, "unsupported_version", "unsupported trace config version");
  }
  if (load_u64(in.data + 48) != 0 || load_u64(in.data + 56) != 0) {
    return set_error(error, "invalid_reserved", "trace config reserved fields must be zero");
  }
  TraceConfigRec rec;
  rec.flags = load_u16(in.data + 6);
  rec.event_count = load_u32(in.data + 8);
  rec.schema_hash = load_u32(in.data + 12);
  rec.mode = load_u32(in.data + 16);
  rec.max_events = load_u32(in.data + 20);
  rec.start_unix_ns = load_u64(in.data + 24);
  rec.end_unix_ns = load_u64(in.data + 32);
  rec.data_size = load_u64(in.data + 40);
  if (!validate_trace_config(rec, error)) return false;
  out = rec;
  return true;
}

bool serialize_trace_event(const TraceEventRec& rec,
                           std::vector<uint8_t>& out, std::string* error) {
  if (!validate_trace_event(rec, error)) return false;
  ByteWriter w(kTraceEventRecSize);
  w.u64(rec.seq);
  w.u64(rec.timestamp_ns);
  w.u32(rec.event_type);
  w.u32(rec.node_id);
  w.u32(rec.tensor_id);
  w.u32(rec.kernel_id);
  w.u64(rec.data_offset);
  w.u64(rec.data_size);
  w.u32(rec.flags);
  w.u32(rec.payload_crc32c);
  w.u32(rec.thread_id);
  w.u32(0);
  out = w.take();
  return true;
}

bool validate_trace_event(const TraceEventRec& rec, std::string* error) {
  if (rec.event_type < trace_event_type::kMin ||
      rec.event_type > trace_event_type::kMax) {
    return set_error(error, "bad_trace", "invalid trace event_type");
  }
  if ((rec.flags & ~trace_event_flags::kKnownMask) != 0) {
    return set_error(error, "bad_trace", "trace event reserved flag bits set");
  }
  if (rec.data_size != 0 && (rec.data_offset % 64u) != 0) {
    return set_error(error, "bad_trace", "trace event data_offset must be 64-byte aligned");
  }
  if (rec.data_size == 0 && rec.payload_crc32c != 0) {
    return set_error(error, "bad_trace",
                     "trace event payload_crc32c must be 0 when data_size is 0");
  }
  return true;
}

bool parse_trace_event(ByteView in, TraceEventRec& out, std::string* error) {
  if (in.size != kTraceEventRecSize) {
    return set_error(error, "bad_trace", "trace event record must be 64 bytes");
  }
  if (load_u32(in.data + 60) != 0) {
    return set_error(error, "invalid_reserved", "trace event reserved field must be zero");
  }
  TraceEventRec rec;
  rec.seq = load_u64(in.data + 0);
  rec.timestamp_ns = load_u64(in.data + 8);
  rec.event_type = load_u32(in.data + 16);
  rec.node_id = load_u32(in.data + 20);
  rec.tensor_id = load_u32(in.data + 24);
  rec.kernel_id = load_u32(in.data + 28);
  rec.data_offset = load_u64(in.data + 32);
  rec.data_size = load_u64(in.data + 40);
  rec.flags = load_u32(in.data + 48);
  rec.payload_crc32c = load_u32(in.data + 52);
  rec.thread_id = load_u32(in.data + 56);
  if (!validate_trace_event(rec, error)) return false;
  out = rec;
  return true;
}

bool build_trace_sections(const TraceBuildInput& input, TraceSections& out,
                          std::string* error,
                          const TraceTensorValidator* tensor_validator) {
  TraceBuildInput in = input;
  std::stable_sort(in.events.begin(), in.events.end(),
                   [](const TraceBuildEvent& a, const TraceBuildEvent& b) {
                     return a.rec.seq < b.rec.seq;
                   });
  if (in.events.size() > (1u << 24)) {
    return set_error(error, "limit_exceeded", "trace event count exceeds 2^24");
  }
  TraceConfigRec config = in.config;
  config.event_count = static_cast<uint32_t>(in.events.size());
  if (config.max_events != 0 && config.max_events < config.event_count) {
    return set_error(error, "bad_trace",
                     "trace max_events must be 0 or >= event_count");
  }
  if (!validate_trace_config(config, error)) return false;

  ByteWriter data_writer;
  for (size_t i = 0; i < in.events.size(); ++i) {
    TraceBuildEvent& ev = in.events[i];
    if (i > 0) {
      if (ev.rec.seq <= in.events[i - 1].rec.seq) {
        return set_error(error, "bad_trace", "trace event seq must be strictly increasing");
      }
      if (ev.rec.timestamp_ns < in.events[i - 1].rec.timestamp_ns) {
        return set_error(error, "bad_trace",
                         "trace event timestamps must be globally nondecreasing");
      }
    }
    ev.rec.data_size = static_cast<uint64_t>(ev.data.size);
    ev.rec.payload_crc32c = crc32c_bytes(ev.data);
    ev.rec.data_offset = 0;
    if (!validate_trace_event(ev.rec, error)) return false;
    if (!validate_event_tensor_ref(ev.rec, config, tensor_validator, error)) {
      return false;
    }
    if (ev.data.size != 0) {
      if (!data_writer.align_to(64)) {
        return set_error(error, "overflow", "trace data alignment overflow");
      }
      ev.rec.data_offset = data_writer.size();
      data_writer.bytes(ev.data);
    }
  }
  std::vector<uint8_t> data_payload = data_writer.take();
  config.data_size = static_cast<uint64_t>(data_payload.size());
  std::vector<uint8_t> config_payload;
  if (!serialize_trace_config(config, config_payload, error)) return false;
  ByteWriter ev_writer;
  for (const TraceBuildEvent& ev : in.events) {
    std::vector<uint8_t> rec_bytes;
    if (!serialize_trace_event(ev.rec, rec_bytes, error)) return false;
    ev_writer.bytes(rec_bytes.data(), rec_bytes.size());
  }
  out = TraceSections();
  out.config = make_section(section_id::kTraceConfig,
                            section_kind::kRuntimeCaches, 0, 1,
                            std::move(config_payload));
  out.events = make_section(section_id::kTraceEvents,
                            section_kind::kRuntimeCaches, 0,
                            static_cast<uint64_t>(in.events.size()),
                            ev_writer.take());
  if (!data_payload.empty()) {
    out.has_data = true;
    out.data = make_section(section_id::kTraceData,
                            section_kind::kRuntimeCaches,
                            section_flags::kBlob, 0, data_payload);
  }
  return true;
}

bool decode_trace_sections(ByteView config_payload, ByteView events_payload,
                           bool has_data_section, ByteView data_payload,
                           uint32_t events_count, DecodedTraceSet& out,
                           std::string* error,
                           const TraceTensorValidator* tensor_validator) {
  DecodedTraceSet result;
  if (!parse_trace_config(config_payload, result.config, error)) return false;
  if (events_count != result.config.event_count) {
    return set_error(error, "bad_trace",
                     "section 105 count must equal config event_count");
  }
  if (!has_data_section) {
    if (result.config.data_size != 0) {
      return set_error(error, "bad_trace",
                       "trace config data_size is nonzero but section 106 is absent");
    }
  } else if (result.config.data_size != data_payload.size) {
    return set_error(error, "bad_trace",
                     "trace config data_size does not equal section 106 size");
  }
  uint64_t expected_events_bytes = 0;
  if (!checked_mul(result.config.event_count,
                   static_cast<uint64_t>(kTraceEventRecSize),
                   expected_events_bytes) ||
      expected_events_bytes != events_payload.size) {
    return set_error(error, "bad_trace",
                     "section 105 payload size does not match event_count*64");
  }
  struct Interval {
    uint64_t begin;
    uint64_t end;
  };
  std::vector<Interval> slices;
  result.events.resize(result.config.event_count);
  bool any_data = false;
  for (uint32_t i = 0; i < result.config.event_count; ++i) {
    ByteView rec_view;
    if (!events_payload.sub(static_cast<size_t>(i) * kTraceEventRecSize,
                            kTraceEventRecSize, rec_view)) {
      return set_error(error, "bad_trace", "trace event table truncated");
    }
    DecodedTraceEvent& dec = result.events[i];
    if (!parse_trace_event(rec_view, dec.rec, error)) return false;
    if (i > 0) {
      const TraceEventRec& prev = result.events[i - 1].rec;
      if (dec.rec.seq <= prev.seq) {
        return set_error(error, "bad_trace",
                         "trace event seq must be strictly increasing");
      }
      if (dec.rec.timestamp_ns < prev.timestamp_ns) {
        return set_error(error, "bad_trace",
                         "trace event timestamps must be globally nondecreasing");
      }
    }
    if (!validate_event_tensor_ref(dec.rec, result.config, tensor_validator,
                                   error)) {
      return false;
    }
    if (dec.rec.data_size == 0) {
      dec.data = ByteView();
      continue;
    }
    any_data = true;
    if (!has_data_section) {
      return set_error(error, "bad_trace",
                       "trace event references data but section 106 is absent");
    }
    uint64_t end = 0;
    if (!checked_add(dec.rec.data_offset, dec.rec.data_size, end) ||
        end > data_payload.size) {
      return set_error(error, "bad_trace",
                       "trace event data slice exceeds section 106");
    }
    for (const Interval& iv : slices) {
      if (dec.rec.data_offset < iv.end && iv.begin < end) {
        return set_error(error, "bad_trace", "trace event data slices overlap");
      }
    }
    slices.push_back({dec.rec.data_offset, end});
    if (!data_payload.sub(static_cast<size_t>(dec.rec.data_offset),
                          static_cast<size_t>(dec.rec.data_size), dec.data)) {
      return set_error(error, "bad_trace", "trace event data slice failed");
    }
    if (crc32c_bytes(dec.data) != dec.rec.payload_crc32c) {
      return set_error(error, "bad_trace", "trace event payload CRC mismatch");
    }
  }
  if (any_data && !has_data_section) {
    return set_error(error, "bad_trace", "section 106 required for event data");
  }
  out = std::move(result);
  return true;
}

bool decode_trace_sections(const std::vector<RawSection>& sections,
                           DecodedTraceSet& out, std::string* error,
                           const TraceTensorValidator* tensor_validator) {
  const RawSection* config =
      find_raw_section(sections, section_id::kTraceConfig);
  const RawSection* events =
      find_raw_section(sections, section_id::kTraceEvents);
  const RawSection* data = find_raw_section(sections, section_id::kTraceData);
  if (config == nullptr || events == nullptr) {
    return set_error(error, "bad_trace",
                     "trace sections 104 and 105 must both be present");
  }
  if (config->kind != section_kind::kRuntimeCaches ||
      events->kind != section_kind::kRuntimeCaches) {
    return set_error(error, "bad_trace", "trace section kind must be 15");
  }
  if (config->count != 1) {
    return set_error(error, "bad_trace", "trace config count must be 1");
  }
  if (data != nullptr && data->kind != section_kind::kRuntimeCaches) {
    return set_error(error, "bad_trace", "trace data section kind must be 15");
  }
  ByteView data_view = data != nullptr ? data->payload : ByteView();
  return decode_trace_sections(config->payload, events->payload,
                               data != nullptr, data_view,
                               static_cast<uint32_t>(events->count), out,
                               error, tensor_validator);
}

// ---------------------------------------------------------------------------
// Runtime recorder / cache hook bridge
// ---------------------------------------------------------------------------

TraceRecorder::TraceRecorder(uint16_t flags, uint32_t mode,
                             uint32_t max_events) {
  config_.flags = flags;
  config_.mode = mode;
  config_.max_events = max_events;
}

void TraceRecorder::clear() {
  events_.clear();
  payloads_.clear();
  next_seq_ = 0;
  last_timestamp_ = 0;
  have_event_ = false;
}

bool TraceRecorder::append(TraceEventRec rec, ByteView data) {
  const bool ring = (config_.flags & trace_flags::kRingBuffer) != 0;
  if (config_.max_events != 0 && events_.size() >= config_.max_events) {
    if (!ring) return false;
    events_.erase(events_.begin());
    payloads_.erase(payloads_.begin());
  }
  rec.data_size = static_cast<uint64_t>(data.size);
  rec.payload_crc32c = crc32c_bytes(data);
  rec.data_offset = 0;
  payloads_.emplace_back(data.begin(), data.end());
  events_.push_back(rec);
  last_timestamp_ = rec.timestamp_ns;
  have_event_ = true;
  if (sink_ != nullptr) {
    sink_->on_trace_event(events_.back(), ByteView(payloads_.back()));
  }
  return true;
}

bool TraceRecorder::record_event(const TraceEventRec& rec, ByteView data) {
  TraceEventRec copy = rec;
  if (have_event_) {
    if (copy.seq <= events_.back().seq) copy.seq = events_.back().seq + 1;
    if (copy.timestamp_ns < last_timestamp_) copy.timestamp_ns = last_timestamp_;
  }
  if (copy.seq >= next_seq_) next_seq_ = copy.seq + 1;
  if (copy.event_type < trace_event_type::kMin ||
      copy.event_type > trace_event_type::kMax) {
    return false;
  }
  if ((copy.flags & ~trace_event_flags::kKnownMask) != 0) return false;
  return append(copy, data);
}

bool TraceRecorder::record(uint32_t event_type, uint32_t node_id,
                           uint32_t tensor_id, uint32_t kernel_id,
                           ByteView data, uint64_t timestamp_ns, uint32_t flags,
                           uint32_t thread_id) {
  if (event_type < trace_event_type::kMin ||
      event_type > trace_event_type::kMax) {
    return false;
  }
  if ((flags & ~trace_event_flags::kKnownMask) != 0) return false;
  TraceEventRec rec;
  rec.seq = next_seq_;
  rec.timestamp_ns = have_event_ && timestamp_ns < last_timestamp_
                         ? last_timestamp_
                         : timestamp_ns;
  rec.event_type = event_type;
  rec.node_id = node_id;
  rec.tensor_id = tensor_id;
  rec.kernel_id = kernel_id;
  rec.flags = flags;
  rec.thread_id = thread_id;
  ++next_seq_;
  return append(rec, data);
}

bool TraceRecorder::record_cache_event(uint32_t node_id, uint32_t tensor_id,
                                       ByteView data, uint64_t timestamp_ns,
                                       uint32_t flags, uint32_t thread_id) {
  return record(trace_event_type::kCache, node_id, tensor_id, kUint32Max, data,
                timestamp_ns, flags, thread_id);
}

TraceConfigRec TraceRecorder::snapshot_config(uint64_t end_unix_ns) const {
  TraceConfigRec cfg = config_;
  cfg.event_count = static_cast<uint32_t>(events_.size());
  if (cfg.max_events != 0 && cfg.max_events < cfg.event_count) {
    cfg.max_events = cfg.event_count;
  }
  uint64_t data_size = 0;
  for (const std::vector<uint8_t>& payload : payloads_) {
    if (payload.empty()) continue;
    uint64_t aligned = 0;
    if (!align_up(data_size, 64u, aligned)) {
      data_size = 0;
      break;
    }
    data_size = aligned;
    if (!checked_add(data_size, static_cast<uint64_t>(payload.size()), data_size)) {
      data_size = 0;
      break;
    }
  }
  cfg.data_size = data_size;
  if (end_unix_ns < cfg.start_unix_ns) end_unix_ns = cfg.start_unix_ns;
  cfg.end_unix_ns = end_unix_ns;
  return cfg;
}

bool TraceRecorder::build_sections(TraceSections& out, std::string* error,
                                   const TraceTensorValidator* tensor_validator) const {
  TraceBuildInput input;
  input.config = config_;
  input.config.event_count = static_cast<uint32_t>(events_.size());
  input.config.data_size = 0;
  input.events.reserve(events_.size());
  for (size_t i = 0; i < events_.size(); ++i) {
    TraceBuildEvent ev;
    ev.rec = events_[i];
    ev.data = ByteView(payloads_[i]);
    input.events.push_back(ev);
  }
  return build_trace_sections(input, out, error, tensor_validator);
}

}  // namespace v3
}  // namespace qbin
