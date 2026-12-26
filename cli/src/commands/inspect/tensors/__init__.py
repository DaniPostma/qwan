"""QWAN qbin v2 tensor inspector.

This package provides:

* :mod:`commands.inspect.tensors.qbin` — a strict qbin v2 parser/validator and
  tensor descriptor data model (header, directory, strings, metadata, tensor
  directory and payloads, CRC32C/CRC32 checks).
* :mod:`commands.inspect.tensors.dtype` — dtype metadata, layout indexing,
  raw decoding, and dequantization for f32/f16/i8/i4/i32/u8.
* :mod:`commands.inspect.tensors.stats` — statistics, histograms, sparklines,
  heatmaps, raw samples/hexdumps, export, and tensor comparison.
* :mod:`commands.inspect.tensors.render` — plain Rich output (no Textual
  import required).
* :mod:`commands.inspect.tensors.app` — full-screen Textual TUI, imported
  lazily so the plain/CLI paths never require Textual.
* :mod:`commands.inspect.tensors.cli` — argparse CLI entry point.

Public API is re-exported here; use ``from commands.inspect.tensors import
load_qbin`` for the parser.
"""

from __future__ import annotations

from .crc import crc32, crc32c, crc_hex, crc_self_test
from .dtype import (
    DTYPE_F16,
    DTYPE_F32,
    DTYPE_I4,
    DTYPE_I8,
    DTYPE_I32,
    DTYPE_INFO,
    DTYPE_U8,
    DTypeInfo,
    dequantize_samples,
    dtype_info,
    dtype_name,
    element_raw_bits,
    expected_data_size,
    format_sample_value,
    layout_name,
    parse_dtype,
    quant_scheme_name,
    unpack_raw,
)
from .errors import (
    KNOWN_ERROR_CODES,
    QbinError,
    TensorSelectionError,
    render_error_plain,
)
from .qbin import (
    FEATURE_GROUPS,
    FOOTER_SIZE,
    HEADER_SIZE,
    KNOWN_SECTIONS,
    SECTION_ENTRY_SIZE,
    Footer,
    Header,
    MetaValue,
    QbinFile,
    SectionEntry,
    StringPool,
    TensorDescriptor,
    TensorView,
    load_qbin,
    parse_qbin_bytes,
    parse_qbin_file,
)
from .stats import (
    SPARK_BLOCKS,
    CompareResult,
    HeatmapPreview,
    HexRow,
    Histogram,
    SampleRow,
    TensorStats,
    compare_tensors,
    compute_histogram,
    compute_stats,
    descriptor_to_dict,
    element_bit_rows,
    export_tensor,
    export_tensor_csv,
    export_tensor_json,
    format_bytes,
    format_int,
    gradient_char,
    gradient_rgb,
    heatmap_color,
    heatmap_preview,
    raw_hexdump,
    sample_rows,
    sample_values,
    slice_count,
    sparkline,
    tensor_histogram,
    tensor_stats,
)

__version__ = "2.0.0"

_LAZY_TUI = {"TensorInspectorApp", "run_tui"}

__all__ = [
    "__version__",
    # errors
    "QbinError",
    "TensorSelectionError",
    "KNOWN_ERROR_CODES",
    "render_error_plain",
    # crc
    "crc32c",
    "crc32",
    "crc_hex",
    "crc_self_test",
    # dtype
    "DTYPE_F32",
    "DTYPE_F16",
    "DTYPE_I8",
    "DTYPE_I4",
    "DTYPE_I32",
    "DTYPE_U8",
    "DTYPE_INFO",
    "DTypeInfo",
    "dtype_info",
    "dtype_name",
    "layout_name",
    "quant_scheme_name",
    "parse_dtype",
    "expected_data_size",
    "unpack_raw",
    "dequantize_samples",
    "element_raw_bits",
    "format_sample_value",
    # qbin parser/model
    "HEADER_SIZE",
    "FOOTER_SIZE",
    "SECTION_ENTRY_SIZE",
    "KNOWN_SECTIONS",
    "FEATURE_GROUPS",
    "Header",
    "Footer",
    "SectionEntry",
    "StringPool",
    "MetaValue",
    "TensorDescriptor",
    "TensorView",
    "QbinFile",
    "parse_qbin_bytes",
    "parse_qbin_file",
    "load_qbin",
    # stats / export / compare
    "SPARK_BLOCKS",
    "TensorStats",
    "Histogram",
    "HeatmapPreview",
    "SampleRow",
    "HexRow",
    "CompareResult",
    "compute_stats",
    "compute_histogram",
    "tensor_stats",
    "tensor_histogram",
    "sparkline",
    "gradient_rgb",
    "gradient_char",
    "heatmap_color",
    "heatmap_preview",
    "slice_count",
    "sample_values",
    "sample_rows",
    "element_bit_rows",
    "raw_hexdump",
    "format_bytes",
    "format_int",
    "descriptor_to_dict",
    "export_tensor",
    "export_tensor_json",
    "export_tensor_csv",
    "compare_tensors",
    # TUI (lazy)
    "TensorInspectorApp",
    "run_tui",
]


def __getattr__(name: str):
    if name in _LAZY_TUI:
        from . import app as _app

        return getattr(_app, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def main(argv=None) -> int:
    """Run the tensor inspector CLI (convenience re-export)."""
    from .cli import main as _main

    return _main(argv)
