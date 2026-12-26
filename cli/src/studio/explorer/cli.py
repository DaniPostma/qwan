"""Command-line entry point for the standalone model explorer."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from .compare import compare_readers
from .qbin_reader import QbinError, QbinReader
from .report import build_report, report_to_markdown, write_report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qwan-explorer",
        description="Explore a QWAN qbin v2 bank interactively (Textual TUI) or export a report.",
    )
    parser.add_argument("path", help="path to a .qbin v2 bank")
    parser.add_argument(
        "--compare",
        metavar="PATH",
        default=None,
        help="second bank to compare against (A ↔ B)",
    )
    parser.add_argument(
        "--export",
        metavar="FILE",
        default=None,
        help="write a Markdown (or .json) report to FILE and exit without starting the TUI",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "md", "json"),
        default=None,
        help="report format for --export (default: inferred from FILE extension, else markdown)",
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="print a Markdown report to stdout instead of starting the TUI (automatic when not a TTY)",
    )
    parser.add_argument(
        "--no-stats",
        action="store_true",
        help="omit tensor statistics/histograms from exported/plain reports (faster)",
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=16384,
        metavar="N",
        help="maximum tensor elements sampled for statistics/histograms (default: 16384)",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="skip CRC32C/CRC32 checksum verification (structural validation still runs)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version="qwan-explorer 2.0.0",
    )
    return parser


def _print_error(exc: BaseException) -> None:
    if isinstance(exc, QbinError):
        where = ""
        if exc.section_id is not None:
            where += f" section={exc.section_id}"
        if exc.offset is not None:
            where += f" offset=0x{exc.offset:x}"
        print(f"error [{exc.code}]:{where} {exc.message}", file=sys.stderr)
    else:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)


def _open_pair(args: argparse.Namespace) -> tuple[QbinReader, Optional[QbinReader]]:
    reader = QbinReader(args.path, verify_checksums=not args.no_verify)
    compare_reader = None
    if args.compare:
        try:
            compare_reader = QbinReader(args.compare, verify_checksums=not args.no_verify)
        except Exception:
            reader.close()
            raise
    return reader, compare_reader


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    samples = max(1, int(args.samples))

    if args.export:
        reader = None
        compare_reader = None
        try:
            reader, compare_reader = _open_pair(args)
            comparison = (
                compare_readers(reader, compare_reader, include_stats=False)
                if compare_reader is not None
                else None
            )
            out = write_report(
                reader,
                args.export,
                fmt=args.format,
                include_stats=not args.no_stats,
                max_stats_samples=samples,
                comparison=comparison,
            )
            print(f"Exported report: {out}")
            return 0
        except Exception as exc:
            _print_error(exc)
            return 1
        finally:
            if compare_reader is not None:
                compare_reader.close()
            if reader is not None:
                reader.close()

    tty = bool(getattr(sys.stdin, "isatty", lambda: False)()) and bool(
        getattr(sys.stdout, "isatty", lambda: False)()
    )
    if args.plain or not tty:
        reader = None
        compare_reader = None
        try:
            reader, compare_reader = _open_pair(args)
            comparison = (
                compare_readers(reader, compare_reader, include_stats=False)
                if compare_reader is not None
                else None
            )
            report = build_report(
                reader,
                include_stats=not args.no_stats,
                max_stats_samples=samples,
                comparison=comparison,
            )
            sys.stdout.write(report_to_markdown(report))
            return 0
        except Exception as exc:
            _print_error(exc)
            return 1
        finally:
            if compare_reader is not None:
                compare_reader.close()
            if reader is not None:
                reader.close()

    try:
        from .app import ExplorerApp
    except Exception as exc:
        print(
            f"error: could not start the Textual explorer ({type(exc).__name__}: {exc}); "
            "re-run with --plain or --export for a text report",
            file=sys.stderr,
        )
        return 3

    app = ExplorerApp(
        Path(args.path).expanduser(),
        compare_path=Path(args.compare).expanduser() if args.compare else None,
        verify_checksums=not args.no_verify,
        stats_samples=samples,
    )
    try:
        app.run()
    except Exception as exc:
        _print_error(exc)
        return 1
    return 0


__all__ = ["build_parser", "main"]
