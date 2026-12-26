// QWAN runtime quantization: weight packing, unpacking and layout conversion.
//
// Canonical QuantizedTensor payloads are Sequential (row-major, 4-byte aligned
// packed rows). PackedWeight holds the same codes in a kernel-oriented layout:
//   Sequential  - canonical row-major bitstream, rows 4-byte aligned.
//   Interleaved - 4-row x 8-col padded blocks; inside each block elements are
//                 emitted column-major: (c0,r0..r3), (c1,r0..r3), ...
//   Tiled       - 8-row x 8-col padded blocks, row-major inside each tile.
// Block padding slots are zero-filled and never addressed as logical elements.
// Scales and zero points remain in canonical group order for all layouts.
#pragma once

#include "codec.hpp"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace qwan {
namespace quant {

struct PackedWeight {
    CodecSpec spec;
    int64_t rows = 0;
    int64_t cols = 0;
    WeightLayout layout = WeightLayout::Sequential;
    std::vector<uint8_t> payload;
    std::vector<uint8_t> scales;
    std::vector<uint8_t> zero_points;
};

// Number of code slots in the packed bitstream, including block padding.
Status packed_slot_count(const CodecSpec& spec, int64_t rows, int64_t cols,
                         WeightLayout layout, int64_t& out_slots);

// Packs a canonical QuantizedTensor into the requested layout. When
// `padding_slots` is non-null it receives the number of zero pad code slots.
Status pack_weight(const QuantizedTensor& src, WeightLayout layout,
                   PackedWeight& out, int64_t* padding_slots = nullptr);

// Reconstructs a canonical QuantizedTensor from any packed layout.
Status unpack_weight(const PackedWeight& src, QuantizedTensor& out);

// Converts between packed layouts without changing scale/zero-point data.
Status convert_weight_layout(const PackedWeight& src, WeightLayout target,
                             PackedWeight& out);

// Validates payload/scales/zero-point sizes and spec consistency.
Status validate_packed_weight(const PackedWeight& w);

// Non-owning matrix reference for kernels and dequantizers.
QuantizedMatrixRef make_ref(const PackedWeight& w);

}  // namespace quant
}  // namespace qwan
