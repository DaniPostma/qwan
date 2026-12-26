"""QWAN Studio model explorer (A32).

Public surface
--------------
* :class:`QbinReader` / :class:`QbinError` — pure-Python qbin v2 reader.
* :class:`ExplorerScreen` — reusable Textual :class:`~textual.screen.Screen`
  that A30 can push onto its app, or embed via ``show_chrome=False``.
* :class:`ExplorerView` / :func:`create_view` — embeddable widget/factory for
  the studio ``Models`` tab loader.
* :class:`ExplorerApp` — standalone Textual app.
* :func:`compare_readers` — A ↔ B bank comparison.
* :func:`build_report` / :func:`write_report` — Markdown/JSON report export.
* :func:`main` — CLI entry point (``python -m studio.explorer``).

The reader/compare/report modules use only the standard library.  Textual/Rich
are imported lazily for the interactive screen so headless report/export paths
do not require a terminal UI.
"""

from __future__ import annotations

from .compare import (
    BankComparison,
    FieldChange,
    MetaDiff,
    SectionDiff,
    TensorDiff,
    compare_readers,
)
from .qbin_reader import (
    QbinError,
    QbinReader,
    SearchHit,
    TensorInfo,
    TensorStats,
    crc32,
    crc32c,
    hex_dump,
    hex_dump_lines,
    human_size,
)
from .report import (
    build_report,
    report_to_json,
    report_to_markdown,
    write_report,
)

__all__ = [
    "QbinReader",
    "QbinError",
    "TensorInfo",
    "TensorStats",
    "SearchHit",
    "crc32",
    "crc32c",
    "hex_dump",
    "hex_dump_lines",
    "human_size",
    "BankComparison",
    "FieldChange",
    "SectionDiff",
    "TensorDiff",
    "MetaDiff",
    "compare_readers",
    "build_report",
    "report_to_json",
    "report_to_markdown",
    "write_report",
    "ExplorerScreen",
    "ExplorerView",
    "create_view",
    "ExplorerApp",
    "main",
]


def __getattr__(name: str):
    if name == "ExplorerScreen":
        from .screen import ExplorerScreen

        return ExplorerScreen
    if name == "ExplorerView":
        from .view import ExplorerView

        return ExplorerView
    if name == "create_view":
        from .view import create_view

        return create_view
    if name == "ExplorerApp":
        from .app import ExplorerApp

        return ExplorerApp
    if name == "main":
        from .cli import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
