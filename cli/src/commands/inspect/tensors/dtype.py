"""Tensor dtype, quantization, layout, and dequantization helpers for qbin v2.

Layout follows ``docs/spec/qbin-v2.md`` section 13:

* dtypes: 1=f32, 2=f16, 3=i8, 4=i4, 5=i32, 6=u8
* layouts: 0=row-major, 1=column-major
* quant schemes: 0=none, 1=per-tensor, 2=per-channel, 3=per-group
* i4 packs the even linear index in the low nibble and the odd linear index in
  the high nibble; the final unused high nibble is zero for odd element counts
* dequantization is ``x = (q - zero_point) * scale``
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import List, Sequence, Tuple, Union

from .errors import TensorSelectionError

BytesLike = Union[bytes, bytearray, memoryview]

MAX_RANK = 8
MAX_ELEMENTS = 1 << 48


@dataclass(frozen=True)
class DTypeInfo:
    code: int
    name: str
    bits: int
    bytes_per_element: float
    is_float: bool
    is_signed: bool
    quantizable: bool
    description: str


DTYPE_INFO = {
    1: DTypeInfo(1, "f32", 32, 4.0, True, True, False, "IEEE 754 binary32"),
    2: DTypeInfo(2, "f16", 16, 2.0, True, True, False, "IEEE 754 binary16"),
    3: DTypeInfo(3, "i8", 8, 1.0, False, True, True, "signed 8-bit quantized"),
    4: DTypeInfo(4, "i4", 4, 0.5, False, True, True, "packed signed 4-bit quantized"),
    5: DTypeInfo(5, "i32", 32, 4.0, False, True, False, "signed 32-bit integer"),
    6: DTypeInfo(6, "u8", 8, 1.0, False, False, False, "unsigned 8-bit integer"),
}

DTYPE_BY_NAME = {info.name: info for info in DTYPE_INFO.values()}

DTYPE_F32 = 1
DTYPE_F16 = 2
DTYPE_I8 = 3
DTYPE_I4 = 4
DTYPE_I32 = 5
DTYPE_U8 = 6

LAYOUT_NAMES = {0: "row-major", 1: "column-major"}

QUANT_SCHEME_NAMES = {
    0: "none",
    1: "per-tensor",
    2: "per-channel",
    3: "per-group",
}

TENSOR_FLAG_LABELS = {
    0: "constant",
    1: "trainable",
    2: "has_zero_points",
    3: "tied",
}


def dtype_name(code: int) -> str:
    info = DTYPE_INFO.get(code)
    return info.name if info else "dtype_%d" % code


def dtype_info(code: int) -> DTypeInfo:
    info = DTYPE_INFO.get(code)
    if info is None:
        raise TensorSelectionError("unknown dtype code %r" % (code,))
    return info


def layout_name(code: int) -> str:
    return LAYOUT_NAMES.get(code, "layout_%d" % code)


def quant_scheme_name(code: int) -> str:
    return QUANT_SCHEME_NAMES.get(code, "scheme_%d" % code)


def parse_dtype(text: str) -> int:
    key = text.strip().lower()
    aliases = {
        "float32": "f32", "fp32": "f32", "float": "f32",
        "float16": "f16", "fp16": "f16", "half": "f16",
        "int8": "i8", "s8": "i8",
        "int4": "i4", "s4": "i4",
        "int32": "i32", "s32": "i32",
        "uint8": "u8",
    }
    key = aliases.get(key, key)
    info = DTYPE_BY_NAME.get(key)
    if info is None:
        raise TensorSelectionError("unknown dtype filter %r" % (text,))
    return info.code


def expected_data_size(dtype_code: int, numel: int) -> int:
    info = dtype_info(dtype_code)
    if info.code == DTYPE_I4:
        return (numel + 1) // 2
    if info.bits == 32:
        return numel * 4
    if info.bits == 16:
        return numel * 2
    return numel


def flag_labels(flags: int) -> List[str]:
    labels = []
    for bit in range(4):
        if flags & (1 << bit):
            labels.append(TENSOR_FLAG_LABELS[bit])
    unknown = flags & ~0xF
    if unknown:
        labels.append("unknown:0x%X" % unknown)
    return labels


def coords_from_linear(dims: Sequence[int], layout: int, linear: int) -> List[int]:
    rank = len(dims)
    if rank == 0:
        if linear != 0:
            raise TensorSelectionError("linear index out of range for scalar")
        return []
    if linear < 0:
        raise TensorSelectionError("negative linear index")
    rem = linear
    coords = [0] * rank
    if layout == 0:
        for axis in range(rank - 1, -1, -1):
            dim = int(dims[axis])
            coords[axis] = rem % dim
            rem //= dim
    elif layout == 1:
        for axis in range(rank):
            dim = int(dims[axis])
            coords[axis] = rem % dim
            rem //= dim
    else:
        raise TensorSelectionError("unknown layout %r" % (layout,))
    if rem != 0:
        raise TensorSelectionError("linear index out of range")
    return coords


def linear_from_coords(dims: Sequence[int], layout: int,
                       coords: Sequence[int]) -> int:
    if len(coords) != len(dims):
        raise TensorSelectionError("coordinate rank mismatch")
    for axis, (coord, dim) in enumerate(zip(coords, dims)):
        if coord < 0 or coord >= dim:
            raise TensorSelectionError(
                "coordinate %d out of range for dimension %d (size %d)"
                % (coord, axis, dim)
            )
    total = 0
    if layout == 0:
        for axis in range(len(dims)):
            total = total * dims[axis] + coords[axis]
    elif layout == 1:
        for axis in range(len(dims) - 1, -1, -1):
            total = total * dims[axis] + coords[axis]
    else:
        raise TensorSelectionError("unknown layout %r" % (layout,))
    return total


def quant_param_index(desc, linear: int) -> int:
    """Return the scale/zero-point index used by a linear element index."""
    scheme = desc.quant_scheme
    if scheme in (0, 1):
        return 0
    coords = coords_from_linear(desc.dims, desc.layout, linear)
    if scheme == 2:
        return coords[desc.quant_axis]
    if scheme == 3:
        last = desc.rank - 1
        return coords[last] // desc.quant_group_size
    raise TensorSelectionError("unknown quant scheme %r" % (scheme,))


def unpack_raw(dtype_code: int, buf: BytesLike, start: int = 0,
               count: Union[int, None] = None) -> list:
    """Decode ``count`` raw elements starting at element index ``start``.

    Quantized values are returned as signed integers; f32/f16 as Python
    floats; i32 as signed ints; u8 as unsigned ints.
    """
    info = dtype_info(dtype_code)
    if start < 0:
        raise TensorSelectionError("negative element start")
    view = memoryview(buf)
    if view.format != "B" or view.ndim != 1:
        view = view.cast("B")
    if count is None:
        if info.code == DTYPE_I4:
            total = len(view) * 2
        else:
            total = len(view) // (info.bits // 8)
        count = max(0, total - start)
    if count < 0:
        raise TensorSelectionError("negative element count")
    if count == 0:
        return []

    if info.code == DTYPE_F32:
        off = start * 4
        end = off + count * 4
        if end > len(view):
            raise TensorSelectionError("f32 sample range exceeds payload")
        return list(struct.unpack_from("<%df" % count, view, off))
    if info.code == DTYPE_F16:
        off = start * 2
        end = off + count * 2
        if end > len(view):
            raise TensorSelectionError("f16 sample range exceeds payload")
        return list(struct.unpack_from("<%de" % count, view, off))
    if info.code == DTYPE_I32:
        off = start * 4
        end = off + count * 4
        if end > len(view):
            raise TensorSelectionError("i32 sample range exceeds payload")
        return list(struct.unpack_from("<%di" % count, view, off))
    if info.code == DTYPE_I8:
        off = start
        end = off + count
        if end > len(view):
            raise TensorSelectionError("i8 sample range exceeds payload")
        return [b - 256 if b >= 128 else b for b in bytes(view[off:end])]
    if info.code == DTYPE_U8:
        off = start
        end = off + count
        if end > len(view):
            raise TensorSelectionError("u8 sample range exceeds payload")
        return list(bytes(view[off:end]))
    if info.code == DTYPE_I4:
        last_byte = (start + count - 1) // 2
        if last_byte >= len(view):
            raise TensorSelectionError("i4 sample range exceeds payload")
        out = []
        raw = bytes(view)
        for index in range(start, start + count):
            byte = raw[index >> 1]
            nibble = (byte >> 4) & 0x0F if (index & 1) else byte & 0x0F
            out.append(nibble - 16 if nibble >= 8 else nibble)
        return out
    raise TensorSelectionError("unsupported dtype code %r" % (dtype_code,))


def dequantize_samples(desc, data: BytesLike, scales: Sequence[float],
                       zero_points: Sequence[int], start: int = 0,
                       count: Union[int, None] = None) -> list:
    """Decode and, for quantized dtypes, dequantize elements.

    Returns floats for f32/f16 and quantized dtypes; ints for i32/u8.
    """
    if count is None:
        count = max(0, desc.numel - start)
    if start < 0 or count < 0 or start + count > desc.numel:
        raise TensorSelectionError(
            "sample range [%d, %d) exceeds element count %d"
            % (start, start + count, desc.numel)
        )
    raw = unpack_raw(desc.dtype, data, start, count)
    if desc.dtype not in (DTYPE_I8, DTYPE_I4):
        return raw
    if not scales or not zero_points:
        raise TensorSelectionError("quantized tensor is missing scales or zero points")
    out = []
    for offset, q in enumerate(raw):
        param = quant_param_index(desc, start + offset)
        if param >= len(scales) or param >= len(zero_points):
            raise TensorSelectionError(
                "quantization parameter index %d out of range" % param
            )
        out.append((q - int(zero_points[param])) * float(scales[param]))
    return out


def element_raw_bits(dtype_code: int, buf: BytesLike, index: int) -> Tuple[str, str]:
    """Return ``(hex_bytes, bit_string)`` for one element's raw storage."""
    info = dtype_info(dtype_code)
    view = memoryview(buf)
    if view.format != "B" or view.ndim != 1:
        view = view.cast("B")
    if index < 0 or index >= (len(view) * (2 if info.code == DTYPE_I4 else 1)):
        raise TensorSelectionError("element index out of range")
    if info.code == DTYPE_F32 or info.code == DTYPE_I32:
        off = index * 4
        raw = bytes(view[off:off + 4])
        value = int.from_bytes(raw, "little")
        return raw.hex(), format(value, "032b")
    if info.code == DTYPE_F16:
        off = index * 2
        raw = bytes(view[off:off + 2])
        value = int.from_bytes(raw, "little")
        return raw.hex(), format(value, "016b")
    if info.code == DTYPE_I8 or info.code == DTYPE_U8:
        raw = bytes(view[index:index + 1])
        value = raw[0]
        return raw.hex(), format(value, "08b")
    if info.code == DTYPE_I4:
        byte = bytes(view)[index >> 1]
        nibble = (byte >> 4) & 0x0F if (index & 1) else byte & 0x0F
        return "%02x" % byte, format(nibble, "04b")
    raise TensorSelectionError("unsupported dtype code %r" % (dtype_code,))


def format_sample_value(value: Union[int, float], dtype_code: int) -> str:
    """Format a decoded sample compactly for tables."""
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        if dtype_code == DTYPE_F16:
            return "%.5g" % value
        if abs(value) >= 1e6 or (value != 0.0 and abs(value) < 1e-4):
            return "%.4e" % value
        return "%.6g" % value
    return str(value)


def validate_scale_bits(raw_u32: int) -> bool:
    """Validate an f32 scale stored as raw bits: positive, finite, normal."""
    sign = (raw_u32 >> 31) & 1
    exponent = (raw_u32 >> 23) & 0xFF
    if sign != 0:
        return False
    if exponent == 0 or exponent == 0xFF:
        return False
    return True


def scale_is_valid(value: float) -> bool:
    if not math.isfinite(value) or value <= 0.0:
        return False
    # Positive normal binary32 has exponent in 1..254.
    try:
        packed = struct.pack("<f", value)
    except (OverflowError, ValueError):
        return False
    exponent = (struct.unpack("<I", packed)[0] >> 23) & 0xFF
    return 0 < exponent < 0xFF
