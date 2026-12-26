// Checkpoint I/O to a qbin-v2-compatible tensor bundle (A14).
#pragma once

#include "loader.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {

struct CheckpointTensor {
    std::string name;
    DType dtype = DType::F32;
    std::vector<uint64_t> shape;
    QuantParams quant;
    std::vector<uint8_t> data;
};

struct CheckpointData {
    uint64_t step = 0;
    std::map<std::string, std::string> metadata;
    std::vector<CheckpointTensor> tensors;
};

struct CheckpointOptions {
    uint64_t created_unix = 0;  // deterministic by default
    bool verify_checksums = true;
    bool verify_file_crc = true;
    bool verify_zero_gaps = true;
    bool verify_tensor_crc = true;
    bool fsync_file = true;
    uint16_t max_minor_supported = 0;
    bool allow_minor_forward = false;
};

// Saves a deterministic qbin-compatible bundle with Meta (step + metadata),
// Strings, TensorDirectory, and TensorData. Uses temp file + fsync + rename.
bool save_checkpoint(const std::string& path, const CheckpointData& data,
                     const CheckpointOptions& options, LoadError& error);

// Loads named tensors + metadata + step from a checkpoint/bundle. Tensor data
// is copied into owned buffers in the returned CheckpointData. Tensors are
// ordered by name.
bool load_checkpoint(const std::string& path, CheckpointData& out,
                     const CheckpointOptions& options, LoadError& error);

// Validates tensor names, dtypes, shapes, data sizes, and quant metadata.
bool validate_checkpoint(const CheckpointData& data, std::string& error);

// Convenience constructors for common checkpoint tensors.
bool make_f32_tensor(const std::string& name, const std::vector<uint64_t>& shape,
                     const std::vector<float>& values, CheckpointTensor& out,
                     std::string& error);

// Quantizes f32 values into dtype I8/U8/I4. If scales/zero_points are empty,
// the quant params are computed according to scheme (per_tensor default,
// per_group using group_size, or per_channel along shape[0]). Data bytes are
// packed little-endian (I4 packs two signed nibbles per byte, low nibble first).
bool make_quantized_tensor(const std::string& name, const std::vector<uint64_t>& shape,
                           const std::vector<float>& values, DType dtype,
                           QuantScheme scheme, uint32_t group_size,
                           const std::vector<float>& scales,
                           const std::vector<float>& zero_points,
                           CheckpointTensor& out, std::string& error);

} // namespace runtime
} // namespace qwan
