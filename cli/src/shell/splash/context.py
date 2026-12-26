"""First-run, recent-workspace and session-restore context for the splash.

Callers may pass a loose app-state mapping (from the platform/state layer),
explicit dataclasses, or nothing at all.  Detection reads only local marker
files and environment variables and never mutates user state.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class RecentWorkspace:
    """One entry in the recent-workspaces list."""

    path: str
    name: str = ""
    last_opened: str | None = None
    model: str | None = None

    @property
    def display_name(self) -> str:
        if self.name:
            return self.name
        cleaned = self.path.rstrip("/\\")
        return Path(cleaned).name if cleaned else self.path

    @property
    def detail(self) -> str:
        parts = [self.path]
        if self.model:
            parts.append(self.model)
        if self.last_opened:
            parts.append(f"last opened {self.last_opened}")
        return " · ".join(p for p in parts if p)

    @classmethod
    def from_value(cls, value: Any) -> "RecentWorkspace | None":
        if isinstance(value, cls):
            return value
        if isinstance(value, str) and value.strip():
            return cls(path=value.strip())
        if isinstance(value, Mapping):
            path = value.get("path") or value.get("workspace") or value.get("dir") or value.get("cwd")
            if not path:
                return None
            return cls(
                path=str(path),
                name=str(value.get("name") or ""),
                last_opened=_optional_str(
                    value.get("last_opened") or value.get("lastOpened") or value.get("opened_at")
                ),
                model=_optional_str(value.get("model") or value.get("model_name") or value.get("bank")),
            )
        return None


@dataclass(frozen=True)
class SessionRestoreHint:
    """Hint advertising a restorable previous session."""

    session_id: str | None = None
    workspace: str | None = None
    model: str | None = None
    turns: int | None = None
    saved_at: str | None = None
    summary: str | None = None

    @property
    def title(self) -> str:
        if self.session_id:
            return f"Resume session {self.session_id}"
        return "Resume last session"

    @property
    def detail(self) -> str:
        parts: list[str] = []
        if self.model:
            parts.append(self.model)
        if self.workspace:
            parts.append(self.workspace)
        if self.turns is not None:
            parts.append(f"{self.turns} turn" + ("" if self.turns == 1 else "s"))
        if self.saved_at:
            parts.append(f"saved {self.saved_at}")
        if self.summary:
            parts.append(self.summary)
        return " · ".join(parts)

    @classmethod
    def from_value(cls, value: Any) -> "SessionRestoreHint | None":
        if isinstance(value, cls):
            return value
        if isinstance(value, bool):
            return cls() if value else None
        if isinstance(value, str) and value.strip():
            return cls(session_id=value.strip())
        if isinstance(value, Mapping):
            if value.get("available") is False or value.get("resumable") is False:
                return None
            turns_raw = value.get("turns")
            if turns_raw is None:
                turns_raw = value.get("turn_count") or value.get("messages")
            turns: int | None = None
            if isinstance(turns_raw, (int, float)):
                turns = int(turns_raw)
            elif isinstance(turns_raw, (list, tuple)):
                turns = len(turns_raw)
            elif isinstance(turns_raw, str) and turns_raw.isdigit():
                turns = int(turns_raw)
            sid = value.get("session_id") or value.get("id") or value.get("session")
            workspace = (
                value.get("workspace")
                or value.get("workspace_path")
                or value.get("cwd")
            )
            model = value.get("model") or value.get("model_name") or value.get("bank")
            saved = (
                value.get("saved_at")
                or value.get("updated_at")
                or value.get("timestamp")
                or value.get("when")
            )
            summary = value.get("summary") or value.get("preview") or value.get("title")
            if not any((sid, workspace, model, turns, summary)):
                return None
            return cls(
                session_id=_optional_str(sid),
                workspace=_optional_str(workspace),
                model=_optional_str(model),
                turns=turns,
                saved_at=_optional_str(saved),
                summary=_optional_str(summary),
            )
        return None


@dataclass(frozen=True)
class OnboardingState:
    """First-run / onboarding detection result."""

    is_first_run: bool = False
    has_config: bool = False
    onboarding_complete: bool = False
    config_path: str | None = None
    marker_path: str | None = None

    @property
    def show_hint(self) -> bool:
        return self.is_first_run and not self.onboarding_complete


@dataclass(frozen=True)
class SplashContext:
    """Everything dynamic the splash shows besides boot progress."""

    cwd: str | None = None
    workspace_path: str | None = None
    config_path: str | None = None
    model_name: str | None = None
    recent_workspaces: tuple[RecentWorkspace, ...] = ()
    session: SessionRestoreHint | None = None
    onboarding: OnboardingState = field(default_factory=OnboardingState)
    notes: tuple[str, ...] = ()

    @property
    def workspace_name(self) -> str | None:
        if not self.workspace_path:
            return None
        cleaned = self.workspace_path.rstrip("/\\")
        return Path(cleaned).name if cleaned else self.workspace_path

    @classmethod
    def resolve(
        cls,
        *,
        workspace: str | Path | None = None,
        state: Mapping[str, Any] | None = None,
        env: Mapping[str, str] | None = None,
        home: str | Path | None = None,
        config_path: str | Path | None = None,
        first_run: bool | None = None,
        onboarding_complete: bool | None = None,
        session: SessionRestoreHint | Mapping[str, Any] | None = None,
        recent_workspaces: Iterable[Any] | None = None,
        model_name: str | None = None,
    ) -> "SplashContext":
        """Build context from loose inputs, env and local markers.

        All inputs are optional; with no arguments the result is safe and
        simply reports whether this looks like a first run.
        """
        env = os.environ if env is None else env
        state = state if isinstance(state, Mapping) else {}
        try:
            cwd = os.getcwd()
        except OSError:
            cwd = None
        ws_path = str(workspace) if workspace is not None else (
            _optional_str(state.get("workspace") or state.get("workspace_path"))
            or _optional_str(env.get("QWAN_WORKSPACE"))
            or cwd
        )
        home_path: Path | None
        if home is not None:
            home_path = Path(home)
        else:
            home_env = env.get("HOME") or env.get("USERPROFILE")
            if home_env:
                home_path = Path(home_env)
            else:
                try:
                    home_path = Path.home()
                except Exception:
                    home_path = None

        resolved_config = _resolve_config_path(
            explicit=config_path,
            state=state,
            env=env,
            home=home_path,
            workspace=ws_path,
        )
        marker = _resolve_marker_path(env=env, home=home_path, state=state)
        has_config = bool(resolved_config and Path(resolved_config).is_file())
        marker_exists = bool(marker and Path(marker).exists())
        state_complete = state.get("onboarding_complete")
        if onboarding_complete is None:
            if state_complete is not None:
                onboarding_complete = bool(state_complete)
            else:
                onboarding_complete = marker_exists
        if first_run is None:
            env_first = env.get("QWAN_FIRST_RUN")
            if env_first is not None:
                first_run = env_first.strip().lower() in ("1", "true", "yes", "on")
            elif onboarding_complete:
                first_run = False
            else:
                first_run = not has_config
                if state.get("has_run_before") is True or state.get("runs", 0):
                    first_run = False
        onboarding = OnboardingState(
            is_first_run=bool(first_run),
            has_config=has_config,
            onboarding_complete=bool(onboarding_complete),
            config_path=resolved_config,
            marker_path=marker,
        )

        recent: list[RecentWorkspace] = []
        raw_recent: Any = recent_workspaces
        if raw_recent is None:
            for key in ("recent_workspaces", "recent", "workspaces", "recentWorkspaces"):
                if key in state and state[key]:
                    raw_recent = state[key]
                    break
        if raw_recent is None:
            raw_recent = state.get("workspace") if isinstance(state.get("workspace"), Mapping) else None
        if isinstance(raw_recent, (str, Mapping, RecentWorkspace)):
            raw_recent = [raw_recent]
        if isinstance(raw_recent, Iterable):
            for item in raw_recent:
                entry = RecentWorkspace.from_value(item)
                if entry is not None and all(entry.path != r.path for r in recent):
                    recent.append(entry)
        # Current workspace is offered when no recent list exists.
        if not recent and ws_path:
            model = model_name or _optional_str(state.get("model") or state.get("model_name"))
            recent.append(RecentWorkspace(path=ws_path, model=model))

        session_hint: SessionRestoreHint | None
        if session is None:
            raw_session = None
            for key in ("session_restore", "session", "last_session", "resume", "session_hint"):
                if key in state and state[key] not in (None, False):
                    raw_session = state[key]
                    break
            session_hint = SessionRestoreHint.from_value(raw_session)
            if session_hint is None and env.get("QWAN_RESUME"):
                session_hint = SessionRestoreHint(session_id=env["QWAN_RESUME"])
        else:
            session_hint = SessionRestoreHint.from_value(session)

        return cls(
            cwd=cwd,
            workspace_path=_optional_str(ws_path),
            config_path=resolved_config,
            model_name=model_name or _optional_str(state.get("model") or state.get("model_name")),
            recent_workspaces=tuple(recent),
            session=session_hint,
            onboarding=onboarding,
        )


def _optional_str(value: Any) -> str | None:
    if value is None or value is False:
        return None
    text = str(value).strip()
    return text or None


def _config_candidates(
    home: Path | None,
    env: Mapping[str, str],
    workspace: str | None,
) -> list[Path]:
    candidates: list[Path] = []
    explicit = env.get("QWAN_CONFIG")
    if explicit:
        candidates.append(Path(explicit))
    xdg = env.get("XDG_CONFIG_HOME")
    if xdg:
        candidates.append(Path(xdg) / "qwan" / "config.toml")
    if home is not None:
        candidates.append(home / ".config" / "qwan" / "config.toml")
        candidates.append(home / ".qwan" / "config.toml")
    if workspace:
        candidates.append(Path(workspace) / ".qwan" / "config.toml")
        candidates.append(Path(workspace) / "qwan.toml")
    return candidates


def _resolve_config_path(
    *,
    explicit: str | Path | None,
    state: Mapping[str, Any],
    env: Mapping[str, str],
    home: Path | None,
    workspace: str | None,
) -> str | None:
    if explicit is not None:
        return str(explicit)
    for key in ("config_path", "config"):
        value = state.get(key)
        if isinstance(value, (str, Path)) and str(value).strip():
            return str(value)
    for candidate in _config_candidates(home, env, workspace):
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    env_path = env.get("QWAN_CONFIG")
    return env_path if env_path else None


def _resolve_marker_path(
    *,
    env: Mapping[str, str],
    home: Path | None,
    state: Mapping[str, Any],
) -> str | None:
    explicit = state.get("onboarding_marker")
    if isinstance(explicit, (str, Path)) and str(explicit).strip():
        return str(explicit)
    env_home = env.get("QWAN_HOME")
    if env_home:
        return str(Path(env_home) / "onboarding-complete")
    xdg = env.get("XDG_STATE_HOME") or env.get("XDG_CONFIG_HOME")
    if xdg:
        return str(Path(xdg) / "qwan" / "onboarding-complete")
    if home is not None:
        return str(home / ".config" / "qwan" / "onboarding-complete")
    return None
