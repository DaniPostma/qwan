"""``qwan inspect model`` — QWAN Binary v2 model explorer.

Public entry points:
    main(argv=None) -> int            CLI driver (Rich or Textual mode)
    load_model(path) -> QBinDocument  parse/validate a .qbin file
    demo_model() -> QBinDocument      deterministic built-in demo model
    run_model_explorer(...) -> int    library entry point with options
"""

from __future__ import annotations

import argparse
import os
import sys

from .activation import (
    ActivationCatalog,
    build_activation_catalog,
    load_activation_file,
)
from .app import TUI_AVAILABLE, ModelExplorerApp, run_textual
from .demo import build_demo_document
from .errors import ActivationError, QBinError, QBinIOError
from .formats import compute_histogram, compute_stats
from .qbin import (
    QBinDocument,
    load_qbin,
    parse_qbin_bytes,
)
from .rich_view import RICH_AVAILABLE, print_error, run_rich_inspect

__version__ = "2.0.0"

TAB_CHOICES = ("graph", "layers", "tensors", "sections", "activations", "search")


def load_model(path: str, *, verify_section_crcs: bool = True,
               verify_file_crc: bool = True) -> QBinDocument:
    """Load and validate a qbin v2 model for inspection."""
    return load_qbin(path, verify_section_crcs=verify_section_crcs,
                     verify_file_crc=verify_file_crc)


def demo_model() -> QBinDocument:
    """Return the deterministic built-in demo model."""
    return build_demo_document()


def build_parser(prog: str = "qwan inspect model") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Inspect a QWAN Binary v2 (.qbin) model in a Textual TUI "
                    "or render a plain Rich report (no network, no model downloads).",
    )
    parser.add_argument(
        "path", nargs="?", default=None,
        help="path to a .qbin model (omit or use --demo for the built-in demo model)",
    )
    parser.add_argument("--demo", action="store_true",
                        help="force the deterministic built-in demo model")
    parser.add_argument("--no-tui", "--rich", dest="no_tui", action="store_true",
                        help="render plain Rich report instead of launching the TUI")
    parser.add_argument("--tui", action="store_true",
                        help="force interactive Textual TUI (default on a TTY)")
    parser.add_argument("--plain", action="store_true",
                        help="plain text output (implies --no-tui, disables color)")
    parser.add_argument("--tab", choices=TAB_CHOICES, default=None,
                        help="initial TUI tab (default: graph)")
    parser.add_argument("--tensor", metavar="NAME", default=None,
                        help="select tensor by name")
    parser.add_argument("--node", metavar="NAME", default=None,
                        help="select graph node by name")
    parser.add_argument("--section", metavar="ID", type=int, default=None,
                        help="select section by numeric id")
    parser.add_argument("--activation", metavar="NAME", default=None,
                        help="select activation sample by name")
    parser.add_argument("--activation-file", "--activation-data", dest="activation_file",
                        metavar="PATH", default=None,
                        help="load sample activation data from a JSON or text file")
    parser.add_argument("--activation-tensor", metavar="NAME", default=None,
                        help="use tensor values as an activation sample")
    parser.add_argument("--query", "-q", metavar="TEXT", default=None,
                        help="run a search query (string/tensor/node/section/meta)")
    parser.add_argument("--histogram-bins", type=int, default=24, metavar="N",
                        help="number of weight histogram bins (default 24)")
    parser.add_argument("--width", type=int, default=None,
                        help="Rich output width in columns")
    parser.add_argument("--no-verify-file-crc", action="store_true",
                        help="skip whole-file CRC check (section CRCs still verified)")
    parser.add_argument("--no-verify-section-crc", action="store_true",
                        help="skip per-section CRC checks while browsing")
    return parser


def run_model_explorer(
    path: str | None = None,
    *,
    demo: bool = False,
    tui: bool | None = None,
    plain: bool = False,
    tab: str | None = None,
    tensor: str | None = None,
    node: str | None = None,
    section: int | None = None,
    activation: str | None = None,
    activation_file: str | None = None,
    activation_tensor: str | None = None,
    query: str | None = None,
    histogram_bins: int = 24,
    width: int | None = None,
    verify_section_crcs: bool = True,
    verify_file_crc: bool = True,
    doc: QBinDocument | None = None,
    err=None,
) -> int:
    """Load a model (or demo) and launch TUI or Rich report."""
    err = err or sys.stderr
    histogram_bins = max(1, int(histogram_bins or 24))

    if doc is None:
        if demo or path is None:
            doc = demo_model()
        else:
            doc = load_model(path, verify_section_crcs=verify_section_crcs,
                             verify_file_crc=verify_file_crc)

    activation_path = activation_file
    if activation_path is not None:
        # Validate eagerly so both TUI and Rich report fail clearly.
        try:
            load_activation_file(activation_path)
        except ActivationError as exc:
            print(f"[activation_error] {exc}", file=err)
            return 2

    want_tui = tui if tui is not None else (not plain and sys.stdout.isatty())
    if plain:
        want_tui = False

    if not want_tui or not RICH_AVAILABLE:
        if not want_tui and not RICH_AVAILABLE:
            print("[warning] Rich is not installed; using minimal text output",
                  file=err)
        return run_rich_inspect(
            doc, section=section, tensor=tensor, node=node,
            activation=activation, activation_file=activation_path,
            activation_tensor=activation_tensor, query=query,
            hist_bins=histogram_bins, plain=plain, width=width,
        )

    if not TUI_AVAILABLE:
        print("[warning] Textual is not installed; falling back to Rich mode", file=err)
        return run_rich_inspect(
            doc, section=section, tensor=tensor, node=node,
            activation=activation, activation_file=activation_path,
            activation_tensor=activation_tensor, query=query,
            hist_bins=histogram_bins, plain=plain, width=width,
        )

    try:
        catalog = build_activation_catalog(
            doc, activation_path=activation_path,
            activation_tensor=activation_tensor,
        )
    except ActivationError as exc:
        print(f"[activation_error] {exc}", file=err)
        return 2
    except QBinError as exc:
        print(str(exc), file=err)
        return 1

    return run_textual(
        doc, catalog,
        initial_tab=tab or "graph",
        initial_tensor=tensor, initial_node=node,
        initial_section=section, initial_activation=activation,
        initial_query=query, hist_bins=histogram_bins,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    warning = None
    if args.demo and args.path:
        warning = "--demo given; ignoring path argument"
        print(f"[warning] {warning}", file=sys.stderr)
    try:
        return run_model_explorer(
            None if args.demo else args.path,
            demo=args.demo,
            tui=True if args.tui else (False if (args.no_tui or args.plain) else None),
            plain=args.plain,
            tab=args.tab,
            tensor=args.tensor,
            node=args.node,
            section=args.section,
            activation=args.activation,
            activation_file=args.activation_file,
            activation_tensor=args.activation_tensor,
            query=args.query,
            histogram_bins=args.histogram_bins,
            width=args.width,
            verify_section_crcs=not args.no_verify_section_crc,
            verify_file_crc=not args.no_verify_file_crc,
        )
    except QBinError as exc:
        print_error(exc, plain=args.plain)
        return 1
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        print(f"[io_error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "main", "run_model_explorer", "load_model", "demo_model",
    "build_parser", "ModelExplorerApp", "QBinDocument", "QBinError",
    "QBinIOError", "ActivationCatalog", "ActivationError",
    "__version__",
]
