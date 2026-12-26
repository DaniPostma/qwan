// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 instant-training operations (Run 3 A25).
//
// Dense delta application/inversion, rollback snapshots and incremental
// TrainState/history updates. These helpers operate on in-memory payload
// buffers; they never fabricate signatures or external tensor state.

#ifndef QWAN_QBIN_V3_INSTANT_TRAIN_HPP
#define QWAN_QBIN_V3_INSTANT_TRAIN_HPP

#include "checkpoint_format.hpp"

#include <functional>
#include <string>
#include <utility>
#include <vector>

namespace qbin {
namespace v3 {

struct DenseTensor {
  uint16_t dtype = 0;
  uint64_t elems = 0;
  std::vector<uint8_t> data;
};

struct DenseOptimizerBuffers {
  std::vector<uint8_t> m;
  std::vector<uint8_t> v;
  std::vector<uint8_t> master;
};

struct LoraPatchInfo {
  uint64_t out_dim = 0;
  uint64_t in_dim = 0;
  uint32_t rank = 0;
};

struct DeltaInverseContext {
  // Original target bytes before a replace/value_replace delta, used to
  // restore the target when applying the inverse.
  ByteView original_target;
  // Saved optimizer buffers for optimizer_reset inversion.
  const DenseOptimizerBuffers* optimizer_snapshot = nullptr;
};

bool dense_tensor_storage_size(uint16_t dtype, uint64_t elems,
                               uint64_t& out_bytes) noexcept;
bool validate_dense_tensor(const DenseTensor& tensor,
                           std::string* error = nullptr);

// Reads/writes a single logical element using the qbin-v3 dtype encoding.
// Packed sub-byte dtypes are supported. Returns false on invalid dtype,
// out-of-range index or non-finite value for integer targets.
bool read_dense_element(const DenseTensor& tensor, uint64_t index,
                        double& out_value) noexcept;
bool write_dense_element(DenseTensor& tensor, uint64_t index, double value) noexcept;

// Applies a delta in place to `target`. The payload CRC and rec.data_size are
// validated against `patch`. `patch` is the decoded section-125 region.
bool apply_delta_in_place(const DeltaRec& rec, DenseTensor& target,
                          ByteView patch,
                          const LoraPatchInfo* lora = nullptr,
                          DenseOptimizerBuffers* optimizer = nullptr,
                          std::string* error = nullptr);

bool apply_delta_inverse_in_place(const DeltaRec& rec, DenseTensor& target,
                                  ByteView patch,
                                  const DeltaInverseContext& context,
                                  const LoraPatchInfo* lora = nullptr,
                                  DenseOptimizerBuffers* optimizer = nullptr,
                                  std::string* error = nullptr);

// Creates a dense delta payload that transforms `base` into `target` for
// replace/add/scale delta kinds. `template_rec` supplies IDs, flags, steps and
// kind; out_rec receives dtype/size/CRC fields.
bool create_delta_from_difference(const DeltaRec& template_rec,
                                  const DenseTensor& base,
                                  const DenseTensor& target,
                                  std::vector<uint8_t>& payload,
                                  DeltaRec& out_rec,
                                  std::string* error = nullptr);

struct TensorSnapshot {
  uint32_t tensor_id = 0;
  DenseTensor tensor;
};

struct OptimizerSnapshot {
  uint32_t optimizer_id = 0;
  uint32_t tensor_id = 0;
  DenseOptimizerBuffers buffers;
};

struct RollbackSnapshot {
  uint32_t segment_id = 0;
  uint64_t step = 0;
  TrainStateRec state;
  std::vector<TensorSnapshot> tensors;
  std::vector<OptimizerSnapshot> optimizers;
};

bool capture_rollback_snapshot(const RollbackRec& segment,
                               const TrainStateRec& state,
                               const std::vector<TensorSnapshot>& tensors,
                               const std::vector<OptimizerSnapshot>& optimizers,
                               RollbackSnapshot& out,
                               std::string* error = nullptr);

bool restore_rollback_snapshot(const RollbackSnapshot& snapshot,
                               std::vector<TensorSnapshot>& tensors,
                               std::vector<OptimizerSnapshot>& optimizers,
                               TrainStateRec* state = nullptr,
                               std::string* error = nullptr);

using LoraInfoProvider =
    std::function<bool(uint32_t tensor_id, LoraPatchInfo& out)>;
using OriginalTargetProvider =
    std::function<bool(uint32_t delta_id, std::vector<uint8_t>& out)>;
using OptimizerSnapshotProvider =
    std::function<bool(uint32_t delta_id, uint32_t tensor_id,
                       DenseOptimizerBuffers& out)>;

struct DeltaRollbackContext {
  const RollbackSnapshot* checkpoint_snapshot = nullptr;
  LoraInfoProvider lora_provider;
  OriginalTargetProvider original_target_provider;
  OptimizerSnapshotProvider optimizer_snapshot_provider;
};

// Applies a rollback segment. When has_checkpoint_ref is set, restores
// `context.checkpoint_snapshot`. Otherwise inverse deltas are applied in
// reverse order; replace/value_replace require original target bytes from the
// provider, and lora_patch requires a LoraPatchInfo.
bool apply_rollback_segment(const RollbackRec& segment,
                            const std::vector<DecodedDelta>& deltas,
                            std::vector<TensorSnapshot>& tensors,
                            std::vector<OptimizerSnapshot>& optimizers,
                            TrainStateRec* state,
                            const DeltaRollbackContext& context,
                            std::string* error = nullptr);

// Advances TrainState progress monotonically and validates the result.
bool update_train_state_progress(TrainStateRec& state, uint64_t step,
                                 uint64_t epoch, uint64_t sample_offset,
                                 uint64_t tokens_seen, double learning_rate,
                                 float loss_scale,
                                 std::string* error = nullptr);

// Appends a history record enforcing strictly ascending step and
// nondecreasing tokens_seen.
bool append_train_history(std::vector<TrainHistoryRec>& history,
                          const TrainHistoryRec& rec,
                          std::string* error = nullptr);

}  // namespace v3
}  // namespace qbin

#endif  // QWAN_QBIN_V3_INSTANT_TRAIN_HPP
