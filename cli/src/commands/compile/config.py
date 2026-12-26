"""Configuration resolution for ``qwan compile``.

Precedence: explicit CLI flags > environment variables > optional config file
(``.qwan/config.json`` in the current directory or input directory, then
``~/.config/qwan/config.json``) > built-in defaults.

Recognized config keys (under ``"compile"`` or at top level): ``transport``,
``command`` / ``compile_cmd``, ``endpoint``, ``timeout``, ``jobs`` /
``threads``, ``align``, ``quant``, ``dataset``, ``tokenizer``, ``debounce``,
``poll_interval``, ``transport_args``, ``tui``, ``model_name``,
``include_tokenizer``, ``include_index``, ``include_patterns``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def _compile_section(data: dict[str, Any]) -> dict[str, Any]:
    section = data.get("compile")
    merged: dict[str, Any] = {k: v for k, v in data.items() if k not in ("compile",) and not isinstance(v, dict)}
    if isinstance(section, dict):
        merged.update(section)
    return merged


def config_candidates(start: Optional[Path] = None) -> list[Path]:
    base = (start or Path.cwd()).expanduser()
    candidates = [
        base / ".qwan" / "config.json",
        base / "qwan.config.json",
        Path.home() / ".config" / "qwan" / "config.json",
    ]
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        try:
            key = path.resolve()
        except OSError:
            key = path
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def load_config(start: Optional[Path] = None) -> dict[str, Any]:
    """Load the first existing config file (nearest wins, no deep merge)."""

    for path in config_candidates(start):
        if path.is_file():
            return _compile_section(_read_json(path))
    return {}


def env_value(*names: str) -> Optional[str]:
    for name in names:
        value = os.environ.get(name)
        if value is not None and value != "":
            return value
    return None


def env_bool(*names: str) -> Optional[bool]:
    raw = env_value(*names)
    if raw is None:
        return None
    lowered = raw.strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    return None


def env_float(*names: str) -> Optional[float]:
    raw = env_value(*names)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def env_int(*names: str) -> Optional[int]:
    raw = env_value(*names)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def pick(explicit: Any, env: Any, cfg: Any, default: Any) -> Any:
    if explicit is not None:
        return explicit
    if env is not None:
        return env
    if cfg is not None:
        return cfg
    return default


def parse_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("0", "false", "no", "off", ""):
        return False
    return True
