// QWAN runtime quantization engine umbrella header.
//
// Modules:
//   quant_types.hpp - codec specs, statuses, pack helpers, float format convs
//   codec.hpp/.cpp   - int2/int3/int4/int8/block-fp codecs, scales/zps,
//                      quantize/dequantize, activation int8 quantization
//   packing.hpp/.cpp - sequential/interleaved/tiled weight pack/unpack
//   calibration.hpp/.cpp - minmax/percentile/MSE calibration observers
//   plan.hpp/.cpp    - mixed-precision per-layer plans and byte estimates
//   matmul.hpp/.cpp  - quantize-aware f32 and int8-activation matmul
//   bandwidth.hpp/.cpp - per-codec/model bandwidth accounting and savings
//
// C++17 standard library only. No external dependencies, no unit tests in this
// directory; integration contract lives in docs/swarm/A02-report.md.
#pragma once

#include "bandwidth.hpp"
#include "calibration.hpp"
#include "codec.hpp"
#include "matmul.hpp"
#include "packing.hpp"
#include "plan.hpp"
#include "quant_types.hpp"

namespace qwan {
namespace quant {

inline const char* engine_version() { return "a02-quant-1.0"; }

}  // namespace quant
}  // namespace qwan
