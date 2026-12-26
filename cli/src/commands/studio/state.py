"""Session state persistence for ``qwan studio``.

State is stored as JSON in ``$QWAN_HOME/studio-state.json`` (default
``~/.qwan/studio-state.json``) and written atomically. Corrupt or unreadable
state files fall back to defaults without crashing the studio.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .constants import MAX_RECENT, STATE_VERSION, TABS
from .discovery import qwan_home


def state_file_path() -> Path:
    return qwan_home() / "studio-state.json"


@dataclass
class RecentEntry:
    path: str
    title: str = ""
    kind: str = "file"
    tab: str = "home"
    timestamp: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        if not self.title:
            self.title = Path(self.path).name or self.path
        if self.tab not in TABS:
            self.tab = "home"
        if not isinstance(self.timestamp, (int, float)) or self.timestamp <= 0:
            self.timestamp = time.time()

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "title": self.title,
            "kind": self.kind,
            "tab": self.tab,
            "timestamp": float(self.timestamp),
        }

    @classmethod
    def from_dict(cls, data: Any, fallback_tab: str = "home") -> "RecentEntry | None":
        if not isinstance(data, dict):
            return None
        path = data.get("path")
        if not isinstance(path, str) or not path.strip():
            return None
        title = data.get("title") if isinstance(data.get("title"), str) else ""
        kind = data.get("kind") if isinstance(data.get("kind"), str) else "file"
        tab = data.get("tab") if isinstance(data.get("tab"), str) else fallback_tab
        timestamp = data.get("timestamp")
        if not isinstance(timestamp, (int, float)):
            timestamp = 0.0
        return cls(path=path, title=title, kind=kind, tab=tab if tab in TABS else fallback_tab, timestamp=float(timestamp) or time.time())


@dataclass
class StudioState:
    version: int = STATE_VERSION
    theme: str = "dark"
    workspace: str = ""
    active_tab: str = "home"
    model: str | None = None
    recent: list[RecentEntry] = field(default_factory=list)
    sidebar_visible: bool = True
    updated_at: float = 0.0

    def normalize(self, fallback_workspace: str) -> "StudioState":
        if self.theme not in ("dark", "light"):
            self.theme = "dark"
        if self.active_tab not in TABS:
            self.active_tab = "home"
        if not self.workspace or not Path(self.workspace).expanduser().is_dir():
            self.workspace = fallback_workspace
        else:
            self.workspace = str(Path(self.workspace).expanduser())
        if self.model is not None and (not isinstance(self.model, str) or not self.model.strip()):
            self.model = None
        clean: list[RecentEntry] = []
        seen: set[str] = set()
        for entry in self.recent:
            if not isinstance(entry, RecentEntry):
                continue
            if entry.path in seen:
                continue
            seen.add(entry.path)
            clean.append(entry)
            if len(clean) >= MAX_RECENT:
                break
        self.recent = clean
        self.version = STATE_VERSION
        if not isinstance(self.sidebar_visible, bool):
            self.sidebar_visible = True
        if not isinstance(self.updated_at, (int, float)):
            self.updated_at = 0.0
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "theme": self.theme,
            "workspace": self.workspace,
            "active_tab": self.active_tab,
            "model": self.model,
            "recent": [entry.to_dict() for entry in self.recent],
            "sidebar_visible": self.sidebar_visible,
            "updated_at": float(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data: Any, fallback_workspace: str) -> "StudioState":
        if not isinstance(data, dict):
            state = cls()
            return state.normalize(fallback_workspace)
        recent: list[RecentEntry] = []
        raw_recent = data.get("recent")
        if isinstance(raw_recent, list):
            for item in raw_recent:
                entry = RecentEntry.from_dict(item)
                if entry is not None:
                    recent.append(entry)
        model = data.get("model")
        state = cls(
            version=STATE_VERSION,
            theme=data.get("theme") if isinstance(data.get("theme"), str) else "dark",
            workspace=data.get("workspace") if isinstance(data.get("workspace"), str) else "",
            active_tab=data.get("active_tab") if isinstance(data.get("active_tab"), str) else "home",
            model=model if isinstance(model, str) and model.strip() else None,
            recent=recent,
            sidebar_visible=data.get("sidebar_visible") if isinstance(data.get("sidebar_visible"), bool) else True,
            updated_at=float(data.get("updated_at")) if isinstance(data.get("updated_at"), (int, float)) else 0.0,
        )
        return state.normalize(fallback_workspace)


class StudioStateStore:
    """Loads, mutates and persists studio session state."""

    def __init__(self, path: Path | str | None = None, fallback_workspace: Path | str | None = None) -> None:
        self.path = Path(path).expanduser() if path is not None else state_file_path()
        self.fallback_workspace = str(Path(fallback_workspace or Path.cwd()).expanduser())
        self.load_error: str | None = None
        self.save_error: str | None = None
        self.state = StudioState()
        self.load()

    # -- persistence -----------------------------------------------------
    def load(self) -> StudioState:
        self.load_error = None
        raw: Any = None
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                self.load_error = f"Could not read session state: {exc}"
                raw = None
        self.state = StudioState.from_dict(raw, self.fallback_workspace)
        return self.state

    def save(self) -> bool:
        self.state.updated_at = time.time()
        self.save_error = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self.state.to_dict(), indent=2, sort_keys=True) + "\n"
            fd, tmp_name = tempfile.mkstemp(prefix=".studio-state-", suffix=".tmp", dir=str(self.path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, self.path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            return True
        except OSError as exc:
            self.save_error = f"Could not save session state: {exc}"
            return False

    # -- mutations -------------------------------------------------------
    def touch(self) -> None:
        self.state.updated_at = time.time()

    def set_theme(self, theme: str) -> bool:
        if theme not in ("dark", "light"):
            return False
        self.state.theme = theme
        return self.save()

    def toggle_theme(self) -> str:
        self.state.theme = "light" if self.state.theme == "dark" else "dark"
        self.save()
        return self.state.theme

    def set_tab(self, tab: str) -> bool:
        if tab not in TABS:
            return False
        self.state.active_tab = tab
        return self.save()

    def set_workspace(self, workspace: str | Path) -> bool:
        path = Path(workspace).expanduser()
        if not path.is_dir():
            return False
        self.state.workspace = str(path.resolve())
        self.save()
        return True

    def set_model(self, model: str | None) -> bool:
        self.state.model = str(Path(model).expanduser()) if model else None
        return self.save()

    def toggle_sidebar(self) -> bool:
        self.state.sidebar_visible = not self.state.sidebar_visible
        self.save()
        return self.state.sidebar_visible

    def add_recent(
        self,
        path: str | Path,
        title: str | None = None,
        kind: str = "file",
        tab: str | None = None,
    ) -> RecentEntry:
        raw = str(Path(path).expanduser())
        entry = RecentEntry(
            path=raw,
            title=title or Path(raw).name or raw,
            kind=kind,
            tab=tab if tab in TABS else self.state.active_tab,
        )
        self.state.recent = [item for item in self.state.recent if item.path != raw]
        self.state.recent.insert(0, entry)
        del self.state.recent[MAX_RECENT:]
        self.save()
        return entry

    def remove_recent(self, path: str) -> bool:
        before = len(self.state.recent)
        self.state.recent = [item for item in self.state.recent if item.path != path]
        if len(self.state.recent) != before:
            self.save()
            return True
        return False

    def clear_recent(self) -> None:
        self.state.recent = []
        self.save()

    def recent_models(self) -> list[str]:
        return [entry.path for entry in self.state.recent if entry.kind == "model"]

    def state_path(self) -> Path:
        return self.path
