"""TOML reading, writing, and comment-preserving surgical editing.

Python 3.11+ ships :mod:`tomllib`.  On Python 3.10 we prefer ``tomli`` when
installed and otherwise fall back to the small, self-contained TOML parser in
this module.  Editing never requires an external writer: values are patched in
place line-by-line so comments and surrounding formatting survive
``config set`` / ``config unset``.

Public helpers:

* :func:`loads_toml` / :func:`parse_toml` — parse to Python objects.
* :func:`dump_toml` — deterministic renderer with optional inline tables.
* :func:`toml_set_value` — insert or replace one assignment, preserving
  comments.
* :func:`toml_unset_value` — remove one assignment, preserving comments.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

try:  # Python 3.11+
    import tomllib as _tomllib  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - Python 3.10
    _tomllib = None  # type: ignore[assignment]

try:  # optional Python 3.10 backport
    import tomli as _tomli  # type: ignore[import-not-found]
except Exception:  # pragma: no cover
    _tomli = None  # type: ignore[assignment]


class TomlParseError(ValueError):
    """Raised when TOML input cannot be parsed."""

    def __init__(self, message: str, line: Optional[int] = None, column: Optional[int] = None):
        super().__init__(message)
        self.message = message
        self.line = line
        self.column = column


class TomlEditError(ValueError):
    """Raised when a surgical TOML edit cannot be applied."""


_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_UNICODE_ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


def toml_quote_string(value: str) -> str:
    """Render a TOML basic string."""

    out = ['"']
    for ch in value:
        code = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\r":
            out.append("\\r")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04X}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def toml_quote_key(key: str) -> str:
    if _BARE_KEY_RE.match(key):
        return key
    return toml_quote_string(key)


def format_key_path(path: Sequence[str]) -> str:
    return ".".join(toml_quote_key(part) for part in path)


def _parse_error_from_message(message: str) -> TomlParseError:
    line = None
    column = None
    match = re.search(r"\(at line (\d+), column (\d+)\)", message)
    if match:
        line = int(match.group(1))
        column = int(match.group(2))
    return TomlParseError(message, line=line, column=column)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_toml(text: str) -> dict[str, Any]:
    """Parse TOML text into a dict using the best available parser."""

    if not isinstance(text, str):
        raise TomlParseError("TOML input must be text")
    if _tomllib is not None:
        try:
            return _tomllib.loads(text)
        except Exception as exc:  # tomllib.TOMLDecodeError
            err = _parse_error_from_message(str(exc))
            if err.line is None:
                # Some versions append " (at end of document)".
                err = TomlParseError(str(exc))
            raise err from None
    if _tomli is not None:
        try:
            return _tomli.loads(text)  # type: ignore[union-attr]
        except Exception as exc:
            raise _parse_error_from_message(str(exc)) from None
    return _FallbackTomlParser(text).parse()


def loads_toml(text: str) -> dict[str, Any]:
    return parse_toml(text)


class _FallbackTomlParser:
    """Small TOML 1.0 subset parser used only when tomllib/tomli are absent.

    Supports comments, basic/literal/multiline strings, integers (decimal,
    hex, octal, binary), floats (including inf/nan), booleans, arrays, inline
    tables, dotted keys, standard tables, and arrays of tables.  Datetime
    literals are preserved as strings; the config schema rejects unsupported
    types cleanly.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.i = 0
        self.line = 1
        self.col = 1

    # -- low-level --------------------------------------------------------
    def error(self, message: str) -> TomlParseError:
        return TomlParseError(f"{message} (at line {self.line}, column {self.col})", self.line, self.col)

    def peek(self, offset: int = 0) -> str:
        idx = self.i + offset
        return self.text[idx] if idx < self.n else ""

    def advance(self, count: int = 1) -> str:
        chunk = self.text[self.i : self.i + count]
        for ch in chunk:
            if ch == "\n":
                self.line += 1
                self.col = 1
            else:
                self.col += 1
        self.i += len(chunk)
        return chunk

    def skip_spaces(self) -> None:
        while self.peek() in (" ", "\t"):
            self.advance()

    def skip_comment(self) -> None:
        if self.peek() == "#":
            while self.peek() and self.peek() != "\n":
                self.advance()

    def skip_ws_comments_newlines(self) -> None:
        while True:
            ch = self.peek()
            if ch in (" ", "\t", "\r", "\n"):
                self.advance()
            elif ch == "#":
                self.skip_comment()
            else:
                break

    def skip_ws_comments_inline(self) -> None:
        while True:
            ch = self.peek()
            if ch in (" ", "\t"):
                self.advance()
            elif ch == "#":
                self.skip_comment()
            else:
                break

    def expect_line_end(self) -> None:
        self.skip_spaces()
        self.skip_comment()
        ch = self.peek()
        if ch == "\r":
            self.advance()
            ch = self.peek()
        if ch == "\n":
            self.advance()
        elif ch:
            raise self.error(f"unexpected character {ch!r} at end of line")

    # -- document ---------------------------------------------------------
    def parse(self) -> dict[str, Any]:
        root: dict[str, Any] = {}
        current = root
        while True:
            self.skip_ws_comments_newlines()
            if not self.peek():
                break
            if self.peek() == "[":
                array_table = self.peek(1) == "["
                if array_table:
                    self.advance(2)
                else:
                    self.advance(1)
                self.skip_spaces()
                path = self.parse_key_path()
                self.skip_spaces()
                if array_table:
                    if self.text[self.i : self.i + 2] != "]]":
                        raise self.error("expected ']]' to close array table")
                    self.advance(2)
                else:
                    if self.peek() != "]":
                        raise self.error("expected ']' to close table header")
                    self.advance(1)
                self.expect_line_end()
                current = self.open_table(root, path, array_table)
            else:
                key_path = self.parse_key_path()
                self.skip_spaces()
                if self.peek() != "=":
                    raise self.error("expected '=' after key")
                self.advance(1)
                self.skip_spaces()
                value = self.parse_value()
                self.assign(current, key_path, value)
                self.expect_line_end()
        return root

    def open_table(self, root: dict[str, Any], path: list[str], array_table: bool) -> dict[str, Any]:
        node: Any = root
        for index, part in enumerate(path):
            last = index == len(path) - 1
            if last and array_table:
                existing = node.get(part)
                if existing is None:
                    existing = []
                    node[part] = existing
                if not isinstance(existing, list):
                    raise self.error(f"cannot redefine {part!r} as an array of tables")
                table: dict[str, Any] = {}
                existing.append(table)
                return table
            if last:
                existing = node.get(part)
                if existing is None:
                    existing = {}
                    node[part] = existing
                if not isinstance(existing, dict):
                    raise self.error(f"cannot redefine {part!r} as a table")
                return existing
            existing = node.get(part)
            if existing is None:
                existing = {}
                node[part] = existing
            if isinstance(existing, list):
                if not existing or not isinstance(existing[-1], dict):
                    raise self.error(f"cannot descend into array {part!r}")
                node = existing[-1]
            elif isinstance(existing, dict):
                node = existing
            else:
                raise self.error(f"key {part!r} is not a table")
        return node

    def assign(self, table: dict[str, Any], key_path: list[str], value: Any) -> None:
        node = table
        for part in key_path[:-1]:
            existing = node.get(part)
            if existing is None:
                existing = {}
                node[part] = existing
            if not isinstance(existing, dict):
                raise self.error(f"key {part!r} is not a table")
            node = existing
        leaf = key_path[-1]
        if leaf in node:
            raise self.error(f"duplicate key {leaf!r}")
        node[leaf] = value

    def parse_key_path(self) -> list[str]:
        parts: list[str] = []
        while True:
            self.skip_spaces()
            ch = self.peek()
            if not ch:
                raise self.error("expected a key")
            if ch in ('"', "'"):
                parts.append(self.parse_quoted_key())
            else:
                start = self.i
                while True:
                    c = self.peek()
                    if c and (c.isalnum() or c in ("_", "-")):
                        self.advance()
                    else:
                        break
                if self.i == start:
                    raise self.error(f"invalid character {ch!r} in key")
                parts.append(self.text[start : self.i])
            self.skip_spaces()
            if self.peek() == ".":
                self.advance()
                continue
            break
        return parts

    def parse_quoted_key(self) -> str:
        quote = self.peek()
        if quote == '"':
            return self.parse_basic_string()
        return self.parse_literal_string()

    # -- strings ----------------------------------------------------------
    def parse_basic_string(self) -> str:
        self.advance()  # opening quote
        out: list[str] = []
        while True:
            ch = self.peek()
            if not ch or ch == "\n":
                raise self.error("unterminated string")
            if ch == '"':
                self.advance()
                return "".join(out)
            if ch == "\\":
                self.advance()
                out.append(self.parse_escape())
            else:
                if ord(ch) < 0x20 and ch != "\t":
                    raise self.error("control character in string")
                out.append(self.advance())
                continue

    def parse_escape(self) -> str:
        ch = self.peek()
        if not ch:
            raise self.error("unterminated escape")
        if ch in _UNICODE_ESCAPES:
            self.advance()
            return _UNICODE_ESCAPES[ch]
        if ch in ("u", "U"):
            digits = 4 if ch == "u" else 8
            self.advance()
            raw = self.advance(digits)
            if len(raw) != digits or any(c not in "0123456789abcdefABCDEF" for c in raw):
                raise self.error("invalid unicode escape")
            code = int(raw, 16)
            if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
                raise self.error("invalid unicode scalar value")
            return chr(code)
        raise self.error(f"invalid escape sequence \\{ch}")

    def parse_literal_string(self) -> str:
        self.advance()  # opening quote
        start = self.i
        while True:
            ch = self.peek()
            if not ch or ch == "\n":
                raise self.error("unterminated literal string")
            if ch == "'":
                value = self.text[start : self.i]
                self.advance()
                return value
            if ch == "\r":
                raise self.error("carriage return in literal string")
            self.advance()

    def parse_multiline_basic_string(self) -> str:
        self.advance(3)
        if self.peek() == "\r":
            self.advance()
        if self.peek() == "\n":
            self.advance()
        out: list[str] = []
        while True:
            if not self.peek():
                raise self.error("unterminated multiline string")
            if self.text[self.i : self.i + 3] == '"""':
                # Up to two extra quotes may be part of the content.
                extra = 0
                while self.peek(3 + extra) == '"' and extra < 2:
                    extra += 1
                self.advance(3 + extra)
                out.extend(['"'] * extra)
                return "".join(out)
            ch = self.peek()
            if ch == "\\":
                # Line-ending backslash trims whitespace/newlines.
                j = self.i + 1
                while j < self.n and self.text[j] in (" ", "\t", "\r"):
                    j += 1
                if j < self.n and self.text[j] == "\n":
                    self.advance(j - self.i + 1)
                    while self.peek() in (" ", "\t", "\r", "\n"):
                        self.advance()
                    continue
                self.advance()
                out.append(self.parse_escape())
                continue
            out.append(self.advance())

    def parse_multiline_literal_string(self) -> str:
        self.advance(3)
        if self.peek() == "\r":
            self.advance()
        if self.peek() == "\n":
            self.advance()
        start = self.i
        while True:
            if not self.peek():
                raise self.error("unterminated multiline literal string")
            if self.text[self.i : self.i + 3] == "'''":
                extra = 0
                while self.peek(3 + extra) == "'" and extra < 2:
                    extra += 1
                value = self.text[start : self.i] + ("'" * extra)
                self.advance(3 + extra)
                return value
            self.advance()

    # -- values -----------------------------------------------------------
    def parse_value(self) -> Any:
        ch = self.peek()
        if not ch:
            raise self.error("expected a value")
        if self.text[self.i : self.i + 3] == '"""':
            return self.parse_multiline_basic_string()
        if self.text[self.i : self.i + 3] == "'''":
            return self.parse_multiline_literal_string()
        if ch == '"':
            return self.parse_basic_string()
        if ch == "'":
            return self.parse_literal_string()
        if ch == "[":
            return self.parse_array()
        if ch == "{":
            return self.parse_inline_table()
        return self.parse_scalar_token()

    def parse_array(self) -> list[Any]:
        self.advance()  # [
        items: list[Any] = []
        while True:
            self.skip_ws_comments_newlines()
            if self.peek() == "]":
                self.advance()
                return items
            if not self.peek():
                raise self.error("unterminated array")
            items.append(self.parse_value())
            self.skip_ws_comments_newlines()
            ch = self.peek()
            if ch == ",":
                self.advance()
                continue
            if ch == "]":
                self.advance()
                return items
            raise self.error("expected ',' or ']' in array")

    def parse_inline_table(self) -> dict[str, Any]:
        self.advance()  # {
        table: dict[str, Any] = {}
        self.skip_spaces()
        if self.peek() == "}":
            self.advance()
            return table
        while True:
            self.skip_spaces()
            key_path = self.parse_key_path()
            self.skip_spaces()
            if self.peek() != "=":
                raise self.error("expected '=' in inline table")
            self.advance()
            self.skip_spaces()
            value = self.parse_value()
            self.assign(table, key_path, value)
            self.skip_spaces()
            ch = self.peek()
            if ch == ",":
                self.advance()
                self.skip_spaces()
                if self.peek() == "}":
                    self.advance()
                    return table
                continue
            if ch == "}":
                self.advance()
                return table
            raise self.error("expected ',' or '}' in inline table")

    def parse_scalar_token(self) -> Any:
        start = self.i
        while True:
            ch = self.peek()
            if not ch or ch in (" ", "\t", "\r", "\n", ",", "]", "}", "#"):
                break
            self.advance()
        token = self.text[start : self.i]
        if not token:
            raise self.error("expected a value")
        if token == "true":
            return True
        if token == "false":
            return False
        lowered = token.lower()
        if lowered in ("inf", "+inf", "-inf", "nan", "+nan", "-nan"):
            return float(lowered)
        cleaned = token.replace("_", "")
        signless = cleaned[1:] if cleaned.startswith(("+", "-")) else cleaned
        if signless.lower().startswith("0x"):
            try:
                return int(cleaned, 16)
            except ValueError:
                raise self.error(f"invalid integer {token!r}") from None
        if signless.lower().startswith("0o"):
            try:
                return int(cleaned, 8)
            except ValueError:
                raise self.error(f"invalid integer {token!r}") from None
        if signless.lower().startswith("0b"):
            try:
                return int(cleaned, 2)
            except ValueError:
                raise self.error(f"invalid integer {token!r}") from None
        if re.fullmatch(r"[+-]?[0-9]+", cleaned):
            try:
                return int(cleaned, 10)
            except ValueError:
                raise self.error(f"invalid integer {token!r}") from None
        if re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", cleaned):
            try:
                return float(cleaned)
            except ValueError:
                raise self.error(f"invalid number {token!r}") from None
        # Dates/times are kept as strings; schema validation reports them if used.
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[Tt ].*)?", token):
            return token
        raise self.error(f"invalid value {token!r}")


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def format_toml_value(value: Any, *, inline_tables: bool = False) -> str:
    """Render one TOML value (strings, numbers, bools, arrays, inline tables)."""

    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        text = repr(value)
        if "." not in text and "e" not in text and "E" not in text:
            text += ".0"
        return text
    if isinstance(value, str):
        return toml_quote_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(format_toml_value(item) for item in value) + "]"
    if isinstance(value, Mapping):
        items = [f"{toml_quote_key(str(k))} = {format_toml_value(v)}" for k, v in value.items() if v is not None]
        return "{ " + ", ".join(items) + " }" if items else "{}"
    if value is None:
        raise TomlEditError("cannot render null as a TOML value")
    raise TomlEditError(f"cannot render {type(value).__name__} as a TOML value")


def dump_toml(
    data: Mapping[str, Any],
    *,
    inline: Optional[Callable[[tuple[str, ...]], bool]] = None,
) -> str:
    """Render a nested mapping as deterministic pretty TOML.

    ``inline(path)`` may return True for mappings that should be emitted as
    inline tables (e.g. ``compile.defines``) rather than subtables.
    """

    lines: list[str] = []
    is_inline = inline or (lambda _path: False)

    def is_table(value: Any, path: tuple[str, ...]) -> bool:
        return isinstance(value, Mapping) and not is_inline(path)

    def write_table(table: Mapping[str, Any], path: tuple[str, ...]) -> None:
        scalar_items = [
            (key, value)
            for key, value in table.items()
            if value is not None and not is_table(value, path + (str(key),))
        ]
        nested_items = [
            (str(key), value)
            for key, value in table.items()
            if value is not None and is_table(value, path + (str(key),))
        ]
        for key, value in scalar_items:
            lines.append(f"{toml_quote_key(str(key))} = {format_toml_value(value)}")
        for key, value in nested_items:
            child_path = path + (key,)
            if not value:
                continue
            if lines and lines[-1] != "":
                lines.append("")
            lines.append(f"[{format_key_path(child_path)}]")
            write_table(value, child_path)

    write_table(data, ())
    while lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Comment-preserving surgical editing
# ---------------------------------------------------------------------------


@dataclass
class _Assignment:
    key_path: tuple[str, ...]
    table_path: tuple[str, ...]
    full_path: tuple[str, ...]
    line_start: int
    stmt_end: int  # exclusive, at newline (newline not included)
    full_end: int  # exclusive, includes trailing newline if present
    value_start: int
    value_end: int


@dataclass
class _Header:
    table_path: tuple[str, ...]
    array: bool
    line_start: int
    content_start: int


def _split_dotted_key(text: str, *, context: str = "key") -> list[str]:
    """Split a TOML dotted key/header path, respecting quoted segments."""

    parts: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        while i < n and text[i] in (" ", "\t"):
            i += 1
        if i >= n:
            if parts:
                break
            raise TomlEditError(f"empty {context}")
        ch = text[i]
        if ch == '"':
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                c = text[i]
                if c == '"':
                    i += 1
                    closed = True
                    break
                if c == "\\":
                    if i + 1 >= n:
                        raise TomlEditError(f"unterminated escape in {context}")
                    esc = text[i + 1]
                    if esc in _UNICODE_ESCAPES:
                        buf.append(_UNICODE_ESCAPES[esc])
                        i += 2
                        continue
                    if esc in ("u", "U"):
                        width = 4 if esc == "u" else 8
                        raw = text[i + 2 : i + 2 + width]
                        if len(raw) != width:
                            raise TomlEditError(f"invalid unicode escape in {context}")
                        try:
                            buf.append(chr(int(raw, 16)))
                        except (ValueError, OverflowError):
                            raise TomlEditError(f"invalid unicode escape in {context}") from None
                        i += 2 + width
                        continue
                    raise TomlEditError(f"invalid escape in {context}")
                buf.append(c)
                i += 1
            if not closed:
                raise TomlEditError(f"unterminated quoted {context}")
            parts.append("".join(buf))
        elif ch == "'":
            i += 1
            end = text.find("'", i)
            if end < 0:
                raise TomlEditError(f"unterminated literal {context}")
            parts.append(text[i:end])
            i = end + 1
        else:
            start = i
            while i < n and (text[i].isalnum() or text[i] in ("_", "-")):
                i += 1
            if i == start:
                raise TomlEditError(f"invalid character {ch!r} in {context}")
            parts.append(text[start:i])
        while i < n and text[i] in (" ", "\t"):
            i += 1
        if i < n:
            if text[i] == ".":
                i += 1
                continue
            raise TomlEditError(f"unexpected character {text[i]!r} in {context}")
    if not parts:
        raise TomlEditError(f"empty {context}")
    return parts


def _find_statement_end(text: str, start: int) -> tuple[int, int, Optional[int]]:
    """Scan a TOML value beginning at ``start``.

    Returns ``(value_end, stmt_end, comment_start)`` where ``value_end`` is
    just after the last significant value character, ``stmt_end`` is the
    newline index (or end of text), and ``comment_start`` is the index of a
    trailing top-level comment on the statement's final line if present.
    """

    n = len(text)
    i = start
    stack: list[str] = []
    last_sig = start - 1
    string_mode: Optional[str] = None
    comment_start: Optional[int] = None

    while i < n:
        ch = text[i]
        if string_mode is not None:
            if string_mode == '"':
                if ch == "\\":
                    i += 2
                    last_sig = i - 1
                    continue
                if ch == '"':
                    string_mode = None
                    last_sig = i
                    i += 1
                    continue
                if ch == "\n":
                    # Invalid TOML, but stop safely at line end.
                    return last_sig + 1, i, comment_start
                i += 1
                last_sig = i - 1
                continue
            if string_mode == "'":
                if ch == "'":
                    string_mode = None
                    last_sig = i
                    i += 1
                    continue
                if ch == "\n":
                    return last_sig + 1, i, comment_start
                i += 1
                last_sig = i - 1
                continue
            if string_mode in ('"""', "'''"):
                triple = string_mode
                if triple == '"""' and ch == "\\":
                    i += 2
                    last_sig = i - 1
                    continue
                if text.startswith(triple, i):
                    i += 3
                    string_mode = None
                    last_sig = i - 1
                    continue
                i += 1
                last_sig = i - 1
                continue

        # Outside strings
        if ch in (" ", "\t", "\r"):
            i += 1
            continue
        if ch == "\n":
            if stack:
                i += 1
                continue
            return last_sig + 1, i, comment_start
        if ch == "#":
            if stack:
                while i < n and text[i] != "\n":
                    i += 1
                continue
            comment_start = i
            while i < n and text[i] != "\n":
                i += 1
            return last_sig + 1, i, comment_start
        if text.startswith('"""', i):
            string_mode = '"""'
            i += 3
            last_sig = i - 1
            continue
        if text.startswith("'''", i):
            string_mode = "'''"
            i += 3
            last_sig = i - 1
            continue
        if ch == '"':
            string_mode = '"'
            i += 1
            last_sig = i - 1
            continue
        if ch == "'":
            string_mode = "'"
            i += 1
            last_sig = i - 1
            continue
        if ch in "[{":
            stack.append("]" if ch == "[" else "}")
            i += 1
            last_sig = i - 1
            continue
        if ch in "]}":
            if stack and stack[-1] == ch:
                stack.pop()
            i += 1
            last_sig = i - 1
            continue
        i += 1
        last_sig = i - 1

    return last_sig + 1, n, comment_start


def _scan_document(text: str) -> tuple[list[_Assignment], list[_Header]]:
    assignments: list[_Assignment] = []
    headers: list[_Header] = []
    n = len(text)
    i = 0
    line_start = 0
    table_path: tuple[str, ...] = ()

    while i < n:
        # Skip blank/comment lines and indentation at line start.
        pos = i
        while pos < n and text[pos] in (" ", "\t"):
            pos += 1
        if pos >= n:
            break
        ch = text[pos]
        if ch in ("\n", "\r"):
            i = pos + 1
            line_start = i
            continue
        if ch == "#":
            newline = text.find("\n", pos)
            if newline < 0:
                break
            i = newline + 1
            line_start = i
            continue
        if ch == "[":
            array = text.startswith("[[", pos)
            close_idx = pos + (2 if array else 1)
            in_str: Optional[str] = None
            end = -1
            while close_idx < n:
                c = text[close_idx]
                if in_str is not None:
                    if c == "\\" and in_str == '"':
                        close_idx += 2
                        continue
                    if c == in_str:
                        in_str = None
                    close_idx += 1
                    continue
                if c in ('"', "'"):
                    in_str = c
                    close_idx += 1
                    continue
                if array and text.startswith("]]", close_idx):
                    end = close_idx
                    break
                if not array and c == "]":
                    end = close_idx
                    break
                if c == "\n":
                    break
                close_idx += 1
            if end < 0:
                raise TomlEditError("unterminated table header")
            inner = text[pos + (2 if array else 1) : end]
            path = tuple(_split_dotted_key(inner, context="table header"))
            newline = text.find("\n", end)
            content_start = n if newline < 0 else newline + 1
            headers.append(_Header(path, array, line_start, content_start))
            if not array:
                table_path = path
            else:
                table_path = path
            i = content_start
            line_start = i
            continue

        # key = value statement
        key_start = pos
        eq = pos
        in_str = None
        while eq < n:
            c = text[eq]
            if in_str is not None:
                if c == "\\" and in_str == '"':
                    eq += 2
                    continue
                if c == in_str:
                    in_str = None
                eq += 1
                continue
            if c in ('"', "'"):
                in_str = c
                eq += 1
                continue
            if c == "=":
                break
            if c == "\n":
                raise TomlEditError(f"expected '=' on line {text.count(chr(10), 0, eq) + 1}")
            eq += 1
        if eq >= n:
            raise TomlEditError("expected '=' after key")
        key_text = text[key_start:eq].strip()
        key_path = tuple(_split_dotted_key(key_text, context="key"))
        value_search = eq + 1
        while value_search < n and text[value_search] in (" ", "\t"):
            value_search += 1
        value_end, stmt_end, _comment = _find_statement_end(text, value_search)
        full_end = stmt_end
        if full_end < n and text[full_end] == "\n":
            full_end += 1
        full_path = tuple(table_path) + tuple(key_path)
        assignments.append(
            _Assignment(
                key_path=key_path,
                table_path=table_path,
                full_path=full_path,
                line_start=line_start,
                stmt_end=stmt_end,
                full_end=full_end,
                value_start=value_search,
                value_end=value_end,
            )
        )
        i = full_end
        line_start = i

    return assignments, headers


def toml_find_value(text: str, full_path: Sequence[str]) -> Optional[tuple[int, int]]:
    """Return the raw ``(start, end)`` character span of a value, if present."""

    target = tuple(full_path)
    assignments, _headers = _scan_document(text)
    for item in assignments:
        if item.full_path == target:
            return item.value_start, item.value_end
    return None


def toml_set_value(text: str, full_path: Sequence[str], value: Any) -> str:
    """Set one TOML value, preserving comments and unrelated formatting."""

    path = tuple(full_path)
    if not path:
        raise TomlEditError("TOML key path may not be empty")
    rendered = format_toml_value(value)
    assignments, headers = _scan_document(text)

    for item in assignments:
        if item.full_path == path:
            return text[: item.value_start] + rendered + text[item.value_end :]

    table_path = path[:-1]
    leaf = path[-1]
    assignment_line = f"{toml_quote_key(leaf)} = {rendered}\n"

    if not table_path:
        # Root scalar: must appear before the first table header.
        if headers:
            pos = headers[0].line_start
            prefix = text[:pos]
            if prefix and not prefix.endswith("\n"):
                prefix += "\n"
            return prefix + assignment_line + text[pos:]
        if text and not text.endswith("\n"):
            text += "\n"
        return text + assignment_line

    # Find a section matching the table path.
    matching_headers = [h for h in headers if h.table_path == table_path and not h.array]
    if matching_headers:
        header = matching_headers[-1]
        later = [h for h in headers if h.line_start > header.line_start]
        section_end = later[0].line_start if later else len(text)
        prefix = text[:section_end]
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        return prefix + assignment_line + text[section_end:]

    # Append a new table.
    out = text
    if out and not out.endswith("\n"):
        out += "\n"
    if out:
        if not out.endswith("\n\n"):
            out += "\n"
    header_line = f"[{format_key_path(table_path)}]\n"
    return out + header_line + assignment_line


def toml_unset_value(text: str, full_path: Sequence[str]) -> tuple[str, bool]:
    """Remove one TOML assignment.  Returns ``(new_text, removed)``."""

    path = tuple(full_path)
    assignments, _headers = _scan_document(text)
    for item in assignments:
        if item.full_path == path:
            return text[: item.line_start] + text[item.full_end :], True
    return text, False


def toml_key_exists(text: str, full_path: Sequence[str]) -> bool:
    return toml_find_value(text, full_path) is not None


__all__ = [
    "TomlEditError",
    "TomlParseError",
    "dump_toml",
    "format_key_path",
    "format_toml_value",
    "loads_toml",
    "parse_toml",
    "toml_find_value",
    "toml_key_exists",
    "toml_quote_key",
    "toml_quote_string",
    "toml_set_value",
    "toml_unset_value",
]
