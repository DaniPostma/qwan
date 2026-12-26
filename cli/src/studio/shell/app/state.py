"""Atomic persistence for the Run 4 Studio shell.

State lives at ``$XDG_STATE_HOME/qwan/studio/studio.json`` (falling back to
``~/.local/state/qwan/studio/studio.json``).  Reads are defensive: malformed
or partially invalid files fall back to defaults with a diagnostic instead of
crashing the shell.  Writes validate the payload, write a sibling temp file,
fsync it, and publish it with ``os.replace``.  ``--no-state`` selects an
in-memory store that never touches disk.  No wall clock is read here.
"""

from __future__ import annotations

import errno
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

from studio.design.tokens.palette import ThemeName

from .models import (
    CONTEXT_DEFAULT,
    CONTEXT_MAX,
    CONTEXT_MIN,
    SIDEBAR_DEFAULT,
    SIDEBAR_MAX,
    SIDEBAR_MIN,
    ROUTE_ALIASES,
    SCREEN_SPECS,
    DensityMode,
    FocusRegion,
    UiState,
    resolve_route,
)
from .retrieval import STATION_ORDER

STATE_VERSION = 2
STATE_SCHEMA = "qwan-studio-shell-state/1"
STATE_FILENAME = "studio.json"

ALLOWED_PANES = ("main", "secondary", "context", "sidebar", "spine")
ALLOWED_KEYMAP_MODES = ("default", "vim")


@dataclass(frozen=True)
class SaveResult:
    """Outcome of one persistence attempt."""

    ok: bool
    path: str
    error_code: str = ""
    message: str = ""
    skipped: bool = False


def default_state_path(env: Optional[Mapping[str, str]] = None) -> Path:
    source = os.environ if env is None else env
    override = source.get("QWAN_STUDIO_STATE_DIR")
    if override:
        return Path(override).expanduser() / STATE_FILENAME
    base = source.get("XDG_STATE_HOME")
    if base:
        return Path(base).expanduser() / "qwan" / "studio" / STATE_FILENAME
    return Path.home() / ".local" / "state" / "qwan" / "studio" / STATE_FILENAME


def _text(value: Any, default: str = "", limit: int = 200) -> str:
    if isinstance(value, str):
        return value[:limit]
    return default


def _flag(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _integer(value: Any, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(minimum, min(maximum, value))


def _ratio(value: Any, default: float, minimum: float = 0.2, maximum: float = 0.8) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = float(value)
    if number != number:  # NaN guard without wall-clock or network imports
        return default
    return max(minimum, min(maximum, number))


def _string_map(value: Any, *, limit: int = 40) -> dict[str, str]:
    result: dict[str, str] = {}
    if isinstance(value, Mapping):
        for count, (key, item) in enumerate(value.items()):
            if count >= limit:
                break
            if isinstance(key, str) and isinstance(item, str):
                result[key[:80]] = item[:120]
    return result


def _int_map(value: Any, *, limit: int = 60) -> dict[str, int]:
    result: dict[str, int] = {}
    if isinstance(value, Mapping):
        for count, (key, item) in enumerate(value.items()):
            if count >= limit:
                break
            if isinstance(key, str) and isinstance(item, int) and not isinstance(item, bool):
                result[key[:80]] = max(0, min(1_000_000, int(item)))
    return result


def _scroll_map(value: Any, *, limit: int = 80) -> dict[str, tuple[int, int]]:
    result: dict[str, tuple[int, int]] = {}
    if isinstance(value, Mapping):
        for count, (key, item) in enumerate(value.items()):
            if count >= limit:
                break
            if not isinstance(key, str):
                continue
            if isinstance(item, (list, tuple)) and len(item) == 2:
                x, y = item
                if (
                    isinstance(x, int)
                    and not isinstance(x, bool)
                    and isinstance(y, int)
                    and not isinstance(y, bool)
                ):
                    result[key[:80]] = (
                        max(0, min(1_000_000, int(x))),
                        max(0, min(1_000_000, int(y))),
                    )
    return result


def _sanitize_tabs(value: Any) -> dict[str, str]:
    result: dict[str, str] = {}
    if not isinstance(value, Mapping):
        return result
    for screen_id, tab_id in value.items():
        if not isinstance(screen_id, str) or not isinstance(tab_id, str):
            continue
        spec = SCREEN_SPECS.get(screen_id)
        if spec is None or not spec.tabs:
            continue
        result[screen_id] = spec.tab_for(tab_id)
    return result


def _sanitize_screen_map(value: Any) -> dict[str, str]:
    result: dict[str, str] = {}
    if not isinstance(value, Mapping):
        return result
    for screen_id, target in value.items():
        if isinstance(screen_id, str) and isinstance(target, str):
            if screen_id in SCREEN_SPECS:
                result[screen_id] = target[:120]
    return result


def _sanitize_selection_map(value: Any) -> dict[str, int]:
    result: dict[str, int] = {}
    if not isinstance(value, Mapping):
        return result
    for screen_id, index in value.items():
        if (
            isinstance(screen_id, str)
            and screen_id in SCREEN_SPECS
            and isinstance(index, int)
            and not isinstance(index, bool)
        ):
            result[screen_id] = max(0, min(10_000, int(index)))
    return result


def state_from_dict(data: Any, base: Optional[UiState] = None) -> UiState:
    """Build a validated :class:`UiState` from persisted JSON data.

    Unknown keys, wrong value types, and stale identifiers are dropped rather
    than raised so a corrupt or older file never blocks startup.
    """

    state = base if base is not None else UiState()
    if not isinstance(data, Mapping):
        return state
    version = data.get("version")
    if isinstance(version, int) and not isinstance(version, bool):
        if version > STATE_VERSION:
            # Future schema: keep safe defaults, do not guess new semantics.
            return state
    raw_screen = _text(data.get("screen"), state.screen)
    try:
        screen = resolve_route(raw_screen)
    except KeyError:
        screen = state.screen
    state.screen = screen
    raw_station = _text(data.get("station"), state.station)
    state.station = raw_station if raw_station in STATION_ORDER else state.station
    pane = _text(data.get("active_pane"), state.active_pane)
    state.active_pane = pane if pane in ALLOWED_PANES else state.active_pane
    region = _text(data.get("active_region"), state.active_region.value)
    try:
        state.active_region = FocusRegion(region)
    except ValueError:
        state.active_region = state.active_region
    state.focus_target = _text(data.get("focus_target"), state.focus_target)
    state.selected_station_index = _integer(
        data.get("selected_station_index"), state.selected_station_index, 0, len(STATION_ORDER) - 1
    )
    state.selected_candidate = _integer(
        data.get("selected_candidate"), state.selected_candidate, 0, 999
    )
    state.hero_list_view = _flag(data.get("hero_list_view"), state.hero_list_view)
    keymap_mode = _text(data.get("keymap_mode"), state.keymap_mode)
    state.keymap_mode = keymap_mode if keymap_mode in ALLOWED_KEYMAP_MODES else state.keymap_mode
    state.sidebar_collapsed = _flag(data.get("sidebar_collapsed"), state.sidebar_collapsed)
    state.sidebar_width = _integer(
        data.get("sidebar_width"), state.sidebar_width, SIDEBAR_MIN, SIDEBAR_MAX
    )
    state.context_visible = _flag(data.get("context_visible"), state.context_visible)
    state.context_open = _flag(data.get("context_open"), state.context_open)
    state.context_width = _integer(
        data.get("context_width"), state.context_width, CONTEXT_MIN, CONTEXT_MAX
    )
    state.split_ratio = _ratio(data.get("split_ratio"), state.split_ratio)
    state.split_collapsed = _flag(data.get("split_collapsed"), state.split_collapsed)
    state.default_split_ratio = _ratio(
        data.get("default_split_ratio"), state.default_split_ratio
    )
    if "active_tabs" in data:
        state.active_tabs = _sanitize_tabs(data.get("active_tabs"))
    if "screen_focus" in data:
        state.screen_focus = _sanitize_screen_map(data.get("screen_focus"))
    if "screen_selection" in data:
        state.screen_selection = _sanitize_selection_map(data.get("screen_selection"))
    if "scroll" in data:
        state.scroll = _scroll_map(data.get("scroll"))
    theme = _text(data.get("theme"), state.theme, limit=48)
    try:
        state.theme = ThemeName.parse(theme).value
    except ValueError:
        state.theme = state.theme
    density = _text(data.get("density"), state.density, limit=24)
    state.density = DensityMode.parse(density).value
    state.last_action = _text(data.get("last_action"), state.last_action, limit=80)
    state.profile = _text(data.get("profile"), state.profile, limit=48)
    state.project_name = _text(data.get("project_name"), state.project_name, limit=120)
    state.project_path = _text(data.get("project_path"), state.project_path, limit=400)
    state.model_target = _text(data.get("model_target"), state.model_target, limit=160)
    state.version = STATE_VERSION
    return state


def validate_payload(payload: Any) -> list[str]:
    """Return validation error strings for a would-be persisted payload."""

    errors: list[str] = []
    if not isinstance(payload, Mapping):
        return ["state payload must be a JSON object"]
    version = payload.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        errors.append("version must be an integer")
    elif version != STATE_VERSION:
        errors.append(f"version must be {STATE_VERSION}")
    screen = payload.get("screen")
    if not isinstance(screen, str) or screen not in ROUTE_ALIASES:
        errors.append("screen must be a canonical route")
    station = payload.get("station")
    if not isinstance(station, str) or station not in STATION_ORDER:
        errors.append("station must be a retrieval station id")
    density = payload.get("density")
    if not isinstance(density, str) or density.lower() not in (
        "comfortable",
        "compact",
        "dense",
    ):
        errors.append("density must be comfortable, compact, or dense")
    ratio = payload.get("split_ratio")
    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)):
        errors.append("split_ratio must be a number")
    elif not (0.1 <= float(ratio) <= 0.9):
        errors.append("split_ratio must be between 0.1 and 0.9")
    sidebar = payload.get("sidebar_width")
    if isinstance(sidebar, bool) or not isinstance(sidebar, int):
        errors.append("sidebar_width must be an integer")
    elif not (SIDEBAR_MIN <= sidebar <= SIDEBAR_MAX):
        errors.append(f"sidebar_width must be {SIDEBAR_MIN}..{SIDEBAR_MAX}")
    context = payload.get("context_width")
    if isinstance(context, bool) or not isinstance(context, int):
        errors.append("context_width must be an integer")
    elif not (CONTEXT_MIN <= context <= CONTEXT_MAX):
        errors.append(f"context_width must be {CONTEXT_MIN}..{CONTEXT_MAX}")
    return errors


def sanitize_payload(state: UiState) -> dict[str, Any]:
    """Return the exact, schema-checked payload written to disk."""

    raw = state.to_dict()
    cleaned = state_from_dict(raw, UiState()).to_dict()
    cleaned["schema"] = STATE_SCHEMA
    cleaned["version"] = STATE_VERSION
    return cleaned


class StateStore:
    """Load and atomically persist :class:`UiState`."""

    def __init__(
        self,
        path: Optional[Path | str] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        no_state: bool = False,
        no_restore: bool = False,
    ) -> None:
        self.path = Path(path).expanduser() if path is not None else default_state_path(env)
        self.no_state = bool(no_state)
        self.no_restore = bool(no_restore)
        self.last_error = ""
        self.last_error_code = ""
        self.last_result: Optional[SaveResult] = None
        self.loaded = False
        self.load_errors: list[str] = []
        self.state: UiState = UiState()

    @property
    def memory_only(self) -> bool:
        return self.no_state

    def load(self) -> UiState:
        """Read and validate persisted state; never raises on bad input."""

        self.loaded = True
        self.last_error = ""
        self.last_error_code = ""
        self.load_errors = []
        if self.no_state or self.no_restore:
            self.state = UiState()
            return self.state
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self.state = UiState()
            return self.state
        except OSError as exc:
            self.last_error = str(exc)
            self.last_error_code = "E_PERMISSION" if self._is_permission(exc) else "E_STATE_READ"
            self.load_errors.append(self.last_error)
            self.state = UiState()
            return self.state
        try:
            data = json.loads(raw)
        except (ValueError, TypeError) as exc:
            self.last_error = "Ignored invalid studio state: " + str(exc)
            self.load_errors.append(self.last_error)
            self.state = UiState()
            return self.state
        if not isinstance(data, Mapping):
            self.last_error = "Ignored invalid studio state: root is not an object"
            self.load_errors.append(self.last_error)
            self.state = UiState()
            return self.state
        schema = data.get("schema")
        if schema is not None and schema != STATE_SCHEMA:
            self.last_error = "Ignored studio state with unknown schema " + repr(schema)
            self.load_errors.append(self.last_error)
            self.state = UiState()
            return self.state
        version = data.get("version")
        if isinstance(version, int) and not isinstance(version, bool) and version > STATE_VERSION:
            self.last_error = (
                "Ignored studio state from newer version " + str(version)
            )
            self.load_errors.append(self.last_error)
            self.state = UiState()
            return self.state
        try:
            self.state = state_from_dict(data, UiState())
        except Exception as exc:  # defensive: never let corrupt state crash
            self.last_error = "Ignored invalid studio state: " + str(exc)
            self.load_errors.append(self.last_error)
            self.state = UiState()
        return self.state

    def save(self, state: Optional[UiState] = None) -> bool:
        return self.save_result(state).ok

    def save_result(self, state: Optional[UiState] = None) -> SaveResult:
        """Validate and atomically write state; reports ``E_PERMISSION``."""

        if state is not None:
            self.state = state
        if self.no_state:
            result = SaveResult(
                ok=False,
                path=str(self.path),
                error_code="",
                message="State persistence is disabled.",
                skipped=True,
            )
            self.last_result = result
            return result
        try:
            payload = sanitize_payload(self.state)
        except Exception as exc:
            result = SaveResult(
                ok=False,
                path=str(self.path),
                error_code="E_STATE_INVALID",
                message="State was not written: " + str(exc),
            )
            self._remember_failure(result)
            return result
        errors = validate_payload(payload)
        if errors:
            result = SaveResult(
                ok=False,
                path=str(self.path),
                error_code="E_STATE_INVALID",
                message="State was not written: " + "; ".join(errors),
            )
            self._remember_failure(result)
            return result
        tmp_name = ""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            body = json.dumps(payload, indent=2, sort_keys=True) + "\n"
            fd, tmp_name = tempfile.mkstemp(
                prefix=".studio-", suffix=".json", dir=str(self.path.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
            tmp_name = ""
            result = SaveResult(ok=True, path=str(self.path))
            self.last_result = result
            self.last_error = ""
            self.last_error_code = ""
            return result
        except OSError as exc:
            result = SaveResult(
                ok=False,
                path=str(self.path),
                error_code="E_PERMISSION" if self._is_permission(exc) else "E_STATE_WRITE",
                message=self._write_message(exc),
            )
            self._remember_failure(result)
            return result
        finally:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    def _remember_failure(self, result: SaveResult) -> None:
        self.last_result = result
        self.last_error = result.message
        self.last_error_code = result.error_code

    def _write_message(self, exc: OSError) -> str:
        if self._is_permission(exc):
            return (
                "Could not write Studio state at "
                + str(self.path)
                + ": permission denied. Check the directory permissions or start with --no-state."
            )
        return "Could not write Studio state at " + str(self.path) + ": " + str(exc)

    @staticmethod
    def _is_permission(exc: BaseException) -> bool:
        if isinstance(exc, PermissionError):
            return True
        if isinstance(exc, OSError) and exc.errno in (
            errno.EACCES,
            errno.EPERM,
            errno.EROFS,
        ):
            return True
        return False

    def reset(self, *, persist: bool = True) -> UiState:
        self.state = UiState()
        self.last_error = ""
        self.last_error_code = ""
        if persist and not self.no_state:
            self.save(self.state)
        return self.state

    def exists(self) -> bool:
        return self.path.exists()


__all__ = [
    "ALLOWED_KEYMAP_MODES",
    "ALLOWED_PANES",
    "STATE_FILENAME",
    "STATE_SCHEMA",
    "STATE_VERSION",
    "SaveResult",
    "StateStore",
    "default_state_path",
    "sanitize_payload",
    "state_from_dict",
    "validate_payload",
]
