"""File IO helpers for the Studio settings view.

Supports deterministic JSON and TOML serialisation, atomic writes, dotted-key
get/set/remove and flattening.  Uses stdlib ``tomllib`` on Python 3.11+ with a
small self-contained fallback parser for Python 3.10.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

try:  # Python 3.11+
    import tomllib as _tomllib  # type: ignore
except Exception:  # pragma: no cover - Python 3.10 fallback
    _tomllib = None


class SettingsFileError(Exception):
    """Raised when a settings file cannot be read, parsed or written."""


FORMATS = ("json", "toml")


def infer_format(path: "str | os.PathLike[str]", fmt: Optional[str] = None) -> str:
    if fmt:
        normalized = str(fmt).strip().lower().lstrip(".")
        if normalized in ("json",):
            return "json"
        if normalized in ("toml", "tml"):
            return "toml"
        raise SettingsFileError(f"unsupported format {fmt!r}; use json or toml")
    suffix = Path(path).suffix.lower()
    return "json" if suffix == ".json" else "toml"


def flatten_document(data: Any, prefix: str = "") -> dict[str, Any]:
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


def get_document_key(document: Mapping[str, Any], flat_key: str) -> tuple[Any, bool]:
    current: Any = document
    for part in flat_key.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None, False
        current = current[part]
    return current, True


def set_document_key(document: dict[str, Any], flat_key: str, value: Any) -> None:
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
# TOML serialisation / parsing
# ---------------------------------------------------------------------------
_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\b", "\\b")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\f", "\\f")
        .replace("\r", "\\r")
    )
    escaped = "".join(
        ch if ord(ch) >= 0x20 and ord(ch) != 0x7F else f"\\u{ord(ch):04x}"
        for ch in escaped
    )
    return f'"{escaped}"'


def _toml_key(key: str) -> str:
    return key if _BARE_KEY_RE.match(key) else _toml_quote(key)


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
        return _toml_quote(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if value is None:
        return '""'
    return _toml_quote(str(value))


def dumps_toml(document: Mapping[str, Any]) -> str:
    lines: list[str] = []

    def emit(path: list[str], table: Mapping[str, Any], *, header: bool) -> None:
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
            emit(path + [key], value, header=True)

    emit([], document, header=False)
    return "\n".join(lines).rstrip() + "\n" if lines else ""


def _strip_comment(line: str) -> str:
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


def _parse_key_path(text: str) -> list[str]:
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


def _parse_simple_value(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return ""
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            return json.loads(text)
        except ValueError:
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
        return [
            _parse_simple_value(part)
            for part in _split_unquoted(inner, ",")
            if part.strip()
        ]
    if text.startswith("{") and text.endswith("}"):
        inner = text[1:-1].strip()
        result: dict[str, Any] = {}
        if inner:
            for part in _split_unquoted(inner, ","):
                if "=" not in part:
                    continue
                key_raw, value_raw = part.split("=", 1)
                keys = _parse_key_path(key_raw)
                if keys:
                    result[keys[-1]] = _parse_simple_value(value_raw)
        return result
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
    for raw_line in text.splitlines():
        line = _strip_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("["):
            if line.startswith("[["):
                raise SettingsFileError("array-of-tables is not supported")
            if not line.endswith("]"):
                raise SettingsFileError(f"invalid TOML table header: {raw_line!r}")
            path = _parse_key_path(line[1:-1])
            if not path:
                raise SettingsFileError("empty TOML table header")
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
        if "=" not in line:
            raise SettingsFileError(f"invalid TOML assignment: {raw_line!r}")
        key_text, value_text = line.split("=", 1)
        keys = _parse_key_path(key_text)
        if not keys:
            raise SettingsFileError(f"invalid TOML key: {raw_line!r}")
        target = current
        for part in keys[:-1]:
            child = target.get(part)
            if not isinstance(child, dict):
                child = {}
                target[part] = child
            target = child
        target[keys[-1]] = _parse_simple_value(value_text)
    return document


def loads_document(text: str, fmt: str = "json") -> dict[str, Any]:
    normalized = infer_format(f"settings.{fmt}", fmt)
    try:
        if normalized == "json":
            data = json.loads(text) if text.strip() else {}
        elif _tomllib is not None:
            data = _tomllib.loads(text)
        else:  # pragma: no cover - Python 3.10 fallback
            data = _fallback_toml_loads(text)
    except SettingsFileError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SettingsFileError(f"could not parse {normalized.upper()} settings: {exc}") from None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise SettingsFileError("settings file root must be a table/object")
    return data


def dumps_document(document: Mapping[str, Any], fmt: str = "json") -> str:
    normalized = infer_format(f"settings.{fmt}", fmt)
    if normalized == "toml":
        return dumps_toml(document)
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def read_document(path: "str | os.PathLike[str]", fmt: Optional[str] = None) -> tuple[dict[str, Any], Optional[str]]:
    file_path = Path(path)
    if not file_path.exists():
        return {}, None
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        return {}, f"could not read {file_path}: {exc}"
    try:
        return loads_document(text, infer_format(file_path, fmt)), None
    except SettingsFileError as exc:
        return {}, str(exc)


def write_text_atomic(path: "str | os.PathLike[str]", text: str) -> None:
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SettingsFileError(f"could not create directory {target.parent}: {exc}") from None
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
        raise SettingsFileError(f"could not write {target}: {exc}") from None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def write_document(path: "str | os.PathLike[str]", document: Mapping[str, Any], fmt: Optional[str] = None) -> int:
    target = Path(path)
    chosen = infer_format(target, fmt)
    text = dumps_document(document, chosen)
    write_text_atomic(target, text)
    return len(text.encode("utf-8"))


__all__ = [
    "FORMATS",
    "SettingsFileError",
    "dumps_document",
    "dumps_toml",
    "flatten_document",
    "get_document_key",
    "infer_format",
    "loads_document",
    "read_document",
    "remove_document_key",
    "set_document_key",
    "write_document",
    "write_text_atomic",
]
