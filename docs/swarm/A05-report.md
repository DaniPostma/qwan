# A05 Report — Qbin Tensor Store (`src/qbin/tensors/`)

Scope: tensor dtypes/shapes, IEEE binary16 conversion, int8/int4 quantization,
tensor descriptors/zero-copy views/owned tensors, and the deterministic tensor
section codec. All code is C++17 standard library only, no stubs, no build or
test commands were run (swarm rule).

## Files

- `dtype.hpp` — `DType {F32,F16,I8,U8,I4,U4}`, name/parse/bits/size,
  `Shape` (rank <= 8, u64 dims, row-major `strides()`, checked `numel()`),
  checked add/mul/align helpers, packed-int4 row geometry
  (`packed_int4_data_size`, 4-byte aligned row strides).
- `half.hpp/.cpp` — pure bit-op binary16 conversion, round-to-nearest-even,
  signed zero, subnormals, inf, NaN; bulk f32<->f16 array helpers.
- `quant.hpp/.cpp` — `QuantScheme` (per-tensor/per-channel, symmetric/asymmetric,
  int8/int4), `QuantParams` (f32 scales, int8 zero points), quantization and
  dequantization along any row-major axis, row helpers, nx4 nibble helpers,
  f32/f16 scale array encoding/decoding.
- `tensor.hpp/.cpp` — `TensorBlock`, `TensorPayloadLayout`,
  `validate_tensor_metadata`, `compute_tensor_payload_layout`,
  `validate_tensor_block`, `TensorView` (zero-copy typed/raw/logical access,
  bounds/coord access, `dequantize_to_f32`, CRC32C hook), owned `Tensor`
  (builders for f32/f16/i8/u8/quantized).
- `tensor_codec.hpp/.cpp` — deterministic tensor-section encoder/decoder,
  canonical uvarint metadata, header/meta/table/data CRC32C, alignment checks,
  overlap checks, ascending id ordering.
- `docs/swarm/A05-report.md` — this report.

All symbols live in `namespace qbin::tensors`. `include/qbin/*.hpp` was not
present when this module was written, so local compatible structs are defined
here (see Assumptions).

## Quantization contract

- int8: signed two's complement. int4: signed two's complement nibble.
- Symmetric schemes use `[-127,127]` / `[-7,7]`, `zp = 0`,
  `scale = max_abs / qmax`.
- Asymmetric schemes use full range `[-128,127]` / `[-8,7]`, include zero in
  the observed `[min,max]`, `scale = (max-min)/(qmax-qmin)`,
  `zp = clamp(round(qmin - min/scale), qmin, qmax)`.
- `q = clamp(round_to_nearest_even(x/scale) + zp, qmin, qmax)`;
  `x = (q - zp) * scale`. Non-finite source values are treated as 0.
- Packed int4: two nibbles/byte, low nibble = even logical index, high nibble =
  odd logical index. Logical rows are slices of the innermost dimension; each
  row is padded to a 4-byte aligned stride with zero padding bytes.
- Per-channel params are indexed by channel along `QuantParams::axis`
  (row-major flat layout, channel = `(flat / inner) % dims[axis]`).

## Tensor section binary layout

All multi-byte integers little-endian, all offsets section-relative.

### Header (80 bytes)

| off | size | field |
|---:|---:|---|
| 0 | 8 | magic `"QWTNS2\0\0"` |
| 8 | 2 | `version_major = 1` |
| 10 | 2 | `version_minor = 0` |
| 12 | 4 | `header_size = 80` |
| 16 | 4 | `flags` (bit0 `LE`, must be 1; other bits rejected) |
| 20 | 4 | `alignment` (power of two >= 32; writers default 64) |
| 24 | 8 | `section_size` |
| 32 | 8 | `meta_offset` |
| 40 | 8 | `meta_size` |
| 48 | 8 | `table_offset` |
| 56 | 8 | `table_size` |
| 64 | 4 | `tensor_count` |
| 68 | 4 | `header_crc32c` (CRC32C of 80 bytes with this field zeroed) |
| 72 | 4 | `meta_crc32c` |
| 76 | 4 | `table_crc32c` |

### Metadata region

For each tensor in ascending `id` order: canonical `uvarint(name_len)` followed
by `name_len` raw bytes. Canonical LEB128 is enforced on decode (max 10 bytes,
10th byte 0 or 1, no overlong encodings, no trailing metadata).

### Descriptor table (`tensor_count * 144` bytes)

For each tensor in ascending `id` order:

| off | size | field |
|---:|---:|---|
| 0 | 4 | `id` |
| 4 | 1 | `dtype` |
| 5 | 1 | `quant_scheme` |
| 6 | 1 | `quant_axis` |
| 7 | 1 | `rank` |
| 8 | 4 | `flags` (bit0 `F16_SCALES`) |
| 12 | 4 | `alignment` (effective max of section/block alignment) |
| 16 | 8 | `data_offset` |
| 24 | 8 | `data_size` |
| 32 | 8 | `scales_offset` |
| 40 | 8 | `scales_size` |
| 48 | 8 | `zero_points_offset` |
| 56 | 8 | `zero_points_size` |
| 64 | 8 | `name_offset` (section-relative to first name byte) |
| 72 | 4 | `name_len` |
| 76 | 4 | `data_crc32c` (over `data_size` bytes) |
| 80 | 64 | `dims[8]` u64 row-major; entries >= rank must be 0 |

### Payload region

After header/meta/table, for each tensor in ascending `id` order: data,
scales, zero_points blocks, each starting at `align_up(cursor, max(section
alignment, block alignment))`. Blocks with size 0 have offset 0. Padding bytes
are zero. Decoder rejects out-of-bounds, unaligned, misordered, overlapping or
pre-table payloads, duplicate/non-ascending ids, size mismatches, and all CRC
mismatches.

## Public API summary

- `Shape{...}`, `numel()`, `strides()`, `stride(axis)`,
  `packed_int4_data_size(shape)`.
- `float_to_f16_bits`, `f16_bits_to_float`, bit-level and array helpers.
- `quantize_tensor(src, shape, scheme, axis)` -> `QuantizeResult{params,data}`.
- `dequantize_tensor(data, size, shape, params)` -> `std::vector<float>`.
- `quantize_row_int8/int4`, `dequantize_row_int8/int4`.
- `encode_scales_f32/f16`, `decode_scales_f32/f16`.
- `Tensor::make_f32/make_f16/make_f16_from_f32/make_i8/make_u8/make_quantized`.
- `TensorView::create(block, section_base, section_size, view, &err)`.
  Access: `f32_at`, `f16_bits_at`, `f16_at`, `i8_at`, `u8_at`, `i4_at`,
  `u4_at`, `raw_at`, `at`, `flat_index`, `at_coords`,
  `dequantize_to_f32(dst,count)`, `dequantize_to_f32_vector`,
  `set_checksum_hook`, `compute_checksum`, `checksum_matches`.
- `encode_tensor_section(vector<TensorInput>, alignment = 64)` and overload for
  `vector<Tensor>`.
- `decode_tensor_section(data, size, out, &err)` (and vector overload);
  `DecodedTensorSection{blocks, views, find_block(id), find_view(id)}`.

## Integration notes

- **A10 (compiler backend):** build weights as `Tensor` (`make_quantized` for
  int8/int4, `make_f16_from_f32` for fp16), collect them and call
  `encode_tensor_section`. Ids should be stable/unique; encoding sorts by id.
  Use `f16_scales=true` if the runtime should fetch binary16 scales.
- **A11 (runtime dense kernels):** consume `TensorView` directly from the
  mmapped section. `view.data()` is the native packed payload (int8 or packed
  int4 with 4-byte row striding), `view.scales()` / `view.zero_points()` are
  contiguous arrays. Use `scheme_*` helpers (`scheme_is_int4`,
  `scheme_is_per_channel`, `scheme_is_asymmetric`, `scheme_qmin/qmax`) to pick
  kernels; `dequantize_to_f32` provides a reference path for validation.
- **A14 (loader/scheduler):** place the encoded buffer either inside one
  tensor section or split: A02/A03 may map `blocks[i]` descriptors into the
  directory section and payload offsets remain offsets into their own section
  base. If sections 32/33 are split, add the section-33 absolute base to
  `data_offset/scales_offset/zero_points_offset` before constructing
  `TensorBlock` values for `TensorView`. `DecodedTensorSection` views keep
  pointers into the decoded span, so keep the mmap/buffer alive; decoded data
  CRCs are verified before views are exposed. The 64-byte section alignment in
  the v2 file guarantees default `kTensorDefaultAlignment=64` zero-copy rules.

## Assumptions / deviations to reconcile with A02

1. `docs/spec/qbin-v2.md` defines sections 32/33 but no explicit
   `TensorDirHeader`/`TensorDesc` byte record in the current revision. This
   module defines a self-contained tensor section (header + varint name
   metadata + fixed 144-byte descriptors + aligned payloads) with version 1.0.
   If A02 fixes section-32/33 record layouts, use `TensorBlock` as the semantic
   model and translate at the A03/A14 boundary.
2. Namespace is `qbin::tensors` and headers are in `src/qbin/tensors/` because
   `include/qbin/` is owned by A02 and was absent.
3. Tensor `alignment` defaults to 64 (v2 zero-copy) but 32 and other powers of
   two >= 32 are accepted by the codec; encoded descriptors store the effective
   alignment.
4. Symmetric quantization stores no zero-point array (implicit 0); asymmetric
   stores one signed byte per scale. Scales default to f32 unless
   `kTensorFlagF16Scales` is set.
5. Unquantized `I4`/`U4` tensors use the same packed two-nibble layout with
   signed/unsigned interpretation respectively; quantized int4 is signed.
