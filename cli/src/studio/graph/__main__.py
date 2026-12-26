"""Standalone entry point: ``python -m studio.graph [path] [--demo]``."""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from .model import create_demo_document
from .parser import load_document
from .render import render_ascii
from .screen import TEXTUAL_AVAILABLE, run_graph_viewer


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m studio.graph",
        description="QWAN Studio graph viewer (Textual TUI) with plain text fallback.",
    )
    parser.add_argument("path", nargs="?", help="Model spec (.qms) or graph JSON file")
    parser.add_argument("--demo", action="store_true", help="Open the built-in tiny attention demo")
    parser.add_argument("--rankdir", default="LR", choices=["LR", "RL", "TB", "BT"], help="Layout direction")
    parser.add_argument("--ascii", action="store_true", help="Plain ASCII output instead of opening the TUI")
    parser.add_argument("--unicode", action="store_true", help="Plain Unicode output instead of opening the TUI")
    parser.add_argument("--color", action="store_true", help="ANSI color with plain text output")
    parser.add_argument("--validate", action="store_true", help="Print validation issues and exit")
    parser.add_argument("--export", choices=["unicode", "ascii", "spec", "json", "mermaid", "layers", "topology"],
                        help="Print the selected export format and exit")
    parser.add_argument("--export-path", default="qwan-graph-export", help="Base filename used by the TUI export key")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.demo or not args.path:
        doc = create_demo_document()
    else:
        try:
            doc = load_document(args.path)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    from .layout import LayoutOptions, layout_graph
    from .state import GraphViewerState
    from .validation import validate_graph

    if args.validate:
        issues = validate_graph(doc)
        if not issues:
            print("ok: no validation issues")
            return 0
        from .validation import format_issue

        for i, issue in enumerate(issues):
            print(format_issue(issue, i))
        return 1 if any(i.severity == "error" for i in issues) else 0

    if args.export or args.ascii or args.unicode or args.color:
        state = GraphViewerState(doc, layout_options=LayoutOptions(rankdir=args.rankdir))
        fmt = args.export or ("ascii" if args.ascii else "unicode")
        print(state.export(fmt, color=args.color))
        return 0

    if not TEXTUAL_AVAILABLE:
        print("Textual is not installed; showing plain Unicode rendering.", file=sys.stderr)
        layout = layout_graph(doc, LayoutOptions(rankdir=args.rankdir))
        print(render_ascii(doc, layout, unicode=not args.ascii, color=args.color))
        return 0

    run_graph_viewer(doc, export_path=args.export_path)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
