"""Persistent onboarding completion/profile state and qwan.json writer.

State lives in the user's config directory as JSON and is written atomically:

    ${XDG_CONFIG_HOME:-~/.config}/qwan/studio/onboarding.json

Overrides:
    QWAN_ONBOARDING_STATE   explicit state file path
    QWAN_ONBOARDING_MARKER  explicit completion marker path
    QWAN_CONFIG_DIR         base config directory

A completion marker is also written where the shell splash looks for it:

    $QWAN_HOME/onboarding-complete
    $QWAN_CONFIG_DIR/onboarding-complete          (when set explicitly)
    ${XDG_STATE_HOME:-${XDG_CONFIG_HOME:-~/.config}}/qwan/onboarding-complete

so the splash and ``qwan studio`` agree that first-run setup has been handled.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .catalog import get_knob_specs
from .models import (
    CreationOutcome,
    KnobSpec,
    OnboardingProfile,
    OnboardingState,
    OnboardingValidationError,
    STATE_VERSION,
    validate_knobs,
)


def _expand(path: str | Path) -> Path:
    return Path(path).expanduser()


def _home_from(env: Mapping[str, str], home: str | Path | None = None) -> Path:
    if home is not None:
        return _expand(home)
    raw = env.get("HOME") or env.get("USERPROFILE")
    if raw:
        return _expand(raw)
    try:
        return Path.home()
    except RuntimeError:
        return Path.cwd()


def _config_base(env: Mapping[str, str], home: Path) -> Path:
    explicit = env.get("QWAN_CONFIG_DIR")
    if explicit:
        return _expand(explicit)
    xdg = env.get("XDG_CONFIG_HOME")
    if xdg and Path(xdg).is_absolute():
        return _expand(xdg) / "qwan"
    if os.name == "nt" and env.get("APPDATA"):
        return _expand(env["APPDATA"]) / "QWAN"
    if env.get("XDG_CONFIG_HOME"):
        return home / ".config" / "qwan"
    return home / ".config" / "qwan"


def _marker_base(env: Mapping[str, str], home: Path, config_dir: Path) -> Path:
    """Match ``shell.splash.context`` marker discovery for completion state."""
    qwan_home = env.get("QWAN_HOME")
    if qwan_home:
        return _expand(qwan_home)
    if env.get("QWAN_CONFIG_DIR"):
        return config_dir
    state_xdg = env.get("XDG_STATE_HOME") or env.get("XDG_CONFIG_HOME")
    if state_xdg and Path(state_xdg).is_absolute():
        return _expand(state_xdg) / "qwan"
    return config_dir


def default_marker_path(env: Mapping[str, str] | None = None, home: str | Path | None = None) -> Path:
    env = os.environ if env is None else env
    explicit = env.get("QWAN_ONBOARDING_MARKER")
    if explicit:
        return _expand(explicit)
    home_path = _home_from(env, home)
    config_dir = _config_base(env, home_path)
    return _marker_base(env, home_path, config_dir) / "onboarding-complete"


@dataclass(frozen=True)
class OnboardingPaths:
    """Resolved persistence locations for onboarding."""

    state_file: Path
    marker_file: Path
    config_dir: Path

    @classmethod
    def discover(
        cls,
        *,
        env: Mapping[str, str] | None = None,
        home: str | Path | None = None,
        state_file: str | Path | None = None,
        marker_file: str | Path | None = None,
    ) -> "OnboardingPaths":
        env = os.environ if env is None else env
        home_path = _home_from(env, home)
        config_dir = _config_base(env, home_path)
        explicit_state = state_file or env.get("QWAN_ONBOARDING_STATE")
        if explicit_state:
            resolved_state = _expand(explicit_state)
        else:
            resolved_state = config_dir / "studio" / "onboarding.json"
        explicit_marker = marker_file or env.get("QWAN_ONBOARDING_MARKER")
        if explicit_marker:
            resolved_marker = _expand(explicit_marker)
        else:
            resolved_marker = _marker_base(env, home_path, config_dir) / "onboarding-complete"
        return cls(state_file=resolved_state, marker_file=resolved_marker, config_dir=config_dir)

    def as_dict(self) -> dict[str, str]:
        return {
            "state_file": str(self.state_file),
            "marker_file": str(self.marker_file),
            "config_dir": str(self.config_dir),
        }


def _atomic_write_text(path: Path, text: str, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    temp_path = Path(temp_name)
    try:
        os.chmod(temp_name, mode)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


@dataclass
class OnboardingStore:
    """Loads, mutates, and persists onboarding state."""

    paths: OnboardingPaths = field(default_factory=OnboardingPaths.discover)
    state: OnboardingState = field(default_factory=OnboardingState)
    load_error: str = ""
    save_error: str = ""
    loaded_from_marker: bool = False

    def __post_init__(self) -> None:
        if self.state is None:
            self.state = OnboardingState()
        self.load()

    # -- persistence -----------------------------------------------------
    def load(self) -> OnboardingState:
        self.load_error = ""
        self.loaded_from_marker = False
        raw: Any = None
        existed = False
        try:
            if self.paths.state_file.is_file():
                existed = True
                raw = json.loads(self.paths.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            self.load_error = f"Could not read onboarding state: {exc}"
            raw = None
        state = OnboardingState.from_dict(raw)
        marker_exists = False
        try:
            marker_exists = self.paths.marker_file.exists()
        except OSError:
            marker_exists = False
        if marker_exists and not state.dismissed:
            # Older splash builds or a prior install may only have the marker.
            state.completed = True
            try:
                state.completed_at = self.paths.marker_file.stat().st_mtime
            except OSError:
                state.completed_at = time.time()
            self.loaded_from_marker = True
        self.state = state
        return self.state

    def save(self) -> bool:
        self.state.version = STATE_VERSION
        self.state.updated_at = time.time()
        self.save_error = ""
        try:
            payload = json.dumps(self.state.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
            _atomic_write_text(self.paths.state_file, payload)
            return True
        except OSError as exc:
            self.save_error = f"Could not save onboarding state: {exc}"
            return False

    def _write_marker(self, state: OnboardingState) -> None:
        status = "skipped" if state.skipped and not state.completed else "complete"
        payload = {
            "status": status,
            "completed_at": state.completed_at,
            "skipped_at": state.skipped_at,
            "preset_id": state.profile.preset_id,
            "project": state.profile.project_name,
            "project_directory": state.profile.project_directory,
            "template": state.profile.template,
            "retrieval_mode": state.profile.retrieval_mode,
            "retrieval_enabled": state.profile.retrieval_enabled,
            "instant_train": state.profile.instant_train,
            "open_in_studio": state.profile.open_in_studio,
        }
        try:
            _atomic_write_text(
                self.paths.marker_file,
                json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                mode=0o644,
            )
        except OSError as exc:
            self.save_error = f"Could not write completion marker: {exc}"

    def _remove_marker(self) -> None:
        try:
            if self.paths.marker_file.exists():
                self.paths.marker_file.unlink()
        except OSError as exc:
            self.save_error = f"Could not remove completion marker: {exc}"

    # -- state transitions -----------------------------------------------
    @property
    def is_dismissed(self) -> bool:
        return self.state.dismissed

    @property
    def is_complete(self) -> bool:
        return self.state.completed

    def mark_seen_why(self) -> None:
        if not self.state.seen_why_knobs:
            self.state.seen_why_knobs = True
            self.save()

    def mark_run(self) -> None:
        self.state.runs = max(0, int(self.state.runs)) + 1
        self.save()

    def complete(
        self,
        profile: OnboardingProfile,
        *,
        creation: CreationOutcome | None = None,
        qwan_json_path: str = "",
    ) -> bool:
        now = time.time()
        profile.updated_at = now
        profile.qwan_json_path = qwan_json_path or profile.qwan_json_path
        if creation is not None:
            profile.project_name = profile.project_name or creation.project_name
            profile.project_directory = profile.project_directory or creation.directory
        self.state.version = STATE_VERSION
        self.state.completed = True
        self.state.skipped = False
        self.state.completed_at = now
        self.state.skipped_at = 0.0
        self.state.profile = profile
        self.state.runs = max(0, int(self.state.runs)) + 1
        self.state.updated_at = now
        saved = self.save()
        self._write_marker(self.state)
        return saved and not self.save_error

    def skip(self, *, reason: str = "", workspace: str = "") -> bool:
        now = time.time()
        self.state.version = STATE_VERSION
        self.state.skipped = True
        self.state.completed = False
        self.state.skipped_at = now
        self.state.completed_at = 0.0
        if workspace and not self.state.profile.project_directory:
            self.state.profile.project_directory = workspace
        if reason:
            self.state.profile.skipped_review = True
        self.state.updated_at = now
        saved = self.save()
        self._write_marker(self.state)
        return saved and not self.save_error

    def reopen(self) -> OnboardingState:
        """Clear completion/skip state for a re-run, keeping profile defaults."""
        now = time.time()
        self.state.completed = False
        self.state.skipped = False
        self.state.completed_at = 0.0
        self.state.skipped_at = 0.0
        self.state.updated_at = now
        self._remove_marker()
        self.save()
        return self.state

    def reset(self, *, remove_marker: bool = True) -> OnboardingState:
        self.state = OnboardingState()
        self.save_error = ""
        self.load_error = ""
        self.loaded_from_marker = False
        try:
            if self.paths.state_file.exists():
                self.paths.state_file.unlink()
        except OSError as exc:
            self.save_error = f"Could not remove onboarding state: {exc}"
        if remove_marker:
            self._remove_marker()
        return self.state

    def status(self) -> dict[str, Any]:
        return {
            "status": self.state.status,
            "completed": self.state.completed,
            "skipped": self.state.skipped,
            "dismissed": self.state.dismissed,
            "seen_why_knobs": self.state.seen_why_knobs,
            "runs": self.state.runs,
            "completed_at": self.state.completed_at,
            "skipped_at": self.state.skipped_at,
            "updated_at": self.state.updated_at,
            "profile": self.state.profile.to_dict(),
            "paths": self.paths.as_dict(),
            "load_error": self.load_error,
            "save_error": self.save_error,
        }


# ---------------------------------------------------------------------------
# qwan.json writing
# ---------------------------------------------------------------------------
def nest_knobs(knobs: Mapping[str, Any], specs: Mapping[str, KnobSpec] | None = None) -> dict[str, Any]:
    """Convert flat dotted knob paths into a nested qwan.json document."""
    specs = specs if specs is not None else get_knob_specs()
    nested: dict[str, Any] = {}
    for path in sorted(knobs):
        if path not in specs:
            raise OnboardingValidationError([f"unknown knob '{path}'"])
        value = specs[path].coerce(knobs[path]) if specs[path].kind != "string" else knobs[path]
        errors = specs[path].validate(value)
        if errors:
            raise OnboardingValidationError([f"{path}: {error}" for error in errors])
        parts = path.split(".")
        target = nested
        for part in parts[:-1]:
            child = target.get(part)
            if not isinstance(child, dict):
                child = {}
                target[part] = child
            target = child
        target[parts[-1]] = value
    return nested


def _deep_merge(base: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in updates.items():
        existing = result.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            result[key] = _deep_merge(existing, value)
        else:
            result[key] = value
    return result


def write_qwan_json(
    project_directory: str | Path,
    knobs: Mapping[str, Any],
    *,
    merge_existing: bool = True,
    filename: str = "qwan.json",
) -> Path:
    """Write the selected nested knobs to ``<project>/qwan.json`` atomically."""
    specs = get_knob_specs()
    document = nest_knobs(knobs, specs)
    directory = _expand(project_directory)
    path = directory / filename
    if merge_existing and path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            existing = None
        if isinstance(existing, dict):
            document = _deep_merge(existing, document)
    text = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    _atomic_write_text(path, text, mode=0o644)
    return path
