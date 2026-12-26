// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 instant-training checkpoint section codecs (sections 120-127,
// Run 3 A25). Layouts follow docs/spec/qbin-v3.md section 16.

#include "checkpoint_format.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <utility>

namespace qbin {
namespace v3 {

namespace {

constexpr uint64_t kMaxTrainingRecords = 1ull << 24;
constexpr uint64_t kPayloadLimit = (1ull << 46) - 1;

bool fail(std::string* error, const char* code, const std::string& msg) {
  return set_error(error, code, msg);
}

bool is_optimizer_storage_kind(uint16_t kind) {
  return kind == checkpoint_storage_kind::kOptimizerM ||
         kind == checkpoint_storage_kind::kOptimizerV ||
         kind == checkpoint_storage_kind::kMaster;
}

bool validate_region_pair(uint64_t offset, uint64_t size, uint32_t crc,
                          bool present, const char* name,
                          std::string* error) {
  if (!present) {
    if (offset != 0 || size != 0 || crc != 0) {
      return fail(error, "bad_training",
                  std::string(name) + " is absent but has nonzero offset/size/CRC");
    }
    return true;
  }
  if (size == 0) {
    return fail(error, "bad_training",
                std::string(name) + " is present but has zero size");
  }
  if ((offset % 64u) != 0) {
    return fail(error, "bad_training",
                std::string(name) + " offset must be 64-byte aligned");
  }
  return true;
}

struct Range {
  uint64_t begin = 0;
  uint64_t end = 0;
};

bool add_region(std::vector<Range>& ranges, uint64_t offset, uint64_t size,
                uint64_t section_size, const char* name, std::string* error) {
  uint64_t end = 0;
  if (!checked_add(offset, size, end)) {
    return fail(error, "overflow", std::string(name) + " region overflow");
  }
  if (end > section_size) {
    return fail(error, "bad_training",
                std::string(name) + " region exceeds section 122/125");
  }
  if ((offset % 64u) != 0) {
    return fail(error, "bad_training",
                std::string(name) + " region must be 64-byte aligned");
  }
  for (const Range& r : ranges) {
    if (offset < r.end && r.begin < end) {
      return fail(error, "bad_training",
                  std::string(name) + " region overlaps another region");
    }
  }
  ranges.push_back({offset, end});
  return true;
}

void sort_ranges(std::vector<Range>& ranges) {
  std::sort(ranges.begin(), ranges.end(),
            [](const Range& a, const Range& b) { return a.begin < b.begin; });
}

bool check_zero_gaps(ByteView payload, const std::vector<Range>& ranges,
                     const char* section_name, std::string* error) {
  uint64_t cursor = 0;
  for (const Range& r : ranges) {
    if (r.begin < cursor) {
      return fail(error, "bad_training",
                  std::string(section_name) + " region overlap after sort");
    }
    if (r.begin > cursor) {
      if (r.begin > payload.size ||
          !all_zero(payload.data + static_cast<size_t>(cursor),
                    static_cast<size_t>(r.begin - cursor))) {
        return fail(error, "bad_training",
                    std::string(section_name) + " padding bytes must be zero");
      }
    }
    cursor = r.end;
  }
  if (cursor < payload.size) {
    if (!all_zero(payload.data + static_cast<size_t>(cursor),
                  static_cast<size_t>(payload.size - cursor))) {
      return fail(error, "bad_training",
                  std::string(section_name) + " trailing padding must be zero");
    }
  }
  return true;
}

bool validate_checkpoint_tensor_geometry(
    const CheckpointTensorRec& rec, const ByteView& data, const ByteView& scales,
    const CheckpointTensorResolver* resolver,
    const std::vector<OptimizerStateRec>* optimizer_records,
    std::string* error) {
  if (rec.storage_kind == checkpoint_storage_kind::kRng) {
    if (rec.tensor_id != kUint32Max) {
      return fail(error, "bad_training",
                  "RNG checkpoint tensor must use tensor_id UINT32_MAX");
    }
    if (resolver == nullptr || !*resolver) return true;
    return true;
  }
  if (rec.tensor_id == kUint32Max) {
    return fail(error, "bad_training",
                "non-RNG checkpoint tensor must have a valid tensor_id");
  }
  if (resolver != nullptr && *resolver) {
    TensorShapeInfo shape;
    if (!(*resolver)(rec.tensor_id, shape)) {
      return fail(error, "bad_training",
                  "checkpoint tensor_id does not exist in TensorDirectory");
    }
    if (rec.storage_kind != checkpoint_storage_kind::kOther) {
      shape.dtype = rec.dtype;
      if ((rec.flags & checkpoint_tensor_flags::kQuantized) == 0) {
        shape.quant_scheme = 0;
        shape.quant_axis = 0;
        shape.quant_group_size = 0;
        shape.scale_format = 0;
        shape.zero_format = 0;
        shape.codec_flags = 0;
      }
      QuantLayout layout;
      if (!compute_tensor_layout(shape, layout, error, "bad_training")) {
        return false;
      }
      if (rec.data_size != layout.data_bytes) {
        return fail(error, "bad_training",
                    "checkpoint tensor data_size does not match tensor dims/dtype");
      }
      uint64_t scale_bytes = 0;
      uint64_t zero_bytes = 0;
      if (layout.has_scales) {
        if (!checked_mul(layout.scale_count, layout.scale_width,
                         scale_bytes)) {
          return fail(error, "overflow", "checkpoint scales size overflow");
        }
      }
      if (layout.has_zero_points) {
        if (!checked_mul(layout.zero_count, layout.zero_width, zero_bytes)) {
          return fail(error, "overflow",
                      "checkpoint zero-point size overflow");
        }
      }
      const uint64_t layout_bytes =
          layout.has_zero_points ? (scale_bytes + zero_bytes) : scale_bytes;
      if (rec.scales_size != layout_bytes) {
        return fail(error, "bad_training",
                    "checkpoint tensor scales_size does not match quantization layout");
      }
      if (layout.has_scales) {
        ByteView scale_view;
        if (!scales.sub(0, static_cast<size_t>(scale_bytes), scale_view) ||
            !validate_scales(scale_view, shape.scale_format,
                             layout.scale_count, error, "bad_training")) {
          return false;
        }
      }
      if (layout.has_zero_points) {
        ByteView zero_view;
        if (!scales.sub(static_cast<size_t>(scale_bytes),
                        static_cast<size_t>(zero_bytes), zero_view) ||
            !validate_zero_points(zero_view, shape.zero_format,
                                  layout.zero_count, shape.dtype, error,
                                  "bad_training")) {
          return false;
        }
      }
    }
  } else {
    if ((rec.flags & checkpoint_tensor_flags::kQuantized) != 0) {
      if (rec.scales_size == 0) {
        return fail(error, "bad_training",
                    "quantized checkpoint tensor requires scales payload");
      }
    } else if (rec.scales_size != 0) {
      return fail(error, "bad_training",
                  "unquantized checkpoint tensor must not carry scales");
    }
  }
  if (optimizer_records != nullptr && is_optimizer_storage_kind(rec.storage_kind)) {
    bool found = false;
    for (const OptimizerStateRec& o : *optimizer_records) {
      if (o.optimizer_id == rec.optimizer_id) {
        found = true;
        break;
      }
    }
    if (!found) {
      return fail(error, "bad_training",
                  "checkpoint optimizer storage references unknown optimizer_id");
    }
  } else if (!is_optimizer_storage_kind(rec.storage_kind) &&
             rec.optimizer_id != 0) {
    return fail(error, "bad_training",
                "non-optimizer checkpoint storage must have optimizer_id 0");
  }
  (void)data;
  return true;
}

bool validate_delta_geometry(const DeltaRec& rec, ByteView data,
                             const CheckpointTensorResolver* resolver,
                             const CheckpointSparseValidator* sparse_validator,
                             std::string* error) {
  if ((rec.flags & delta_flags::kSparse) != 0) {
    if (rec.sparse_entry == kUint32Max) {
      return fail(error, "bad_training",
                  "sparse delta requires a valid sparse_entry");
    }
    if (sparse_validator != nullptr && *sparse_validator &&
        !(*sparse_validator)(rec.sparse_entry, rec.tensor_id)) {
      return fail(error, "bad_training",
                  "delta sparse_entry does not match target tensor");
    }
  }
  if (resolver == nullptr || !*resolver) {
    if (data.size != rec.data_size) {
      return fail(error, "bad_training", "delta data view size mismatch");
    }
    return true;
  }
  TensorShapeInfo shape;
  if (!(*resolver)(rec.tensor_id, shape)) {
    return fail(error, "bad_training",
                "delta tensor_id does not exist in TensorDirectory");
  }
  if (rec.kind == delta_kind::kOptimizerReset) {
    return true;
  }
  if ((rec.flags & delta_flags::kSparse) != 0 && rec.data_size == 0) {
    return true;
  }
  if (rec.kind == delta_kind::kLoraPatch) {
    // lora_patch has no rank field in DeltaRec; validate only that the dense
    // payload is present and non-empty. Rank/axis validation is performed by
    // the consumer using the target tensor's dimensions.
    if (rec.data_size == 0) {
      return fail(error, "bad_training", "lora_patch delta has empty payload");
    }
    return true;
  }
  if (rec.dtype != shape.dtype) {
    return fail(error, "bad_training",
                "delta payload dtype does not match target tensor dtype");
  }
  QuantLayout layout;
  if (!compute_tensor_layout(shape, layout, error, "bad_training")) {
    return false;
  }
  if (data.size != layout.data_bytes) {
    return fail(error, "bad_training",
                "delta payload size does not match target tensor shape/dtype");
  }
  return true;
}

}  // namespace

// ---------------------------------------------------------------------------
// TrainStateRec (section 120)
// ---------------------------------------------------------------------------

bool serialize_train_state(const TrainStateRec& rec, std::vector<uint8_t>& out,
                           std::string* error) {
  if (!validate_train_state(rec, error)) return false;
  ByteWriter w(kTrainStateRecSize);
  w.u32(kTrainStateMagic);
  w.u16(kTrainStateVersion);
  w.u16(rec.flags);
  w.u64(rec.step);
  w.u64(rec.epoch);
  w.u64(rec.sample_offset);
  w.u64(rec.tokens_seen);
  w.f64(rec.learning_rate);
  w.f32(rec.loss_scale);
  w.u32(rec.warmup_steps);
  w.u32(rec.total_steps);
  w.u16(rec.optimizer_kind);
  w.u16(rec.precision);
  w.u64(rec.rng_seed);
  w.u64(rec.rng_state_offset);
  w.u32(rec.model_hash);
  w.u32(rec.checkpoint_dir_crc32c);
  w.u32(rec.checkpoint_record_count);
  w.u32(rec.optimizer_record_count);
  w.u32(rec.delta_count);
  w.u32(rec.rollback_count);
  w.u64(rec.checkpoint_data_size);
  w.u64(rec.delta_data_size);
  w.u64(rec.created_unix);
  out = w.take();
  return true;
}

bool parse_train_state(ByteView in, TrainStateRec& out,
                       std::string* error) {
  if (in.size != kTrainStateRecSize) {
    return fail(error, "bad_training",
                "TrainStateRec must be exactly 128 bytes");
  }
  if (load_u32(in.data + 0) != kTrainStateMagic) {
    return fail(error, "bad_magic", "TrainStateRec magic is not QTRN");
  }
  if (load_u16(in.data + 4) != kTrainStateVersion) {
    return fail(error, "unsupported_version",
                "unsupported TrainStateRec version");
  }
  TrainStateRec rec;
  rec.flags = load_u16(in.data + 6);
  rec.step = load_u64(in.data + 8);
  rec.epoch = load_u64(in.data + 16);
  rec.sample_offset = load_u64(in.data + 24);
  rec.tokens_seen = load_u64(in.data + 32);
  rec.learning_rate = load_f64(in.data + 40);
  rec.loss_scale = load_f32(in.data + 48);
  rec.warmup_steps = load_u32(in.data + 52);
  rec.total_steps = load_u32(in.data + 56);
  rec.optimizer_kind = load_u16(in.data + 60);
  rec.precision = load_u16(in.data + 62);
  rec.rng_seed = load_u64(in.data + 64);
  rec.rng_state_offset = load_u64(in.data + 72);
  rec.model_hash = load_u32(in.data + 80);
  rec.checkpoint_dir_crc32c = load_u32(in.data + 84);
  rec.checkpoint_record_count = load_u32(in.data + 88);
  rec.optimizer_record_count = load_u32(in.data + 92);
  rec.delta_count = load_u32(in.data + 96);
  rec.rollback_count = load_u32(in.data + 100);
  rec.checkpoint_data_size = load_u64(in.data + 104);
  rec.delta_data_size = load_u64(in.data + 112);
  rec.created_unix = load_u64(in.data + 120);
  if (!validate_train_state(rec, error)) return false;
  out = rec;
  return true;
}

bool validate_train_state(const TrainStateRec& rec, std::string* error) {
  if ((rec.flags & ~train_state_flags::kKnownMask) != 0) {
    return fail(error, "bad_training",
                "TrainState reserved flag bits set");
  }
  if (rec.step == 0) {
    return fail(error, "bad_training", "TrainState step must be > 0");
  }
  if (!finite_f64(rec.learning_rate) || rec.learning_rate < 0.0) {
    return fail(error, "bad_training",
                "TrainState learning_rate must be finite >= 0");
  }
  if (!finite_f32(rec.loss_scale) || !(rec.loss_scale > 0.0f)) {
    return fail(error, "bad_training",
                "TrainState loss_scale must be finite > 0");
  }
  if (rec.total_steps > 0 && rec.warmup_steps > rec.total_steps) {
    return fail(error, "bad_training",
                "TrainState warmup_steps exceeds total_steps");
  }
  if (rec.optimizer_kind > optimizer_kind::kMax) {
    return fail(error, "bad_training", "invalid TrainState optimizer_kind");
  }
  if (rec.precision > 3) {
    return fail(error, "bad_training", "invalid TrainState precision");
  }
  if (rec.checkpoint_record_count > kMaxTrainingRecords ||
      rec.optimizer_record_count > kMaxTrainingRecords ||
      rec.delta_count > kMaxTrainingRecords ||
      rec.rollback_count > kMaxTrainingRecords) {
    return fail(error, "limit_exceeded",
                "TrainState record count exceeds 2^24");
  }
  const bool has_optimizer =
      (rec.flags & train_state_flags::kHasOptimizer) != 0;
  const bool has_checkpoint =
      (rec.flags & train_state_flags::kHasCheckpoint) != 0;
  const bool has_delta = (rec.flags & train_state_flags::kHasDelta) != 0;
  const bool has_rollback =
      (rec.flags & train_state_flags::kHasRollback) != 0;
  if (!has_optimizer && rec.optimizer_record_count != 0) {
    return fail(error, "bad_training",
                "optimizer_record_count must be 0 without has_optimizer flag");
  }
  if (!has_checkpoint) {
    if (rec.checkpoint_dir_crc32c != 0 ||
        rec.checkpoint_record_count != 0 || rec.checkpoint_data_size != 0 ||
        rec.rng_state_offset != 0) {
      return fail(error, "bad_training",
                  "checkpoint fields must be zero without has_checkpoint flag");
    }
  } else {
    if (rec.checkpoint_data_size > kPayloadLimit) {
      return fail(error, "limit_exceeded",
                  "checkpoint_data_size exceeds section size limit");
    }
    if (rec.rng_state_offset != 0) {
      if (rec.rng_state_offset > rec.checkpoint_data_size ||
          rec.checkpoint_data_size - rec.rng_state_offset < 16) {
        return fail(error, "bad_training",
                    "rng_state_offset must leave at least 16 bytes in section 122");
      }
    }
  }
  if (!has_delta) {
    if (rec.delta_count != 0 || rec.delta_data_size != 0) {
      return fail(error, "bad_training",
                  "delta fields must be zero without has_delta flag");
    }
  } else if (rec.delta_data_size > kPayloadLimit) {
    return fail(error, "limit_exceeded",
                "delta_data_size exceeds section size limit");
  }
  if (!has_rollback && rec.rollback_count != 0) {
    return fail(error, "bad_training",
                "rollback_count must be 0 without has_rollback flag");
  }
  return true;
}

// ---------------------------------------------------------------------------
// CheckpointTensorRec (section 121)
// ---------------------------------------------------------------------------

bool serialize_checkpoint_tensor(const CheckpointTensorRec& rec,
                                 std::vector<uint8_t>& out,
                                 std::string* error) {
  if (!validate_checkpoint_tensor(rec, error)) return false;
  ByteWriter w(kCheckpointTensorRecSize);
  w.u32(rec.tensor_id);
  w.u16(rec.storage_kind);
  w.u16(rec.flags);
  w.u32(rec.optimizer_id);
  w.u32(rec.dtype);
  w.u64(rec.data_offset);
  w.u64(rec.data_size);
  w.u64(rec.scales_offset);
  w.u64(rec.scales_size);
  w.u32(rec.data_crc32c);
  w.u32(rec.scales_crc32c);
  w.u64(0);
  out = w.take();
  return true;
}

bool parse_checkpoint_tensor(ByteView in, CheckpointTensorRec& out,
                             std::string* error) {
  if (in.size != kCheckpointTensorRecSize) {
    return fail(error, "bad_training",
                "CheckpointTensorRec must be exactly 64 bytes");
  }
  if (load_u64(in.data + 56) != 0) {
    return fail(error, "invalid_reserved",
                "CheckpointTensorRec reserved0 must be zero");
  }
  CheckpointTensorRec rec;
  rec.tensor_id = load_u32(in.data + 0);
  rec.storage_kind = load_u16(in.data + 4);
  rec.flags = load_u16(in.data + 6);
  rec.optimizer_id = load_u32(in.data + 8);
  rec.dtype = load_u32(in.data + 12);
  rec.data_offset = load_u64(in.data + 16);
  rec.data_size = load_u64(in.data + 24);
  rec.scales_offset = load_u64(in.data + 32);
  rec.scales_size = load_u64(in.data + 40);
  rec.data_crc32c = load_u32(in.data + 48);
  rec.scales_crc32c = load_u32(in.data + 52);
  if (!validate_checkpoint_tensor(rec, error)) return false;
  out = rec;
  return true;
}

bool validate_checkpoint_tensor(const CheckpointTensorRec& rec,
                                std::string* error) {
  if (rec.storage_kind > checkpoint_storage_kind::kMax) {
    return fail(error, "bad_training",
                "invalid CheckpointTensorRec storage_kind");
  }
  if ((rec.flags & ~checkpoint_tensor_flags::kKnownMask) != 0) {
    return fail(error, "bad_training",
                "CheckpointTensorRec reserved flag bits set");
  }
  if (rec.dtype > dtype::kMax || !valid_dtype(rec.dtype)) {
    return fail(error, "bad_training",
                "CheckpointTensorRec invalid dtype code");
  }
  const bool present = (rec.flags & checkpoint_tensor_flags::kPresent) != 0;
  if (present && rec.data_size == 0) {
    return fail(error, "bad_training",
                "present checkpoint tensor must have nonzero data_size");
  }
  if (!present && rec.data_size != 0) {
    return fail(error, "bad_training",
                "absent checkpoint tensor must have zero data_size");
  }
  if (!present && (rec.data_offset != 0 || rec.data_crc32c != 0)) {
    return fail(error, "bad_training",
                "absent checkpoint tensor must have zero data offset/CRC");
  }
  if ((rec.data_offset % 64u) != 0) {
    return fail(error, "bad_training",
                "CheckpointTensorRec data_offset must be 64-byte aligned");
  }
  const bool quantized = (rec.flags & checkpoint_tensor_flags::kQuantized) != 0;
  if (quantized && rec.scales_size == 0) {
    return fail(error, "bad_training",
                "quantized checkpoint tensor requires nonzero scales_size");
  }
  if (!quantized && rec.scales_size != 0) {
    return fail(error, "bad_training",
                "unquantized checkpoint tensor must have zero scales_size");
  }
  if (rec.scales_size == 0) {
    if (rec.scales_offset != 0 || rec.scales_crc32c != 0) {
      return fail(error, "bad_training",
                  "absent checkpoint scales must have zero offset and CRC");
    }
  } else if ((rec.scales_offset % 64u) != 0) {
    return fail(error, "bad_training",
                "CheckpointTensorRec scales_offset must be 64-byte aligned");
  }
  if (rec.storage_kind == checkpoint_storage_kind::kRng) {
    if (rec.tensor_id != kUint32Max) {
      return fail(error, "bad_training",
                  "RNG checkpoint tensor must use tensor_id UINT32_MAX");
    }
  } else if (rec.tensor_id == kUint32Max) {
    return fail(error, "bad_training",
                "non-RNG checkpoint tensor requires a valid tensor_id");
  }
  if (!is_optimizer_storage_kind(rec.storage_kind) && rec.optimizer_id != 0) {
    return fail(error, "bad_training",
                "non-optimizer checkpoint storage must have optimizer_id 0");
  }
  return true;
}

// ---------------------------------------------------------------------------
// OptimizerStateRec (section 123)
// ---------------------------------------------------------------------------

bool serialize_optimizer_state(const OptimizerStateRec& rec,
                               std::vector<uint8_t>& out,
                               std::string* error) {
  if (!validate_optimizer_state(rec, error)) return false;
  ByteWriter w(kOptimizerStateRecSize);
  w.u32(rec.optimizer_id);
  w.u32(rec.tensor_id);
  w.u32(rec.kind);
  w.u32(rec.flags);
  w.f32(rec.lr);
  w.f32(rec.beta1);
  w.f32(rec.beta2);
  w.f32(rec.eps);
  w.f32(rec.weight_decay);
  w.u32(rec.step);
  w.u64(rec.m_offset);
  w.u64(rec.m_size);
  w.u64(rec.v_offset);
  w.u64(rec.v_size);
  w.u64(rec.master_offset);
  w.u64(rec.master_size);
  w.u32(rec.m_crc32c);
  w.u32(rec.v_crc32c);
  w.u32(rec.master_crc32c);
  w.u32(0);
  w.u64(0);
  out = w.take();
  return true;
}

bool parse_optimizer_state(ByteView in, OptimizerStateRec& out,
                           std::string* error) {
  if (in.size != kOptimizerStateRecSize) {
    return fail(error, "bad_training",
                "OptimizerStateRec must be exactly 112 bytes");
  }
  if (load_u32(in.data + 100) != 0 || load_u64(in.data + 104) != 0) {
    return fail(error, "invalid_reserved",
                "OptimizerStateRec reserved fields must be zero");
  }
  OptimizerStateRec rec;
  rec.optimizer_id = load_u32(in.data + 0);
  rec.tensor_id = load_u32(in.data + 4);
  rec.kind = load_u32(in.data + 8);
  rec.flags = load_u32(in.data + 12);
  rec.lr = load_f32(in.data + 16);
  rec.beta1 = load_f32(in.data + 20);
  rec.beta2 = load_f32(in.data + 24);
  rec.eps = load_f32(in.data + 28);
  rec.weight_decay = load_f32(in.data + 32);
  rec.step = load_u32(in.data + 36);
  rec.m_offset = load_u64(in.data + 40);
  rec.m_size = load_u64(in.data + 48);
  rec.v_offset = load_u64(in.data + 56);
  rec.v_size = load_u64(in.data + 64);
  rec.master_offset = load_u64(in.data + 72);
  rec.master_size = load_u64(in.data + 80);
  rec.m_crc32c = load_u32(in.data + 88);
  rec.v_crc32c = load_u32(in.data + 92);
  rec.master_crc32c = load_u32(in.data + 96);
  if (!validate_optimizer_state(rec, error)) return false;
  out = rec;
  return true;
}

bool validate_optimizer_state(const OptimizerStateRec& rec,
                              std::string* error) {
  if (rec.kind > optimizer_state_kind::kMax) {
    return fail(error, "bad_training", "invalid OptimizerState kind");
  }
  if ((rec.flags & ~optimizer_flags::kKnownMask) != 0) {
    return fail(error, "bad_training",
                "OptimizerState reserved flag bits set");
  }
  if (rec.tensor_id == kUint32Max) {
    return fail(error, "bad_training",
                "OptimizerState tensor_id must be valid");
  }
  if (!finite_f32(rec.lr) || rec.lr < 0.0f) {
    return fail(error, "bad_training",
                "OptimizerState lr must be finite >= 0");
  }
  if (!finite_f32(rec.beta1) || rec.beta1 < 0.0f || rec.beta1 >= 1.0f) {
    return fail(error, "bad_training",
                "OptimizerState beta1 must be finite in [0,1)");
  }
  if (!finite_f32(rec.beta2) || rec.beta2 < 0.0f || rec.beta2 >= 1.0f) {
    return fail(error, "bad_training",
                "OptimizerState beta2 must be finite in [0,1)");
  }
  if (!finite_f32(rec.eps) || !(rec.eps > 0.0f)) {
    return fail(error, "bad_training",
                "OptimizerState eps must be finite > 0");
  }
  if (!finite_f32(rec.weight_decay) || rec.weight_decay < 0.0f) {
    return fail(error, "bad_training",
                "OptimizerState weight_decay must be finite >= 0");
  }
  const bool has_m = (rec.flags & optimizer_flags::kHasM) != 0;
  const bool has_v = (rec.flags & optimizer_flags::kHasV) != 0;
  const bool has_master = (rec.flags & optimizer_flags::kHasMaster) != 0;
  if (!validate_region_pair(rec.m_offset, rec.m_size, rec.m_crc32c, has_m,
                            "optimizer m", error)) {
    return false;
  }
  if (!validate_region_pair(rec.v_offset, rec.v_size, rec.v_crc32c, has_v,
                            "optimizer v", error)) {
    return false;
  }
  if (!validate_region_pair(rec.master_offset, rec.master_size,
                            rec.master_crc32c, has_master,
                            "optimizer master", error)) {
    return false;
  }
  if (has_m && rec.m_offset == 0) {
    return fail(error, "bad_training",
                "present optimizer m offset must be nonzero");
  }
  if (has_v && rec.v_offset == 0) {
    return fail(error, "bad_training",
                "present optimizer v offset must be nonzero");
  }
  if (has_master && rec.master_offset == 0) {
    return fail(error, "bad_training",
                "present optimizer master offset must be nonzero");
  }
  if (rec.kind == optimizer_state_kind::kAdamw && (!has_m || !has_v)) {
    return fail(error, "bad_training",
                "adamw optimizer state requires both m and v buffers");
  }
  if (rec.kind == optimizer_state_kind::kSgd && !has_m && !has_v) {
    return fail(error, "bad_training",
                "sgd optimizer state requires at least m or v");
  }
  return true;
}

// ---------------------------------------------------------------------------
// DeltaRec (section 124)
// ---------------------------------------------------------------------------

bool serialize_delta(const DeltaRec& rec, std::vector<uint8_t>& out,
                     std::string* error) {
  if (!validate_delta(rec, error)) return false;
  ByteWriter w(kDeltaRecSize);
  w.u32(rec.delta_id);
  w.u32(rec.tensor_id);
  w.u16(rec.kind);
  w.u16(rec.dtype);
  w.u32(rec.flags);
  w.u64(rec.base_step);
  w.u64(rec.target_step);
  w.u64(rec.data_offset);
  w.u64(rec.data_size);
  w.u32(rec.data_crc32c);
  w.u32(rec.sparse_entry);
  w.u64(0);
  out = w.take();
  return true;
}

bool parse_delta(ByteView in, DeltaRec& out, std::string* error) {
  if (in.size != kDeltaRecSize) {
    return fail(error, "bad_training", "DeltaRec must be exactly 64 bytes");
  }
  if (load_u64(in.data + 56) != 0) {
    return fail(error, "invalid_reserved", "DeltaRec reserved0 must be zero");
  }
  DeltaRec rec;
  rec.delta_id = load_u32(in.data + 0);
  rec.tensor_id = load_u32(in.data + 4);
  rec.kind = load_u16(in.data + 8);
  rec.dtype = load_u16(in.data + 10);
  rec.flags = load_u32(in.data + 12);
  rec.base_step = load_u64(in.data + 16);
  rec.target_step = load_u64(in.data + 24);
  rec.data_offset = load_u64(in.data + 32);
  rec.data_size = load_u64(in.data + 40);
  rec.data_crc32c = load_u32(in.data + 48);
  rec.sparse_entry = load_u32(in.data + 52);
  if (!validate_delta(rec, error)) return false;
  out = rec;
  return true;
}

bool validate_delta(const DeltaRec& rec, std::string* error) {
  if (rec.kind > delta_kind::kMax) {
    return fail(error, "bad_training", "invalid DeltaRec kind");
  }
  if (!valid_dtype(rec.dtype)) {
    return fail(error, "bad_training", "invalid DeltaRec dtype");
  }
  if ((rec.flags & ~delta_flags::kKnownMask) != 0) {
    return fail(error, "bad_training",
                "DeltaRec reserved flag bits set");
  }
  if (rec.tensor_id == kUint32Max) {
    return fail(error, "bad_training",
                "DeltaRec tensor_id must be valid");
  }
  if (rec.target_step <= rec.base_step) {
    return fail(error, "bad_training",
                "DeltaRec target_step must be > base_step");
  }
  if ((rec.data_offset % 64u) != 0) {
    return fail(error, "bad_training",
                "DeltaRec data_offset must be 64-byte aligned");
  }
  const bool sparse = (rec.flags & delta_flags::kSparse) != 0;
  if (sparse) {
    if (rec.sparse_entry == kUint32Max) {
      return fail(error, "bad_training",
                  "sparse DeltaRec requires a valid sparse_entry");
    }
    if (rec.data_size == 0) {
      if (rec.data_offset != 0 || rec.data_crc32c != 0) {
        return fail(error, "bad_training",
                    "sparse template delta must have zero data offset/CRC");
      }
    }
  } else {
    if (rec.sparse_entry != kUint32Max) {
      return fail(error, "bad_training",
                  "non-sparse DeltaRec must use sparse_entry UINT32_MAX");
    }
    if (rec.data_size == 0) {
      return fail(error, "bad_training",
                  "non-sparse DeltaRec must have nonzero data_size");
    }
  }
  if (rec.data_size == 0 && rec.data_offset != 0) {
    return fail(error, "bad_training",
                "DeltaRec data_offset must be 0 when data_size is 0");
  }
  if (rec.data_size == 0 && rec.data_crc32c != 0) {
    return fail(error, "bad_training",
                "DeltaRec data_crc32c must be 0 when data_size is 0");
  }
  return true;
}

// ---------------------------------------------------------------------------
// RollbackRec (section 126)
// ---------------------------------------------------------------------------

bool serialize_rollback(const RollbackRec& rec, std::vector<uint8_t>& out,
                        std::string* error) {
  if (!validate_rollback(rec, error)) return false;
  ByteWriter w(kRollbackRecSize);
  w.u32(rec.segment_id);
  w.u32(rec.flags);
  w.u64(rec.step);
  w.u32(rec.delta_off);
  w.u32(rec.delta_count);
  w.u32(rec.parent_segment);
  w.u32(rec.checkpoint_off);
  w.u32(rec.checkpoint_count);
  w.u32(rec.state_crc32c);
  w.u64(rec.created_unix);
  w.u64(0);
  w.u64(0);
  out = w.take();
  return true;
}

bool parse_rollback(ByteView in, RollbackRec& out, std::string* error) {
  if (in.size != kRollbackRecSize) {
    return fail(error, "bad_training", "RollbackRec must be exactly 64 bytes");
  }
  if (load_u64(in.data + 48) != 0 || load_u64(in.data + 56) != 0) {
    return fail(error, "invalid_reserved",
                "RollbackRec reserved fields must be zero");
  }
  RollbackRec rec;
  rec.segment_id = load_u32(in.data + 0);
  rec.flags = load_u32(in.data + 4);
  rec.step = load_u64(in.data + 8);
  rec.delta_off = load_u32(in.data + 16);
  rec.delta_count = load_u32(in.data + 20);
  rec.parent_segment = load_u32(in.data + 24);
  rec.checkpoint_off = load_u32(in.data + 28);
  rec.checkpoint_count = load_u32(in.data + 32);
  rec.state_crc32c = load_u32(in.data + 36);
  rec.created_unix = load_u64(in.data + 40);
  if (!validate_rollback(rec, error)) return false;
  out = rec;
  return true;
}

bool validate_rollback(const RollbackRec& rec, std::string* error) {
  if ((rec.flags & ~rollback_flags::kKnownMask) != 0) {
    return fail(error, "bad_training",
                "RollbackRec reserved flag bits set");
  }
  if (rec.parent_segment != kUint32Max &&
      rec.parent_segment >= rec.segment_id) {
    return fail(error, "bad_training",
                "RollbackRec parent_segment must be < segment_id or UINT32_MAX");
  }
  const bool has_checkpoint_ref =
      (rec.flags & rollback_flags::kHasCheckpointRef) != 0;
  if (has_checkpoint_ref) {
    if (rec.checkpoint_off == kUint32Max) {
      return fail(error, "bad_training",
                  "rollback has_checkpoint_ref requires checkpoint_off");
    }
    if (rec.checkpoint_count == 0) {
      return fail(error, "bad_training",
                  "rollback has_checkpoint_ref requires checkpoint_count > 0");
    }
  } else {
    if (rec.checkpoint_off != kUint32Max || rec.checkpoint_count != 0) {
      return fail(error, "bad_training",
                  "rollback without has_checkpoint_ref must use checkpoint_off UINT32_MAX and count 0");
    }
  }
  if (rec.delta_count > kMaxTrainingRecords ||
      rec.checkpoint_count > kMaxTrainingRecords) {
    return fail(error, "limit_exceeded",
                "RollbackRec slice count exceeds 2^24");
  }
  return true;
}

// ---------------------------------------------------------------------------
// TrainHistoryRec (section 127)
// ---------------------------------------------------------------------------

bool serialize_history(const TrainHistoryRec& rec, std::vector<uint8_t>& out,
                       std::string* error) {
  if (!validate_history(rec, error)) return false;
  ByteWriter w(kTrainHistoryRecSize);
  w.u64(rec.step);
  w.f32(rec.loss);
  w.f32(rec.lr);
  w.u64(rec.tokens_seen);
  w.f32(rec.grad_norm);
  w.u32(rec.flags);
  out = w.take();
  return true;
}

bool parse_history(ByteView in, TrainHistoryRec& out, std::string* error) {
  if (in.size != kTrainHistoryRecSize) {
    return fail(error, "bad_training",
                "TrainHistoryRec must be exactly 32 bytes");
  }
  TrainHistoryRec rec;
  rec.step = load_u64(in.data + 0);
  rec.loss = load_f32(in.data + 8);
  rec.lr = load_f32(in.data + 12);
  rec.tokens_seen = load_u64(in.data + 16);
  rec.grad_norm = load_f32(in.data + 24);
  rec.flags = load_u32(in.data + 28);
  if (!validate_history(rec, error)) return false;
  out = rec;
  return true;
}

bool validate_history(const TrainHistoryRec& rec, std::string* error) {
  if ((rec.flags & ~history_flags::kKnownMask) != 0) {
    return fail(error, "bad_training",
                "TrainHistoryRec reserved flag bits set");
  }
  if (!finite_f32(rec.loss) || rec.loss < 0.0f) {
    return fail(error, "bad_training",
                "TrainHistoryRec loss must be finite >= 0");
  }
  if (!finite_f32(rec.lr) || rec.lr < 0.0f) {
    return fail(error, "bad_training",
                "TrainHistoryRec lr must be finite >= 0");
  }
  if (!finite_f32(rec.grad_norm) || rec.grad_norm < 0.0f) {
    return fail(error, "bad_training",
                "TrainHistoryRec grad_norm must be finite >= 0");
  }
  return true;
}

// ---------------------------------------------------------------------------
// Bundle builder / decoder
// ---------------------------------------------------------------------------

bool build_checkpoint_sections(const CheckpointBundleInput& input,
                               CheckpointSections& out,
                               std::string* error,
                               const CheckpointTensorResolver* tensor_resolver,
                               const CheckpointSparseValidator* sparse_validator) {
  CheckpointBundleInput in = input;
  TrainStateRec state = in.state;

  bool has_optimizer = !in.optimizer.empty() ||
                       (state.flags & train_state_flags::kHasOptimizer) != 0;
  bool has_checkpoint = !in.checkpoint_tensors.empty() || !in.rng_state.empty() ||
                        (state.flags & train_state_flags::kHasCheckpoint) != 0;
  bool has_delta = !in.deltas.empty() ||
                   (state.flags & train_state_flags::kHasDelta) != 0;
  bool has_rollback = !in.rollback.empty() ||
                      (state.flags & train_state_flags::kHasRollback) != 0;

  // Optimizer buffers live in section 122, which is tied to the has_checkpoint
  // presence bit. Require/promote the checkpoint directory+data pair when any
  // optimizer payload participates in section 122.
  bool optimizer_has_data = false;
  for (const OptimizerStateBuild& o : in.optimizer) {
    if (!o.m.empty() || !o.v.empty() || !o.master.empty()) {
      optimizer_has_data = true;
      break;
    }
  }
  if (optimizer_has_data) has_checkpoint = true;

  if (in.optimizer.size() > kMaxTrainingRecords ||
      in.checkpoint_tensors.size() > kMaxTrainingRecords ||
      in.deltas.size() > kMaxTrainingRecords ||
      in.rollback.size() > kMaxTrainingRecords ||
      in.history.size() > kMaxTrainingRecords) {
    return fail(error, "limit_exceeded",
                "checkpoint record count exceeds 2^24");
  }

  // Determine canonical presence flags while preserving resumable/deterministic.
  if ((state.flags & ~train_state_flags::kKnownMask) != 0) {
    return fail(error, "bad_training",
                "TrainState reserved flag bits set");
  }
  constexpr uint16_t kPresenceMask =
      static_cast<uint16_t>(train_state_flags::kHasOptimizer |
                            train_state_flags::kHasCheckpoint |
                            train_state_flags::kHasDelta |
                            train_state_flags::kHasRollback);
  state.flags = static_cast<uint16_t>(state.flags & ~kPresenceMask);
  if (has_optimizer) state.flags |= train_state_flags::kHasOptimizer;
  if (has_checkpoint) state.flags |= train_state_flags::kHasCheckpoint;
  if (has_delta) state.flags |= train_state_flags::kHasDelta;
  if (has_rollback) state.flags |= train_state_flags::kHasRollback;

  // Sort and validate directories.
  std::stable_sort(in.checkpoint_tensors.begin(), in.checkpoint_tensors.end(),
                   [](const CheckpointTensorBuild& a,
                      const CheckpointTensorBuild& b) {
                     if (a.rec.tensor_id != b.rec.tensor_id) {
                       return a.rec.tensor_id < b.rec.tensor_id;
                     }
                     if (a.rec.storage_kind != b.rec.storage_kind) {
                       return a.rec.storage_kind < b.rec.storage_kind;
                     }
                     return a.rec.optimizer_id < b.rec.optimizer_id;
                   });
  for (size_t i = 1; i < in.checkpoint_tensors.size(); ++i) {
    const CheckpointTensorRec& a = in.checkpoint_tensors[i - 1].rec;
    const CheckpointTensorRec& b = in.checkpoint_tensors[i].rec;
    if (a.tensor_id == b.tensor_id && a.storage_kind == b.storage_kind &&
        a.optimizer_id == b.optimizer_id) {
      return fail(error, "bad_training",
                  "duplicate checkpoint tensor record key");
    }
  }
  std::stable_sort(in.optimizer.begin(), in.optimizer.end(),
                   [](const OptimizerStateBuild& a,
                      const OptimizerStateBuild& b) {
                     return a.rec.optimizer_id < b.rec.optimizer_id;
                   });
  for (size_t i = 1; i < in.optimizer.size(); ++i) {
    if (in.optimizer[i - 1].rec.optimizer_id ==
        in.optimizer[i].rec.optimizer_id) {
      return fail(error, "bad_training", "duplicate optimizer_id");
    }
  }
  std::stable_sort(in.deltas.begin(), in.deltas.end(),
                   [](const DeltaBuild& a, const DeltaBuild& b) {
                     return a.rec.delta_id < b.rec.delta_id;
                   });
  for (size_t i = 1; i < in.deltas.size(); ++i) {
    if (in.deltas[i - 1].rec.delta_id == in.deltas[i].rec.delta_id) {
      return fail(error, "bad_training", "duplicate delta_id");
    }
  }
  std::stable_sort(in.rollback.begin(), in.rollback.end(),
                   [](const RollbackRec& a, const RollbackRec& b) {
                     return a.segment_id < b.segment_id;
                   });
  for (size_t i = 1; i < in.rollback.size(); ++i) {
    if (in.rollback[i - 1].segment_id == in.rollback[i].segment_id) {
      return fail(error, "bad_training", "duplicate rollback segment_id");
    }
  }
  std::stable_sort(in.history.begin(), in.history.end(),
                   [](const TrainHistoryRec& a, const TrainHistoryRec& b) {
                     return a.step < b.step;
                   });
  for (size_t i = 1; i < in.history.size(); ++i) {
    if (in.history[i - 1].step == in.history[i].step) {
      return fail(error, "bad_training", "duplicate history step");
    }
    if (in.history[i].tokens_seen < in.history[i - 1].tokens_seen) {
      return fail(error, "bad_training",
                  "history tokens_seen must be nondecreasing");
    }
  }
  for (const TrainHistoryRec& h : in.history) {
    if (!validate_history(h, error)) return false;
  }

  // Validate cross references that do not depend on serialized offsets.
  std::vector<OptimizerStateRec> optimizer_recs;
  optimizer_recs.reserve(in.optimizer.size());
  for (const OptimizerStateBuild& o : in.optimizer) {
    optimizer_recs.push_back(o.rec);
  }

  ByteWriter data_writer;
  std::vector<Range> data_ranges;

  auto place_region = [&](ByteView bytes, uint64_t& off, bool force_nonzero)
      -> bool {
    if (bytes.empty()) {
      off = 0;
      return true;
    }
    if (!data_writer.align_to(64)) {
      return fail(error, "overflow", "checkpoint data alignment overflow");
    }
    if (force_nonzero && data_writer.size() == 0) {
      data_writer.zeros(64);
    }
    off = static_cast<uint64_t>(data_writer.size());
    data_writer.bytes(bytes.data, bytes.size);
    uint64_t end = 0;
    if (!checked_add(off, static_cast<uint64_t>(bytes.size), end)) {
      return fail(error, "overflow", "checkpoint data region overflow");
    }
    data_ranges.push_back({off, end});
    return true;
  };

  // Checkpoint tensor payloads.
  for (CheckpointTensorBuild& ct : in.checkpoint_tensors) {
    ct.rec.data_offset = 0;
    ct.rec.data_size = static_cast<uint64_t>(ct.data.size);
    ct.rec.scales_offset = 0;
    ct.rec.scales_size = static_cast<uint64_t>(ct.scales.size);
    ct.rec.data_crc32c = crc32c_bytes(ct.data);
    ct.rec.scales_crc32c = ct.scales.size == 0 ? 0 : crc32c_bytes(ct.scales);
    if (ct.data.size != 0) {
      ct.rec.flags |= checkpoint_tensor_flags::kPresent;
    } else {
      ct.rec.flags &= static_cast<uint16_t>(~checkpoint_tensor_flags::kPresent);
    }
    if (!validate_checkpoint_tensor(ct.rec, error)) return false;
    if (!place_region(ct.data, ct.rec.data_offset, false)) return false;
    if (!place_region(ct.scales, ct.rec.scales_offset, false)) return false;
    if (ct.scales.empty()) ct.rec.scales_crc32c = 0;
    if (!validate_checkpoint_tensor_geometry(
            ct.rec, ct.data, ct.scales, tensor_resolver, &optimizer_recs,
            error)) {
      return false;
    }
  }

  // Optimizer payload regions.
  for (OptimizerStateBuild& ob : in.optimizer) {
    ob.rec.m_offset = 0;
    ob.rec.m_size = static_cast<uint64_t>(ob.m.size);
    ob.rec.m_crc32c = ob.m.empty() ? 0 : crc32c_bytes(ob.m);
    ob.rec.v_offset = 0;
    ob.rec.v_size = static_cast<uint64_t>(ob.v.size);
    ob.rec.v_crc32c = ob.v.empty() ? 0 : crc32c_bytes(ob.v);
    ob.rec.master_offset = 0;
    ob.rec.master_size = static_cast<uint64_t>(ob.master.size);
    ob.rec.master_crc32c = ob.master.empty() ? 0 : crc32c_bytes(ob.master);
    ob.rec.flags &= ~optimizer_flags::kKnownMask;
    if (!ob.m.empty()) ob.rec.flags |= optimizer_flags::kHasM;
    if (!ob.v.empty()) ob.rec.flags |= optimizer_flags::kHasV;
    if (!ob.master.empty()) ob.rec.flags |= optimizer_flags::kHasMaster;
    if (!validate_optimizer_state(ob.rec, error)) return false;
    if (!place_region(ob.m, ob.rec.m_offset, true)) return false;
    if (!place_region(ob.v, ob.rec.v_offset, true)) return false;
    if (!place_region(ob.master, ob.rec.master_offset, true)) return false;
    if (!validate_optimizer_state(ob.rec, error)) return false;
  }

  // Optional RNG bytes are placed last so their extent is unambiguous.
  uint64_t rng_offset = 0;
  if (!in.rng_state.empty()) {
    if (in.rng_state.size < 16) {
      return fail(error, "bad_training",
                  "RNG state payload must be at least 16 bytes");
    }
    if (!data_writer.align_to(64)) {
      return fail(error, "overflow", "checkpoint data alignment overflow");
    }
    if (data_writer.size() == 0) {
      // Offset 0 is reserved to mean "absent" for rng_state_offset.
      data_writer.zeros(64);
    }
    rng_offset = static_cast<uint64_t>(data_writer.size());
    data_writer.bytes(in.rng_state.data, in.rng_state.size);
    uint64_t end = 0;
    if (!checked_add(rng_offset, static_cast<uint64_t>(in.rng_state.size),
                     end)) {
      return fail(error, "overflow", "RNG state region overflow");
    }
    data_ranges.push_back({rng_offset, end});
  } else {
    if (data_writer.size() != 0 && !data_writer.align_to(64)) {
      return fail(error, "overflow", "checkpoint data alignment overflow");
    }
  }
  std::vector<uint8_t> checkpoint_data = data_writer.take();
  if (checkpoint_data.size() > kPayloadLimit) {
    return fail(error, "limit_exceeded",
                "checkpoint data section exceeds size limit");
  }

  // Delta data payloads.
  ByteWriter delta_writer;
  std::vector<Range> delta_ranges;
  for (DeltaBuild& db : in.deltas) {
    db.rec.data_offset = 0;
    db.rec.data_size = static_cast<uint64_t>(db.data.size);
    db.rec.data_crc32c = db.data.empty() ? 0 : crc32c_bytes(db.data);
    if (!validate_delta(db.rec, error)) return false;
    if (!db.data.empty()) {
      if (!delta_writer.align_to(64)) {
        return fail(error, "overflow", "delta data alignment overflow");
      }
      db.rec.data_offset = static_cast<uint64_t>(delta_writer.size());
      delta_writer.bytes(db.data.data, db.data.size);
      uint64_t end = 0;
      if (!checked_add(db.rec.data_offset,
                       static_cast<uint64_t>(db.data.size), end)) {
        return fail(error, "overflow", "delta data region overflow");
      }
      delta_ranges.push_back({db.rec.data_offset, end});
    } else {
      db.rec.data_offset = 0;
      db.rec.data_crc32c = 0;
    }
    if (!validate_delta_geometry(db.rec, db.data, tensor_resolver,
                                 sparse_validator, error)) {
      return false;
    }
  }
  if (!delta_writer.empty() && !delta_writer.align_to(64)) {
    return fail(error, "overflow", "delta data alignment overflow");
  }
  std::vector<uint8_t> delta_payload = delta_writer.take();
  if (delta_payload.size() > kPayloadLimit) {
    return fail(error, "limit_exceeded",
                "delta data section exceeds size limit");
  }

  // Validate delta chain per tensor in delta_id order.
  {
    const DeltaRec* last_for_tensor = nullptr;
    (void)last_for_tensor;
    std::vector<std::pair<uint32_t, uint64_t>> chain_ends;
    for (const DeltaBuild& db : in.deltas) {
      bool found = false;
      for (auto& kv : chain_ends) {
        if (kv.first == db.rec.tensor_id) {
          if (db.rec.base_step != kv.second) {
            return fail(error, "bad_training",
                        "delta chain base_step does not equal previous target_step");
          }
          kv.second = db.rec.target_step;
          found = true;
          break;
        }
      }
      if (!found) {
        chain_ends.push_back({db.rec.tensor_id, db.rec.target_step});
      }
    }
  }

  // Validate rollback references.
  {
    size_t delta_count = in.deltas.size();
    size_t checkpoint_count = in.checkpoint_tensors.size();
    for (const RollbackRec& r : in.rollback) {
      if (!validate_rollback(r, error)) return false;
      if (r.parent_segment != kUint32Max) {
        const RollbackRec* parent = nullptr;
        for (const RollbackRec& p : in.rollback) {
          if (p.segment_id == r.parent_segment) {
            parent = &p;
            break;
          }
        }
        if (parent == nullptr) {
          return fail(error, "bad_training",
                      "rollback parent_segment does not exist");
        }
        if (parent->step > r.step) {
          return fail(error, "bad_training",
                      "rollback parent step exceeds child step");
        }
      }
      if (r.delta_count != 0) {
        if (!has_delta) {
          return fail(error, "bad_training",
                      "rollback references deltas but has_delta flag absent");
        }
        uint64_t end = 0;
        if (!checked_add(r.delta_off, r.delta_count, end) ||
            end > delta_count) {
          return fail(error, "bad_training",
                      "rollback delta slice exceeds section 124");
        }
        for (uint32_t i = 0; i < r.delta_count; ++i) {
          const DeltaRec& d = in.deltas[r.delta_off + i].rec;
          if ((d.flags & delta_flags::kRollbackable) == 0) {
            return fail(error, "bad_training",
                        "rollback references a non-rollbackable delta");
          }
        }
      }
      if (r.checkpoint_off != kUint32Max) {
        if (!has_checkpoint) {
          return fail(error, "bad_training",
                      "rollback references checkpoint without has_checkpoint flag");
        }
        uint64_t end = 0;
        if (!checked_add(r.checkpoint_off, r.checkpoint_count, end) ||
            end > checkpoint_count) {
          return fail(error, "bad_training",
                      "rollback checkpoint slice exceeds section 121");
        }
      }
    }
  }

  // If an input tensor resolver is available, verify optimizer tensors exist.
  if (tensor_resolver != nullptr && *tensor_resolver) {
    for (const OptimizerStateRec& o : optimizer_recs) {
      TensorShapeInfo shape;
      if (!(*tensor_resolver)(o.tensor_id, shape)) {
        return fail(error, "bad_training",
                    "optimizer tensor_id does not exist in TensorDirectory");
      }
    }
  }

  // Fill state counts/sizes/CRCs.
  state.checkpoint_record_count =
      static_cast<uint32_t>(in.checkpoint_tensors.size());
  state.optimizer_record_count = static_cast<uint32_t>(in.optimizer.size());
  state.delta_count = static_cast<uint32_t>(in.deltas.size());
  state.rollback_count = static_cast<uint32_t>(in.rollback.size());
  state.checkpoint_data_size =
      static_cast<uint64_t>(checkpoint_data.size());
  state.delta_data_size = static_cast<uint64_t>(delta_payload.size());
  state.rng_state_offset = rng_offset;

  std::vector<uint8_t> checkpoint_dir;
  for (const CheckpointTensorBuild& ct : in.checkpoint_tensors) {
    std::vector<uint8_t> rec_bytes;
    if (!serialize_checkpoint_tensor(ct.rec, rec_bytes, error)) return false;
    checkpoint_dir.insert(checkpoint_dir.end(), rec_bytes.begin(),
                          rec_bytes.end());
  }
  state.checkpoint_dir_crc32c =
      crc32c_bytes(checkpoint_dir.data(), checkpoint_dir.size());

  std::vector<uint8_t> optimizer_payload;
  for (const OptimizerStateBuild& ob : in.optimizer) {
    std::vector<uint8_t> rec_bytes;
    if (!serialize_optimizer_state(ob.rec, rec_bytes, error)) return false;
    optimizer_payload.insert(optimizer_payload.end(), rec_bytes.begin(),
                             rec_bytes.end());
  }
  std::vector<uint8_t> delta_dir;
  for (const DeltaBuild& db : in.deltas) {
    std::vector<uint8_t> rec_bytes;
    if (!serialize_delta(db.rec, rec_bytes, error)) return false;
    delta_dir.insert(delta_dir.end(), rec_bytes.begin(), rec_bytes.end());
  }
  std::vector<uint8_t> rollback_payload;
  for (const RollbackRec& r : in.rollback) {
    std::vector<uint8_t> rec_bytes;
    if (!serialize_rollback(r, rec_bytes, error)) return false;
    rollback_payload.insert(rollback_payload.end(), rec_bytes.begin(),
                            rec_bytes.end());
  }
  std::vector<uint8_t> history_payload;
  for (const TrainHistoryRec& h : in.history) {
    std::vector<uint8_t> rec_bytes;
    if (!serialize_history(h, rec_bytes, error)) return false;
    history_payload.insert(history_payload.end(), rec_bytes.begin(),
                           rec_bytes.end());
  }

  // Validate full train state with filled counts before serializing.
  if (!validate_train_state(state, error)) return false;
  std::vector<uint8_t> state_payload;
  if (!serialize_train_state(state, state_payload, error)) return false;

  CheckpointSections result;
  result.train_state = make_section(
      section_id::kTrainState, section_kind::kTrainingState, 0, 1,
      std::move(state_payload));
  if (has_checkpoint) {
    result.checkpoint_directory = make_section(
        section_id::kTrainCheckpointDirectory, section_kind::kTrainingState, 0,
        static_cast<uint64_t>(in.checkpoint_tensors.size()), checkpoint_dir);
    result.checkpoint_data = make_section(
        section_id::kTrainCheckpointData, section_kind::kTrainingState,
        section_flags::kBlob, 0, checkpoint_data);
    result.has_checkpoint_directory = true;
    result.has_checkpoint_data = true;
  }
  if (has_optimizer) {
    result.optimizer_state = make_section(
        section_id::kTrainOptimizerState, section_kind::kTrainingState, 0,
        static_cast<uint64_t>(in.optimizer.size()), optimizer_payload);
    result.has_optimizer_state = true;
  }
  if (has_delta) {
    result.delta_directory = make_section(
        section_id::kTrainDeltaDirectory, section_kind::kTrainingState, 0,
        static_cast<uint64_t>(in.deltas.size()), delta_dir);
    result.delta_data = make_section(
        section_id::kTrainDeltaData, section_kind::kTrainingState,
        section_flags::kBlob, 0, delta_payload);
    result.has_delta_directory = true;
    result.has_delta_data = true;
  }
  if (has_rollback) {
    result.rollback = make_section(
        section_id::kTrainRollback, section_kind::kTrainingState, 0,
        static_cast<uint64_t>(in.rollback.size()), rollback_payload);
    result.has_rollback = true;
  }
  if (!in.history.empty()) {
    result.history = make_section(
        section_id::kTrainHistory, section_kind::kTrainingState, 0,
        static_cast<uint64_t>(in.history.size()), history_payload);
    result.has_history = true;
  }
  out = std::move(result);
  return true;
}

bool decode_checkpoint_sections(const std::vector<RawSection>& sections,
                                DecodedCheckpointBundle& out,
                                std::string* error,
                                const CheckpointTensorResolver* tensor_resolver,
                                const CheckpointSparseValidator* sparse_validator,
                                uint32_t expected_model_hash) {
  // Reject duplicate training section IDs.
  for (size_t i = 0; i < sections.size(); ++i) {
    const uint32_t id = sections[i].id;
    if (id < section_id::kTrainState || id > section_id::kTrainHistory) continue;
    for (size_t j = i + 1; j < sections.size(); ++j) {
      if (sections[j].id == id) {
        return fail(error, "duplicate_section",
                    "duplicate training section id");
      }
    }
  }

  const RawSection* state_sec =
      find_raw_section(sections, section_id::kTrainState);
  const RawSection* ckpt_dir_sec =
      find_raw_section(sections, section_id::kTrainCheckpointDirectory);
  const RawSection* ckpt_data_sec =
      find_raw_section(sections, section_id::kTrainCheckpointData);
  const RawSection* opt_sec =
      find_raw_section(sections, section_id::kTrainOptimizerState);
  const RawSection* delta_dir_sec =
      find_raw_section(sections, section_id::kTrainDeltaDirectory);
  const RawSection* delta_data_sec =
      find_raw_section(sections, section_id::kTrainDeltaData);
  const RawSection* rollback_sec =
      find_raw_section(sections, section_id::kTrainRollback);
  const RawSection* history_sec =
      find_raw_section(sections, section_id::kTrainHistory);

  if (state_sec == nullptr) {
    return fail(error, "bad_training",
                "training section 120 TrainState is required");
  }
  const auto check_kind = [&](const RawSection* sec, const char* name) -> bool {
    if (sec != nullptr && sec->kind != section_kind::kTrainingState) {
      return fail(error, "bad_training",
                  std::string(name) + " section kind must be 16");
    }
    return true;
  };
  if (!check_kind(state_sec, "TrainState") ||
      !check_kind(ckpt_dir_sec, "TrainCheckpointDirectory") ||
      !check_kind(ckpt_data_sec, "TrainCheckpointData") ||
      !check_kind(opt_sec, "TrainOptimizerState") ||
      !check_kind(delta_dir_sec, "TrainDeltaDirectory") ||
      !check_kind(delta_data_sec, "TrainDeltaData") ||
      !check_kind(rollback_sec, "TrainRollback") ||
      !check_kind(history_sec, "TrainHistory")) {
    return false;
  }
  if (ckpt_data_sec != nullptr &&
      (ckpt_data_sec->flags & section_flags::kBlob) == 0) {
    return fail(error, "bad_training",
                "TrainCheckpointData must be a BLOB section");
  }
  if (delta_data_sec != nullptr &&
      (delta_data_sec->flags & section_flags::kBlob) == 0) {
    return fail(error, "bad_training",
                "TrainDeltaData must be a BLOB section");
  }
  if (state_sec->count != 1) {
    return fail(error, "bad_training", "TrainState section count must be 1");
  }

  DecodedCheckpointBundle result;
  if (!parse_train_state(state_sec->payload, result.state, error)) return false;
  const TrainStateRec& st = result.state;

  const bool has_optimizer =
      (st.flags & train_state_flags::kHasOptimizer) != 0;
  const bool has_checkpoint =
      (st.flags & train_state_flags::kHasCheckpoint) != 0;
  const bool has_delta = (st.flags & train_state_flags::kHasDelta) != 0;
  const bool has_rollback =
      (st.flags & train_state_flags::kHasRollback) != 0;

  if (has_optimizer != (opt_sec != nullptr)) {
    return fail(error, "bad_training",
                "has_optimizer flag must match presence of section 123");
  }
  if (has_checkpoint != (ckpt_dir_sec != nullptr) ||
      has_checkpoint != (ckpt_data_sec != nullptr)) {
    return fail(error, "bad_training",
                "has_checkpoint flag must match presence of sections 121+122");
  }
  if (has_delta != (delta_dir_sec != nullptr) ||
      has_delta != (delta_data_sec != nullptr)) {
    return fail(error, "bad_training",
                "has_delta flag must match presence of sections 124+125");
  }
  if (has_rollback != (rollback_sec != nullptr)) {
    return fail(error, "bad_training",
                "has_rollback flag must match presence of section 126");
  }
  if (expected_model_hash != 0 && st.model_hash != 0 &&
      st.model_hash != expected_model_hash) {
    return fail(error, "bad_training",
                "TrainState model_hash does not match ModelConfig fingerprint");
  }

  // Section 121 + 122: checkpoint tensors.
  std::vector<Range> ckpt_ranges;
  if (has_checkpoint) {
    if (ckpt_dir_sec->count != st.checkpoint_record_count) {
      return fail(error, "bad_training",
                  "section 121 count does not match TrainState");
    }
    if (ckpt_data_sec->payload.size != st.checkpoint_data_size) {
      return fail(error, "bad_training",
                  "section 122 size does not match TrainState");
    }
    if (ckpt_dir_sec->payload.size !=
        static_cast<uint64_t>(st.checkpoint_record_count) *
            kCheckpointTensorRecSize) {
      return fail(error, "bad_training",
                  "section 121 payload size does not match record count");
    }
    if (crc32c_bytes(ckpt_dir_sec->payload) != st.checkpoint_dir_crc32c) {
      return fail(error, "bad_training",
                  "section 121 CRC does not match TrainState");
    }
  }

  // Section 123 optimizer records are parsed before tensor directory so
  // optimizer_id references can be validated.
  if (has_optimizer) {
    if (opt_sec->count != st.optimizer_record_count) {
      return fail(error, "bad_training",
                  "section 123 count does not match TrainState");
    }
    if (opt_sec->payload.size !=
        static_cast<uint64_t>(st.optimizer_record_count) *
            kOptimizerStateRecSize) {
      return fail(error, "bad_training",
                  "section 123 payload size does not match record count");
    }
    result.optimizer.resize(st.optimizer_record_count);
    uint32_t last_id = 0;
    bool have_last = false;
    for (uint32_t i = 0; i < st.optimizer_record_count; ++i) {
      ByteView rec_view;
      if (!opt_sec->payload.sub(static_cast<size_t>(i) * kOptimizerStateRecSize,
                                kOptimizerStateRecSize, rec_view)) {
        return fail(error, "bad_training", "section 123 truncated");
      }
      DecodedOptimizerState& dec = result.optimizer[i];
      if (!parse_optimizer_state(rec_view, dec.rec, error)) return false;
      if (have_last && dec.rec.optimizer_id <= last_id) {
        return fail(error, "bad_training",
                    "section 123 records must be sorted by unique optimizer_id");
      }
      last_id = dec.rec.optimizer_id;
      have_last = true;
      if (tensor_resolver != nullptr && *tensor_resolver) {
        TensorShapeInfo shape;
        if (!(*tensor_resolver)(dec.rec.tensor_id, shape)) {
          return fail(error, "bad_training",
                      "optimizer tensor_id does not exist");
        }
      }
      auto take_opt_region = [&](bool present, uint64_t off, uint64_t size,
                                 uint32_t crc, const char* name,
                                 ByteView& view) -> bool {
        if (!present) {
          view = ByteView();
          return true;
        }
        if (!has_checkpoint) {
          return fail(error, "bad_training",
                      std::string(name) +
                          " requires TrainCheckpointData section 122 presence");
        }
        if (!add_region(ckpt_ranges, off, size,
                        ckpt_data_sec->payload.size, name, error)) {
          return false;
        }
        if (!ckpt_data_sec->payload.sub(static_cast<size_t>(off),
                                        static_cast<size_t>(size), view)) {
          return fail(error, "bad_training",
                      std::string(name) + " slice failed");
        }
        if (crc32c_bytes(view) != crc) {
          return fail(error, "bad_training",
                      std::string(name) + " CRC mismatch");
        }
        return true;
      };
      if (!take_opt_region(
              (dec.rec.flags & optimizer_flags::kHasM) != 0, dec.rec.m_offset,
              dec.rec.m_size, dec.rec.m_crc32c, "optimizer m", dec.m) ||
          !take_opt_region(
              (dec.rec.flags & optimizer_flags::kHasV) != 0, dec.rec.v_offset,
              dec.rec.v_size, dec.rec.v_crc32c, "optimizer v", dec.v) ||
          !take_opt_region(
              (dec.rec.flags & optimizer_flags::kHasMaster) != 0,
              dec.rec.master_offset, dec.rec.master_size,
              dec.rec.master_crc32c, "optimizer master", dec.master)) {
        return false;
      }
    }
  }

  if (has_checkpoint) {
    result.checkpoint_tensors.resize(st.checkpoint_record_count);
    std::vector<OptimizerStateRec> opt_recs;
    opt_recs.reserve(result.optimizer.size());
    for (const DecodedOptimizerState& o : result.optimizer) {
      opt_recs.push_back(o.rec);
    }
    uint32_t prev_tensor = 0;
    uint16_t prev_kind = 0;
    uint32_t prev_opt = 0;
    bool have_last = false;
    for (uint32_t i = 0; i < st.checkpoint_record_count; ++i) {
      ByteView rec_view;
      if (!ckpt_dir_sec->payload.sub(
              static_cast<size_t>(i) * kCheckpointTensorRecSize,
              kCheckpointTensorRecSize, rec_view)) {
        return fail(error, "bad_training", "section 121 truncated");
      }
      DecodedCheckpointTensor& dec = result.checkpoint_tensors[i];
      if (!parse_checkpoint_tensor(rec_view, dec.rec, error)) return false;
      if (have_last) {
        if (dec.rec.tensor_id < prev_tensor ||
            (dec.rec.tensor_id == prev_tensor &&
             (dec.rec.storage_kind < prev_kind ||
              (dec.rec.storage_kind == prev_kind &&
               dec.rec.optimizer_id <= prev_opt)))) {
          return fail(error, "bad_training",
                      "section 121 records must be sorted by unique "
                      "(tensor_id, storage_kind, optimizer_id)");
        }
      }
      have_last = true;
      prev_tensor = dec.rec.tensor_id;
      prev_kind = dec.rec.storage_kind;
      prev_opt = dec.rec.optimizer_id;

      const bool present =
          (dec.rec.flags & checkpoint_tensor_flags::kPresent) != 0;
      auto take_tensor_region = [&](bool active, uint64_t off, uint64_t size,
                                    uint32_t crc, const char* name,
                                    ByteView& view) -> bool {
        if (!active) {
          view = ByteView();
          return true;
        }
        if (!add_region(ckpt_ranges, off, size,
                        ckpt_data_sec->payload.size, name, error)) {
          return false;
        }
        if (!ckpt_data_sec->payload.sub(static_cast<size_t>(off),
                                        static_cast<size_t>(size), view)) {
          return fail(error, "bad_training",
                      std::string(name) + " slice failed");
        }
        if (crc32c_bytes(view) != crc) {
          return fail(error, "bad_training",
                      std::string(name) + " CRC mismatch");
        }
        return true;
      };
      if (!take_tensor_region(present, dec.rec.data_offset, dec.rec.data_size,
                              dec.rec.data_crc32c, "checkpoint tensor data",
                              dec.data) ||
          !take_tensor_region(dec.rec.scales_size != 0,
                              dec.rec.scales_offset, dec.rec.scales_size,
                              dec.rec.scales_crc32c,
                              "checkpoint tensor scales", dec.scales)) {
        return false;
      }
      if (!validate_checkpoint_tensor_geometry(
              dec.rec, dec.data, dec.scales, tensor_resolver, &opt_recs,
              error)) {
        return false;
      }
    }
  }

  // RNG state occupies the tail of section 122 starting at rng_state_offset.
  if (st.rng_state_offset != 0) {
    if (!has_checkpoint) {
      return fail(error, "bad_training",
                  "rng_state_offset requires checkpoint data section");
    }
    if (st.rng_state_offset > ckpt_data_sec->payload.size ||
        ckpt_data_sec->payload.size - st.rng_state_offset < 16) {
      return fail(error, "bad_training",
                  "rng_state_offset outside section 122");
    }
    if (!add_region(ckpt_ranges, st.rng_state_offset,
                    ckpt_data_sec->payload.size - st.rng_state_offset,
                    ckpt_data_sec->payload.size, "rng state", error)) {
      return false;
    }
    if (!ckpt_data_sec->payload.sub(
            static_cast<size_t>(st.rng_state_offset),
            static_cast<size_t>(ckpt_data_sec->payload.size -
                                st.rng_state_offset),
            result.rng_state)) {
      return fail(error, "bad_training", "rng state slice failed");
    }
  }
  if (has_checkpoint) {
    sort_ranges(ckpt_ranges);
    if (!check_zero_gaps(ckpt_data_sec->payload, ckpt_ranges,
                         "section 122", error)) {
      return false;
    }
  }

  // Sections 124 + 125: deltas.
  std::vector<Range> delta_ranges;
  if (has_delta) {
    if (delta_dir_sec->count != st.delta_count) {
      return fail(error, "bad_training",
                  "section 124 count does not match TrainState");
    }
    if (delta_data_sec->payload.size != st.delta_data_size) {
      return fail(error, "bad_training",
                  "section 125 size does not match TrainState");
    }
    if (delta_dir_sec->payload.size !=
        static_cast<uint64_t>(st.delta_count) * kDeltaRecSize) {
      return fail(error, "bad_training",
                  "section 124 payload size does not match record count");
    }
    result.deltas.resize(st.delta_count);
    std::vector<std::pair<uint32_t, uint64_t>> chain_ends;
    for (uint32_t i = 0; i < st.delta_count; ++i) {
      ByteView rec_view;
      if (!delta_dir_sec->payload.sub(static_cast<size_t>(i) * kDeltaRecSize,
                                      kDeltaRecSize, rec_view)) {
        return fail(error, "bad_training", "section 124 truncated");
      }
      DecodedDelta& dec = result.deltas[i];
      if (!parse_delta(rec_view, dec.rec, error)) return false;
      if (i > 0 &&
          dec.rec.delta_id <= result.deltas[i - 1].rec.delta_id) {
        return fail(error, "bad_training",
                    "section 124 records must be sorted by unique delta_id");
      }
      bool found = false;
      for (auto& kv : chain_ends) {
        if (kv.first == dec.rec.tensor_id) {
          if (dec.rec.base_step != kv.second) {
            return fail(error, "bad_training",
                        "delta chain base_step does not equal previous target_step");
          }
          kv.second = dec.rec.target_step;
          found = true;
          break;
        }
      }
      if (!found) {
        chain_ends.push_back({dec.rec.tensor_id, dec.rec.target_step});
      }
      if (dec.rec.data_size != 0) {
        if (!add_region(delta_ranges, dec.rec.data_offset, dec.rec.data_size,
                        delta_data_sec->payload.size, "delta data",
                        error)) {
          return false;
        }
        if (!delta_data_sec->payload.sub(
                static_cast<size_t>(dec.rec.data_offset),
                static_cast<size_t>(dec.rec.data_size), dec.data)) {
          return fail(error, "bad_training", "delta data slice failed");
        }
        if (crc32c_bytes(dec.data) != dec.rec.data_crc32c) {
          return fail(error, "bad_training", "delta data CRC mismatch");
        }
      }
      if (!validate_delta_geometry(dec.rec, dec.data, tensor_resolver,
                                   sparse_validator, error)) {
        return false;
      }
    }
    sort_ranges(delta_ranges);
    if (!check_zero_gaps(delta_data_sec->payload, delta_ranges,
                         "section 125", error)) {
      return false;
    }
  }

  // Section 126 rollback segments.
  if (has_rollback) {
    if (rollback_sec->count != st.rollback_count) {
      return fail(error, "bad_training",
                  "section 126 count does not match TrainState");
    }
    if (rollback_sec->payload.size !=
        static_cast<uint64_t>(st.rollback_count) * kRollbackRecSize) {
      return fail(error, "bad_training",
                  "section 126 payload size does not match record count");
    }
    result.rollback.resize(st.rollback_count);
    for (uint32_t i = 0; i < st.rollback_count; ++i) {
      ByteView rec_view;
      if (!rollback_sec->payload.sub(
              static_cast<size_t>(i) * kRollbackRecSize, kRollbackRecSize,
              rec_view)) {
        return fail(error, "bad_training", "section 126 truncated");
      }
      RollbackRec& r = result.rollback[i];
      if (!parse_rollback(rec_view, r, error)) return false;
      if (i > 0) {
        if (r.segment_id <= result.rollback[i - 1].segment_id) {
          return fail(error, "bad_training",
                      "section 126 records must be sorted by unique segment_id");
        }
        if (result.rollback[i - 1].step > r.step) {
          return fail(error, "bad_training",
                      "rollback segment steps must be nondecreasing");
        }
      }
      if (r.parent_segment != kUint32Max) {
        const RollbackRec* parent = nullptr;
        for (const RollbackRec& p : result.rollback) {
          if (p.segment_id == r.parent_segment) {
            parent = &p;
            break;
          }
        }
        if (parent == nullptr) {
          return fail(error, "bad_training",
                      "rollback parent_segment does not exist");
        }
        if (parent->step > r.step) {
          return fail(error, "bad_training",
                      "rollback parent step exceeds child step");
        }
      }
      if (r.delta_count != 0) {
        if (!has_delta) {
          return fail(error, "bad_training",
                      "rollback references delta section not present");
        }
        uint64_t end = 0;
        if (!checked_add(r.delta_off, r.delta_count, end) ||
            end > result.deltas.size()) {
          return fail(error, "bad_training",
                      "rollback delta slice exceeds section 124");
        }
        for (uint32_t k = 0; k < r.delta_count; ++k) {
          const DeltaRec& d = result.deltas[r.delta_off + k].rec;
          if ((d.flags & delta_flags::kRollbackable) == 0) {
            return fail(error, "bad_training",
                        "rollback references non-rollbackable delta");
          }
        }
      }
      if (r.checkpoint_off != kUint32Max) {
        if (!has_checkpoint) {
          return fail(error, "bad_training",
                      "rollback references checkpoint section not present");
        }
        uint64_t end = 0;
        if (!checked_add(r.checkpoint_off, r.checkpoint_count, end) ||
            end > result.checkpoint_tensors.size()) {
          return fail(error, "bad_training",
                      "rollback checkpoint slice exceeds section 121");
        }
      }
    }
  }

  // Section 127 history.
  if (history_sec != nullptr) {
    if (history_sec->count > kMaxTrainingRecords) {
      return fail(error, "limit_exceeded",
                  "history record count exceeds 2^24");
    }
    if (history_sec->payload.size !=
        static_cast<uint64_t>(history_sec->count) * kTrainHistoryRecSize) {
      return fail(error, "bad_training",
                  "section 127 payload size does not match count");
    }
    result.history.resize(static_cast<size_t>(history_sec->count));
    for (uint64_t i = 0; i < history_sec->count; ++i) {
      ByteView rec_view;
      if (!history_sec->payload.sub(
              static_cast<size_t>(i) * kTrainHistoryRecSize,
              kTrainHistoryRecSize, rec_view)) {
        return fail(error, "bad_training", "section 127 truncated");
      }
      TrainHistoryRec& h = result.history[static_cast<size_t>(i)];
      if (!parse_history(rec_view, h, error)) return false;
      if (i > 0) {
        const TrainHistoryRec& prev = result.history[static_cast<size_t>(i - 1)];
        if (h.step <= prev.step) {
          return fail(error, "bad_training",
                      "history steps must be strictly ascending");
        }
        if (h.tokens_seen < prev.tokens_seen) {
          return fail(error, "bad_training",
                      "history tokens_seen must be nondecreasing");
        }
      }
    }
  }

  out = std::move(result);
  return true;
}

}  // namespace v3
}  // namespace qbin
