"""Command-line interface for the qbin v2 tensor inspector.

Usage examples::

    python -m commands.inspect.tensors model.qbin
    python -m commands.inspect.tensors model.qbin --list --dtype i4
    python -m commands.inspect.tensors model.qbin --tensor weight.lm_head --heatmap
    python -m commands.inspect.tensors model.qbin --tensor 3 --samples 32 --bits
    python -m commands.inspect.tensors model.qbin --compare 0 3 --tolerance 1e-5
    python -m commands.inspect.tensors model.qbin --tensor weight --export-json out.json
    python -m commands.inspect.tensors model.qbin --tui
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .errors import QbinError, TensorSelectionError, render_error_plain
from .qbin import QbinFile, TensorView, parse_qbin_file
from .render import (
    HAVE_RICH,
    build_bits_table,
    build_hex_table,
    build_histogram_text,
    build_heatmap_text,
    build_samples_table,
    print_compare,
    print_error,
    print_header_footer,
    print_metadata,
    print_overview,
    print_sections,
    print_tensor,
    print_tensor_list,
)
from .stats import (
    compare_tensors,
    descriptor_to_dict,
    export_tensor,
    export_tensor_csv,
    export_tensor_json,
    heatmap_preview,
    sample_values,
    slice_count,
    sparkline,
    tensor_histogram,
    tensor_stats,
)

try:  # Rich is optional for the plain path.
    from rich.console import Console as _RichConsole
except Exception:  # pragma: no cover
    _RichConsole = None  # type: ignore


def _auto_int(text: str) -> int:
    """Parse an int accepting decimal, ``0x`` hex, and ``_`` separators."""
    value = str(text).strip().replace("_", "")
    try:
        return int(value, 0)
    except ValueError:
        pass
    try:
        return int(value, 10)
    except ValueError:
        raise argparse.ArgumentTypeError("invalid integer value: %r" % (text,))


def _nonnegative_int(text: str) -> int:
    value = _auto_int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("value must be >= 0, got %d" % value)
    return value


def _positive_int(text: str) -> int:
    value = _auto_int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("value must be >= 1, got %d" % value)
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="inspect tensors",
        description=(
            "Inspect tensors in a qbin v2 file: searchable tensor directory, "
            "descriptor details, stats, sparklines, color heatmaps, histograms, "
            "dequantized samples, raw bits/hex, compare and export. Use --tui "
            "for the full-screen Textual viewer."
        ),
    )
    parser.add_argument("file", help="path to a qbin v2 file")
    parser.add_argument(
        "--version",
        action="version",
        version="qwan inspect tensors (qbin v2)",
    )

    # View mode
    parser.add_argument("--overview", action="store_true", help="show file overview")
    parser.add_argument("--sections", action="store_true", help="show section directory")
    parser.add_argument(
        "--header", "--header-footer", dest="header", action="store_true",
        help="show qbin header/footer fields",
    )
    parser.add_argument("--metadata", action="store_true", help="show metadata records")
    parser.add_argument(
        "--list", "--search", dest="list_tensors", action="store_true",
        help="list/search tensors",
    )
    parser.add_argument("--tui", action="store_true", help="launch the Textual TUI")
    parser.add_argument("--json", action="store_true", help="emit JSON where supported")

    # Filters for --list (also used to validate selectors)
    parser.add_argument("--query", default="", help="case-insensitive tensor name substring")
    parser.add_argument("--dtype", default=None, help="filter by dtype (f32 f16 i8 i4 i32 u8)")
    parser.add_argument("--quant", default=None, help="filter by quantization scheme/name")
    parser.add_argument("--min-rank", type=_nonnegative_int, default=None)
    parser.add_argument("--max-rank", type=_nonnegative_int, default=None)

    # Tensor selection for detail/export/compare
    selector = parser.add_mutually_exclusive_group()
    selector.add_argument(
        "--tensor", "--name", dest="tensor", default=None,
        help="tensor name or index (name lookup first, then numeric index)",
    )
    selector.add_argument(
        "--index", dest="index", type=_auto_int, default=None,
        help="tensor descriptor index (0-based)",
    )

    # Detail options
    parser.add_argument("--start", type=_nonnegative_int, default=0,
                        help="first element index for samples/bits (default 0)")
    parser.add_argument(
        "--samples", type=_nonnegative_int, default=None,
        help="number of samples/elements to show or export (detail default 16; "
             "export default full range up to --sample-limit)",
    )
    parser.add_argument("--heatmap", dest="heatmap", action="store_true", default=True,
                        help="show 2D heatmap preview (default)")
    parser.add_argument("--no-heatmap", dest="heatmap", action="store_false",
                        help="hide 2D heatmap preview")
    parser.add_argument("--histogram", dest="histogram", action="store_true", default=True,
                        help="show histogram (default)")
    parser.add_argument("--no-histogram", dest="histogram", action="store_false",
                        help="hide histogram")
    parser.add_argument("--samples-table", dest="samples_table", action="store_true",
                        default=True, help="show sample table (default)")
    parser.add_argument("--no-samples", dest="samples_table", action="store_false",
                        help="hide sample table")
    parser.add_argument("--bits", action="store_true",
                        help="show raw bits + hex table")
    parser.add_argument("--hex-offset", type=_auto_int, default=None,
                        help="byte offset into payload for raw hexdump (0x allowed)")
    parser.add_argument("--hex-length", type=_nonnegative_int, default=128,
                        help="number of payload bytes in raw hexdump (default 128)")
    parser.add_argument("--slice", "--slice-index", dest="slice_index",
                        type=_nonnegative_int, default=0,
                        help="leading-dimension slice index for heatmap (default 0)")
    parser.add_argument("--max-rows", type=_positive_int, default=20,
                        help="heatmap rows shown (default 20)")
    parser.add_argument("--max-cols", type=_positive_int, default=64,
                        help="heatmap columns shown (default 64)")
    parser.add_argument("--stats-samples", type=_nonnegative_int, default=50_000,
                        help="max elements for stats/histogram (0 = full scan; default 50000)")
    parser.add_argument("--bins", type=_positive_int, default=32,
                        help="histogram bins (default 32)")

    # Compare options
    parser.add_argument(
        "--compare", nargs=2, metavar=("A", "B"), default=None,
        help="compare two tensors (name or index each) in the file",
    )
    parser.add_argument(
        "--compare-file", default=None,
        help="second qbin file for B in --compare (A is from FILE)",
    )
    parser.add_argument("--tolerance", type=float, default=1e-6,
                        help="absolute comparison tolerance (default 1e-6)")
    parser.add_argument("--rel-tolerance", type=float, default=1e-5,
                        help="relative comparison tolerance (default 1e-5)")
    parser.add_argument("--compare-samples", type=_nonnegative_int, default=50_000,
                        help="max elements compared (0 = all; default 50000)")

    # Export options
    export = parser.add_mutually_exclusive_group()
    export.add_argument(
        "--export-json", nargs="?", const="", default=None, metavar="PATH",
        help="export selected tensor as JSON (optional path)",
    )
    export.add_argument(
        "--export-csv", nargs="?", const="", default=None, metavar="PATH",
        help="export selected tensor samples as CSV (optional path)",
    )
    parser.add_argument("--output", default=None,
                        help="output path for --export-json/--export-csv")
    parser.add_argument("--sample-limit", type=_nonnegative_int, default=10_000,
                        help="max samples in export output (default 10000; 0 = no cap)")

    # Integrity options
    parser.add_argument("--no-crc", action="store_true",
                        help="skip CRC32C/CRC32 verification (header/file/dir/"
                             "sections/tensor payloads/string hashes)")
    parser.add_argument("--no-gaps", action="store_true",
                        help="skip zero-padding verification between sections/records")

    return parser


def _selector_from_args(args: argparse.Namespace) -> Optional[Any]:
    if args.index is not None:
        return int(args.index)
    if args.tensor is not None:
        return args.tensor
    return None


def _error_console():
    if HAVE_RICH and _RichConsole is not None:
        try:
            return _RichConsole(stderr=True)
        except Exception:
            return None
    return None


def _emit_error(exc: BaseException) -> None:
    console = _error_console()
    if console is not None:
        print_error(exc, console)
    elif HAVE_RICH:
        print_error(exc)
    else:
        print(render_error_plain(exc), file=sys.stderr)


def _safe_filename(name: str, fallback: str = "tensor") -> str:
    cleaned = "".join(
        ch if (ch.isalnum() or ch in "._-") else "_" for ch in name
    ).strip("._")
    return cleaned or fallback


def _default_export_path(view: TensorView, fmt: str) -> str:
    return os.path.join(".", "%s.%s" % (_safe_filename(view.name), fmt))


def _json_dump(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=True))


def _section_to_dict(entry) -> Dict[str, Any]:
    return {
        "id": entry.id,
        "name": entry.name,
        "kind": entry.kind,
        "kind_name": entry.kind_name,
        "flags": entry.flags,
        "required": entry.required,
        "blob": entry.is_blob,
        "offset": entry.offset,
        "size": entry.size,
        "count": entry.count,
        "alignment": entry.alignment,
        "payload_version": entry.payload_version,
        "crc32c": "0x%08X" % entry.crc32c,
        "crc32": "0x%08X" % entry.crc32,
        "crc_checked": entry.crc_checked,
    }


def _meta_to_json_value(item) -> Any:
    value = item.value
    if item.value_type == 5 and isinstance(value, (bytes, bytearray)):
        return {"length": len(value), "hex": bytes(value).hex()}
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return str(value)
    return value


def _meta_to_dict(item) -> Dict[str, Any]:
    return {
        "key": item.key,
        "type": item.type_name,
        "value_type": item.value_type,
        "value": _meta_to_json_value(item),
    }


def _handle_overview(qbin: QbinFile, args: argparse.Namespace) -> None:
    if args.json:
        _json_dump(qbin.summary())
    else:
        print_overview(qbin)


def _handle_sections(qbin: QbinFile, args: argparse.Namespace) -> None:
    if args.json:
        _json_dump([_section_to_dict(entry) for entry in qbin.sections])
    else:
        print_sections(qbin)


def _handle_header(qbin: QbinFile, args: argparse.Namespace) -> None:
    if args.json:
        header = qbin.header
        footer = qbin.footer
        _json_dump(
            {
                "header": {
                    "version": "%d.%d" % (header.version_major, header.version_minor),
                    "header_size": header.header_size,
                    "section_count": header.section_count,
                    "flags": header.flags,
                    "flag_labels": header.flag_labels,
                    "checksum_alg": header.checksum_alg,
                    "header_crc32c": "0x%08X" % header.header_crc32c,
                    "directory_offset": header.directory_offset,
                    "directory_size": header.directory_size,
                    "directory_crc32c": "0x%08X" % header.directory_crc32c,
                    "file_size": header.file_size,
                    "footer_offset": header.footer_offset,
                    "created_unix": header.created_unix,
                    "feature_bits": header.feature_bits,
                    "feature_labels": header.feature_labels,
                    "first_section_offset": header.first_section_offset,
                },
                "footer": {
                    "footer_size": footer.footer_size,
                    "checksum_alg": footer.checksum_alg,
                    "directory_offset": footer.directory_offset,
                    "directory_size": footer.directory_size,
                    "directory_crc32c": "0x%08X" % footer.directory_crc32c,
                    "footer_crc32c": "0x%08X" % footer.footer_crc32c,
                    "file_size": footer.file_size,
                    "file_crc32c": "0x%08X" % footer.file_crc32c,
                    "reserved": footer.reserved,
                },
            }
        )
    else:
        print_header_footer(qbin)


def _handle_metadata(qbin: QbinFile, args: argparse.Namespace) -> None:
    if args.json:
        _json_dump([_meta_to_dict(item) for item in qbin.meta])
    else:
        print_metadata(qbin)


def _resolve_list_views(qbin: QbinFile, args: argparse.Namespace) -> List[TensorView]:
    return qbin.search_tensors(
        query=args.query or "",
        dtype=args.dtype,
        quant=args.quant,
        min_rank=args.min_rank,
        max_rank=args.max_rank,
    )


def _handle_list(qbin: QbinFile, args: argparse.Namespace) -> None:
    if args.json:
        views = _resolve_list_views(qbin, args)
        _json_dump([descriptor_to_dict(view.descriptor) for view in views])
    else:
        # Validate filters up front so CLI errors are reported with a nonzero exit.
        qbin.search_tensors(
            query=args.query or "",
            dtype=args.dtype,
            quant=args.quant,
            min_rank=args.min_rank,
            max_rank=args.max_rank,
        )
        print_tensor_list(
            qbin,
            query=args.query or "",
            dtype=args.dtype,
            quant=args.quant,
            min_rank=args.min_rank,
            max_rank=args.max_rank,
        )


def _handle_detail(qbin: QbinFile, selector: Any, args: argparse.Namespace) -> int:
    view = qbin.resolve_tensor(selector)
    desc = view.descriptor
    if args.start < 0 or args.start > desc.numel:
        raise QbinError(
            "bad_argument",
            "sample start %d is outside tensor element count %d"
            % (args.start, desc.numel),
        )
    if args.samples is not None and args.samples > desc.numel - args.start:
        raise QbinError(
            "bad_argument",
            "sample range [%d, %d) exceeds tensor element count %d"
            % (args.start, args.start + args.samples, desc.numel),
        )
    if args.hex_offset is not None:
        if args.hex_offset < 0 or args.hex_offset > desc.data_size:
            raise QbinError(
                "bad_argument",
                "hex offset %d is outside payload size %d"
                % (args.hex_offset, desc.data_size),
            )
    if args.heatmap:
        total_slices = slice_count(desc)
        if args.slice_index >= total_slices:
            raise QbinError(
                "bad_argument",
                "slice index %d is outside [0, %d)"
                % (args.slice_index, total_slices),
            )
    if args.json:
        start = args.start
        count = args.samples
        payload = export_tensor(
            view,
            start=start,
            count=count,
            sample_limit=args.sample_limit if args.sample_limit > 0 else 10**9,
            stats_max_elements=args.stats_samples,
        )
        histogram = tensor_histogram(
            view,
            bins=args.bins,
            start=start,
            count=count,
            max_elements=args.stats_samples,
        )
        payload["histogram"] = histogram.to_dict()
        payload["hexdump"] = []
        if args.hex_offset is not None:
            from .stats import raw_hexdump

            effective_length = min(args.hex_length, desc.data_size - args.hex_offset)
            payload["hexdump"] = [
                {
                    "offset": row.offset,
                    "hex": row.hex_text,
                    "ascii": row.ascii_text,
                }
                for row in raw_hexdump(view, args.hex_offset, effective_length)
            ]
        if args.heatmap:
            try:
                preview = heatmap_preview(
                    view,
                    max_rows=args.max_rows,
                    max_cols=args.max_cols,
                    slice_index=args.slice_index,
                )
                payload["heatmap"] = {
                    "slice_index": preview.slice_index,
                    "slice_count": preview.slice_count,
                    "slice_coords": list(preview.slice_coords),
                    "matrix_rows": preview.matrix_rows,
                    "matrix_cols": preview.matrix_cols,
                    "row_indices": preview.row_indices,
                    "col_indices": preview.col_indices,
                    "cells": preview.cells,
                    "min": preview.minimum,
                    "max": preview.maximum,
                    "sampled": preview.sampled,
                }
            except Exception as exc:
                payload["heatmap_error"] = render_error_plain(exc)
        _json_dump(payload)
        return 0

    sample_count = 16 if args.samples is None else args.samples
    sample_count = min(sample_count, desc.numel - args.start)
    result = print_tensor(
        qbin,
        selector,
        sample_start=args.start,
        sample_count=sample_count,
        show_heatmap=args.heatmap,
        show_histogram=args.histogram,
        show_samples=args.samples_table,
        show_bits=args.bits,
        hex_offset=args.hex_offset,
        hex_length=args.hex_length,
        slice_index=args.slice_index,
        max_rows=args.max_rows,
        max_cols=args.max_cols,
        stats_max_elements=args.stats_samples,
        histogram_bins=args.bins,
    )
    return 0 if result is not None else 1


def _handle_compare(qbin: QbinFile, args: argparse.Namespace) -> int:
    selector_a, selector_b = args.compare
    view_a = qbin.resolve_tensor(selector_a)
    qbin_b = qbin
    if args.compare_file:
        qbin_b = parse_qbin_file(
            args.compare_file,
            verify_crc=not args.no_crc,
            verify_gaps=not args.no_gaps,
        )
    view_b = qbin_b.resolve_tensor(selector_b)
    result = compare_tensors(
        view_a,
        view_b,
        max_elements=args.compare_samples,
        tolerance=args.tolerance,
        rel_tolerance=args.rel_tolerance,
    )
    if args.json:
        payload = result.to_dict()
        payload["allclose"] = result.allclose
        _json_dump(payload)
    else:
        print_compare(result)
    return 0


def _handle_export(qbin: QbinFile, selector: Any, args: argparse.Namespace,
                  fmt: str) -> int:
    view = qbin.resolve_tensor(selector)
    explicit = args.export_json if fmt == "json" else args.export_csv
    if explicit:
        target = explicit
    elif args.output:
        target = args.output
    else:
        target = _default_export_path(view, fmt)
    count = args.samples
    try:
        if fmt == "json":
            content = export_tensor_json(
                view,
                start=args.start,
                count=count,
                sample_limit=args.sample_limit,
                stats_max_elements=args.stats_samples,
            )
        else:
            content = export_tensor_csv(
                view,
                start=args.start,
                count=count,
                sample_limit=args.sample_limit,
            )
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(content)
    except QbinError:
        raise
    except OSError as exc:
        raise QbinError(
            "io_error",
            "cannot write %s: %s" % (target, exc.strerror or exc),
        )
    size = len(content.encode("utf-8"))
    print("exported %s (%s) to %s" % (view.name, fmt.upper(), target))
    print("bytes: %d  samples/range: start=%d count=%s" % (
        size, args.start, "all" if count is None else count
    ))
    return 0


def _run(args: argparse.Namespace) -> int:
    selector = _selector_from_args(args)

    if args.tui:
        try:
            from .app import run_tui
        except Exception as exc:
            raise QbinError(
                "unsupported_feature",
                "Textual TUI is unavailable: %s" % (exc,),
            )
        run_tui(
            args.file,
            verify_crc=not args.no_crc,
            stats_budget=args.stats_samples if args.stats_samples > 0 else 20_000,
        )
        return 0

    qbin = parse_qbin_file(
        args.file,
        verify_crc=not args.no_crc,
        verify_gaps=not args.no_gaps,
    )

    if args.compare is not None:
        try:
            return _handle_compare(qbin, args)
        except QbinError:
            raise
        except Exception as exc:
            _emit_error(exc)
            return 1

    export_fmt = None
    if args.export_json is not None:
        export_fmt = "json"
    elif args.export_csv is not None:
        export_fmt = "csv"
    if export_fmt is not None:
        if selector is None:
            raise QbinError(
                "bad_argument",
                "export requires --tensor/--name or --index",
            )
        return _handle_export(qbin, selector, args, export_fmt)

    try:
        if selector is not None:
            return _handle_detail(qbin, selector, args)
        if args.sections:
            _handle_sections(qbin, args)
            return 0
        if args.header:
            _handle_header(qbin, args)
            return 0
        if args.metadata:
            _handle_metadata(qbin, args)
            return 0
        filter_requested = bool(
            args.list_tensors
            or args.query
            or args.dtype
            or args.quant
            or args.min_rank is not None
            or args.max_rank is not None
        )
        if filter_requested:
            _handle_list(qbin, args)
            return 0
        if args.overview:
            _handle_overview(qbin, args)
            return 0
        # Default view: overview followed by the tensor directory.
        if args.json:
            payload = qbin.summary()
            payload["tensors"] = [
                descriptor_to_dict(view.descriptor) for view in qbin.tensors
            ]
            _json_dump(payload)
        else:
            print_overview(qbin)
            if qbin.tensors:
                print_tensor_list(qbin)
        return 0
    except QbinError:
        raise
    except Exception as exc:
        _emit_error(exc)
        return 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        return 2
    try:
        return _run(args)
    except KeyboardInterrupt:
        _emit_error(QbinError("io_error", "interrupted"))
        return 130
    except QbinError as exc:
        _emit_error(exc)
        return 1
    except TensorSelectionError as exc:
        _emit_error(QbinError("bad_argument", str(exc)))
        return 1
    except (FileNotFoundError, PermissionError, IsADirectoryError, OSError) as exc:
        _emit_error(exc)
        return 1
    except Exception as exc:
        _emit_error(exc)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
