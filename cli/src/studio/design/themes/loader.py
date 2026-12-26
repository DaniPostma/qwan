"""Theme loading, TOML/JSON parsing and custom-theme discovery.

Custom themes may be shipped as JSON or TOML (``.json``, ``.toml``, ``.tml``,
``.theme``, ``.conf``).  A theme file only needs to override the tokens it
changes: it inherits everything else from its base theme (``extends`` /
``base``), which defaults to ``qwan-dark`` or ``qwan-light`` according to the
declared appearance.

Discovery follows the Run 3 CLI convention: user config, user data, project
``.qwan/themes`` and finally explicit ``QWAN_THEME_DIRS`` /
``QWAN_THEME_PATH`` / ``QWAN_THEME_DIR`` entries (later directories win on
name collisions inside the registry).

The module is standard-library only.  When :mod:`tomllib` is available
(Python 3.11+) it is preferred for TOML; on Python 3.10 a small built-in
TOML-ish parser accepts the subset used by QWAN theme files.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .builtins import BUILTIN_THEME_NAMES, find_builtin_theme
from .color import Color, ansi16_index, nearest_ansi16, nearest_ansi256
from .theme import GlyphSet, Gradient, Theme, ThemeError
from .tokens import (
    REQUIRED_TOKENS,
    canonical_token_name,
    map_token_mapping,
    normalize_token_name,
)

__all__ = [
    "THEME_FILE_SUFFIXES",
    "ThemeLoadError",
    "normalize_theme_key",
    "parse_toml_like",
    "parse_theme_data",
    "load_theme_string",
    "load_theme_file",
    "merge_theme_with_base",
    "default_theme_dirs",
    "discover_theme_files",
    "load_discovered_themes",
]

THEME_FILE_SUFFIXES: tuple[str, ...] = (".json", ".toml", ".tml", ".theme", ".conf")

_METADATA_KEYS = frozenset(
    {
        "name",
        "id",
        "label",
        "title",
        "mode",
        "appearance",
        "monochrome",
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
        "semantic",
        "fallbacks",
        "x256",
        "ansi256",
        "ansi16",
        "glyphs",
        "durations",
        "durations_ms",
        "gradients",
    }
)

_TOML_HEADER_RE = re.compile(r"^\[([^\[\]]+)\]$")
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


class ThemeLoadError(ValueError):
    """Raised when a theme source cannot be read, parsed or validated."""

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
            location = self.path
        if line is not None:
            location = f"{location}:{line}" if location else f"line {line}"
        super().__init__(f"{location}: {message}" if location else message)


def normalize_theme_key(name: Any) -> str:
    """Normalise a theme name or alias for case-insensitive lookup."""
    text = str(name).strip().lower()
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text)
    return text.strip("-")


# ---------------------------------------------------------------------------
# TOML parsing (stdlib tomllib -> optional tomli -> built-in subset parser)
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
        raise ThemeLoadError("empty key", code="parse-error")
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


def _parse_toml_value(raw: str) -> Any:
    text = raw.strip()
    if not text:
        raise ThemeLoadError("missing value", code="parse-error")
    if text.startswith('"""') or text.startswith("'''"):
        quote = text[:3]
        if not text.endswith(quote) or len(text) < 6:
            raise ThemeLoadError("unterminated multi-line string", code="parse-error")
        body = text[3:-3]
        if quote == '"""':
            return _unquote_double('"' + body + '"')
        return body
    if text[0] == '"':
        if len(text) < 2 or not text.endswith('"'):
            raise ThemeLoadError("unterminated string", code="parse-error")
        return _unquote_double(text)
    if text[0] == "'":
        if len(text) < 2 or not text.endswith("'"):
            raise ThemeLoadError("unterminated string", code="parse-error")
        return text[1:-1]
    if text[0] == "[":
        if not text.endswith("]"):
            raise ThemeLoadError("unterminated array", code="parse-error")
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_parse_toml_value(part) for part in _split_top_level(inner, ",")]
    if text[0] == "{":
        if not text.endswith("}"):
            raise ThemeLoadError("unterminated inline table", code="parse-error")
        inner = text[1:-1].strip()
        result: dict[str, Any] = {}
        if not inner:
            return result
        for part in _split_top_level(inner, ","):
            eq = _find_top_level(part, "=")
            if eq < 0:
                raise ThemeLoadError(
                    f"invalid inline table entry: {part!r}", code="parse-error"
                )
            key_parts = _split_dotted_key(part[:eq])
            value = _parse_toml_value(part[eq + 1 :])
            container = result
            for segment in key_parts[:-1]:
                next_container = container.get(segment)
                if not isinstance(next_container, dict):
                    next_container = {}
                    container[segment] = next_container
                container = next_container
            container[key_parts[-1]] = value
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
    # Bare strings allow unquoted colour functions such as rgba(1, 2, 3, 0.5).
    return text


def _set_nested(target: dict[str, Any], key_parts: Sequence[str], value: Any) -> None:
    container = target
    for segment in key_parts[:-1]:
        existing = container.get(segment)
        if not isinstance(existing, dict):
            existing = {}
            container[segment] = existing
        container = existing
    container[key_parts[-1]] = value


def _parse_toml_fallback(text: str, *, source: str | None = None) -> dict[str, Any]:
    root: dict[str, Any] = {}
    table_path: list[str] = []
    buffer = ""
    buffer_line = 1
    balance = 0

    def current_table() -> dict[str, Any]:
        container: dict[str, Any] = root
        for segment in table_path:
            container = container[segment]
        return container

    def flush(line_no: int) -> None:
        nonlocal buffer
        statement = buffer.strip()
        buffer = ""
        if not statement:
            return
        try:
            eq = _find_top_level(statement, "=")
            if eq < 0:
                raise ThemeLoadError(
                    f"expected 'key = value', got {statement!r}", code="parse-error"
                )
            key_text = statement[:eq].strip()
            value_text = statement[eq + 1 :].strip()
            if not key_text:
                raise ThemeLoadError("empty key", code="parse-error")
            if not value_text:
                raise ThemeLoadError(f"key {key_text!r} has no value", code="parse-error")
            _set_nested(
                current_table(),
                _split_dotted_key(key_text),
                _parse_toml_value(value_text),
            )
        except ThemeLoadError as exc:
            raise ThemeLoadError(
                str(exc), path=source, line=buffer_line, code=exc.code
            ) from exc

    for line_no, original in enumerate(text.splitlines(), start=1):
        line = _strip_comment(original)
        if not line.strip():
            continue
        stripped = line.strip()
        if not buffer and stripped.startswith("["):
            if stripped.startswith("[["):
                raise ThemeLoadError(
                    "array-of-tables syntax is not supported",
                    path=source,
                    line=line_no,
                    code="parse-error",
                )
            match = _TOML_HEADER_RE.match(stripped)
            if match is None:
                raise ThemeLoadError(
                    "unterminated table header",
                    path=source,
                    line=line_no,
                    code="parse-error",
                )
            path_parts = _split_dotted_key(match.group(1))
            container = root
            for segment in path_parts:
                existing = container.get(segment)
                if existing is None:
                    existing = {}
                    container[segment] = existing
                if not isinstance(existing, dict):
                    raise ThemeLoadError(
                        f"table header {stripped!r} conflicts with an existing value",
                        path=source,
                        line=line_no,
                        code="parse-error",
                    )
                container = existing
            table_path = path_parts
            continue
        if not buffer:
            buffer_line = line_no
        buffer = f"{buffer}\n{line}" if buffer else line
        # Track brackets outside strings so multi-line arrays/tables accumulate.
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
        flush(line_no)
        balance = 0

    if buffer.strip():
        flush(len(text.splitlines()))
    return root


def parse_toml_like(text: str, *, source: str | None = None) -> dict[str, Any]:
    """Parse a TOML theme document using the stdlib when available."""
    try:
        import tomllib  # type: ignore[import-not-found]
    except ImportError:
        tomllib = None  # type: ignore[assignment]
    if tomllib is not None:
        try:
            data = tomllib.loads(text)
        except (ValueError, TypeError) as exc:
            line = getattr(exc, "lineno", None)
            raise ThemeLoadError(
                f"invalid TOML: {exc}", path=source, line=line, code="parse-error"
            ) from exc
        if not isinstance(data, Mapping):
            raise ThemeLoadError(
                "TOML theme root must be a table", path=source, code="invalid-schema"
            )
        return dict(data)
    try:
        import tomli  # type: ignore[import-not-found]
    except ImportError:
        tomli = None  # type: ignore[assignment]
    if tomli is not None:
        try:
            data = tomli.loads(text)
        except (ValueError, TypeError) as exc:
            line = getattr(exc, "lineno", None)
            raise ThemeLoadError(
                f"invalid TOML: {exc}", path=source, line=line, code="parse-error"
            ) from exc
        if not isinstance(data, Mapping):
            raise ThemeLoadError(
                "TOML theme root must be a table", path=source, code="invalid-schema"
            )
        return dict(data)
    return _parse_toml_fallback(text, source=source)


def _parse_source_text(
    text: str, *, fmt: str | None, source: str | None
) -> Mapping[str, Any]:
    stripped = text.lstrip()
    if fmt is None or str(fmt).strip().lower() in ("", "auto"):
        fmt_name = "json" if stripped.startswith("{") else "toml"
    else:
        fmt_name = str(fmt).strip().lower().lstrip(".")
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
    raise ThemeLoadError(
        f"unsupported theme format {fmt!r}", path=source, code="unsupported-format"
    )


# ---------------------------------------------------------------------------
# Data extraction
# ---------------------------------------------------------------------------


def _coerce_aliases(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return tuple(
            part.strip() for part in value.split(",") if part.strip()
        )
    if isinstance(value, (list, tuple, set)):
        return tuple(str(item).strip() for item in value if str(item).strip())
    return (str(value).strip(),)


def _normalise_payload(data: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(data)
    nested = payload.get("theme")
    if isinstance(nested, Mapping):
        merged: dict[str, Any] = dict(nested)
        for key, value in payload.items():
            if key != "theme":
                merged[key] = value
        payload = merged
    return payload


def _fallback_index(value: Any, kind: str, background: Color | None) -> int:
    maximum = 15 if kind == "ansi16" else 255
    if isinstance(value, bool):
        raise ThemeLoadError(f"invalid {kind} fallback {value!r}", code="invalid-fallback")
    if isinstance(value, int):
        index = value
    elif isinstance(value, str):
        text = value.strip()
        lowered = text.lower()
        if lowered in ("", "default", "none", "transparent", "-1"):
            index = -1
        elif lowered.lstrip("+-").isdigit():
            index = int(lowered)
        elif kind == "ansi16":
            try:
                index = ansi16_index(lowered)
            except ValueError:
                try:
                    index = nearest_ansi16(lowered, background=background)
                except ValueError as exc:
                    raise ThemeLoadError(
                        f"invalid ansi16 fallback {value!r}", code="invalid-fallback"
                    ) from exc
        else:
            try:
                index = nearest_ansi256(lowered, background=background)
            except ValueError as exc:
                raise ThemeLoadError(
                    f"invalid x256 fallback {value!r}", code="invalid-fallback"
                ) from exc
    else:
        raise ThemeLoadError(f"invalid {kind} fallback {value!r}", code="invalid-fallback")
    if index < -1 or index > maximum:
        raise ThemeLoadError(
            f"{kind} fallback index out of range: {index}",
            code="invalid-fallback",
        )
    return index


def _extract_fallback_maps(
    payload: Mapping[str, Any], mapped_tokens: dict[str, Any], background: Color | None
) -> tuple[dict[str, int], dict[str, int]]:
    x256: dict[str, int] = {}
    ansi16: dict[str, int] = {}

    def absorb(container: Mapping[str, Any]) -> None:
        for raw_token, raw_entry in container.items():
            token = canonical_token_name(raw_token)
            if isinstance(raw_entry, Mapping):
                if "x256" in raw_entry:
                    x256[token] = _fallback_index(raw_entry["x256"], "x256", background)
                if "ansi256" in raw_entry:
                    x256[token] = _fallback_index(
                        raw_entry["ansi256"], "x256", background
                    )
                if "ansi16" in raw_entry:
                    ansi16[token] = _fallback_index(
                        raw_entry["ansi16"], "ansi16", background
                    )
            elif container is not mapped_tokens:
                # Direct ``ansi16 = { token = index }`` mapping.
                pass

    fallbacks = payload.get("fallbacks")
    if isinstance(fallbacks, Mapping):
        nested_x = fallbacks.get("x256", fallbacks.get("256", fallbacks.get("ansi256")))
        if isinstance(nested_x, Mapping):
            for raw_token, raw_value in nested_x.items():
                x256[canonical_token_name(raw_token)] = _fallback_index(
                    raw_value, "x256", background
                )
        nested_a = fallbacks.get("ansi16", fallbacks.get("16"))
        if isinstance(nested_a, Mapping):
            for raw_token, raw_value in nested_a.items():
                ansi16[canonical_token_name(raw_token)] = _fallback_index(
                    raw_value, "ansi16", background
                )
        # Also accept a direct token -> {x256, ansi16} map.
        absorb(fallbacks)
    elif fallbacks is not None:
        raise ThemeLoadError("fallbacks must be a mapping", code="invalid-fallbacks")

    for key in ("x256", "ansi256"):
        raw = payload.get(key)
        if raw is None:
            continue
        if not isinstance(raw, Mapping):
            raise ThemeLoadError(f"{key} fallbacks must be a mapping", code="invalid-fallbacks")
        for raw_token, raw_value in raw.items():
            x256[canonical_token_name(raw_token)] = _fallback_index(
                raw_value, "x256", background
            )
    raw_ansi16 = payload.get("ansi16")
    if raw_ansi16 is not None:
        if not isinstance(raw_ansi16, Mapping):
            raise ThemeLoadError("ansi16 fallbacks must be a mapping", code="invalid-fallbacks")
        for raw_token, raw_value in raw_ansi16.items():
            ansi16[canonical_token_name(raw_token)] = _fallback_index(
                raw_value, "ansi16", background
            )
    return x256, ansi16


def _parse_durations(payload: Mapping[str, Any]) -> dict[str, int]:
    raw = payload.get("durations", payload.get("durations_ms"))
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ThemeLoadError("durations must be a mapping", code="invalid-durations")
    result: dict[str, int] = {}
    for raw_key, raw_value in raw.items():
        if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
            raise ThemeLoadError(
                f"duration {raw_key!r} must be numeric", code="invalid-durations"
            )
        if raw_value < 0:
            raise ThemeLoadError(
                f"duration {raw_key!r} must be non-negative", code="invalid-durations"
            )
        result[str(raw_key)] = int(raw_value)
    return result


def _parse_gradients(payload: Mapping[str, Any]) -> dict[str, Gradient | None]:
    raw = payload.get("gradients")
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ThemeLoadError("gradients must be a mapping", code="invalid-gradients")
    result: dict[str, Gradient | None] = {}
    for raw_name, raw_value in raw.items():
        name = str(raw_name).strip()
        if not name:
            raise ThemeLoadError("gradient name must not be empty", code="invalid-gradients")
        if raw_value is None or raw_value is False:
            result[name] = None
            continue
        if isinstance(raw_value, Gradient):
            result[name] = raw_value
            continue
        if isinstance(raw_value, Mapping):
            stops = raw_value.get("stops", raw_value.get("colors"))
            direction = str(raw_value.get("direction", "horizontal"))
        elif isinstance(raw_value, Sequence) and not isinstance(
            raw_value, (str, bytes, bytearray)
        ):
            stops = raw_value
            direction = "horizontal"
        else:
            raise ThemeLoadError(
                f"invalid gradient definition for {name!r}", code="invalid-gradients"
            )
        if not isinstance(stops, Sequence) or isinstance(stops, (str, bytes, bytearray)):
            raise ThemeLoadError(
                f"gradient {name!r} stops must be a list", code="invalid-gradients"
            )
        if len(stops) < 2:
            raise ThemeLoadError(
                f"gradient {name!r} needs at least two stops", code="invalid-gradients"
            )
        try:
            result[name] = Gradient(
                name=name,
                stops=tuple(Color.parse(stop) for stop in stops),
                direction=direction,
            )
        except (TypeError, ValueError) as exc:
            raise ThemeLoadError(
                f"invalid gradient {name!r}: {exc}", code="invalid-gradients"
            ) from exc
    return result


def _resolve_base(
    name: str,
    base_resolver: Callable[[str], Theme | None] | None,
) -> Theme | None:
    if base_resolver is not None:
        try:
            candidate = base_resolver(name)
        except KeyError:
            candidate = None
        if candidate is not None:
            return candidate
    builtin = find_builtin_theme(name)
    if builtin is not None:
        return builtin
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
    """Build a :class:`Theme` from parsed JSON/TOML data.

    ``base_resolver`` is consulted before built-ins so a custom theme can
    extend another custom theme.  When ``auto_base`` is true, themes without
    an explicit base inherit from ``qwan-dark`` / ``qwan-light`` matching
    their declared appearance.
    """
    if not isinstance(data, Mapping):
        raise ThemeLoadError(
            f"theme data must be a mapping, got {type(data).__name__}",
            path=source,
            code="invalid-schema",
        )
    payload = _normalise_payload(data)

    name_value = payload.get("name", payload.get("id"))
    if name_value is None or not str(name_value).strip():
        name_value = default_name
    if name_value is None or not str(name_value).strip():
        raise ThemeLoadError("theme is missing a 'name'", path=source, code="missing-name")
    name = str(name_value).strip()

    raw_palette: Any = payload.get("tokens")
    if raw_palette is None:
        raw_palette = payload.get("palette")
    if raw_palette is None:
        raw_palette = payload.get("colors")
    if raw_palette is None:
        raw_palette = payload.get("semantic")
    if raw_palette is None:
        raw_palette = {
            key: value for key, value in payload.items() if key not in _METADATA_KEYS
        }
    if not isinstance(raw_palette, Mapping):
        raise ThemeLoadError(
            "theme tokens must be a mapping", path=source, code="invalid-tokens"
        )
    try:
        mapped = map_token_mapping(raw_palette)
    except (TypeError, ValueError) as exc:
        raise ThemeLoadError(str(exc), path=source, code="invalid-tokens") from exc

    overrides: dict[str, Color] = {}
    for token, raw_value in mapped.items():
        if isinstance(raw_value, Mapping):
            color_value = raw_value.get("hex", raw_value.get("color", raw_value.get("value")))
            if color_value is None:
                raise ThemeLoadError(
                    f"token {token!r} is missing a colour value",
                    path=source,
                    code="invalid-token",
                )
        else:
            color_value = raw_value
        try:
            overrides[token] = Color.parse(color_value)
        except (TypeError, ValueError) as exc:
            raise ThemeLoadError(
                f"token {token!r} has invalid colour {color_value!r}: {exc}",
                path=source,
                code="invalid-color",
            ) from exc

    declared_mode = payload.get("mode", payload.get("appearance"))
    explicit_mode = "mode" in payload or "appearance" in payload
    monochrome_flag = bool(payload.get("monochrome", False))
    mode: str | None = None
    if declared_mode is not None:
        raw_mode = str(declared_mode).strip().lower()
        if raw_mode in ("dark", "dim", "night", "black"):
            mode = "dark"
        elif raw_mode in ("light", "bright", "day", "paper"):
            mode = "light"
        elif raw_mode in ("mono", "monochrome", "no-color", "nocolor"):
            mode = "dark"
            monochrome_flag = True
        else:
            raise ThemeLoadError(
                f"theme mode must be 'dark', 'light' or 'mono', got {declared_mode!r}",
                path=source,
                code="invalid-mode",
            )

    explicit_base = "extends" in payload or "base" in payload
    raw_base = payload.get("extends") if "extends" in payload else payload.get("base")
    base_name: str | None = None
    if explicit_base:
        if raw_base is None or raw_base is False:
            base_name = None
        elif isinstance(raw_base, str):
            cleaned = raw_base.strip()
            base_name = None if cleaned.lower() in ("", "none", "null", "false") else cleaned
        else:
            base_name = str(raw_base).strip() or None
    elif auto_base:
        base_name = "qwan-light" if mode == "light" else "qwan-dark"

    base_theme: Theme | None = None
    if base_name is not None:
        base_theme = _resolve_base(base_name, base_resolver)
        if base_theme is None:
            raise ThemeLoadError(
                f"unknown base theme {base_name!r}; available built-ins: "
                f"{', '.join(BUILTIN_THEME_NAMES)}",
                path=source,
                code="unknown-base",
            )

    tokens: dict[str, Color] = {}
    x256: dict[str, int] = {}
    ansi16: dict[str, int] = {}
    durations: dict[str, int] = {}
    gradients: dict[str, Gradient] = {}
    glyphs = GlyphSet()
    extra: dict[str, Any] = {}
    if base_theme is not None:
        tokens.update(base_theme.tokens)
        x256.update(base_theme.x256)
        ansi16.update(base_theme.ansi16)
        durations.update(base_theme.durations_ms)
        gradients.update(base_theme.gradients)
        glyphs = base_theme.glyphs.merged()
        extra.update(base_theme.extra)
        if mode is None and not explicit_mode:
            mode = base_theme.mode
        if not monochrome_flag and "monochrome" not in payload:
            monochrome_flag = base_theme.monochrome
    if mode is None:
        mode = "dark"
    tokens.update(overrides)

    background = tokens.get("bg.canvas")
    override_x256, override_ansi16 = _extract_fallback_maps(payload, mapped, background)
    # Token entries may embed fallbacks directly as {hex, x256, ansi16}.
    for token, raw_value in mapped.items():
        if isinstance(raw_value, Mapping):
            if "x256" in raw_value:
                override_x256[token] = _fallback_index(
                    raw_value["x256"], "x256", background
                )
            if "ansi256" in raw_value:
                override_x256[token] = _fallback_index(
                    raw_value["ansi256"], "x256", background
                )
            if "ansi16" in raw_value:
                override_ansi16[token] = _fallback_index(
                    raw_value["ansi16"], "ansi16", background
                )
    x256.update(override_x256)
    ansi16.update(override_ansi16)

    if "glyphs" in payload and payload.get("glyphs") is not None:
        try:
            glyph_override = GlyphSet.from_mapping(payload.get("glyphs"))
        except ThemeError as exc:
            raise ThemeLoadError(str(exc), path=source, code="invalid-glyphs") from exc
        glyphs = GlyphSet(
            unicode={**glyphs.unicode, **glyph_override.unicode},
            ascii={**glyphs.ascii, **glyph_override.ascii},
        )
    durations.update(_parse_durations(payload))
    for grad_name, grad in _parse_gradients(payload).items():
        if grad is None:
            gradients.pop(grad_name, None)
        else:
            gradients[grad_name] = grad

    if "mode" in payload and str(payload.get("mode", "")).strip().lower() in (
        "mono",
        "monochrome",
        "no-color",
        "nocolor",
    ):
        mode = "dark"
    if monochrome_flag:
        mode = "dark"

    aliases = _coerce_aliases(payload.get("aliases", payload.get("alias")))
    label_value = payload.get("label", payload.get("title"))
    label = str(label_value).strip() if label_value is not None else ""
    if not label:
        label = name.replace("-", " ").replace("_", " ").title()
    description_value = payload.get("description")
    if description_value is not None:
        description = str(description_value)
    elif base_theme is not None:
        description = base_theme.description
    else:
        description = ""
    for key, value in payload.items():
        if key in _METADATA_KEYS:
            continue
        if key in mapped:
            continue
        extra[key] = value
    for meta_key in ("version", "author", "$schema", "schema"):
        if meta_key in payload:
            extra[meta_key] = payload[meta_key]

    missing = [token for token in REQUIRED_TOKENS if token not in tokens]
    if missing and require_complete:
        shown = ", ".join(missing[:8])
        suffix = "..." if len(missing) > 8 else ""
        raise ThemeLoadError(
            f"theme {name!r} is missing required tokens: {shown}{suffix}",
            path=source,
            code="missing-token",
        )

    try:
        return Theme(
            name=name,
            mode=mode,
            tokens=tokens,
            label=label,
            description=description,
            aliases=aliases,
            base=base_name,
            source=source,
            x256=x256,
            ansi16=ansi16,
            glyphs=glyphs,
            durations_ms=durations,
            gradients=gradients,
            monochrome=monochrome_flag,
            extra=extra,
        )
    except (ThemeError, TypeError, ValueError) as exc:
        raise ThemeLoadError(
            f"invalid theme {name!r}: {exc}", path=source, code="invalid-theme"
        ) from exc


def merge_theme_with_base(
    base: Theme,
    overrides: Mapping[str, Any] | Theme,
    *,
    name: str | None = None,
    source: str | None = None,
) -> Theme:
    """Return a new theme by layering ``overrides`` on top of ``base``."""
    if isinstance(overrides, Theme):
        merged_tokens = dict(base.tokens)
        merged_tokens.update(overrides.tokens)
        merged_x256 = dict(base.x256)
        merged_x256.update(overrides.x256)
        merged_ansi16 = dict(base.ansi16)
        merged_ansi16.update(overrides.ansi16)
        merged_durations = dict(base.durations_ms)
        merged_durations.update(overrides.durations_ms)
        merged_gradients = dict(base.gradients)
        merged_gradients.update(overrides.gradients)
        merged_glyphs = GlyphSet(
            unicode={**base.glyphs.unicode, **overrides.glyphs.unicode},
            ascii={**base.glyphs.ascii, **overrides.glyphs.ascii},
        )
        return Theme(
            name=name or overrides.name,
            mode=overrides.mode,
            tokens=merged_tokens,
            label=overrides.label or base.label,
            description=overrides.description or base.description,
            aliases=tuple(overrides.aliases),
            base=base.name,
            source=source if source is not None else overrides.source,
            x256=merged_x256,
            ansi16=merged_ansi16,
            glyphs=merged_glyphs,
            durations_ms=merged_durations,
            gradients=merged_gradients,
            monochrome=overrides.monochrome,
            extra={**base.extra, **overrides.extra},
        )
    if not isinstance(overrides, Mapping):
        raise ThemeLoadError("theme overrides must be a mapping or Theme")
    try:
        mapped = map_token_mapping(overrides)
    except (TypeError, ValueError) as exc:
        raise ThemeLoadError(str(exc), code="invalid-tokens") from exc
    merged_tokens = dict(base.tokens)
    for token, raw_value in mapped.items():
        if isinstance(raw_value, Mapping):
            color_value = raw_value.get("hex", raw_value.get("color", raw_value.get("value")))
        else:
            color_value = raw_value
        if color_value is None:
            raise ThemeLoadError(f"token {token!r} is missing a colour value")
        merged_tokens[token] = Color.parse(color_value)
    return Theme(
        name=name or base.name,
        mode=base.mode,
        tokens=merged_tokens,
        label=base.label,
        description=base.description,
        aliases=tuple(base.aliases),
        base=base.name,
        source=source if source is not None else base.source,
        x256=dict(base.x256),
        ansi16=dict(base.ansi16),
        glyphs=base.glyphs.merged(),
        durations_ms=dict(base.durations_ms),
        gradients=dict(base.gradients),
        monochrome=base.monochrome,
        extra=dict(base.extra),
    )


# ---------------------------------------------------------------------------
# String / file loading
# ---------------------------------------------------------------------------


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
    """Parse and build a theme from a JSON or TOML string."""
    data = _parse_source_text(text, fmt=fmt, source=source)
    return parse_theme_data(
        data,
        base_resolver=base_resolver,
        source=source,
        default_name=default_name,
        require_complete=require_complete,
        auto_base=auto_base,
    )


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ThemeLoadError(f"cannot read theme file: {exc}", path=path, code="io-error") from exc
    except UnicodeDecodeError as exc:
        raise ThemeLoadError(
            f"theme file is not valid UTF-8: {exc}", path=path, code="encoding-error"
        ) from exc


def _format_from_path(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix in (".toml", ".tml", ".conf"):
        return "toml"
    if suffix == ".theme":
        try:
            head = path.read_text(encoding="utf-8").lstrip()
        except (OSError, UnicodeDecodeError):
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
    """Load a single JSON or TOML theme file."""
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
    """Return candidate custom-theme directories in increasing precedence."""
    environment = env if env is not None else os.environ
    dirs: list[Path] = []
    home_value = environment.get("HOME")
    home = Path(home_value).expanduser() if home_value else Path.home()
    if include_user:
        xdg_config = environment.get("XDG_CONFIG_HOME")
        config_root = Path(xdg_config).expanduser() if xdg_config else home / ".config"
        dirs.append(config_root / "qwan" / "themes")
        dirs.append(home / ".qwan" / "themes")
        xdg_data = environment.get("XDG_DATA_HOME")
        data_root = (
            Path(xdg_data).expanduser() if xdg_data else home / ".local" / "share"
        )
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
    """List candidate theme files from custom directories, sorted by name."""
    if dirs is None:
        directories = default_theme_dirs(
            env,
            cwd=cwd,
            include_user=include_user,
            include_project=include_project,
        )
    elif isinstance(dirs, (str, os.PathLike)):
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
            if not entry.is_file() or entry.suffix.lower() not in THEME_FILE_SUFFIXES:
                continue
            try:
                key = str(entry.resolve())
            except OSError:
                key = str(entry)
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
    """Load custom themes, retrying themes whose base appears later."""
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
        retry: list[tuple[Path, Mapping[str, Any]]] = []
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
                    retry.append((path, data))
                elif errors is not None:
                    errors.append(str(exc))
                continue
            loaded[normalize_theme_key(theme.name)] = theme
            progress = True
        if not retry:
            break
        if not progress:
            for path, data in retry:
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
            break
        pending = retry
    return loaded
