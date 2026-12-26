"""Layered settings store, validation, persistence and import/export.

Layer precedence (highest first):

1. ``cli``      — explicit overrides passed by the hosting command.
2. ``env``      — ``QWAN_*`` environment variables (including ``QWAN_KEYMAP_*``).
3. ``project``  — ``<workspace>/.qwan/settings.toml`` (or ``.json``).
4. ``user``     — ``$XDG_CONFIG_HOME/qwan/studio/settings.toml``.
5. ``system``   — ``/etc/qwan/studio/settings.toml``.
6. ``default``  — schema defaults.

The manager keeps a validated pending copy separate from the saved effective
values so the TUI can show dirty state, live previews and per-layer value
indicators before writing anything to disk.  Only the target write scope
(``user`` by default, or ``project``) is modified on save; other layers are
preserved and remain visible as overrides.
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from .keymap import (
    DEFAULT_KEYMAP,
    KEYMAP_ACTION_BY_ID,
    KEYMAP_ACTIONS,
    KeymapAction,
    KeymapError,
    KeymapIssue,
    canonicalize_chord,
    keymap_errors,
    validate_keymap,
)
from .schema import (
    DEFAULT_SETTINGS_SCHEMA,
    SettingField,
    SettingKind,
    SettingsSchema,
    SettingsValidationError,
)

try:  # Python 3.11+
    import tomllib as _tomllib  # type: ignore
except Exception:  # pragma: no cover - Python 3.10 fallback
    _tomllib = None


LAYERS: tuple[str, ...] = ("cli", "env", "project", "user", "system", "default")
FILE_LAYERS: tuple[str, ...] = ("system", "user", "project")
WRITE_SCOPES: tuple[str, ...] = ("user", "project", "system")
FORMATS: tuple[str, ...] = ("toml", "json")

SOURCE_LABELS: dict[str, str] = {
    "default": "DEFAULT",
    "system": "SYSTEM",
    "user": "USER",
    "project": "PROJECT",
    "env": "ENV",
    "cli": "CLI",
}

SOURCE_ORDER: dict[str, int] = {layer: index for index, layer in enumerate(LAYERS)}


class SettingsError(Exception):
    """Base error for settings operations."""


class SettingsIOError(SettingsError):
    """Raised when a settings file cannot be read or written."""


@dataclass(frozen=True)
class SettingsPaths:
    """Filesystem locations participating in settings layering."""

    workspace: Path
    project_path: Path
    user_path: Path
    system_path: Path
    explicit_project: bool = False

    def path_for(self, scope: str) -> Optional[Path]:
        if scope == "project":
            return self.project_path
        if scope == "user":
            return self.user_path
        if scope == "system":
            return self.system_path
        return None

    def origin_for(self, layer: str) -> str:
        if layer == "env":
            return "environment"
        if layer == "cli":
            return "command line overrides"
        if layer == "default":
            return "schema defaults"
        path = self.path_for(layer)
        return str(path) if path is not None else layer

    @classmethod
    def discover(
        cls,
        workspace: Optional["str | os.PathLike[str]"] = None,
        env: Optional[Mapping[str, str]] = None,
        project_file: Optional["str | os.PathLike[str]"] = None,
        user_file: Optional["str | os.PathLike[str]"] = None,
    ) -> "SettingsPaths":
        environment = os.environ if env is None else env
        raw_workspace = workspace or _env(environment, "QWAN_WORKSPACE") or os.getcwd()
        ws = Path(raw_workspace).expanduser()
        try:
            ws = ws.resolve()
        except OSError:
            pass

        explicit_project = False
        raw_project = project_file or _env(environment, "QWAN_PROJECT_SETTINGS") or _env(
            environment, "QWAN_STUDIO_PROJECT_SETTINGS"
        )
        if raw_project:
            project_path = Path(raw_project).expanduser()
            explicit_project = True
        else:
            project_path = ws / ".qwan" / "settings.toml"

        raw_user = user_file or _env(environment, "QWAN_USER_SETTINGS") or _env(
            environment, "QWAN_STUDIO_USER_SETTINGS"
        )
        if raw_user:
            user_path = Path(raw_user).expanduser()
        else:
            user_path = _default_user_settings_path(environment)

        raw_system = _env(environment, "QWAN_SYSTEM_SETTINGS") or _env(
            environment, "QWAN_STUDIO_SYSTEM_SETTINGS"
        )
        if raw_system:
            system_path = Path(raw_system).expanduser()
        else:
            system_path = _default_system_settings_path(environment)

        return cls(
            workspace=ws,
            project_path=project_path,
            user_path=user_path,
            system_path=system_path,
            explicit_project=explicit_project,
        )

    def describe(self) -> dict[str, Any]:
        return {
            "workspace": str(self.workspace),
            "project_path": str(self.project_path),
            "user_path": str(self.user_path),
            "system_path": str(self.system_path),
        }


def _env(environment: Mapping[str, str], name: str) -> Optional[str]:
    value = environment.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _default_user_settings_path(environment: Mapping[str, str]) -> Path:
    appdata = _env(environment, "APPDATA")
    if os.name == "nt" and appdata:
        return Path(appdata) / "qwan" / "studio" / "settings.toml"
    xdg = _env(environment, "XDG_CONFIG_HOME")
    if xdg:
        base = Path(xdg).expanduser()
    else:
        home = _env(environment, "HOME") or _env(environment, "USERPROFILE")
        base = (Path(home) if home else Path.home()) / ".config"
    return base / "qwan" / "studio" / "settings.toml"


def _default_system_settings_path(environment: Mapping[str, str]) -> Path:
    if os.name == "nt":
        programdata = _env(environment, "PROGRAMDATA")
        if programdata:
            return Path(programdata) / "qwan" / "studio" / "settings.toml"
    return Path("/etc/qwan/studio/settings.toml")


def infer_format(path: "str | os.PathLike[str]", fmt: Optional[str] = None) -> str:
    if fmt:
        normalized = fmt.strip().lower().lstrip(".")
        if normalized in FORMATS:
            return normalized
        if normalized in ("tml",):
            return "toml"
        raise SettingsError(f"unsupported settings format {fmt!r}; use toml or json")
    suffix = Path(path).suffix.lower()
    if suffix == ".json":
        return "json"
    return "toml"


def flatten_document(data: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten a nested mapping into dotted keys."""

    flat: dict[str, Any] = {}
    if not isinstance(data, Mapping):
        return flat
    for raw_key, value in data.items():
        key = str(raw_key)
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping):
            flat.update(flatten_document(value, full))
        else:
            flat[full] = value
    return flat


def _get_nested(document: Mapping[str, Any], path: Sequence[str]) -> Any:
    current: Any = document
    for part in path:
        if not isinstance(current, Mapping) or part not in current:
            return None, False
        current = current[part]
    return current, True


def get_document_key(document: Mapping[str, Any], flat_key: str) -> tuple[Any, bool]:
    """Read a dotted key from a settings document, with keymap handling."""

    if flat_key.startswith("keymap."):
        action = flat_key[len("keymap."):]
        table = document.get("keymap")
        if isinstance(table, Mapping) and action in table:
            return table[action], True
        return None, False
    path = flat_key.split(".")
    return _get_nested(document, path)


def set_document_key(document: dict[str, Any], flat_key: str, value: Any) -> None:
    """Set a dotted key in a nested settings document."""

    if flat_key.startswith("keymap."):
        action = flat_key[len("keymap."):]
        table = document.get("keymap")
        if not isinstance(table, dict):
            table = {}
            document["keymap"] = table
        table[action] = value
        return
    parts = flat_key.split(".")
    current: dict[str, Any] = document
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def remove_document_key(document: dict[str, Any], flat_key: str) -> bool:
    """Remove a dotted key from a nested document, pruning empty tables."""

    if flat_key.startswith("keymap."):
        action = flat_key[len("keymap."):]
        table = document.get("keymap")
        if isinstance(table, dict) and action in table:
            del table[action]
            if not table:
                document.pop("keymap", None)
            return True
        return False
    parts = flat_key.split(".")
    chain: list[dict[str, Any]] = [document]
    current: Any = document
    for part in parts[:-1]:
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
        if not isinstance(current, dict):
            return False
        chain.append(current)
    if parts[-1] not in current:
        return False
    del current[parts[-1]]
    for index in range(len(parts) - 2, -1, -1):
        child = chain[index].get(parts[index])
        if isinstance(child, dict) and not child:
            chain[index].pop(parts[index], None)
        else:
            break
    return True


# ---------------------------------------------------------------------------
# TOML / JSON serialisation
# ---------------------------------------------------------------------------
_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_quote_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\b", "\\b")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\f", "\\f")
        .replace("\r", "\\r")
    )
    # Escape remaining control characters.
    escaped = "".join(
        ch if ord(ch) >= 0x20 and ord(ch) != 0x7F else f"\\u{ord(ch):04x}"
        for ch in escaped
    )
    return f'"{escaped}"'


def _toml_key(key: str) -> str:
    if _BARE_KEY_RE.match(key):
        return key
    return _toml_quote_string(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:
            return "nan"
        if value == float("inf"):
            return "inf"
        if value == float("-inf"):
            return "-inf"
        return repr(value)
    if isinstance(value, str):
        return _toml_quote_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if value is None:
        return '""'
    return _toml_quote_string(str(value))


def dumps_toml(document: Mapping[str, Any]) -> str:
    """Serialise a nested settings mapping to deterministic TOML."""

    lines: list[str] = []

    def emit_table(path: list[str], table: Mapping[str, Any], *, header: bool) -> None:
        scalars: list[tuple[str, Any]] = []
        subtables: list[tuple[str, Mapping[str, Any]]] = []
        for key in sorted(table.keys(), key=lambda item: str(item)):
            value = table[key]
            if isinstance(value, Mapping):
                subtables.append((str(key), value))
            elif value is not None:
                scalars.append((str(key), value))
        if header:
            if lines and lines[-1] != "":
                lines.append("")
            lines.append("[" + ".".join(_toml_key(part) for part in path) + "]")
        for key, value in scalars:
            lines.append(f"{_toml_key(key)} = {_toml_value(value)}")
        for key, value in subtables:
            emit_table(path + [key], value, header=True)

    emit_table([], document, header=False)
    text = "\n".join(lines).rstrip() + "\n" if lines else ""
    return text


def _strip_toml_comment(line: str) -> str:
    quote: Optional[str] = None
    escaped = False
    for index, ch in enumerate(line):
        if quote == '"':
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quote = None
            continue
        if quote == "'":
            if ch == "'":
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            continue
        if ch == "#":
            return line[:index]
    return line


def _split_unquoted(text: str, separator: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quote: Optional[str] = None
    escaped = False
    depth = 0
    for ch in text:
        if quote == '"':
            current.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quote = None
            continue
        if quote == "'":
            current.append(ch)
            if ch == "'":
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            current.append(ch)
            continue
        if ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
        if ch == separator and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    parts.append("".join(current))
    return parts


def _parse_toml_key_path(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quote: Optional[str] = None
    escaped = False
    for ch in text.strip():
        if quote == '"':
            if escaped:
                current.append(ch)
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quote = None
            else:
                current.append(ch)
            continue
        if quote == "'":
            if ch == "'":
                quote = None
            else:
                current.append(ch)
            continue
        if ch in ('"', "'"):
            quote = ch
            continue
        if ch == ".":
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def _parse_simple_toml_value(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return ""
    if text.startswith('"""') and text.endswith('"""') and len(text) >= 6:
        return text[3:-3]
    if text.startswith("'''") and text.endswith("'''") and len(text) >= 6:
        return text[3:-3]
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            return json.loads(text)
        except ValueError:
            # Basic manual unescape fallback.
            body = text[1:-1]
            return (
                body.replace("\\n", "\n")
                .replace("\\t", "\t")
                .replace("\\r", "\r")
                .replace('\\"', '"')
                .replace("\\\\", "\\")
            )
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1]
    lowered = text.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered in ("inf", "+inf"):
        return float("inf")
    if lowered == "-inf":
        return float("-inf")
    if lowered in ("nan", "+nan", "-nan"):
        return float("nan")
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_parse_simple_toml_value(part) for part in _split_unquoted(inner, ",") if part.strip()]
    cleaned = text.replace("_", "")
    if re.fullmatch(r"[+-]?0[xX][0-9a-fA-F]+", cleaned):
        return int(cleaned, 16)
    if re.fullmatch(r"[+-]?\d+", cleaned):
        return int(cleaned)
    if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?", cleaned):
        return float(cleaned) if any(ch in cleaned for ch in ".eE") else int(cleaned)
    return text


def _fallback_toml_loads(text: str) -> dict[str, Any]:
    document: dict[str, Any] = {}
    current: dict[str, Any] = document
    pending_lines: list[str] = []
    for raw_line in text.splitlines():
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if pending_lines:
            pending_lines.append(line)
            if not line.endswith(("]", "}")):
                continue
            line = " ".join(pending_lines)
            pending_lines = []
        if line.startswith("["):
            if line.startswith("[["):
                raise SettingsError("array-of-tables is not supported in settings files")
            if not line.endswith("]"):
                raise SettingsError(f"invalid TOML table header: {raw_line!r}")
            path = _parse_toml_key_path(line[1:-1])
            if not path:
                raise SettingsError("empty TOML table header")
            target = document
            for part in path[:-1]:
                child = target.get(part)
                if not isinstance(child, dict):
                    child = {}
                    target[part] = child
                target = child
            last = path[-1]
            if not isinstance(target.get(last), dict):
                target[last] = {}
            current = target[last]
            continue
        eq_parts = _split_unquoted(line, "=")
        if len(eq_parts) < 2:
            raise SettingsError(f"invalid TOML assignment: {raw_line!r}")
        key_text = eq_parts[0].strip()
        value_text = "=".join(eq_parts[1:]).strip()
        if not key_text:
            raise SettingsError(f"empty TOML key: {raw_line!r}")
        keys = _parse_toml_key_path(key_text)
        if not keys:
            raise SettingsError(f"invalid TOML key: {raw_line!r}")
        target = current
        for part in keys[:-1]:
            child = target.get(part)
            if not isinstance(child, dict):
                child = {}
                target[part] = child
            target = child
        target[keys[-1]] = _parse_simple_toml_value(value_text)
    return document


def loads_settings_text(text: str, fmt: str = "toml") -> dict[str, Any]:
    """Parse TOML or JSON settings text into a nested mapping."""

    normalized = infer_format(f"settings.{fmt}", fmt) if fmt else "toml"
    try:
        if normalized == "json":
            data = json.loads(text) if text.strip() else {}
        elif _tomllib is not None:
            data = _tomllib.loads(text)
        else:  # pragma: no cover - Python 3.10 fallback
            data = _fallback_toml_loads(text)
    except SettingsError:
        raise
    except Exception as exc:  # noqa: BLE001 - surfaced as parse error
        raise SettingsError(f"could not parse {normalized.upper()} settings: {exc}") from None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise SettingsError("settings file root must be a table/object")
    return data


def read_settings_file(path: "str | os.PathLike[str]") -> tuple[dict[str, Any], Optional[str]]:
    """Read a settings file, returning ``(document, error_message)``."""

    file_path = Path(path)
    if not file_path.exists():
        return {}, None
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        return {}, f"could not read {file_path}: {exc}"
    try:
        fmt = infer_format(file_path)
        return loads_settings_text(text, fmt), None
    except SettingsError as exc:
        return {}, str(exc)


def dump_settings_text(document: Mapping[str, Any], fmt: str = "toml") -> str:
    normalized = infer_format(f"settings.{fmt}", fmt) if fmt else "toml"
    if normalized == "json":
        return json.dumps(document, indent=2, sort_keys=True) + "\n"
    return dumps_toml(document)


def write_text_atomic(path: "str | os.PathLike[str]", text: str) -> None:
    """Atomically write *text* to *path* using a sibling temp file."""

    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SettingsIOError(f"could not create directory {target.parent}: {exc}") from None
    tmp_name: Optional[str] = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
        tmp_name = None
    except OSError as exc:
        raise SettingsIOError(f"could not write {target}: {exc}") from None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Resolution / result records
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LayerValue:
    """One layer's contribution to a resolved value."""

    layer: str
    value: Any
    origin: str
    raw: Any = None
    valid: bool = True
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "value": self.value,
            "origin": self.origin,
            "valid": self.valid,
            "error": self.error,
        }


@dataclass(frozen=True)
class ValueResolution:
    """Resolved effective value plus layered provenance."""

    key: str
    value: Any
    source: str
    locked: bool
    layers: tuple[LayerValue, ...]
    errors: tuple[str, ...] = ()
    env_names: tuple[str, ...] = ()

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source.upper())

    @property
    def locked_by(self) -> Optional[str]:
        return self.source if self.locked else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "source": self.source,
            "locked": self.locked,
            "layers": [layer.to_dict() for layer in self.layers],
            "errors": list(self.errors),
            "env_names": list(self.env_names),
        }


@dataclass(frozen=True)
class SaveResult:
    ok: bool
    path: Optional[str]
    saved: tuple[str, ...]
    errors: dict[str, str] = field(default_factory=dict)
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "path": self.path,
            "saved": list(self.saved),
            "errors": dict(self.errors),
            "message": self.message,
        }


@dataclass(frozen=True)
class ImportResult:
    ok: bool
    applied: tuple[str, ...]
    errors: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    message: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "applied": list(self.applied),
            "errors": dict(self.errors),
            "warnings": list(self.warnings),
            "message": self.message,
            "source": self.source,
        }


@dataclass(frozen=True)
class ExportResult:
    ok: bool
    path: str = ""
    fmt: str = "toml"
    mode: str = "pending"
    bytes_written: int = 0
    message: str = ""
    errors: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "path": self.path,
            "fmt": self.fmt,
            "mode": self.mode,
            "bytes_written": self.bytes_written,
            "message": self.message,
            "errors": dict(self.errors),
        }


# ---------------------------------------------------------------------------
# Settings manager
# ---------------------------------------------------------------------------
class SettingsManager:
    """Layered settings manager with pending edits, validation and I/O."""

    def __init__(
        self,
        schema: Optional[SettingsSchema] = None,
        paths: Optional[SettingsPaths] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        cli_overrides: Optional[Mapping[str, Any]] = None,
        target_scope: str = "user",
        workspace: Optional["str | os.PathLike[str]"] = None,
    ) -> None:
        self.schema = schema or DEFAULT_SETTINGS_SCHEMA
        self._env = os.environ if env is None else env
        self.paths = paths or SettingsPaths.discover(workspace=workspace, env=self._env)
        if target_scope not in WRITE_SCOPES:
            raise SettingsError(
                f"unknown write scope {target_scope!r}; use one of {', '.join(WRITE_SCOPES)}"
            )
        self.target_scope = target_scope
        self.save_error: Optional[str] = None
        self.last_saved_path: Optional[str] = None
        self.last_save_keys: tuple[str, ...] = ()

        self.layer_docs: dict[str, dict[str, Any]] = {"system": {}, "user": {}, "project": {}}
        self.layer_errors: dict[str, str] = {}
        self._layer_flat: dict[str, dict[str, Any]] = {layer: {} for layer in FILE_LAYERS}

        self._cli_flat: dict[str, Any] = {}
        self._cli_invalid: dict[str, tuple[Any, str]] = {}
        self._cli_keymap_raw: dict[str, Any] = {}
        self._env_values: dict[str, Any] = {}
        self._env_invalid: dict[str, tuple[str, str]] = {}
        self._env_keymap: dict[str, Any] = {}
        self._env_keymap_invalid: dict[str, tuple[str, str]] = {}

        self._pending: dict[str, Any] = {}
        self._pending_keymap: dict[str, str] = {}
        self._invalid: dict[str, tuple[Any, str]] = {}
        self._reset_keys: set[str] = set()
        self._reset_keymap: set[str] = set()
        self._layer_errors_cache: dict[tuple[str, str], str] = {}

        self._load_layers()
        self._load_env()
        self._load_cli(cli_overrides or {})
        self._initialise_pending()

    # -- loading ---------------------------------------------------------
    def _load_layers(self) -> None:
        self.layer_errors = {}
        for layer in FILE_LAYERS:
            path = self.paths.path_for(layer)
            if path is None:
                continue
            doc, error = read_settings_file(path)
            if error:
                self.layer_errors[layer] = error
            self.layer_docs[layer] = doc
            self._layer_flat[layer] = flatten_document(doc)

    def _load_env(self) -> None:
        self._env_values = {}
        self._env_invalid = {}
        self._env_keymap = {}
        self._env_keymap_invalid = {}
        for field in self.schema.fields:
            for env_name in field.env_names:
                if env_name not in self._env:
                    continue
                raw = self._env.get(env_name)
                if raw is None:
                    continue
                candidate = raw.strip() if isinstance(raw, str) else raw
                if candidate == "":
                    continue
                try:
                    self._env_values[field.key] = field.coerce(candidate)
                except SettingsValidationError as exc:
                    self._env_invalid[field.key] = (env_name, exc.message)
                break
        for action_item in KEYMAP_ACTIONS:
            env_name = keymap_env_name(action_item.action)
            if env_name not in self._env:
                continue
            raw = self._env.get(env_name)
            if raw is None:
                continue
            candidate = str(raw).strip()
            if not candidate:
                continue
            try:
                self._env_keymap[action_item.action] = canonicalize_chord(candidate)
            except KeymapError as exc:
                self._env_keymap_invalid[action_item.action] = (env_name, str(exc))

    def _load_cli(self, overrides: Mapping[str, Any]) -> None:
        self._cli_flat = {}
        self._cli_invalid = {}
        self._cli_keymap_raw = {}
        flat: dict[str, Any] = {}
        for key, value in overrides.items():
            if isinstance(value, Mapping):
                flat.update(flatten_document({str(key): value}))
            else:
                flat[str(key)] = value
        for raw_key, raw_value in flat.items():
            key = str(raw_key)
            if key.startswith("keymap."):
                action = key[len("keymap."):]
                if action in KEYMAP_ACTION_BY_ID:
                    try:
                        self._cli_keymap_raw[action] = canonicalize_chord(str(raw_value))
                    except KeymapError as exc:
                        self._cli_invalid[key] = (raw_value, str(exc))
                else:
                    self._cli_invalid[key] = (raw_value, "unknown keymap action")
                continue
            field = self.schema.find(key)
            if field is None:
                self._cli_invalid[key] = (raw_value, "unknown setting")
                continue
            try:
                self._cli_flat[key] = field.coerce(raw_value)
            except SettingsValidationError as exc:
                self._cli_invalid[key] = (raw_value, exc.message)

    def _initialise_pending(self) -> None:
        self._pending = {}
        self._invalid = {}
        self._reset_keys = set()
        self._reset_keymap = set()
        for field in self.schema.fields:
            self._pending[field.key] = self._resolve_field(field).value
        self._pending_keymap = {}
        for action_item in KEYMAP_ACTIONS:
            self._pending_keymap[action_item.action] = self._resolve_keymap(action_item.action).value

    # -- resolution ------------------------------------------------------
    def _resolve_field(self, field: SettingField) -> ValueResolution:
        layers: list[LayerValue] = []
        errors: list[str] = []

        def add(layer: str, value: Any, origin: str, raw: Any = None, valid: bool = True, error: str = "") -> None:
            layers.append(LayerValue(layer=layer, value=value, origin=origin, raw=raw, valid=valid, error=error))
            if error:
                errors.append(f"{layer}: {error}")

        if field.key in self._cli_flat:
            add("cli", self._cli_flat[field.key], self.paths.origin_for("cli"))
        elif field.key in self._cli_invalid:
            raw, message = self._cli_invalid[field.key]
            add("cli", None, self.paths.origin_for("cli"), raw=raw, valid=False, error=message)

        if field.key in self._env_values:
            add("env", self._env_values[field.key], self.paths.origin_for("env"))
        elif field.key in self._env_invalid:
            env_name, message = self._env_invalid[field.key]
            add("env", None, self.paths.origin_for("env"), raw=env_name, valid=False, error=f"{env_name}: {message}")

        for layer in ("project", "user", "system"):
            flat = self._layer_flat.get(layer, {})
            if field.key not in flat:
                continue
            raw = flat[field.key]
            try:
                coerced = field.coerce(raw)
            except SettingsValidationError as exc:
                error_text = exc.message
                self._layer_errors_cache[(layer, field.key)] = error_text
                add(
                    layer,
                    None,
                    self.paths.origin_for(layer),
                    raw=raw,
                    valid=False,
                    error=error_text,
                )
                continue
            add(layer, coerced, self.paths.origin_for(layer), raw=raw)

        chosen: Optional[LayerValue] = None
        for entry in layers:
            if entry.valid:
                chosen = entry
                break
        if chosen is None:
            chosen = LayerValue(
                layer="default",
                value=field.default,
                origin=self.paths.origin_for("default"),
                raw=field.default,
            )
            layers.append(chosen)
        else:
            # default is still part of the provenance stack
            layers.append(
                LayerValue(
                    layer="default",
                    value=field.default,
                    origin=self.paths.origin_for("default"),
                    raw=field.default,
                )
            )
        source = chosen.layer
        locked = source in ("cli", "env")
        return ValueResolution(
            key=field.key,
            value=chosen.value,
            source=source,
            locked=locked,
            layers=tuple(layers),
            errors=tuple(errors),
            env_names=field.env_names,
        )

    def _resolve_keymap(self, action: str) -> ValueResolution:
        item = KEYMAP_ACTION_BY_ID[action]
        key = f"keymap.{action}"
        layers: list[LayerValue] = []
        errors: list[str] = []
        value: Any = None
        chosen: Optional[LayerValue] = None

        def consider(layer: str, raw_value: Any, origin: str) -> Optional[LayerValue]:
            nonlocal errors
            try:
                canonical = canonicalize_chord(str(raw_value))
            except KeymapError as exc:
                message = str(exc)
                errors.append(f"{layer}: {message}")
                layers.append(
                    LayerValue(
                        layer=layer,
                        value=None,
                        origin=origin,
                        raw=raw_value,
                        valid=False,
                        error=message,
                    )
                )
                return None
            entry = LayerValue(layer=layer, value=canonical, origin=origin, raw=raw_value)
            layers.append(entry)
            return entry

        # CLI override
        if action in self._cli_keymap_raw:
            entry = consider("cli", self._cli_keymap_raw[action], self.paths.origin_for("cli"))
            if entry is not None and chosen is None:
                chosen = entry
        elif key in self._cli_invalid:
            raw_value, message = self._cli_invalid[key]
            layers.append(
                LayerValue(
                    layer="cli",
                    value=None,
                    origin=self.paths.origin_for("cli"),
                    raw=raw_value,
                    valid=False,
                    error=message,
                )
            )
            errors.append(f"cli: {message}")

        # Environment override
        if action in self._env_keymap:
            entry = consider("env", self._env_keymap[action], self.paths.origin_for("env"))
            if entry is not None and chosen is None:
                chosen = entry
        elif action in self._env_keymap_invalid:
            env_name, message = self._env_keymap_invalid[action]
            layers.append(
                LayerValue(
                    layer="env",
                    value=None,
                    origin=self.paths.origin_for("env"),
                    raw=env_name,
                    valid=False,
                    error=f"{env_name}: {message}",
                )
            )
            errors.append(f"env: {env_name}: {message}")

        for layer in ("project", "user", "system"):
            flat = self._layer_flat.get(layer, {})
            if key not in flat:
                continue
            entry = consider(layer, flat[key], self.paths.origin_for(layer))
            if entry is not None and chosen is None:
                chosen = entry

        if chosen is None:
            chosen = LayerValue(
                layer="default",
                value=item.default,
                origin=self.paths.origin_for("default"),
                raw=item.default,
            )
            layers.append(chosen)
        else:
            layers.append(
                LayerValue(
                    layer="default",
                    value=item.default,
                    origin=self.paths.origin_for("default"),
                    raw=item.default,
                )
            )
        return ValueResolution(
            key=key,
            value=chosen.value,
            source=chosen.layer,
            locked=chosen.layer in ("cli", "env"),
            layers=tuple(layers),
            errors=tuple(errors),
            env_names=(keymap_env_name(action),),
        )

    def resolution(self, key: str) -> ValueResolution:
        field = self.schema.field(key)
        return self._resolve_field(field)

    def effective_value(self, key: str) -> Any:
        return self.resolution(key).value

    def effective_values(self) -> dict[str, Any]:
        return {field.key: self._resolve_field(field).value for field in self.schema.fields}

    def invalid_layer_errors(self) -> dict[str, str]:
        """Return errors for invalid values found in saved layer files/env/cli."""

        result: dict[str, str] = {}
        for field in self.schema.fields:
            res = self._resolve_field(field)
            if res.errors:
                result[field.key] = "; ".join(res.errors)
        return result

    # -- pending values --------------------------------------------------
    def pending_value(self, key: str) -> Any:
        self.schema.field(key)
        return self._pending.get(key, self.effective_value(key))

    def pending_text(self, key: str) -> str:
        field = self.schema.field(key)
        if key in self._invalid:
            return str(self._invalid[key][0])
        return field.format_value(self.pending_value(key))

    def is_invalid(self, key: str) -> bool:
        return key in self._invalid

    def field_error(self, key: str) -> str:
        if key in self._invalid:
            return self._invalid[key][1]
        return ""

    def set_pending(self, key: str, raw: Any) -> tuple[bool, Any, str]:
        """Coerce and stage *raw* for *key*.

        Returns ``(ok, value, error_message)``.  Invalid input is remembered
        so validation/dirty state reflects it and save/export are blocked.
        """

        field = self.schema.field(key)
        res = self._resolve_field(field)
        if res.locked:
            message = f"managed by {res.source_label.lower()} ({res.source})"
            return False, self._pending.get(key), message
        try:
            value = field.coerce(raw)
        except SettingsValidationError as exc:
            self._invalid[key] = (raw, exc.message)
            return False, self._pending.get(key), exc.message
        self._invalid.pop(key, None)
        self._pending[key] = value
        if key in self._reset_keys and value != field.default:
            self._reset_keys.discard(key)
        return True, value, ""

    def set_value(self, key: str, raw: Any) -> Any:
        ok, value, error = self.set_pending(key, raw)
        if not ok:
            raise SettingsValidationError(key, error)
        return value

    def is_dirty(self, key: str) -> bool:
        field = self.schema.field(key)
        if key in self._invalid:
            return True
        res = self._resolve_field(field)
        if res.locked:
            return False
        pending = self._pending.get(key, res.value)
        if pending != res.value:
            return True
        if key in self._reset_keys and self._target_stores_key(key):
            return True
        return False

    def dirty_keys(self) -> list[str]:
        keys = [field.key for field in self.schema.fields if self.is_dirty(field.key)]
        keys.extend(f"keymap.{action}" for action in self._dirty_keymap_actions())
        return keys

    @property
    def has_dirty(self) -> bool:
        return bool(self.dirty_keys())

    @property
    def dirty_count(self) -> int:
        return len(self.dirty_keys())

    def dirty_field_keys(self) -> list[str]:
        return [field.key for field in self.schema.fields if self.is_dirty(field.key)]

    def _target_stores_key(self, flat_key: str) -> bool:
        doc = self.layer_docs.get(self.target_scope, {})
        _value, exists = get_document_key(doc, flat_key)
        return exists

    def reset_field(self, key: str) -> tuple[bool, str]:
        field = self.schema.field(key)
        res = self._resolve_field(field)
        if res.locked:
            return False, f"managed by {res.source_label.lower()}"
        self._invalid.pop(key, None)
        self._pending[key] = field.default
        if self._pending[key] != res.value or self._target_stores_key(key):
            self._reset_keys.add(key)
        else:
            self._reset_keys.discard(key)
        return True, ""

    def reset_category(self, category: str) -> int:
        count = 0
        for field in self.schema.fields_for(category):
            ok, _message = self.reset_field(field.key)
            if ok:
                count += 1
        if category == "editor":
            count += self.reset_keymap()
        return count

    def reset_all(self) -> int:
        count = 0
        for field in self.schema.fields:
            ok, _message = self.reset_field(field.key)
            if ok:
                count += 1
        count += self.reset_keymap()
        return count

    def discard_changes(self) -> None:
        self._initialise_pending()

    # -- validation ------------------------------------------------------
    def validation_errors(self) -> dict[str, str]:
        errors = {key: message for key, (_raw, message) in self._invalid.items()}
        for action, message in keymap_errors(self._pending_keymap).items():
            errors.setdefault(f"keymap.{action}", message)
        return errors

    def validation_error_count(self) -> int:
        return len(self.validation_errors())

    def validate_all(self) -> bool:
        if self.validation_errors():
            return False
        for field in self.schema.fields:
            try:
                field.coerce(self._pending.get(field.key, field.default))
            except SettingsValidationError as exc:
                self._invalid[field.key] = (self._pending.get(field.key), exc.message)
        return not self.validation_errors()

    # -- keymap ----------------------------------------------------------
    def keymap_actions(self) -> tuple[KeymapAction, ...]:
        return KEYMAP_ACTIONS

    def keymap_resolution(self, action: str) -> ValueResolution:
        if action not in KEYMAP_ACTION_BY_ID:
            raise KeymapError(f"unknown keymap action {action!r}", action=action)
        return self._resolve_keymap(action)

    def keymap_source(self, action: str) -> str:
        return self._resolve_keymap(action).source

    def keymap_locked(self, action: str) -> bool:
        return self._resolve_keymap(action).locked

    def effective_keymap(self) -> dict[str, str]:
        return {item.action: self._resolve_keymap(item.action).value for item in KEYMAP_ACTIONS}

    def pending_keymap(self) -> dict[str, str]:
        return dict(self._pending_keymap)

    def pending_keybinding(self, action: str) -> str:
        if action not in KEYMAP_ACTION_BY_ID:
            raise KeymapError(f"unknown keymap action {action!r}", action=action)
        return self._pending_keymap.get(action, DEFAULT_KEYMAP[action])

    def keymap_issues(self) -> list[KeymapIssue]:
        return validate_keymap(self._pending_keymap)

    def keymap_conflicts(self) -> list[KeymapIssue]:
        return [issue for issue in self.keymap_issues() if issue.severity == "error"]

    def keymap_error_for(self, action: str) -> str:
        return keymap_errors(self._pending_keymap).get(action, "")

    def _dirty_keymap_actions(self) -> list[str]:
        changed: list[str] = []
        for item in KEYMAP_ACTIONS:
            if self.keymap_locked(item.action):
                continue
            effective = self._resolve_keymap(item.action).value
            pending = self._pending_keymap.get(item.action, item.default)
            if pending != effective:
                changed.append(item.action)
            elif item.action in self._reset_keymap and self._target_stores_key(f"keymap.{item.action}"):
                changed.append(item.action)
        return changed

    def is_keymap_dirty(self, action: str) -> bool:
        return action in self._dirty_keymap_actions()

    def set_pending_keybinding(self, action: str, chord: str) -> tuple[bool, str, str]:
        if action not in KEYMAP_ACTION_BY_ID:
            return False, "", f"unknown keymap action {action!r}"
        if self._resolve_keymap(action).locked:
            source = self._resolve_keymap(action).source_label.lower()
            return False, self._pending_keymap.get(action, ""), f"managed by {source}"
        try:
            canonical = canonicalize_chord(chord)
        except KeymapError as exc:
            return False, self._pending_keymap.get(action, ""), str(exc)
        self._pending_keymap[action] = canonical
        default = KEYMAP_ACTION_BY_ID[action].default
        if action in self._reset_keymap and canonical != default:
            self._reset_keymap.discard(action)
        return True, canonical, ""

    def set_keybinding(self, action: str, chord: str) -> str:
        ok, canonical, error = self.set_pending_keybinding(action, chord)
        if not ok:
            raise KeymapError(error, action=action, chord=chord)
        return canonical

    def reset_keybinding(self, action: str) -> tuple[bool, str]:
        if action not in KEYMAP_ACTION_BY_ID:
            return False, f"unknown keymap action {action!r}"
        res = self._resolve_keymap(action)
        if res.locked:
            return False, f"managed by {res.source_label.lower()}"
        default = KEYMAP_ACTION_BY_ID[action].default
        self._pending_keymap[action] = default
        if default != res.value or self._target_stores_key(f"keymap.{action}"):
            self._reset_keymap.add(action)
        else:
            self._reset_keymap.discard(action)
        return True, ""

    def reset_keymap(self) -> int:
        count = 0
        for item in KEYMAP_ACTIONS:
            ok, _message = self.reset_keybinding(item.action)
            if ok:
                count += 1
        return count

    # -- save ------------------------------------------------------------
    def target_path(self, scope: Optional[str] = None) -> Path:
        chosen = scope or self.target_scope
        if chosen not in WRITE_SCOPES:
            raise SettingsError(f"unknown write scope {chosen!r}")
        path = self.paths.path_for(chosen)
        if path is None:  # pragma: no cover - defensive
            raise SettingsError(f"no path for scope {chosen!r}")
        return path

    def set_target_scope(self, scope: str) -> None:
        if scope not in WRITE_SCOPES:
            raise SettingsError(f"unknown write scope {scope!r}")
        self.target_scope = scope

    def save(self, scope: Optional[str] = None) -> SaveResult:
        chosen = scope or self.target_scope
        if chosen not in WRITE_SCOPES:
            return SaveResult(False, None, (), {"scope": f"unknown scope {chosen!r}"}, "Invalid save scope")
        try:
            target = self.target_path(chosen)
        except SettingsError as exc:
            return SaveResult(False, None, (), {"scope": str(exc)}, str(exc))
        errors = self.validation_errors()
        if errors:
            message = f"Validation failed: {len(errors)} field(s) need attention"
            self.save_error = message
            return SaveResult(False, str(target), (), errors, message)
        if not self.has_dirty:
            return SaveResult(True, str(target), (), {}, "No changes to save")
        doc = copy.deepcopy(self.layer_docs.get(chosen, {}))
        saved: list[str] = []
        for field in self.schema.fields:
            key = field.key
            if not self.is_dirty(key):
                continue
            res = self._resolve_field(field)
            if res.locked:
                continue
            value = self._pending.get(key, field.default)
            if value == field.default or key in self._reset_keys:
                remove_document_key(doc, key)
            else:
                set_document_key(doc, key, value)
            saved.append(key)
        for action in self._dirty_keymap_actions():
            item = KEYMAP_ACTION_BY_ID[action]
            chord = self._pending_keymap.get(action, item.default)
            flat_key = f"keymap.{action}"
            if chord == item.default or action in self._reset_keymap:
                remove_document_key(doc, flat_key)
            else:
                set_document_key(doc, flat_key, chord)
            saved.append(flat_key)
        if not saved:
            return SaveResult(True, str(target), (), {}, "No changes to save")
        try:
            text = dump_settings_text(doc, infer_format(target))
            write_text_atomic(target, text)
        except (SettingsError, SettingsIOError) as exc:
            self.save_error = str(exc)
            return SaveResult(False, str(target), (), {"io": str(exc)}, str(exc))
        self.layer_docs[chosen] = doc
        self._layer_flat[chosen] = flatten_document(doc)
        self.save_error = None
        self.last_saved_path = str(target)
        self.last_save_keys = tuple(saved)
        self._initialise_pending()
        return SaveResult(True, str(target), tuple(saved), {}, f"Saved {len(saved)} setting(s) to {chosen} config")

    # -- import / export -------------------------------------------------
    def _build_document(self, mode: str, *, use_pending: bool) -> dict[str, Any]:
        if mode not in ("effective", "pending", "overrides"):
            raise SettingsError(f"unknown export mode {mode!r}")
        doc: dict[str, Any] = {}
        keymap_out: dict[str, str] = {}
        for field in self.schema.fields:
            if use_pending:
                value = self._pending.get(field.key, self.effective_value(field.key))
            else:
                value = self.effective_value(field.key)
            if mode == "overrides" and value == field.default:
                continue
            set_document_key(doc, field.key, value)
        for item in KEYMAP_ACTIONS:
            if use_pending:
                chord = self._pending_keymap.get(item.action, item.default)
            else:
                chord = self._resolve_keymap(item.action).value
            if mode == "overrides" and chord == item.default:
                continue
            keymap_out[item.action] = chord
        if keymap_out:
            doc["keymap"] = keymap_out
        return doc

    def export_document(self, mode: str = "pending") -> dict[str, Any]:
        if mode == "pending":
            errors = self.validation_errors()
            if errors:
                raise SettingsError(
                    "cannot export pending settings while validation errors exist"
                )
            return self._build_document(mode, use_pending=True)
        if mode == "effective":
            return self._build_document(mode, use_pending=False)
        if mode == "overrides":
            errors = self.validation_errors()
            if errors:
                raise SettingsError(
                    "cannot export overrides while validation errors exist"
                )
            return self._build_document(mode, use_pending=True)
        raise SettingsError(f"unknown export mode {mode!r}")

    def export_text(self, fmt: str = "toml", mode: str = "pending") -> str:
        doc = self.export_document(mode)
        return dump_settings_text(doc, fmt)

    def default_export_path(self, fmt: Optional[str] = None) -> Path:
        chosen_fmt = fmt or self._pending.get("advanced.config_format", "toml")
        if chosen_fmt not in FORMATS:
            chosen_fmt = "toml"
        raw_dir = self._pending.get("paths.export_dir") or "~/.qwan/studio/exports"
        base = Path(str(raw_dir)).expanduser()
        if not base.is_absolute():
            base = self.paths.workspace / base
        return base / f"qwan-studio-settings.{chosen_fmt}"

    def export_to_file(
        self,
        path: Optional["str | os.PathLike[str]"] = None,
        fmt: Optional[str] = None,
        mode: str = "pending",
    ) -> ExportResult:
        errors = self.validation_errors()
        if mode in ("pending", "overrides") and errors:
            return ExportResult(
                ok=False,
                fmt=fmt or "toml",
                mode=mode,
                message="Fix validation errors before exporting",
                errors=errors,
            )
        target = Path(path).expanduser() if path else self.default_export_path(fmt)
        chosen_fmt = infer_format(target, fmt)
        try:
            text = self.export_text(chosen_fmt, mode)
            write_text_atomic(target, text)
        except (SettingsError, SettingsIOError) as exc:
            return ExportResult(
                ok=False,
                path=str(target),
                fmt=chosen_fmt,
                mode=mode,
                message=str(exc),
                errors={"io": str(exc)},
            )
        return ExportResult(
            ok=True,
            path=str(target),
            fmt=chosen_fmt,
            mode=mode,
            bytes_written=len(text.encode("utf-8")),
            message=f"Exported {mode} settings to {target}",
        )

    def import_file(
        self,
        path: "str | os.PathLike[str]",
        *,
        replace: bool = False,
        fmt: Optional[str] = None,
    ) -> ImportResult:
        file_path = Path(path).expanduser()
        try:
            text = file_path.read_text(encoding="utf-8")
        except OSError as exc:
            return ImportResult(
                ok=False,
                applied=(),
                errors={"io": str(exc)},
                message=f"Could not read {file_path}: {exc}",
                source=str(file_path),
            )
        chosen_fmt = infer_format(file_path, fmt)
        return self.import_text(text, fmt=chosen_fmt, replace=replace, source=str(file_path))

    def import_text(
        self,
        text: str,
        *,
        fmt: str = "toml",
        replace: bool = False,
        source: str = "<text>",
    ) -> ImportResult:
        try:
            data = loads_settings_text(text, fmt)
        except SettingsError as exc:
            return ImportResult(
                ok=False,
                applied=(),
                errors={"parse": str(exc)},
                message=str(exc),
                source=source,
            )
        return self.import_payload(data, replace=replace, source=source)

    def import_payload(
        self,
        payload: Mapping[str, Any],
        *,
        replace: bool = False,
        source: str = "<payload>",
    ) -> ImportResult:
        if not isinstance(payload, Mapping):
            return ImportResult(
                ok=False,
                applied=(),
                errors={"payload": "settings payload must be an object/table"},
                message="Import payload must be a table/object",
                source=source,
            )
        flat = flatten_document(payload)
        errors: dict[str, str] = {}
        warnings: list[str] = []
        field_updates: dict[str, Any] = {}
        keymap_updates: dict[str, str] = {}

        for raw_key, raw_value in flat.items():
            key = str(raw_key)
            if key.startswith("keymap."):
                action = key[len("keymap."):]
                if action not in KEYMAP_ACTION_BY_ID:
                    warnings.append(f"unknown keymap action {action!r} ignored")
                    continue
                res = self._resolve_keymap(action)
                if res.locked:
                    warnings.append(f"keymap {action} ignored: managed by {res.source_label.lower()}")
                    continue
                try:
                    keymap_updates[action] = canonicalize_chord(str(raw_value))
                except KeymapError as exc:
                    errors[key] = str(exc)
                continue
            field = self.schema.find(key)
            if field is None:
                warnings.append(f"unknown setting {key!r} ignored")
                continue
            res = self._resolve_field(field)
            if res.locked:
                warnings.append(f"{key} ignored: managed by {res.source_label.lower()}")
                continue
            try:
                field_updates[key] = field.coerce(raw_value)
            except SettingsValidationError as exc:
                errors[key] = exc.message

        if errors:
            return ImportResult(
                ok=False,
                applied=(),
                errors=errors,
                warnings=tuple(warnings),
                message=f"Import validation failed: {len(errors)} error(s); no changes applied",
                source=source,
            )

        # Commit atomically: everything validated.
        applied: list[str] = []
        if replace:
            for field in self.schema.fields:
                res = self._resolve_field(field)
                if res.locked:
                    continue
                self._pending[field.key] = field.default
                self._invalid.pop(field.key, None)
                if self._target_stores_key(field.key):
                    self._reset_keys.add(field.key)
                else:
                    self._reset_keys.discard(field.key)
                applied.append(field.key)
            for item in KEYMAP_ACTIONS:
                res = self._resolve_keymap(item.action)
                if res.locked:
                    continue
                self._pending_keymap[item.action] = item.default
                if self._target_stores_key(f"keymap.{item.action}"):
                    self._reset_keymap.add(item.action)
                else:
                    self._reset_keymap.discard(item.action)
                applied.append(f"keymap.{item.action}")
            self._invalid.clear()
        for key, value in field_updates.items():
            field = self.schema.field(key)
            self._pending[key] = value
            self._invalid.pop(key, None)
            if key in self._reset_keys and value != field.default:
                self._reset_keys.discard(key)
            if not replace:
                applied.append(key)
        for action, chord in keymap_updates.items():
            self._pending_keymap[action] = chord
            if action in self._reset_keymap and chord != KEYMAP_ACTION_BY_ID[action].default:
                self._reset_keymap.discard(action)
            if not replace:
                applied.append(f"keymap.{action}")
        warnings.extend(self._conflict_warnings())
        message = (
            f"Imported {len(field_updates)} setting(s) and {len(keymap_updates)} keybinding(s)"
            + (" (replace mode)" if replace else " (merged)")
        )
        return ImportResult(
            ok=True,
            applied=tuple(dict.fromkeys(applied)),
            errors={},
            warnings=tuple(warnings),
            message=message,
            source=source,
        )

    def _conflict_warnings(self) -> list[str]:
        conflicts = self.keymap_conflicts()
        return [f"keymap conflict: {issue.action}: {issue.message}" for issue in conflicts]

    # -- helpers ---------------------------------------------------------
    def expand_path(self, value: str) -> Path:
        raw = os.path.expandvars(os.path.expanduser(str(value)))
        path = Path(raw)
        if not path.is_absolute():
            path = self.paths.workspace / path
        return path

    def pending_path(self, key: str) -> Path:
        return self.expand_path(str(self.pending_value(key)))

    def layer_summary(self, key: str) -> list[tuple[str, str, str]]:
        """Return ``(layer, formatted_value, origin)`` rows for indicators."""

        if key.startswith("keymap."):
            action = key[len("keymap."):]
            res = self._resolve_keymap(action)
            return [
                (
                    entry.layer,
                    str(entry.value) if entry.valid else f"invalid: {entry.error}",
                    entry.origin,
                )
                for entry in res.layers
            ]
        field = self.schema.field(key)
        res = self._resolve_field(field)
        return [
            (
                entry.layer,
                field.format_value(entry.value) if entry.valid else f"invalid: {entry.error}",
                entry.origin,
            )
            for entry in res.layers
        ]

    def describe(self) -> dict[str, Any]:
        return {
            "schema": self.schema.name,
            "version": self.schema.version,
            "paths": self.paths.describe(),
            "target_scope": self.target_scope,
            "dirty": self.dirty_keys(),
            "errors": self.validation_errors(),
            "layer_errors": self.layer_errors,
            "effective": self.effective_values(),
            "keymap": self.pending_keymap(),
        }


def keymap_env_name(action: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", action).strip("_").upper()
    return f"QWAN_KEYMAP_{normalized}"


__all__ = [
    "ExportResult",
    "FILE_LAYERS",
    "FORMATS",
    "ImportResult",
    "LAYERS",
    "LayerValue",
    "SOURCE_LABELS",
    "SaveResult",
    "SettingsError",
    "SettingsIOError",
    "SettingsManager",
    "SettingsPaths",
    "ValueResolution",
    "WRITE_SCOPES",
    "dump_settings_text",
    "dumps_toml",
    "flatten_document",
    "get_document_key",
    "infer_format",
    "keymap_env_name",
    "loads_settings_text",
    "read_settings_file",
    "remove_document_key",
    "set_document_key",
    "write_text_atomic",
]
