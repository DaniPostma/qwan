#pragma once

// IEEE 754 binary16 (half precision) conversion helpers implemented with
// pure C++17 integer bit operations. Conversions use round-to-nearest-even
// and handle signed zero, subnormals, infinities and NaNs.
// All symbols live in namespace qbin::tensors.

#include <cstddef>
#include <cstdint>

namespace qbin::tensors {

// Convert raw binary32 bits to raw binary16 bits (round-to-nearest-even).
uint16_t f32_bits_to_f16_bits(uint32_t f32_bits) noexcept;

// Convert raw binary16 bits to raw binary32 bits (exact; NaNs stay NaN).
uint32_t f16_bits_to_f32_bits(uint16_t f16_bits) noexcept;

uint16_t float_to_f16_bits(float value) noexcept;
float f16_bits_to_float(uint16_t bits) noexcept;

// Bulk helpers. Source and destination must not overlap in the same element
// type; distinct buffers are required.
void f32_array_to_f16_bits(const float* src, uint16_t* dst, size_t count) noexcept;
void f16_bits_array_to_f32(const uint16_t* src, float* dst, size_t count) noexcept;

}  // namespace qbin::tensors
