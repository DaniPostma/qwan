"""Theme loading, custom-theme discovery and registry.

Built-in themes are defined in :mod:`design.themes.builtin`.  User themes can
be discovered from the following locations (in increasing precedence):

1. ``$XDG_CONFIG_HOME/qwan/themes`` (default ``~/.config/qwan/themes``)
2. ``~/.qwan/themes``
3. ``$XDG_DATA_HOME/qwan/themes`` (default ``~/.local/share/qwan/themes``)
4. ``<cwd>/.qwan/themes``
5. directories listed in ``$QWAN_THEME_DIRS`` / ``$QWAN_THEME_PATH`` /
   ``$QWAN_THEME_DIR`` (``os.pathsep`` separated)

Theme files may be JSON or TOML-ish (``.json``, ``.toml``, ``.tml``,
``.theme``, ``.conf``).  A theme file can inherit from a built-in or another
theme via ``extends`` and only override the tokens it wants to change.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .builtin import BUILTIN_THEME_DEFINITIONS
from .color import Color
from .theme import Theme
from .tokens import (
    REQUIRED_TOKENS,
    canonical_token_name,
    map_semantic_tokens,
)

THEME_FILE_SUFFIXES: tuple[str, ...] = (".json", ".toml", ".tml", ".theme", ".conf")

_METADATA_KEYS = frozenset(
    {
        "name",
        "id",
        "label",
        "title",
        "mode",
        "appearance",
        "description",
        "aliases",
        "alias",
        "extends",
        "base",
        "version",
        "author",
        "$schema",
        "schema",
        "theme",
        "tokens",
        "colors",
        "palette",
    }
)


class ThemeLoadError(ValueError):
    """Raised when a theme file/source cannot be parsed or loaded."""

    def __init__(
        self,
        message: str,
        *,
        path: str | os.PathLike[str] | None = None,
        line: int | None = None,
        code: str | None = None,
    ) -> None:
        self.path = str(path) if path is not None else None
        self.line = line
        self.code = code
        location = ""
        if self.path:
            location += self.path
        if line is not None:
            location += f":{line}" if location else f"line {line}"
        full = f"{location}: {message}" if location else message
        super().__init__(full)


# ---------------------------------------------------------------------------
# Minimal TOML-ish parser (stdlib only, Python 3.10 compatible)
# ---------------------------------------------------------------------------


def _strip_comment(line: str) -> str:
    quote: str | None = None
    escaped = False
    out: list[str] = []
    for char in line:
        if quote is not None:
            out.append(char)
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            out.append(char)
        elif char == "#":
            break
        else:
            out.append(char)
    return "".join(out).rstrip()


def _split_top_level(text: str, delimiter: str = ",") -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quote: str | None = None
    escaped = False
    depth = 0
    for char in text:
        if quote is not None:
            current.append(char)
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            current.append(char)
        elif char in "[{(":
            depth += 1
            current.append(char)
        elif char in "]})":
            depth = max(0, depth - 1)
            current.append(char)
        elif char == delimiter and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if current or text.strip():
        parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _find_top_level(text: str, needle: str) -> int:
    quote: str | None = None
    escaped = False
    depth = 0
    for index, char in enumerate(text):
        if quote is not None:
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
        elif char in "[{(":
            depth += 1
        elif char in "]})":
            depth = max(0, depth - 1)
        elif char == needle and depth == 0:
            return index
    return -1


def _split_dotted_key(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quote: str | None = None
    escaped = False
    for char in text.strip():
        if quote is not None:
            current.append(char)
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            current.append(char)
        elif char == ".":
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    parts.append("".join(current).strip())
    cleaned: list[str] = []
    for part in parts:
        if not part:
            continue
        if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"'):
            part = part[1:-1]
        cleaned.append(part)
    if not cleaned:
        raise ThemeLoadError("empty key")
    return cleaned


def _unquote_double(raw: str) -> str:
    try:
        value = json.loads(raw)
        if isinstance(value, str):
            return value
    except (ValueError, TypeError):
        pass
    body = raw[1:-1]
    replacements = {
        "\\n": "\n",
        "\\t": "\t",
        "\\r": "\r",
        "\\b": "\b",
        "\\f": "\f",
        '\\"': '"',
        "\\\\": "\\",
    }
    out: list[str] = []
    index = 0
    while index < len(body):
        if body[index] == "\\" and index + 1 < len(body):
            pair = body[index : index + 2]
            if pair in replacements:
                out.append(replacements[pair])
                index += 2
                continue
            if pair == "\\u" and index + 6 <= len(body):
                try:
                    out.append(chr(int(body[index + 2 : index + 6], 16)))
                    index += 6
                    continue
                except ValueError:
                    pass
        out.append(body[index])
        index += 1
    return "".join(out)


_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def _parse_toml_value(raw: str) -> Any:
    text = raw.strip()
    if not text:
        raise ThemeLoadError("missing value")
    if text.startswith('"""') or text.startswith("'''"):
        quote = text[:3]
        if not text.endswith(quote) or len(text) < 6:
            raise ThemeLoadError("unterminated multi-line string")
        body = text[3:-3]
        if quote == '"""':
            return _unquote_double('"' + body + '"')
        return body
    if text[0] == '"':
        if len(text) < 2 or not text.endswith('"'):
            raise ThemeLoadError("unterminated string")
        return _unquote_double(text)
    if text[0] == "'":
        if len(text) < 2 or not text.endswith("'"):
            raise ThemeLoadError("unterminated string")
        return text[1:-1]
    if text[0] == "[":
        if not text.endswith("]"):
            raise ThemeLoadError("unterminated array")
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_parse_toml_value(part) for part in _split_top_level(inner, ",")]
    if text[0] == "{":
        if not text.endswith("}"):
            raise ThemeLoadError("unterminated inline table")
        inner = text[1:-1].strip()
        result: dict[str, Any] = {}
        if not inner:
            return result
        for part in _split_top_level(inner, ","):
            eq = _find_top_level(part, "=")
            if eq < 0:
                raise ThemeLoadError(f"invalid inline table entry: {part!r}")
            key_parts = _split_dotted_key(part[:eq])
            value = _parse_toml_value(part[eq + 1 :])
            target = result
            for segment in key_parts[:-1]:
                next_target = target.get(segment)
                if not isinstance(next_target, dict):
                    next_target = {}
                    target[segment] = next_target
                target = next_target
            target[key_parts[-1]] = value
        return result
    lowered = text.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _NUMBER_RE.match(text):
        try:
            if any(ch in text for ch in ".eE"):
                return float(text)
            return int(text)
        except ValueError:
            pass
    # TOML-ish bare string (e.g. rgba(...) without a leading #).
    return text


def _set_nested(target: dict[str, Any], key_parts: Sequence[str], value: Any) -> None:
    current = target
    for segment in key_parts[:-1]:
        existing = current.get(segment)
        if not isinstance(existing, dict):
            existing = {}
            current[segment] = existing
        current = existing
    current[key_parts[-1]] = value


def parse_toml_like(text: str, *, source: str | None = None) -> dict[str, Any]:
    """Parse the TOML-ish subset used by QWAN theme files."""
    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    buffer = ""
    buffer_start_line = 1
    balance = 0

    def flush(line_no: int) -> None:
        nonlocal buffer, buffer_start_line
        if not buffer.strip():
            buffer = ""
            return
        try:
            _parse_statement(buffer, current)
        except ThemeLoadError as exc:
            if exc.path is None:
                raise ThemeLoadError(str(exc), path=source, line=buffer_start_line) from exc
            raise
        buffer = ""

    def _parse_statement(statement: str, target: dict[str, Any]) -> None:
        stripped = statement.strip()
        if not stripped:
            return
        if stripped.startswith("["):
            if stripped.startswith("[["):
                raise ThemeLoadError("array-of-tables syntax is not supported")
            if not stripped.endswith("]"):
                raise ThemeLoadError("unterminated table header")
            header = stripped[1:-1].strip()
            if not header:
                raise ThemeLoadError("empty table header")
            path_parts = _split_dotted_key(header)
            container = target
            for segment in path_parts:
                existing = container.get(segment)
                if existing is None:
                    existing = {}
                    container[segment] = existing
                if not isinstance(existing, dict):
                    raise ThemeLoadError(f"table {header!r} conflicts with an existing value")
                container = existing
            return
        eq = _find_top_level(stripped, "=")
        if eq < 0:
            raise ThemeLoadError(f"expected 'key = value', got {stripped!r}")
        key_text = stripped[:eq].strip()
        value_text = stripped[eq + 1 :].strip()
        if not key_text:
            raise ThemeLoadError("empty key")
        if not value_text:
            raise ThemeLoadError(f"key {key_text!r} has no value")
        key_parts = _split_dotted_key(key_text)
        value = _parse_toml_value(value_text)
        _set_nested(target, key_parts, value)

    # Track current table via a stack path so multi-line statements still work.
    table_path: list[str] = []

    def get_table(path: list[str]) -> dict[str, Any]:
        target = root
        for segment in path:
            target = target[segment]  # type: ignore[assignment]
        return target

    lines = text.splitlines()
    for line_no, original in enumerate(lines, start=1):
        line = _strip_comment(original)
        if not line.strip():
            continue
        if not buffer:
            buffer_start_line = line_no
            stripped = line.strip()
            if stripped.startswith("[") and not stripped.startswith("[["):
                if stripped.endswith("]"):
                    header = stripped[1:-1].strip()
                    if not header:
                        raise ThemeLoadError("empty table header", path=source, line=line_no)
                    path_parts = _split_dotted_key(header)
                    container = root
                    for segment in path_parts:
                        existing = container.get(segment)
                        if existing is None:
                            existing = {}
                            container[segment] = existing
                        if not isinstance(existing, dict):
                            raise ThemeLoadError(
                                f"table {header!r} conflicts with an existing value",
                                path=source,
                                line=line_no,
                            )
                        container = existing
                    table_path = path_parts
                    continue
                raise ThemeLoadError("unterminated table header", path=source, line=line_no)
        # Accumulate multi-line arrays / inline tables / strings.
        buffer = f"{buffer}\n{line}" if buffer else line
        quote: str | None = None
        escaped = False
        for char in line:
            if quote is not None:
                if quote == '"' and escaped:
                    escaped = False
                elif quote == '"' and char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
                continue
            if char in ("'", '"'):
                quote = char
            elif char in "[{(":
                balance += 1
            elif char in "]})":
                balance -= 1
        if balance > 0:
            continue
        current = get_table(table_path)
        flush(line_no)
        buffer = ""
        balance = 0

    if buffer.strip():
        current = get_table(table_path)
        flush(len(lines))
    return root


# ---------------------------------------------------------------------------
# Theme data extraction / construction
# ---------------------------------------------------------------------------


def _normalise_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(data)
    nested_theme = payload.get("theme")
    if isinstance(nested_theme, Mapping):
        merged: dict[str, Any] = dict(nested_theme)
        for key, value in payload.items():
            if key != "theme":
                merged[key] = value
        payload = merged
    return payload


def _coerce_aliases(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(",")]
        return tuple(part for part in parts if part)
    if isinstance(value, (list, tuple, set)):
        return tuple(str(item).strip() for item in value if str(item).strip())
    return (str(value).strip(),)


def _extract_payload_fields(
    data: Mapping[str, Any],
    *,
    default_name: str | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    payload = _normalise_payload(data)
    raw_tokens: Any = payload.get("tokens")
    if raw_tokens is None:
        raw_tokens = payload.get("colors")
    if raw_tokens is None:
        raw_tokens = payload.get("palette")
    if raw_tokens is None:
        raw_tokens = {
            key: value for key, value in payload.items() if key not in _METADATA_KEYS
        }
    if not isinstance(raw_tokens, Mapping):
        raise ThemeLoadError(
            "theme tokens must be a mapping", path=source, code="invalid-tokens"
        )
    try:
        mapped = map_semantic_tokens(raw_tokens)
    except (TypeError, ValueError) as exc:
        raise ThemeLoadError(str(exc), path=source, code="invalid-tokens") from exc

    name = payload.get("name", payload.get("id"))
    if name is None or not str(name).strip():
        if default_name:
            name = default_name
        else:
            raise ThemeLoadError("theme is missing a 'name'", path=source, code="missing-name")
    name = str(name).strip()
    mode_value = payload.get("mode", payload.get("appearance", "dark"))
    mode = str(mode_value).strip().lower()
    if mode in ("dim", "night"):
        mode = "dark"
    elif mode in ("bright", "day"):
        mode = "light"
    if mode not in ("dark", "light"):
        raise ThemeLoadError(
            f"theme mode must be 'dark' or 'light', got {mode_value!r}",
            path=source,
            code="invalid-mode",
        )
    label = str(payload.get("label", payload.get("title", "")) or "").strip()
    description = str(payload.get("description", "") or "").strip()
    aliases = _coerce_aliases(payload.get("aliases", payload.get("alias")))
    explicit_extends = "extends" in payload or "base" in payload
    if "extends" in payload:
        raw_extends = payload.get("extends")
    elif "base" in payload:
        raw_extends = payload.get("base")
    else:
        raw_extends = None
    extra = {
        key: value
        for key, value in payload.items()
        if key not in _METADATA_KEYS and key not in raw_tokens
    }
    for meta_key in ("version", "author", "$schema", "schema"):
        if meta_key in payload:
            extra[meta_key] = payload[meta_key]
    return {
        "name": name,
        "mode": mode,
        "explicit_mode": ("mode" in payload) or ("appearance" in payload),
        "label": label,
        "description": description,
        "aliases": aliases,
        "explicit_extends": explicit_extends,
        "raw_extends": raw_extends,
        "tokens": mapped,
        "extra": extra,
    }


def builtin_themes() -> dict[str, Theme]:
    """Construct fresh :class:`Theme` instances for all built-in themes."""
    result: dict[str, Theme] = {}
    for definition in BUILTIN_THEME_DEFINITIONS:
        tokens = {
            canonical_token_name(raw_name): Color.parse(raw_value)
            for raw_name, raw_value in definition["tokens"].items()
        }
        theme = Theme(
            name=definition["name"],
            mode=definition["mode"],
            tokens=tokens,
            label=definition.get("label", ""),
            description=definition.get("description", ""),
            aliases=tuple(definition.get("aliases", ())),
            source="builtin",
            extra={"builtin": True},
        )
        result[theme.name] = theme
    return result


_BUILTINS: dict[str, Theme] = builtin_themes()


def get_builtin_theme(name: str) -> Theme | None:
    key = normalize_theme_key(name)
    for theme in _BUILTINS.values():
        if normalize_theme_key(theme.name) == key:
            return theme
        if any(normalize_theme_key(alias) == key for alias in theme.aliases):
            return theme
    return None


def parse_theme_data(
    data: Mapping[str, Any],
    *,
    base_resolver: Callable[[str], Theme | None] | None = None,
    source: str | None = None,
    default_name: str | None = None,
    require_complete: bool = True,
    auto_base: bool = True,
) -> Theme:
    """Build a :class:`Theme` from parsed JSON/TOML data."""
    if not isinstance(data, Mapping):
        raise ThemeLoadError(
            f"theme data must be a mapping, got {type(data).__name__}",
            path=source,
            code="invalid-schema",
        )
    fields = _extract_payload_fields(data, default_name=default_name, source=source)
    overrides: dict[str, Color] = fields["tokens"]
    base_name: str | None = None
    if fields["explicit_extends"]:
        raw_extends = fields["raw_extends"]
        if raw_extends is None or raw_extends is False:
            base_name = None
        elif isinstance(raw_extends, str):
            cleaned = raw_extends.strip()
            if cleaned.lower() in ("", "none", "null", "false"):
                base_name = None
            else:
                base_name = cleaned
        else:
            base_name = str(raw_extends)
    elif auto_base:
        base_name = "default-dark" if fields["mode"] == "dark" else "default-light"

    base_theme: Theme | None = None
    if base_name is not None:
        if base_resolver is not None:
            try:
                base_theme = base_resolver(base_name)
            except KeyError:
                base_theme = None
        if base_theme is None:
            base_theme = get_builtin_theme(base_name)
        if base_theme is None:
            raise ThemeLoadError(
                f"unknown base theme {base_name!r}",
                path=source,
                code="unknown-base",
            )

    merged_tokens: dict[str, Color] = {}
    if base_theme is not None:
        merged_tokens.update(
            {key: Color.parse(value) for key, value in base_theme.tokens.items()}
        )
    merged_tokens.update(overrides)

    missing = [token for token in REQUIRED_TOKENS if token not in merged_tokens]
    if missing and require_complete:
        preview = ", ".join(missing[:8])
        suffix = "..." if len(missing) > 8 else ""
        raise ThemeLoadError(
            f"theme {fields['name']!r} is missing required tokens: {preview}{suffix}",
            path=source,
            code="missing-token",
        )

    mode = fields["mode"]
    if base_theme is not None and not fields["explicit_mode"]:
        # An inherited theme naturally follows the base appearance.
        mode = base_theme.mode
    label = fields["label"] or (base_theme.label if base_theme else "")
    if not label:
        label = fields["name"].replace("-", " ").replace("_", " ").title()
    aliases = fields["aliases"]

    return Theme(
        name=fields["name"],
        mode=mode,
        tokens=merged_tokens,
        label=label,
        description=fields["description"],
        aliases=aliases,
        source=source,
        extends=base_name,
        extra=fields["extra"],
    )


# ---------------------------------------------------------------------------
# File loading
# ---------------------------------------------------------------------------


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ThemeLoadError(f"cannot read theme file: {exc}", path=path) from exc
    except UnicodeDecodeError as exc:
        raise ThemeLoadError(f"theme file is not valid UTF-8: {exc}", path=path) from exc


def _parse_source_text(text: str, *, fmt: str | None, source: str | None) -> Mapping[str, Any]:
    stripped = text.lstrip()
    if fmt is None or str(fmt).lower() in ("auto", ""):
        fmt_name = "json" if stripped.startswith("{") else "toml"
    else:
        fmt_name = str(fmt).lower().lstrip(".")
    if fmt_name == "json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ThemeLoadError(
                f"invalid JSON: {exc.msg}", path=source, line=exc.lineno, code="parse-error"
            ) from exc
        if not isinstance(data, Mapping):
            raise ThemeLoadError(
                "JSON theme root must be an object",
                path=source,
                line=1,
                code="invalid-schema",
            )
        return data
    if fmt_name in ("toml", "tml", "toml-ish", "tomlish", "theme", "conf", "ini"):
        return parse_toml_like(text, source=source)
    raise ThemeLoadError(f"unsupported theme format {fmt!r}", path=source, code="unsupported-format")


def load_theme_string(
    text: str,
    *,
    fmt: str | None = None,
    base_resolver: Callable[[str], Theme | None] | None = None,
    source: str | None = None,
    default_name: str | None = None,
    require_complete: bool = True,
    auto_base: bool = True,
) -> Theme:
    """Parse and build a theme from a JSON or TOML-ish string."""
    data = _parse_source_text(text, fmt=fmt, source=source)
    return parse_theme_data(
        data,
        base_resolver=base_resolver,
        source=source,
        default_name=default_name,
        require_complete=require_complete,
        auto_base=auto_base,
    )


def _format_from_path(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix in (".toml", ".tml", ".conf"):
        return "toml"
    if suffix == ".theme":
        # .theme files can be either JSON or TOML-ish; sniff content.
        try:
            head = path.read_text(encoding="utf-8").lstrip()
        except OSError:
            return None
        return "json" if head.startswith("{") else "toml"
    return None


def load_theme_file(
    path: str | os.PathLike[str],
    *,
    base_resolver: Callable[[str], Theme | None] | None = None,
    require_complete: bool = True,
    auto_base: bool = True,
    default_name: str | None = None,
) -> Theme:
    """Load a single theme from a JSON or TOML-ish file."""
    theme_path = Path(path).expanduser()
    if not theme_path.exists():
        raise ThemeLoadError("theme file does not exist", path=theme_path, code="not-found")
    if not theme_path.is_file():
        raise ThemeLoadError("theme path is not a file", path=theme_path, code="not-file")
    text = _read_text(theme_path)
    fmt = _format_from_path(theme_path)
    if fmt is None:
        fmt = "json" if text.lstrip().startswith("{") else "toml"
    if default_name is None:
        default_name = theme_path.stem
    return load_theme_string(
        text,
        fmt=fmt,
        base_resolver=base_resolver,
        source=str(theme_path),
        default_name=default_name,
        require_complete=require_complete,
        auto_base=auto_base,
    )


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _split_env_dirs(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(os.pathsep) if part.strip()]


def default_theme_dirs(
    env: Mapping[str, str] | None = None,
    *,
    cwd: str | os.PathLike[str] | None = None,
    include_user: bool = True,
    include_project: bool = True,
) -> list[Path]:
    """Return custom-theme directories in increasing precedence order."""
    environment = env if env is not None else os.environ
    dirs: list[Path] = []
    home = Path(environment.get("HOME") or Path.home()).expanduser()

    if include_user:
        xdg_config = environment.get("XDG_CONFIG_HOME")
        config_root = Path(xdg_config).expanduser() if xdg_config else home / ".config"
        dirs.append(config_root / "qwan" / "themes")
        dirs.append(home / ".qwan" / "themes")
        xdg_data = environment.get("XDG_DATA_HOME")
        data_root = Path(xdg_data).expanduser() if xdg_data else home / ".local" / "share"
        dirs.append(data_root / "qwan" / "themes")

    if include_project:
        work_dir = Path(cwd).expanduser() if cwd is not None else Path.cwd()
        dirs.append(work_dir / ".qwan" / "themes")

    for env_key in ("QWAN_THEME_DIRS", "QWAN_THEME_PATH", "QWAN_THEME_DIR"):
        for entry in _split_env_dirs(environment.get(env_key)):
            dirs.append(Path(entry).expanduser())

    seen: set[str] = set()
    unique: list[Path] = []
    for directory in dirs:
        key = str(directory)
        if key not in seen:
            seen.add(key)
            unique.append(directory)
    return unique


def discover_theme_files(
    dirs: Iterable[str | os.PathLike[str]] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    include_user: bool = True,
    include_project: bool = True,
) -> list[Path]:
    """List candidate theme files from custom directories (sorted)."""
    if dirs is None:
        directories = default_theme_dirs(
            env,
            cwd=cwd,
            include_user=include_user,
            include_project=include_project,
        )
    else:
        if isinstance(dirs, (str, os.PathLike)):
            directories = [Path(dirs)]
        else:
            directories = [Path(item) for item in dirs]
    files: list[Path] = []
    seen: set[str] = set()
    for directory in directories:
        directory = Path(directory).expanduser()
        if not directory.exists() or not directory.is_dir():
            continue
        try:
            entries = sorted(directory.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file():
                continue
            if entry.suffix.lower() not in THEME_FILE_SUFFIXES:
                continue
            key = str(entry.resolve()) if entry.exists() else str(entry)
            if key in seen:
                continue
            seen.add(key)
            files.append(entry)
    return files


def _read_theme_data_file(path: Path) -> Mapping[str, Any]:
    text = _read_text(path)
    fmt = _format_from_path(path)
    if fmt is None:
        fmt = "json" if text.lstrip().startswith("{") else "toml"
    return _parse_source_text(text, fmt=fmt, source=str(path))


def load_discovered_themes(
    dirs: Iterable[str | os.PathLike[str]] | None = None,
    *,
    base_resolver: Callable[[str], Theme | None] | None = None,
    errors: list[str] | None = None,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    include_user: bool = True,
    include_project: bool = True,
    require_complete: bool = True,
    auto_base: bool = True,
) -> dict[str, Theme]:
    """Load all custom themes from ``dirs`` (or default locations).

    Files that reference another custom theme are retried until their base is
    available.  Problems are collected in ``errors`` when provided instead of
    aborting the whole discovery pass.
    """
    paths = discover_theme_files(
        dirs,
        env=env,
        cwd=cwd,
        include_user=include_user,
        include_project=include_project,
    )
    pending: list[tuple[Path, Mapping[str, Any]]] = []
    for path in paths:
        try:
            pending.append((path, _read_theme_data_file(path)))
        except ThemeLoadError as exc:
            if errors is not None:
                errors.append(str(exc))
    loaded: dict[str, Theme] = {}

    def resolver(name: str) -> Theme | None:
        key = normalize_theme_key(name)
        for theme in loaded.values():
            if normalize_theme_key(theme.name) == key:
                return theme
            if any(normalize_theme_key(alias) == key for alias in theme.aliases):
                return theme
        if base_resolver is not None:
            return base_resolver(name)
        return None

    while pending:
        progress = False
        next_pending: list[tuple[Path, Mapping[str, Any]]] = []
        for path, data in pending:
            try:
                theme = parse_theme_data(
                    data,
                    base_resolver=resolver,
                    source=str(path),
                    default_name=path.stem,
                    require_complete=require_complete,
                    auto_base=auto_base,
                )
            except ThemeLoadError as exc:
                if exc.code == "unknown-base":
                    next_pending.append((path, data))
                elif errors is not None:
                    errors.append(str(exc))
                continue
            loaded[theme.name] = theme
            progress = True
        if not next_pending:
            pending = []
            break
        if not progress:
            for path, data in next_pending:
                try:
                    parse_theme_data(
                        data,
                        base_resolver=resolver,
                        source=str(path),
                        default_name=path.stem,
                        require_complete=require_complete,
                        auto_base=auto_base,
                    )
                except ThemeLoadError as exc:
                    if errors is not None:
                        errors.append(str(exc))
            pending = []
        else:
            pending = next_pending
    return loaded


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


def normalize_theme_key(name: str) -> str:
    """Normalise a theme name/alias for case-insensitive lookup."""
    text = str(name).strip().lower()
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text)
    return text


class ThemeRegistry:
    """Collection of built-in and custom themes with alias resolution."""

    def __init__(
        self,
        *,
        load_builtins: bool = True,
        theme_dirs: Iterable[str | os.PathLike[str]] | None = None,
        auto_discover: bool = True,
        env: Mapping[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
    ) -> None:
        self._themes: dict[str, Theme] = {}
        self._aliases: dict[str, str] = {}
        self._builtin_keys: set[str] = set()
        self._discovered_keys: set[str] = set()
        self._theme_dirs = theme_dirs
        self._env = env
        self._cwd = cwd
        self.errors: list[str] = []
        if load_builtins:
            for theme in builtin_themes().values():
                key = self.register(theme, override=True)
                self._builtin_keys.add(key)
        if auto_discover:
            self.reload_custom()

    # -- registration -------------------------------------------------
    def _key(self, name: str) -> str:
        return normalize_theme_key(name)

    def register(self, theme: Theme, *, override: bool = True) -> str:
        if not isinstance(theme, Theme):
            raise TypeError("register expects a Theme instance")
        key = self._key(theme.name)
        if not key:
            raise ThemeLoadError("theme name must not be empty", code="missing-name")
        if key in self._themes and not override:
            raise ThemeLoadError(f"theme {theme.name!r} is already registered", code="duplicate-theme")
        # Drop stale aliases pointing at this key before rebinding.
        stale = [alias for alias, target in self._aliases.items() if target == key]
        for alias in stale:
            del self._aliases[alias]
        self._themes[key] = theme
        for alias in (theme.name, *theme.aliases):
            alias_key = self._key(alias)
            if not alias_key or alias_key == key:
                continue
            existing = self._themes.get(alias_key)
            if existing is not None and self._key(existing.name) != key:
                # Never let an alias shadow a real theme name.
                continue
            self._aliases[alias_key] = key
        return key

    def unregister(self, name: str) -> bool:
        key = self._resolve_key(name)
        if key is None:
            return False
        self._themes.pop(key, None)
        self._builtin_keys.discard(key)
        self._discovered_keys.discard(key)
        for alias in [a for a, target in self._aliases.items() if target == key]:
            del self._aliases[alias]
        return True

    def _resolve_key(self, name: str) -> str | None:
        key = self._key(name)
        if key in self._themes:
            return key
        if key in self._aliases:
            target = self._aliases[key]
            if target in self._themes:
                return target
        return None

    # -- lookup -------------------------------------------------------
    def get(self, name: str, default: Theme | None = None) -> Theme | None:
        key = self._resolve_key(name)
        if key is None:
            return default
        return self._themes[key]

    def __getitem__(self, name: str) -> Theme:
        theme = self.get(name)
        if theme is None:
            raise KeyError(f"unknown theme: {name!r}")
        return theme

    def __contains__(self, name: object) -> bool:
        if not isinstance(name, str):
            return False
        return self._resolve_key(name) is not None

    def __iter__(self):
        return iter(self.themes())

    def __len__(self) -> int:
        return len(self._themes)

    def themes(self) -> list[Theme]:
        return [self._themes[key] for key in sorted(self._themes)]

    def names(self) -> list[str]:
        return [theme.name for theme in self.themes()]

    def available(self, mode: str | None = None) -> list[str]:
        themes = self.themes()
        if mode is not None:
            wanted = str(mode).strip().lower()
            themes = [theme for theme in themes if theme.mode == wanted]
        return [theme.name for theme in themes]

    def by_mode(self, mode: str) -> list[Theme]:
        wanted = str(mode).strip().lower()
        return [theme for theme in self.themes() if theme.mode == wanted]

    def aliases_for(self, name: str) -> tuple[str, ...]:
        theme = self.get(name)
        if theme is None:
            return ()
        return tuple(sorted(alias for alias, target in self._aliases.items() if target == self._key(theme.name)))

    # -- discovery / loading -----------------------------------------
    def load_file(
        self,
        path: str | os.PathLike[str],
        *,
        override: bool = True,
        require_complete: bool = True,
    ) -> Theme:
        def resolver(name: str) -> Theme | None:
            found = self.get(name)
            if found is not None:
                return found
            return get_builtin_theme(name)

        theme = load_theme_file(
            path,
            base_resolver=resolver,
            require_complete=require_complete,
        )
        self.register(theme, override=override)
        return theme

    def load_string(
        self,
        text: str,
        *,
        fmt: str | None = None,
        source: str | None = None,
        default_name: str | None = None,
        override: bool = True,
        require_complete: bool = True,
    ) -> Theme:
        def resolver(name: str) -> Theme | None:
            found = self.get(name)
            if found is not None:
                return found
            return get_builtin_theme(name)

        theme = load_theme_string(
            text,
            fmt=fmt,
            base_resolver=resolver,
            source=source,
            default_name=default_name,
            require_complete=require_complete,
        )
        self.register(theme, override=override)
        return theme

    def reload_custom(self) -> list[Theme]:
        """Re-scan custom theme directories, preserving built-in themes."""
        self.errors = []
        for key in list(self._discovered_keys):
            self.unregister(key)
        self._discovered_keys.clear()
        # Restore built-ins that may have been shadowed by a custom theme.
        for key, builtin in builtin_themes().items():
            builtin_key = self._key(key)
            if builtin_key not in self._themes:
                self.register(builtin, override=True)
                self._builtin_keys.add(builtin_key)

        loaded = load_discovered_themes(
            self._theme_dirs,
            base_resolver=lambda name: self.get(name),
            errors=self.errors,
            env=self._env,
            cwd=self._cwd,
            require_complete=True,
        )
        # Register in deterministic order (sorted by theme name) so alias
        # resolution is reproducible regardless of filesystem ordering.
        for name in sorted(loaded):
            key = self.register(loaded[name], override=True)
            self._discovered_keys.add(key)
        return [loaded[name] for name in sorted(loaded)]

    def custom_names(self) -> list[str]:
        return sorted(self._themes[key].name for key in self._discovered_keys if key in self._themes)

    def builtin_names(self) -> list[str]:
        return sorted(self._themes[key].name for key in self._builtin_keys if key in self._themes)

    def load_errors(self) -> list[str]:
        return list(self.errors)

    def to_dict(self) -> dict[str, dict[str, Any]]:
        return {theme.name: theme.to_dict() for theme in self.themes()}


class ThemeLoader:
    """Convenience facade over :class:`ThemeRegistry`."""

    def __init__(self, registry: ThemeRegistry | None = None, **registry_kwargs: Any) -> None:
        self.registry = registry if registry is not None else ThemeRegistry(**registry_kwargs)

    @property
    def errors(self) -> list[str]:
        return self.registry.errors

    def available(self, mode: str | None = None) -> list[str]:
        return self.registry.available(mode)

    def get(self, name: str, default: Theme | None = None) -> Theme | None:
        return self.registry.get(name, default)

    def discover(self) -> list[Theme]:
        return self.registry.reload_custom()

    def load_file(self, path: str | os.PathLike[str], **kwargs: Any) -> Theme:
        return self.registry.load_file(path, **kwargs)

    def load_string(self, text: str, **kwargs: Any) -> Theme:
        return self.registry.load_string(text, **kwargs)

    def load_discovered(self) -> dict[str, Theme]:
        return load_discovered_themes(
            self.registry._theme_dirs,
            base_resolver=self.registry.get,
            errors=self.registry.errors,
            env=self.registry._env,
            cwd=self.registry._cwd,
        )

    def parse(self, data: Mapping[str, Any], **kwargs: Any) -> Theme:
        return parse_theme_data(
            data,
            base_resolver=lambda name: self.registry.get(name),
            **kwargs,
        )


load_theme = load_theme_file
discover_themes = load_discovered_themes


__all__ = [
    "THEME_FILE_SUFFIXES",
    "ThemeLoadError",
    "ThemeLoader",
    "ThemeRegistry",
    "builtin_themes",
    "get_builtin_theme",
    "parse_toml_like",
    "parse_theme_data",
    "load_theme_string",
    "load_theme_file",
    "load_theme",
    "default_theme_dirs",
    "discover_theme_files",
    "load_discovered_themes",
    "discover_themes",
    "normalize_theme_key",
]
