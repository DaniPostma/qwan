"""Standalone Textual application hosting :class:`ExplorerScreen`."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from textual.app import App

from .screen import ExplorerScreen


class ExplorerApp(App):
    """Interactive model explorer application.

    Run with ``python -m studio.explorer <model.qbin>`` or construct directly::

        ExplorerApp("compiled/qwan.qbin", compare_path="old.qbin").run()
    """

    TITLE = "QWAN Model Explorer"
    SUB_TITLE = "qbin v2 model inspection"
    CSS = ExplorerScreen.DEFAULT_CSS

    def __init__(
        self,
        path: Path | str,
        *,
        compare_path: Optional[Path | str] = None,
        verify_checksums: bool = True,
        stats_samples: int = 16384,
        export_path: Optional[Path | str] = None,
    ) -> None:
        super().__init__()
        self._path = Path(path).expanduser() if path is not None else None
        self._compare_path = Path(compare_path).expanduser() if compare_path else None
        self._verify_checksums = bool(verify_checksums)
        self._stats_samples = max(1, int(stats_samples))
        self._export_path = Path(export_path).expanduser() if export_path else None

    def on_mount(self) -> None:
        self.push_screen(
            ExplorerScreen(
                self._path,
                compare_path=self._compare_path,
                standalone=True,
                show_chrome=True,
                verify_checksums=self._verify_checksums,
                stats_samples=self._stats_samples,
                close_mode="exit",
                export_path=self._export_path,
            )
        )


__all__ = ["ExplorerApp"]
