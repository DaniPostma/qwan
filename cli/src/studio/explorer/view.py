"""Embeddable studio widget wrapper for the model explorer.

The CLI studio (A30) mounts optional tab views as Textual *widgets* inside its
own :class:`ViewHost`, not as standalone screens.  :class:`ExplorerView`
provides the same explorer UI as :class:`~studio.explorer.screen.ExplorerScreen`
without Header/Footer chrome, and :func:`create_view` is the factory discovered
by the studio loader.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Input, Static, Tree

from .screen import _ExplorerContent


class ExplorerView(_ExplorerContent, Vertical):
    """Embeddable model explorer widget (used by the Studio ``Models`` tab)."""

    DEFAULT_CSS = (
        "ExplorerView { height: 1fr; width: 1fr; }\n"
        + _ExplorerContent.DEFAULT_CSS.replace("ExplorerScreen {", "ExplorerView {", 1)
    )

    BINDINGS = [
        Binding("r", "reload", "Reload"),
        Binding("s", "focus_search", "Search"),
        Binding("slash", "focus_search", "Search", show=False),
        Binding("c", "focus_compare", "Compare"),
        Binding("t", "focus_tree", "Tree"),
        Binding("e", "export_report", "Export"),
        Binding("z", "hex_prev", "Hex -", show=False),
        Binding("x", "hex_next", "Hex +", show=False),
        Binding("question_mark", "show_help", "Help", show=False),
    ]

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        context: Any = None,
        compare_path: Optional[Path | str] = None,
        verify_checksums: bool = True,
        stats_samples: int = 16384,
        export_path: Optional[Path | str] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            path=path,
            compare_path=compare_path,
            standalone=False,
            show_chrome=False,
            verify_checksums=verify_checksums,
            stats_samples=stats_samples,
            close_mode="none",
            export_path=export_path,
            **kwargs,
        )
        self.context = context
        self._context_model: Optional[str] = None
        if context is not None:
            model = getattr(context, "model", None)
            self._context_model = str(model) if model else None

    def compose(self) -> ComposeResult:
        with Vertical(id="explorer-root"):
            yield Static(Text("Model Explorer", style="bold"), id="title-bar")
            with Horizontal(id="input-bar"):
                yield Input(
                    placeholder="Search tensors, metadata, sections, strings, nodes…  (s)",
                    id="search-input",
                )
                yield Input(
                    placeholder="Compare bank path (optional, press c then Enter)…",
                    id="compare-input",
                )
            yield Static("", id="status-bar")
            with Horizontal(id="explorer-body"):
                yield Tree("(loading)", id="nav-tree")
                with VerticalScroll(id="right-pane"):
                    yield Static(id="detail-panel")
                    yield Static(id="hex-panel")

    def refresh_data(self) -> None:
        """Called by the studio host when the selected model changes."""
        if self.context is None:
            return
        model = getattr(self.context, "model", None)
        model_s = str(model) if model else None
        if model_s != self._context_model:
            self._context_model = model_s
            if model_s:
                # Surface a missing/invalid selection as a load error rather
                # than silently keeping the previously displayed bank.
                self.load_path(model_s)
            elif getattr(self, "is_mounted", False):
                self.path = None
                self._load_current()
            return
        if self.path is not None and getattr(self, "is_mounted", False):
            # Re-read the current bank if it changed on disk.
            self.reload()


def _resolve_context_path(context: Any) -> Optional[Path]:
    model = getattr(context, "model", None)
    if model:
        # Honor an explicit selection even if the file is currently missing:
        # the explorer then shows a clear, actionable load error.
        return Path(str(model)).expanduser()
    workspace = getattr(context, "workspace", None)
    if not workspace:
        return None
    ws = Path(str(workspace)).expanduser()
    # Prefer A30's discovery routine when available; fall back to a small
    # deterministic workspace scan.
    try:
        from commands.studio.discovery import discover_models  # type: ignore

        recent = []
        for entry in getattr(context, "recent", []) or []:
            path = getattr(entry, "path", None)
            if path:
                recent.append(str(path))
        candidates = discover_models(ws, recent, limit=20)
        if candidates:
            return Path(candidates[0].path)
    except Exception:
        pass
    patterns = ("*.qbin", "compiled/*.qbin", "models/*.qbin", "*/*.qbin", "models/*/*.qbin")
    found: list[Path] = []
    for pattern in patterns:
        try:
            for path in ws.glob(pattern):
                if path.is_file() and path not in found:
                    found.append(path)
        except OSError:
            continue
    if not found:
        return None
    found.sort(key=lambda p: (-(p.stat().st_mtime if p.exists() else 0.0), str(p)))
    return found[0]


def create_view(context: Any = None) -> ExplorerView:
    """Factory for the studio view loader: return an embeddable explorer widget."""
    path = _resolve_context_path(context) if context is not None else None
    return ExplorerView(path=path, context=context)


__all__ = ["ExplorerView", "create_view"]
