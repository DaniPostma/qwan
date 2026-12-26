"""Persistent shell state: layout, tabs, recents, onboarding, preferences.

State is stored as JSON under ``$XDG_STATE_HOME/qwan/studio/shell.json`` (or
``~/.local/state/qwan/studio/shell.json``) with atomic replace writes.  Reads
are defensive: a corrupt or partial file falls back to defaults rather than
crashing the shell.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

from .models import (
    DEFAULT_ONBOARDING_STEPS,
    LayoutState,
    RecentProject,
    SessionState,
    TabSpec,
)

STATE_VERSION = 1
MAX_RECENTS = 20
RECENT_SIDEBAR_COUNT = 5


def default_state_path(env: Optional[Mapping[str, str]] = None) -> Path:
    source = os.environ if env is None else env
    base = source.get("QWAN_STUDIO_STATE_DIR") or source.get("XDG_STATE_HOME")
    if base:
        root = Path(base)
        if source.get("QWAN_STUDIO_STATE_DIR"):
            return root / "shell.json"
        return root / "qwan" / "studio" / "shell.json"
    return Path.home() / ".local" / "state" / "qwan" / "studio" / "shell.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class StateStore:
    """Load, mutate, and persist :class:`SessionState`."""

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        autosave: bool = False,
    ) -> None:
        self.path = Path(path) if path is not None else default_state_path(env)
        self.autosave = autosave
        self.state: SessionState = SessionState(version=STATE_VERSION)
        self.last_error: str = ""

    # -- persistence -------------------------------------------------------

    def load(self) -> SessionState:
        self.last_error = ""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self.state = SessionState(version=STATE_VERSION)
            return self.state
        except OSError as exc:
            self.last_error = f"could not read state: {exc}"
            self.state = SessionState(version=STATE_VERSION)
            return self.state
        try:
            data = json.loads(raw)
            if not isinstance(data, Mapping):
                raise ValueError("state root is not an object")
            self.state = SessionState.from_dict(data)
            self.state.version = STATE_VERSION
        except Exception as exc:  # corrupt file: keep a default state
            self.last_error = f"ignored invalid state: {exc}"
            self.state = SessionState(version=STATE_VERSION)
        return self.state

    def save(self, state: Optional[SessionState] = None) -> bool:
        if state is not None:
            self.state = state
        self.state.version = STATE_VERSION
        self.state.updated_at = _utc_now()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self.state.to_dict(), indent=2, sort_keys=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".shell-", suffix=".json", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, self.path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    tmp_name = ""
                raise
            return True
        except OSError as exc:
            self.last_error = f"could not save state: {exc}"
            return False

    def maybe_save(self) -> bool:
        if self.autosave:
            return self.save()
        return False

    def reset(self, *, persist: bool = True) -> SessionState:
        self.state = SessionState(version=STATE_VERSION)
        if persist:
            self.save()
        return self.state

    # -- onboarding --------------------------------------------------------

    @property
    def onboarding_steps(self):
        return DEFAULT_ONBOARDING_STEPS

    def onboarding_step(self) -> int:
        return max(0, min(self.state.onboarding_step, len(DEFAULT_ONBOARDING_STEPS) - 1))

    def advance_onboarding(self) -> bool:
        """Advance one step; returns True when onboarding just completed."""

        total = len(DEFAULT_ONBOARDING_STEPS)
        if self.state.onboarding_complete:
            return False
        if self.state.onboarding_step + 1 >= total:
            self.state.onboarding_step = total - 1
            self.state.onboarding_complete = True
            self.maybe_save()
            return True
        self.state.onboarding_step += 1
        self.maybe_save()
        return False

    def previous_onboarding(self) -> int:
        self.state.onboarding_step = max(0, self.state.onboarding_step - 1)
        self.maybe_save()
        return self.state.onboarding_step

    def complete_onboarding(self, *, complete: bool = True) -> None:
        self.state.onboarding_complete = complete
        if complete:
            self.state.onboarding_step = len(DEFAULT_ONBOARDING_STEPS) - 1
        self.maybe_save()

    def reset_onboarding(self) -> None:
        self.state.onboarding_complete = False
        self.state.onboarding_step = 0
        self.maybe_save()

    # -- recents -----------------------------------------------------------

    def record_recent(
        self,
        project: RecentProject,
        *,
        limit: int = MAX_RECENTS,
    ) -> list[RecentProject]:
        now = project.last_opened or _utc_now()
        entry = RecentProject(
            name=project.name,
            path=project.path,
            model_target=project.model_target,
            kind=project.kind,
            last_opened=now,
            pinned=project.pinned,
            exists=project.exists,
            meta=project.meta,
        )
        recents = [r for r in self.state.recents if r.path != entry.path and r.name != entry.name]
        recents.insert(0, entry)
        pinned = [r for r in recents if r.pinned]
        normal = [r for r in recents if not r.pinned]
        self.state.recents = (pinned + normal)[: max(1, int(limit))]
        self.state.last_project = entry.path or entry.name
        self.maybe_save()
        return list(self.state.recents)

    def remove_recent(self, path_or_name: str) -> bool:
        before = len(self.state.recents)
        self.state.recents = [
            r for r in self.state.recents if r.path != path_or_name and r.name != path_or_name
        ]
        removed = len(self.state.recents) != before
        if removed:
            if self.state.last_project == path_or_name:
                self.state.last_project = self.state.recents[0].path if self.state.recents else ""
            self.maybe_save()
        return removed

    def clear_recents(self) -> None:
        self.state.recents = []
        self.state.last_project = ""
        self.maybe_save()

    def toggle_pin_recent(self, path_or_name: str) -> bool:
        updated = False
        result: list[RecentProject] = []
        for item in self.state.recents:
            if item.path == path_or_name or item.name == path_or_name:
                from dataclasses import replace as _replace

                item = _replace(item, pinned=not item.pinned)
                updated = True
            result.append(item)
        if updated:
            pinned = [r for r in result if r.pinned]
            normal = [r for r in result if not r.pinned]
            self.state.recents = pinned + normal
            self.maybe_save()
        return updated

    def recent_projects(
        self,
        *,
        limit: Optional[int] = None,
        existing_only: bool = False,
    ) -> list[RecentProject]:
        out: list[RecentProject] = []
        for item in self.state.recents:
            if existing_only and item.path and not Path(item.path).expanduser().exists():
                continue
            out.append(item)
            if limit is not None and len(out) >= limit:
                break
        return out

    def sidebar_recents(self) -> list[RecentProject]:
        return self.recent_projects(limit=RECENT_SIDEBAR_COUNT)

    # -- layout / preferences ---------------------------------------------

    def set_active_view(self, view_id: str) -> None:
        self.state.layout.active_view = view_id
        self.maybe_save()

    def set_sidebar_collapsed(self, collapsed: bool) -> None:
        self.state.layout.sidebar_collapsed = bool(collapsed)
        self.maybe_save()

    def toggle_sidebar(self) -> bool:
        self.state.layout.sidebar_collapsed = not self.state.layout.sidebar_collapsed
        self.maybe_save()
        return self.state.layout.sidebar_collapsed

    def set_context_visible(self, visible: bool) -> None:
        self.state.layout.context_visible = bool(visible)
        self.maybe_save()

    def toggle_context(self) -> bool:
        self.state.layout.context_visible = not self.state.layout.context_visible
        self.maybe_save()
        return self.state.layout.context_visible

    def set_sidebar_width(self, width: int) -> int:
        clamped = max(20, min(40, int(width)))
        self.state.layout.sidebar_width = clamped
        self.maybe_save()
        return clamped

    def set_context_width(self, width: int) -> int:
        clamped = max(28, min(48, int(width)))
        self.state.layout.context_width = clamped
        self.maybe_save()
        return clamped

    def set_theme(self, name: str) -> None:
        self.state.theme = str(name)
        self.maybe_save()

    def set_tabs(self, tabs: Iterable[TabSpec], active: Optional[str] = None) -> None:
        self.state.tabs = list(tabs)
        if active is not None:
            self.state.active_tab = active
        elif self.state.tabs and self.state.active_tab not in {t.id for t in self.state.tabs}:
            self.state.active_tab = self.state.tabs[0].id
        self.maybe_save()


__all__ = [
    "MAX_RECENTS",
    "RECENT_SIDEBAR_COUNT",
    "STATE_VERSION",
    "StateStore",
    "default_state_path",
]
