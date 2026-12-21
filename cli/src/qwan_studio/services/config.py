"""Configuration service (§4.4.6, §6.1.2 config). Layered TOML: flags → env →
workspace → user → system → defaults. Validated against a Pydantic settings model.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from ..api.base import ServiceError

__all__ = ["Settings", "ConfigService"]


class Sources(BaseModel):
    corpus: bool = True
    expanded: bool = True
    dialogue: bool = True
    code: bool = False
    scraped: bool = True


class CompileSection(BaseModel):
    jobs: int = 0
    sources: Sources = Field(default_factory=Sources)
    ternary_only: bool = False
    incremental: bool = True


class AskSection(BaseModel):
    threshold: float = 0.5
    spectral_gap: float = 0.25
    creativity: int = Field(default=0, ge=0, le=2)
    pushback: int = Field(default=1, ge=0, le=2)
    allow_abstain: bool = True
    context_turns: int = 2


class TrainSection(BaseModel):
    saturation_patience: int = 3
    transactional: bool = True
    promotion_guard: str = "no-regression"


class UiSection(BaseModel):
    theme: str = "calm-dark"
    density: str = "comfortable"
    icons: str = "unicode"
    transparent_background: bool = True
    reduced_motion: bool = False
    low_power: bool = False
    inspector_width: int = 32
    tab_limit: int = 20
    keymap: str = "default"
    toast_seconds: int = 3


class PrivacySection(BaseModel):
    log_queries: bool = False
    telemetry: bool = False


class StoreSection(BaseModel):
    retention_days: int = 30
    max_event_bytes: str = "2GB"


class EngineSection(BaseModel):
    bridge: str = "qwan-engine-bridge"
    idle_timeout: str = "15m"
    call_timeout: str = "60s"
    max_query_workers: int = 4
    max_compile_workers: int = 2


class DaemonSection(BaseModel):
    mode: str = "auto"
    auto_upgrade: bool = True


class WorkspaceSection(BaseModel):
    name: str | None = None
    bank: str | None = None
    dataset: str | None = None


class Settings(BaseModel):
    workspace: WorkspaceSection = Field(default_factory=WorkspaceSection)
    engine: EngineSection = Field(default_factory=EngineSection)
    daemon: DaemonSection = Field(default_factory=DaemonSection)
    compile: CompileSection = Field(default_factory=CompileSection)
    ask: AskSection = Field(default_factory=AskSection)
    train: TrainSection = Field(default_factory=TrainSection)
    ui: UiSection = Field(default_factory=UiSection)
    privacy: PrivacySection = Field(default_factory=PrivacySection)
    store: StoreSection = Field(default_factory=StoreSection)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()

    def get(self, dotted: str) -> Any:
        cur: Any = self.to_dict()
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                raise KeyError(dotted)
            cur = cur[part]
        return cur

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        cur = self.to_dict()
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = value
        # re-validate
        Settings.model_validate(self.to_dict())


class ConfigService:
    def __init__(self, workspace_dir: str | Path | None = None,
                 user_dir: Path | None = None) -> None:
        self.workspace_dir = Path(workspace_dir) if workspace_dir else None
        self.user_dir = user_dir or Path.home() / ".config" / "qwan-studio"
        self._cache: dict[str, Any] = {}

    # -- resolution ---------------------------------------------------

    def resolve(self, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        # system (none bundled) -> user -> workspace
        user_file = self.user_dir / "config.toml"
        if user_file.exists():
            merged = self._deep_merge(merged, self._read_toml(user_file))
        if self.workspace_dir:
            ws_file = self.workspace_dir / ".qwan" / "config.toml"
            if ws_file.exists():
                merged = self._deep_merge(merged, self._read_toml(ws_file))
        settings = Settings.model_validate(merged)
        if overrides:
            for k, v in (overrides or {}).items():
                settings.set(k, v)
        return settings.to_dict()

    def validate(self, file: str | Path) -> list[str]:
        errors: list[str] = []
        try:
            data = self._read_toml(Path(file))
            Settings.model_validate(data)
        except Exception as exc:  # pragma: no cover - validation
            errors.append(str(exc))
        return errors

    @staticmethod
    def _defaults() -> dict[str, Any]:
        return Settings().to_dict()

    @classmethod
    def _key_known(cls, key: str) -> bool:
        cur: Any = cls._defaults()
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return False
            cur = cur[part]
        return True

    def _origin_for(self, key: str) -> str:
        def has(d: Any) -> bool:
            cur = d
            for part in key.split("."):
                if not isinstance(cur, dict) or part not in cur:
                    return False
                cur = cur[part]
            return True

        if self.workspace_dir:
            wf = self.workspace_dir / ".qwan" / "config.toml"
            if wf.exists():
                try:
                    if has(self._read_toml(wf)):
                        return "workspace"
                except Exception:
                    pass
        uf = self.user_dir / "config.toml"
        if uf.exists():
            try:
                if has(self._read_toml(uf)):
                    return "user"
            except Exception:
                pass
        return "default"

    def get(self, key: str, *, origin: bool = False) -> tuple[Any, str | None]:
        if not self._key_known(key):
            raise ServiceError("CONFIG_KEY_UNKNOWN", f"unknown config key {key!r}",
                               hint="try `qwan-studio config list --all`")
        merged = self.resolve()
        cur: Any = merged
        for part in key.split("."):
            cur = cur[part]
        return cur, self._origin_for(key)

    def set(self, key: str, value: str, layer: str = "workspace") -> Any:
        if not self._key_known(key):
            raise ServiceError("CONFIG_KEY_UNKNOWN", f"unknown config key {key!r}",
                               hint="try `qwan-studio config list --all`")
        target = self._target_file(layer)
        data = self._read_toml(target) if target.exists() else {}
        coerced = self._coerce(value)
        self._set_dotted(data, key, coerced)
        try:
            validated = Settings.model_validate(self._deep_merge(self._defaults(), data))
        except Exception as exc:  # noqa: BLE001
            raise ServiceError("CONFIG_INVALID", f"invalid value for {key}: {value!r}",
                               hint="check the setting type/range with `qwan-studio config list --all`") from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".toml.tmp")
        tmp.write_text(self._dump_toml(data), encoding="utf-8")
        tmp.replace(target)
        self._cache.clear()
        return validated.get(key)

    def unset(self, key: str, layer: str = "workspace") -> Any:
        if not self._key_known(key):
            raise ServiceError("CONFIG_KEY_UNKNOWN", f"unknown config key {key!r}",
                               hint="try `qwan-studio config list --all`")
        target = self._target_file(layer)
        if target.exists():
            data = self._read_toml(target)
            self._unset_dotted(data, key)
            tmp = target.with_suffix(".toml.tmp")
            tmp.write_text(self._dump_toml(data), encoding="utf-8")
            tmp.replace(target)
            self._cache.clear()
        return self.get(key)[0]

    def list_with_origins(self) -> list[dict[str, Any]]:
        merged = self.resolve()
        rows: list[dict[str, Any]] = []

        def walk(d: dict[str, Any], prefix: str = "") -> None:
            for k, v in d.items():
                key = f"{prefix}{k}"
                if isinstance(v, dict):
                    walk(v, key + ".")
                else:
                    rows.append({"key": key, "value": v, "origin": self._origin_for(key)})

        walk(merged)
        return rows

    def list_all(self) -> dict[str, Any]:
        return self.resolve()

    # -- internals ----------------------------------------------------

    def _target_file(self, layer: str) -> Path:
        if layer == "workspace":
            if not self.workspace_dir:
                raise ServiceError("CONFIG_INVALID", "no workspace configured; use --user or -w")
            return self.workspace_dir / ".qwan" / "config.toml"
        return self.user_dir / "config.toml"

    @staticmethod
    def _read_toml(path: Path) -> dict[str, Any]:
        with path.open("rb") as f:
            return tomllib.load(f)

    @staticmethod
    def _deep_merge(base: dict, overlay: dict) -> dict:
        result = dict(base)
        for k, v in overlay.items():
            if k in result and isinstance(result[k], dict) and isinstance(v, dict):
                result[k] = ConfigService._deep_merge(result[k], v)
            else:
                result[k] = v
        return result

    @staticmethod
    def _coerce(value: str) -> Any:
        low = value.lower()
        if low in ("true", "false"):
            return low == "true"
        try:
            return int(value)
        except ValueError:
            pass
        try:
            return float(value)
        except ValueError:
            pass
        return value

    @staticmethod
    def _set_dotted(data: dict, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        cur = data
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = value

    @staticmethod
    def _unset_dotted(data: dict, dotted: str) -> None:
        parts = dotted.split(".")
        cur = data
        for part in parts[:-1]:
            if not isinstance(cur, dict) or part not in cur:
                return
            cur = cur[part]
        if isinstance(cur, dict):
            cur.pop(parts[-1], None)

    @staticmethod
    def _dump_toml(data: dict[str, Any]) -> str:
        lines: list[str] = []

        def walk(d: dict, prefix: str = "") -> None:
            for k, v in d.items():
                key = f"{prefix}{k}"
                if isinstance(v, dict):
                    lines.append(f"[{key}]")
                    walk(v, key + ".")
                else:
                    lines.append(f"{k} = {_toml_literal(v)}")

        walk(data)
        return "\n".join(lines) + "\n"


def _toml_literal(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_literal(x) for x in v) + "]"
    return repr(v)
