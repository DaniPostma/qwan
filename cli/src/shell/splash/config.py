"""Configuration, build metadata and environment handling for the splash.

Everything here is pure standard-library Python (``tomllib`` is used when
available on Python 3.11+; JSON fallback works on 3.10).  No subprocess is
spawned: git metadata is read directly from ``.git`` files so the splash works
in sandboxes where running git is undesirable.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from .steps import (
    DEFAULT_STEPS,
    StepSpec,
    specs_from_config,
)


class MotionMode(str, Enum):
    """Motion preference."""

    AUTO = "auto"
    ANIMATED = "animated"
    REDUCED = "reduced"
    STATIC = "static"


class ColorDepth(str, Enum):
    """Colour capability."""

    AUTO = "auto"
    TRUECOLOR = "truecolor"
    ANSI256 = "ansi256"
    ANSI16 = "ansi16"
    MONO = "mono"

    # Convenient aliases accepted in config/env.
    TRUE = "truecolor"
    TRUECOLOR_ALIAS = "truecolor"


_COLOR_ALIASES = {
    "auto": ColorDepth.AUTO,
    "truecolor": ColorDepth.TRUECOLOR,
    "true": ColorDepth.TRUECOLOR,
    "24bit": ColorDepth.TRUECOLOR,
    "24-bit": ColorDepth.TRUECOLOR,
    "rgb": ColorDepth.TRUECOLOR,
    "256": ColorDepth.ANSI256,
    "ansi256": ColorDepth.ANSI256,
    "xterm256": ColorDepth.ANSI256,
    "16": ColorDepth.ANSI16,
    "ansi16": ColorDepth.ANSI16,
    "ansi": ColorDepth.ANSI16,
    "basic": ColorDepth.ANSI16,
    "mono": ColorDepth.MONO,
    "none": ColorDepth.MONO,
    "off": ColorDepth.MONO,
    "no-color": ColorDepth.MONO,
    "nocolor": ColorDepth.MONO,
}

_MOTION_ALIASES = {
    "auto": MotionMode.AUTO,
    "animated": MotionMode.ANIMATED,
    "animate": MotionMode.ANIMATED,
    "on": MotionMode.ANIMATED,
    "true": MotionMode.ANIMATED,
    "full": MotionMode.ANIMATED,
    "reduced": MotionMode.REDUCED,
    "reduce": MotionMode.REDUCED,
    "motion-reduced": MotionMode.REDUCED,
    "static": MotionMode.STATIC,
    "off": MotionMode.STATIC,
    "false": MotionMode.STATIC,
    "none": MotionMode.STATIC,
}

_TRUTHY = {"1", "true", "yes", "on", "enable", "enabled", "y"}
_FALSY = {"0", "false", "no", "off", "disable", "disabled", "n"}

DEFAULT_TAGLINE = "self-based neural retrieval & inference"
DEFAULT_ONBOARDING_HINT = (
    "First run? Create a workspace with `qwan init`, compile a model with "
    "`qwan compile`, then chat with `qwan chat`."
)


def parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _TRUTHY:
            return True
        if token in _FALSY:
            return False
    return default


def parse_motion(value: Any, default: MotionMode = MotionMode.AUTO) -> MotionMode:
    if isinstance(value, MotionMode):
        return value
    if isinstance(value, str):
        return _MOTION_ALIASES.get(value.strip().lower(), default)
    if isinstance(value, bool):
        return MotionMode.ANIMATED if value else MotionMode.STATIC
    return default


def parse_color_depth(value: Any, default: ColorDepth = ColorDepth.AUTO) -> ColorDepth:
    if isinstance(value, ColorDepth):
        return value
    if isinstance(value, str):
        return _COLOR_ALIASES.get(value.strip().lower(), default)
    return default


@dataclass(frozen=True)
class BuildInfo:
    """Version + build/git information displayed in the version chip."""

    version: str = "2.0.0"
    commit: str | None = None
    branch: str | None = None
    build_date: str | None = None
    channel: str | None = None
    dirty: bool = False
    source: str = "unknown"

    @property
    def short_commit(self) -> str | None:
        if not self.commit:
            return None
        return self.commit[:7]

    @property
    def version_label(self) -> str:
        if self.version.lower().startswith("v"):
            return self.version
        return f"v{self.version}"

    @property
    def chip_text(self) -> str:
        parts = [self.version_label]
        if self.short_commit:
            parts.append(self.short_commit + ("*" if self.dirty else ""))
        if self.branch:
            parts.append(self.branch)
        if self.channel and self.channel not in ("stable", "release"):
            parts.append(self.channel)
        return " · ".join(parts)

    @property
    def build_line(self) -> str:
        parts: list[str] = []
        if self.commit:
            parts.append(f"commit {self.short_commit}")
            if self.dirty:
                parts.append("modified")
        if self.branch:
            parts.append(f"branch {self.branch}")
        if self.build_date:
            parts.append(self.build_date)
        if self.channel:
            parts.append(self.channel)
        if self.source and self.source not in ("unknown", "default"):
            parts.append(f"source {self.source}")
        return " · ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "commit": self.commit,
            "branch": self.branch,
            "build_date": self.build_date,
            "channel": self.channel,
            "dirty": self.dirty,
            "source": self.source,
        }


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _resolve_git_dir(root: Path) -> Path | None:
    git_path = root / ".git"
    try:
        if git_path.is_dir():
            return git_path
        if git_path.is_file():
            text = _read_text(git_path) or ""
            if text.startswith("gitdir:"):
                target = text.split(":", 1)[1].strip()
                candidate = Path(target)
                if not candidate.is_absolute():
                    candidate = (root / candidate).resolve()
                if candidate.is_dir():
                    return candidate
    except OSError:
        return None
    return None


def _read_git_metadata(root: Path) -> tuple[str | None, str | None, bool]:
    """Return (commit, branch, dirty_guess) by reading .git files only."""
    git_dir = _resolve_git_dir(root)
    if git_dir is None:
        return None, None, False
    head = _read_text(git_dir / "HEAD")
    if not head:
        return None, None, False
    commit: str | None = None
    branch: str | None = None
    if head.startswith("ref:"):
        ref = head.split(":", 1)[1].strip()
        branch = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
        commit = _read_text(git_dir / ref)
        if commit is None:
            packed = _read_text(git_dir / "packed-refs") or ""
            for line in packed.splitlines():
                line = line.strip()
                if not line or line.startswith("#") or line.startswith("^"):
                    continue
                parts = line.split(None, 1)
                if len(parts) == 2 and parts[1] == ref:
                    commit = parts[0]
                    break
    else:
        commit = head
        branch = "detached"
    if commit:
        commit = commit.split()[0].strip()
        if len(commit) < 7 or any(ch not in "0123456789abcdefABCDEF" for ch in commit):
            commit = None
    return commit, branch, False


def _candidate_roots(explicit: Path | None = None) -> list[Path]:
    roots: list[Path] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved not in seen and resolved.is_dir():
            seen.add(resolved)
            roots.append(resolved)

    if explicit is not None:
        add(Path(explicit))
    module_root = Path(__file__).resolve()
    for parent in module_root.parents[:6]:
        add(parent)
    try:
        add(Path.cwd())
    except OSError:
        pass
    return roots


def resolve_build_info(
    root: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    *,
    version: str | None = None,
    commit: str | None = None,
    branch: str | None = None,
    build_date: str | None = None,
    channel: str | None = None,
) -> BuildInfo:
    """Resolve version and build metadata from args, env, VERSION and .git.

    Precedence: explicit args > environment > repository files > defaults.
    """
    env = os.environ if env is None else env
    explicit_root = Path(root) if root is not None else None
    roots = _candidate_roots(explicit_root)

    file_version: str | None = None
    git_commit: str | None = None
    git_branch: str | None = None
    git_dirty = False
    source = "default"
    git_root_used: Path | None = None

    for candidate in roots:
        version_file = candidate / "VERSION"
        if file_version is None:
            text = _read_text(version_file)
            if text:
                file_version = text.splitlines()[0].strip()
                source = "VERSION"
        if git_commit is None:
            found_commit, found_branch, dirty = _read_git_metadata(candidate)
            if found_commit:
                git_commit = found_commit
                git_branch = found_branch
                git_dirty = dirty
                git_root_used = candidate
                if source == "default":
                    source = "git"
        if file_version is not None and git_commit is not None:
            break

    resolved_version = (
        version
        or env.get("QWAN_VERSION")
        or env.get("QWAN_BUILD_VERSION")
        or file_version
        or "2.0.0"
    )
    resolved_commit = (
        commit
        or env.get("QWAN_BUILD_COMMIT")
        or env.get("QWAN_COMMIT")
        or env.get("GIT_COMMIT")
        or git_commit
    )
    resolved_branch = (
        branch
        or env.get("QWAN_BUILD_BRANCH")
        or env.get("QWAN_BRANCH")
        or env.get("GIT_BRANCH")
        or git_branch
    )
    resolved_date = (
        build_date
        or env.get("QWAN_BUILD_DATE")
        or env.get("BUILD_DATE")
    )
    resolved_channel = (
        channel
        or env.get("QWAN_CHANNEL")
        or env.get("QWAN_BUILD_CHANNEL")
    )
    dirty_override = env.get("QWAN_BUILD_DIRTY")
    resolved_dirty = parse_bool(dirty_override, git_dirty) if dirty_override is not None else git_dirty
    if resolved_commit and source == "default" and git_root_used is None:
        source = "env"
    return BuildInfo(
        version=str(resolved_version).strip().lstrip("v") or "2.0.0",
        commit=str(resolved_commit).strip() if resolved_commit else None,
        branch=str(resolved_branch).strip() if resolved_branch else None,
        build_date=str(resolved_date).strip() if resolved_date else None,
        channel=str(resolved_channel).strip() if resolved_channel else None,
        dirty=resolved_dirty,
        source=source,
    )


@dataclass(frozen=True)
class SplashConfig:
    """User-tunable splash/boot configuration.

    Attributes are intentionally presentation-focused; real boot work stays
    with the caller.  Durations are multiplied by ``duration_scale``.
    """

    enabled: bool = True
    wordmark: str = "QWAN"
    brand_name: str = "QWAN"
    tagline: str = DEFAULT_TAGLINE
    version: str | None = None
    build: BuildInfo | None = None

    steps: tuple[StepSpec, ...] = DEFAULT_STEPS
    duration_scale: float = 1.0
    min_display: float = 0.0
    motion: MotionMode = MotionMode.AUTO
    color_depth: ColorDepth = ColorDepth.AUTO
    ascii_only: bool = False
    unicode: bool = True

    show_banner: bool = True
    show_tagline: bool = True
    show_version_chip: bool = True
    show_build_info: bool = True
    show_steps: bool = True
    show_progress: bool = True
    show_hints: bool = True
    show_skip_hint: bool = True
    show_session_restore: bool = True
    show_recent_workspace: bool = True
    show_onboarding: bool = True

    skip_on_any_key: bool = True
    skip_on_ctrl_c: bool = True
    restore_key: str = "r"
    auto_dismiss: bool = True

    onboarding_hint: str = DEFAULT_ONBOARDING_HINT
    recent_workspace_limit: int = 3
    max_width: int = 96

    gradient_start: str = "#22d3ee"
    gradient_mid: str = "#818cf8"
    gradient_end: str = "#f472b6"

    palette_overrides: Mapping[str, str] = field(default_factory=dict)

    @property
    def animated(self) -> bool:
        return self.motion == MotionMode.ANIMATED

    @property
    def static(self) -> bool:
        return self.motion == MotionMode.STATIC

    def with_build(self, build: BuildInfo) -> "SplashConfig":
        return replace(self, build=build)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "wordmark": self.wordmark,
            "brand_name": self.brand_name,
            "tagline": self.tagline,
            "motion": self.motion.value,
            "color_depth": self.color_depth.value,
            "ascii_only": self.ascii_only,
            "duration_scale": self.duration_scale,
            "show_banner": self.show_banner,
            "show_tagline": self.show_tagline,
            "show_version_chip": self.show_version_chip,
            "show_build_info": self.show_build_info,
            "show_steps": self.show_steps,
            "show_progress": self.show_progress,
            "show_hints": self.show_hints,
            "show_skip_hint": self.show_skip_hint,
            "show_session_restore": self.show_session_restore,
            "show_recent_workspace": self.show_recent_workspace,
            "show_onboarding": self.show_onboarding,
            "skip_on_any_key": self.skip_on_any_key,
            "skip_on_ctrl_c": self.skip_on_ctrl_c,
        }

    # ------------------------------------------------------------- constructors
    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "SplashConfig":
        """Build a config from a mapping (e.g. parsed TOML/JSON).

        Accepts either a top-level splash mapping or a full app config with a
        ``splash`` section (also checks ``ui.splash`` / ``tui.splash``).
        Unknown keys are ignored.
        """
        if not isinstance(data, Mapping):
            return cls()
        section: Mapping[str, Any] = data
        for key in ("splash",):
            nested = data.get(key)
            if isinstance(nested, Mapping):
                section = nested
                break
        else:
            for parent in ("ui", "tui", "cli"):
                parent_val = data.get(parent)
                if isinstance(parent_val, Mapping) and isinstance(parent_val.get("splash"), Mapping):
                    section = parent_val["splash"]
                    break
        kwargs: dict[str, Any] = {}
        if "enabled" in section:
            kwargs["enabled"] = parse_bool(section["enabled"], True)
        for key in (
            "wordmark",
            "brand_name",
            "tagline",
            "onboarding_hint",
            "restore_key",
            "gradient_start",
            "gradient_mid",
            "gradient_end",
        ):
            if key in section and isinstance(section[key], str):
                kwargs[key] = section[key]
        if "version" in section and section["version"] is not None:
            kwargs["version"] = str(section["version"])
        if "steps" in section:
            steps = section["steps"]
            if isinstance(steps, (list, tuple)):
                kwargs["steps"] = specs_from_config(steps)
            elif isinstance(steps, Mapping):
                converted = []
                for step_id, val in steps.items():
                    if isinstance(val, Mapping):
                        entry = dict(val)
                        entry.setdefault("id", step_id)
                        converted.append(entry)
                    elif isinstance(val, bool):
                        if val:
                            converted.append(str(step_id))
                    else:
                        converted.append(str(step_id))
                kwargs["steps"] = specs_from_config(converted)
        if "duration_scale" in section:
            try:
                kwargs["duration_scale"] = max(0.0, min(float(section["duration_scale"]), 20.0))
            except (TypeError, ValueError):
                pass
        if "min_display" in section:
            try:
                kwargs["min_display"] = max(0.0, float(section["min_display"]))
            except (TypeError, ValueError):
                pass
        if "motion" in section:
            kwargs["motion"] = parse_motion(section["motion"])
        if "reduced_motion" in section:
            if parse_bool(section["reduced_motion"]):
                kwargs["motion"] = MotionMode.REDUCED
        if "static" in section and parse_bool(section["static"]):
            kwargs["motion"] = MotionMode.STATIC
        if "color_depth" in section:
            kwargs["color_depth"] = parse_color_depth(section["color_depth"])
        for key in (
            "ascii_only",
            "unicode",
            "show_banner",
            "show_tagline",
            "show_version_chip",
            "show_build_info",
            "show_steps",
            "show_progress",
            "show_hints",
            "show_skip_hint",
            "show_session_restore",
            "show_recent_workspace",
            "show_onboarding",
            "skip_on_any_key",
            "skip_on_ctrl_c",
            "auto_dismiss",
        ):
            if key in section:
                kwargs[key] = parse_bool(section[key], getattr(cls, key))
        for key in ("recent_workspace_limit", "max_width"):
            if key in section:
                try:
                    kwargs[key] = max(1, int(section[key]))
                except (TypeError, ValueError):
                    pass
        if isinstance(section.get("palette"), Mapping):
            kwargs["palette_overrides"] = {
                str(k): str(v) for k, v in section["palette"].items()
            }
        return cls(**kwargs)

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        base: "SplashConfig | None" = None,
    ) -> "SplashConfig":
        """Apply environment overrides on top of ``base`` (or defaults)."""
        env = os.environ if env is None else env
        current = base or cls()
        kwargs: dict[str, Any] = {}

        def _set_bool(name: str, env_key: str) -> None:
            if env_key in env:
                kwargs[name] = parse_bool(env[env_key], getattr(current, name))

        if "QWAN_SPLASH" in env:
            kwargs["enabled"] = parse_bool(env["QWAN_SPLASH"], current.enabled)
        if "QWAN_NO_SPLASH" in env and parse_bool(env["QWAN_NO_SPLASH"]):
            kwargs["enabled"] = False
        if "QWAN_QUIET" in env and parse_bool(env["QWAN_QUIET"]):
            kwargs["enabled"] = False
        if "QWAN_SPLASH_ENABLED" in env:
            kwargs["enabled"] = parse_bool(env["QWAN_SPLASH_ENABLED"], current.enabled)

        motion = current.motion
        if "QWAN_SPLASH_MOTION" in env:
            motion = parse_motion(env["QWAN_SPLASH_MOTION"], motion)
        if "QWAN_MOTION" in env:
            motion = parse_motion(env["QWAN_MOTION"], motion)
        if any(parse_bool(env.get(k, "")) for k in (
            "QWAN_REDUCED_MOTION",
            "QWAN_SPLASH_REDUCED_MOTION",
            "NO_MOTION",
            "PREFERS_REDUCED_MOTION",
        )):
            motion = MotionMode.REDUCED
        if "QWAN_SPLASH_STATIC" in env and parse_bool(env["QWAN_SPLASH_STATIC"]):
            motion = MotionMode.STATIC
        kwargs["motion"] = motion

        depth = current.color_depth
        if "QWAN_SPLASH_COLOR" in env:
            depth = parse_color_depth(env["QWAN_SPLASH_COLOR"], depth)
        if "QWAN_COLOR_DEPTH" in env:
            depth = parse_color_depth(env["QWAN_COLOR_DEPTH"], depth)
        if "FORCE_COLOR" in env and parse_bool(env["FORCE_COLOR"]):
            if depth == ColorDepth.AUTO:
                depth = ColorDepth.TRUECOLOR
        if "NO_COLOR" in env and str(env.get("NO_COLOR", "")) != "0":
            depth = ColorDepth.MONO
        if "QWAN_NO_COLOR" in env and parse_bool(env.get("QWAN_NO_COLOR"), True):
            depth = ColorDepth.MONO
        kwargs["color_depth"] = depth

        if "QWAN_SPLASH_DURATION" in env:
            try:
                kwargs["duration_scale"] = max(0.0, min(float(env["QWAN_SPLASH_DURATION"]), 20.0))
            except (TypeError, ValueError):
                pass
        if "QWAN_SPLASH_ASCII" in env:
            kwargs["ascii_only"] = parse_bool(env["QWAN_SPLASH_ASCII"], current.ascii_only)
        if "QWAN_ASCII" in env and parse_bool(env["QWAN_ASCII"]):
            kwargs["ascii_only"] = True
        if "QWAN_SPLASH_VERSION_CHIP" in env:
            kwargs["show_version_chip"] = parse_bool(
                env["QWAN_SPLASH_VERSION_CHIP"], current.show_version_chip
            )
        if "QWAN_SPLASH_ONBOARDING" in env:
            kwargs["show_onboarding"] = parse_bool(
                env["QWAN_SPLASH_ONBOARDING"], current.show_onboarding
            )
        if "QWAN_SPLASH_SKIP_ON_KEY" in env:
            kwargs["skip_on_any_key"] = parse_bool(
                env["QWAN_SPLASH_SKIP_ON_KEY"], current.skip_on_any_key
            )
        return replace(current, **kwargs)

    @classmethod
    def from_sources(
        cls,
        mapping: Mapping[str, Any] | None = None,
        env: Mapping[str, str] | None = None,
        *,
        path: str | Path | None = None,
    ) -> "SplashConfig":
        """Resolve defaults < config file < mapping < environment."""
        env = os.environ if env is None else env
        file_data = read_config_mapping(path, env)
        config = cls.from_mapping(file_data) if file_data else cls()
        if mapping:
            overlay: Mapping[str, Any] = mapping
            if isinstance(mapping.get("splash"), Mapping):
                overlay = mapping["splash"]
            else:
                for parent in ("ui", "tui", "cli"):
                    parent_val = mapping.get(parent)
                    if isinstance(parent_val, Mapping) and isinstance(
                        parent_val.get("splash"), Mapping
                    ):
                        overlay = parent_val["splash"]
                        break
            config = cls.from_mapping({**_flatten_for_merge(config), **dict(overlay)})
        return cls.from_env(env, base=config)

    @classmethod
    def load(
        cls,
        path: str | Path | None = None,
        *,
        env: Mapping[str, str] | None = None,
    ) -> "SplashConfig":
        """Convenience alias for :meth:`from_sources` with no mapping."""
        return cls.from_sources(None, env, path=path)


def _flatten_for_merge(config: SplashConfig) -> dict[str, Any]:
    return {
        "enabled": config.enabled,
        "wordmark": config.wordmark,
        "brand_name": config.brand_name,
        "tagline": config.tagline,
        "version": config.version,
        "steps": list(config.steps),
        "duration_scale": config.duration_scale,
        "min_display": config.min_display,
        "motion": config.motion.value,
        "color_depth": config.color_depth.value,
        "ascii_only": config.ascii_only,
        "unicode": config.unicode,
        "show_banner": config.show_banner,
        "show_tagline": config.show_tagline,
        "show_version_chip": config.show_version_chip,
        "show_build_info": config.show_build_info,
        "show_steps": config.show_steps,
        "show_progress": config.show_progress,
        "show_hints": config.show_hints,
        "show_skip_hint": config.show_skip_hint,
        "show_session_restore": config.show_session_restore,
        "show_recent_workspace": config.show_recent_workspace,
        "show_onboarding": config.show_onboarding,
        "skip_on_any_key": config.skip_on_any_key,
        "skip_on_ctrl_c": config.skip_on_ctrl_c,
        "restore_key": config.restore_key,
        "auto_dismiss": config.auto_dismiss,
        "onboarding_hint": config.onboarding_hint,
        "recent_workspace_limit": config.recent_workspace_limit,
        "max_width": config.max_width,
        "gradient_start": config.gradient_start,
        "gradient_mid": config.gradient_mid,
        "gradient_end": config.gradient_end,
        "palette": dict(config.palette_overrides),
    }


def read_config_mapping(
    path: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Mapping[str, Any]:
    """Read a TOML or JSON config file, returning ``{}`` on any failure."""
    env = os.environ if env is None else env
    candidates: list[Path] = []
    if path is not None:
        candidates.append(Path(path))
    else:
        env_path = env.get("QWAN_CONFIG") or env.get("QWAN_SPLASH_CONFIG")
        if env_path:
            candidates.append(Path(env_path))
    for candidate in candidates:
        try:
            if not candidate.is_file():
                continue
            raw = candidate.read_bytes()
        except OSError:
            continue
        text = raw.decode("utf-8", errors="replace")
        if candidate.suffix.lower() == ".json":
            try:
                data = json.loads(text)
            except (ValueError, TypeError):
                continue
            return data if isinstance(data, Mapping) else {}
        try:  # Python 3.11+
            import tomllib  # type: ignore[import-not-found]
        except Exception:
            tomllib = None  # type: ignore[assignment]
        if tomllib is not None:
            try:
                data = tomllib.loads(text)
            except Exception:
                continue
            return data if isinstance(data, Mapping) else {}
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            continue
        return data if isinstance(data, Mapping) else {}
    return {}
