// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 instant-training checkpoint format (sections 120-127, A25).
//
// Normative layouts follow docs/spec/qbin-v3.md section 16:
//   * 120 TrainStateRec (128 B, magic "QTRN");
//   * 121 TrainCheckpointDirectory: CheckpointTensorRec (64 B);
//   * 122 TrainCheckpointData raw BLOB;
//   * 123 TrainOptimizerState: OptimizerStateRec (112 B);
//   * 124 TrainDeltaDirectory: DeltaRec (64 B);
//   * 125 TrainDeltaData raw BLOB;
//   * 126 TrainRollback: RollbackRec (64 B);
//   * 127 TrainHistory: TrainHistoryRec (32 B).
//
// All errors use the stable "bad_training" prefix (unless a typed limit/overflow
// error is more specific).

#ifndef QWAN_QBIN_V3_CHECKPOINT_FORMAT_HPP
#define QWAN_QBIN_V3_CHECKPOINT_FORMAT_HPP

#include "payload.hpp"
#include "wire.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qbin {
namespace v3 {

constexpr uint32_t kTrainStateRecSize = 128;
constexpr uint32_t kCheckpointTensorRecSize = 64;
constexpr uint32_t kOptimizerStateRecSize = 112;
constexpr uint32_t kDeltaRecSize = 64;
constexpr uint32_t kRollbackRecSize = 64;
constexpr uint32_t kTrainHistoryRecSize = 32;
constexpr uint32_t kTrainStateMagic = 0x4E525451u;  // "QTRN" LE (Q=51 T=54 R=52 N=4E)
constexpr uint16_t kTrainStateVersion = 1;

namespace train_state_flags {
constexpr uint16_t kHasOptimizer = 1u << 0;
constexpr uint16_t kHasCheckpoint = 1u << 1;
constexpr uint16_t kHasDelta = 1u << 2;
constexpr uint16_t kHasRollback = 1u << 3;
constexpr uint16_t kResumable = 1u << 4;
constexpr uint16_t kDeterministic = 1u << 5;
constexpr uint16_t kKnownMask = 0x003Fu;
}  // namespace train_state_flags

namespace checkpoint_storage_kind {
constexpr uint16_t kFull = 0;
constexpr uint16_t kOptimizerM = 1;
constexpr uint16_t kOptimizerV = 2;
constexpr uint16_t kMaster = 3;
constexpr uint16_t kRng = 4;
constexpr uint16_t kOther = 5;
constexpr uint16_t kMax = 5;
}  // namespace checkpoint_storage_kind

namespace checkpoint_tensor_flags {
constexpr uint16_t kPresent = 1u << 0;
constexpr uint16_t kFp16Stored = 1u << 1;
constexpr uint16_t kBf16Stored = 1u << 2;
constexpr uint16_t kQuantized = 1u << 3;
constexpr uint16_t kKnownMask = 0x000Fu;
}  // namespace checkpoint_tensor_flags

namespace optimizer_kind {
constexpr uint16_t kNone = 0;
constexpr uint16_t kAdamw = 1;
constexpr uint16_t kSgd = 2;
constexpr uint16_t kAdafactor = 3;
constexpr uint16_t kLion = 4;
constexpr uint16_t kCustom = 5;
constexpr uint16_t kMax = 5;
}  // namespace optimizer_kind

namespace optimizer_flags {
constexpr uint32_t kHasM = 1u << 0;
constexpr uint32_t kHasV = 1u << 1;
constexpr uint32_t kHasMaster = 1u << 2;
constexpr uint32_t kHasScales = 1u << 3;
constexpr uint32_t kKnownMask = 0x0000000Fu;
}  // namespace optimizer_flags

namespace optimizer_state_kind {
constexpr uint32_t kAdamw = 0;
constexpr uint32_t kSgd = 1;
constexpr uint32_t kAdafactor = 2;
constexpr uint32_t kLion = 3;
constexpr uint32_t kLora = 4;
constexpr uint32_t kCustom = 5;
constexpr uint32_t kMax = 5;
}  // namespace optimizer_state_kind

namespace delta_kind {
constexpr uint16_t kReplace = 0;
constexpr uint16_t kAdd = 1;
constexpr uint16_t kScale = 2;
constexpr uint16_t kLoraPatch = 3;
constexpr uint16_t kOptimizerReset = 4;
constexpr uint16_t kValueReplace = 5;
constexpr uint16_t kMax = 5;
}  // namespace delta_kind

namespace delta_flags {
constexpr uint32_t kRollbackable = 1u << 0;
constexpr uint32_t kSparse = 1u << 1;
constexpr uint32_t kQuantized = 1u << 2;
constexpr uint32_t kKnownMask = 0x00000007u;
}  // namespace delta_flags

namespace rollback_flags {
constexpr uint32_t kValid = 1u << 0;
constexpr uint32_t kHasCheckpointRef = 1u << 1;
constexpr uint32_t kRollbackable = 1u << 2;
constexpr uint32_t kKnownMask = 0x00000007u;
}  // namespace rollback_flags

namespace history_flags {
constexpr uint32_t kCheckpointed = 1u << 0;
constexpr uint32_t kRolledBack = 1u << 1;
constexpr uint32_t kKnownMask = 0x00000003u;
}  // namespace history_flags

struct TrainStateRec {
  uint16_t flags = 0;
  uint64_t step = 0;
  uint64_t epoch = 0;
  uint64_t sample_offset = 0;
  uint64_t tokens_seen = 0;
  double learning_rate = 0.0;
  float loss_scale = 1.0f;
  uint32_t warmup_steps = 0;
  uint32_t total_steps = 0;
  uint16_t optimizer_kind = optimizer_kind::kNone;
  uint16_t precision = 0;
  uint64_t rng_seed = 0;
  uint64_t rng_state_offset = 0;
  uint32_t model_hash = 0;
  uint32_t checkpoint_dir_crc32c = 0;
  uint32_t checkpoint_record_count = 0;
  uint32_t optimizer_record_count = 0;
  uint32_t delta_count = 0;
  uint32_t rollback_count = 0;
  uint64_t checkpoint_data_size = 0;
  uint64_t delta_data_size = 0;
  uint64_t created_unix = 0;
};

struct CheckpointTensorRec {
  uint32_t tensor_id = 0;
  uint16_t storage_kind = checkpoint_storage_kind::kFull;
  uint16_t flags = 0;
  uint32_t optimizer_id = 0;
  uint32_t dtype = 0;
  uint64_t data_offset = 0;
  uint64_t data_size = 0;
  uint64_t scales_offset = 0;
  uint64_t scales_size = 0;
  uint32_t data_crc32c = 0;
  uint32_t scales_crc32c = 0;
};

struct OptimizerStateRec {
  uint32_t optimizer_id = 0;
  uint32_t tensor_id = 0;
  uint32_t kind = 0;
  uint32_t flags = 0;
  float lr = 0.0f;
  float beta1 = 0.0f;
  float beta2 = 0.0f;
  float eps = 0.0f;
  float weight_decay = 0.0f;
  uint32_t step = 0;
  uint64_t m_offset = 0;
  uint64_t m_size = 0;
  uint64_t v_offset = 0;
  uint64_t v_size = 0;
  uint64_t master_offset = 0;
  uint64_t master_size = 0;
  uint32_t m_crc32c = 0;
  uint32_t v_crc32c = 0;
  uint32_t master_crc32c = 0;
};

struct DeltaRec {
  uint32_t delta_id = 0;
  uint32_t tensor_id = 0;
  uint16_t kind = 0;
  uint16_t dtype = 0;
  uint32_t flags = 0;
  uint64_t base_step = 0;
  uint64_t target_step = 0;
  uint64_t data_offset = 0;
  uint64_t data_size = 0;
  uint32_t data_crc32c = 0;
  uint32_t sparse_entry = kUint32Max;
};

struct RollbackRec {
  uint32_t segment_id = 0;
  uint32_t flags = 0;
  uint64_t step = 0;
  uint32_t delta_off = 0;
  uint32_t delta_count = 0;
  uint32_t parent_segment = kUint32Max;
  uint32_t checkpoint_off = kUint32Max;
  uint32_t checkpoint_count = 0;
  uint32_t state_crc32c = 0;
  uint64_t created_unix = 0;
};

struct TrainHistoryRec {
  uint64_t step = 0;
  float loss = 0.0f;
  float lr = 0.0f;
  uint64_t tokens_seen = 0;
  float grad_norm = 0.0f;
  uint32_t flags = 0;
};

bool serialize_train_state(const TrainStateRec& rec, std::vector<uint8_t>& out,
                           std::string* error = nullptr);
bool parse_train_state(ByteView in, TrainStateRec& out,
                       std::string* error = nullptr);
bool validate_train_state(const TrainStateRec& rec, std::string* error = nullptr);

bool serialize_checkpoint_tensor(const CheckpointTensorRec& rec,
                                 std::vector<uint8_t>& out,
                                 std::string* error = nullptr);
bool parse_checkpoint_tensor(ByteView in, CheckpointTensorRec& out,
                             std::string* error = nullptr);
bool validate_checkpoint_tensor(const CheckpointTensorRec& rec,
                                std::string* error = nullptr);

bool serialize_optimizer_state(const OptimizerStateRec& rec,
                               std::vector<uint8_t>& out,
                               std::string* error = nullptr);
bool parse_optimizer_state(ByteView in, OptimizerStateRec& out,
                           std::string* error = nullptr);
bool validate_optimizer_state(const OptimizerStateRec& rec,
                              std::string* error = nullptr);

bool serialize_delta(const DeltaRec& rec, std::vector<uint8_t>& out,
                     std::string* error = nullptr);
bool parse_delta(ByteView in, DeltaRec& out,
                 std::string* error = nullptr);
bool validate_delta(const DeltaRec& rec, std::string* error = nullptr);

bool serialize_rollback(const RollbackRec& rec, std::vector<uint8_t>& out,
                        std::string* error = nullptr);
bool parse_rollback(ByteView in, RollbackRec& out,
                    std::string* error = nullptr);
bool validate_rollback(const RollbackRec& rec, std::string* error = nullptr);

bool serialize_history(const TrainHistoryRec& rec, std::vector<uint8_t>& out,
                       std::string* error = nullptr);
bool parse_history(ByteView in, TrainHistoryRec& out,
                   std::string* error = nullptr);
bool validate_history(const TrainHistoryRec& rec, std::string* error = nullptr);

using CheckpointTensorResolver =
    std::function<bool(uint32_t tensor_id, TensorShapeInfo& out)>;
using CheckpointSparseValidator =
    std::function<bool(uint32_t sparse_entry, uint32_t tensor_id)>;

struct CheckpointTensorBuild {
  CheckpointTensorRec rec;
  ByteView data;
  ByteView scales;
};

struct OptimizerStateBuild {
  OptimizerStateRec rec;
  ByteView m;
  ByteView v;
  ByteView master;
};

struct DeltaBuild {
  DeltaRec rec;
  ByteView data;
};

struct CheckpointBundleInput {
  TrainStateRec state;
  std::vector<CheckpointTensorBuild> checkpoint_tensors;
  std::vector<OptimizerStateBuild> optimizer;
  std::vector<DeltaBuild> deltas;
  std::vector<RollbackRec> rollback;
  std::vector<TrainHistoryRec> history;
  ByteView rng_state;
};

struct CheckpointSections {
  EncodedSection train_state;
  EncodedSection checkpoint_directory;
  EncodedSection checkpoint_data;
  EncodedSection optimizer_state;
  EncodedSection delta_directory;
  EncodedSection delta_data;
  EncodedSection rollback;
  EncodedSection history;
  bool has_checkpoint_directory = false;
  bool has_checkpoint_data = false;
  bool has_optimizer_state = false;
  bool has_delta_directory = false;
  bool has_delta_data = false;
  bool has_rollback = false;
  bool has_history = false;
};

struct DecodedCheckpointTensor {
  CheckpointTensorRec rec;
  ByteView data;
  ByteView scales;
};

struct DecodedOptimizerState {
  OptimizerStateRec rec;
  ByteView m;
  ByteView v;
  ByteView master;
};

struct DecodedDelta {
  DeltaRec rec;
  ByteView data;
};

struct DecodedCheckpointBundle {
  TrainStateRec state;
  std::vector<DecodedCheckpointTensor> checkpoint_tensors;
  std::vector<DecodedOptimizerState> optimizer;
  std::vector<DecodedDelta> deltas;
  std::vector<RollbackRec> rollback;
  std::vector<TrainHistoryRec> history;
  ByteView rng_state;
};

// Builds sections 120-127 from high-level checkpoint inputs, packing section
// 122 and 125 data regions at 64-byte alignment and filling state counts/sizes/
// CRCs. Section presence follows state presence flags or nonempty inputs.
bool build_checkpoint_sections(const CheckpointBundleInput& input,
                               CheckpointSections& out,
                               std::string* error = nullptr,
                               const CheckpointTensorResolver* tensor_resolver = nullptr,
                               const CheckpointSparseValidator* sparse_validator = nullptr);

// Decodes and validates sections 120-127 (only present sections need be in
// `sections`). Returned ByteViews point into `sections` payload buffers.
bool decode_checkpoint_sections(const std::vector<RawSection>& sections,
                                DecodedCheckpointBundle& out,
                                std::string* error = nullptr,
                                const CheckpointTensorResolver* tensor_resolver = nullptr,
                                const CheckpointSparseValidator* sparse_validator = nullptr,
                                uint32_t expected_model_hash = 0);

}  // namespace v3
}  // namespace qbin

#endif  // QWAN_QBIN_V3_CHECKPOINT_FORMAT_HPP
