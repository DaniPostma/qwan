"""CodeBlock: scrollable, syntax-highlighted source viewer.

The highlighter is a dependency-free scanner that recognises comments,
strings, numbers and language keywords.  It emits semantic token kinds
(``text``, ``keyword``, ``string``, ``number``, ``comment``) which map onto the
theme's ``code_*`` tokens.  Plain output keeps the full text while Rich keeps
the colours.  CodeBlock supports line selection, scrolling, highlighted lines
and live source replacement through :meth:`set_data` / ``bind``.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .base import Line, Widget
from .theme import display_width

Token = Tuple[str, str]

# ---------------------------------------------------------------------------
# Language keyword tables and tokenizer
# ---------------------------------------------------------------------------

_LANGUAGE_ALIASES: Dict[str, str] = {
    "py": "python", "python3": "python",
    "js": "javascript", "jsx": "javascript", "node": "javascript",
    "ts": "typescript", "tsx": "typescript",
    "rs": "rust",
    "sh": "bash", "shell": "bash", "zsh": "bash",
    "c++": "cpp", "cc": "cpp", "cxx": "cpp",
    "yml": "yaml",
    "rb": "ruby",
    "kt": "kotlin",
    "md": "markdown",
    "txt": "text", "plain": "text",
    "": "text",
}

_KEYWORDS: Dict[str, Set[str]] = {
    "python": {
        "false", "none", "true", "and", "as", "assert", "async", "await", "break",
        "class", "continue", "def", "del", "elif", "else", "except", "finally",
        "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal",
        "not", "or", "pass", "raise", "return", "try", "while", "with", "yield",
        "match", "case",
    },
    "javascript": {
        "break", "case", "catch", "class", "const", "continue", "debugger",
        "default", "delete", "do", "else", "export", "extends", "false", "finally",
        "for", "function", "if", "import", "in", "instanceof", "let", "new", "null",
        "return", "super", "switch", "this", "throw", "true", "try", "typeof",
        "undefined", "var", "void", "while", "with", "yield", "async", "await",
        "static", "from", "as", "of",
    },
    "typescript": {
        "break", "case", "catch", "class", "const", "continue", "debugger",
        "default", "delete", "do", "else", "export", "extends", "false", "finally",
        "for", "function", "if", "import", "in", "instanceof", "let", "new", "null",
        "return", "super", "switch", "this", "throw", "true", "try", "typeof",
        "undefined", "var", "void", "while", "with", "yield", "async", "await",
        "interface", "type", "enum", "implements", "public", "private", "protected",
        "readonly", "declare", "namespace", "abstract", "as", "from", "of", "static",
    },
    "rust": {
        "as", "async", "await", "break", "const", "continue", "crate", "dyn", "else",
        "enum", "extern", "false", "fn", "for", "if", "impl", "in", "let", "loop",
        "match", "mod", "move", "mut", "pub", "ref", "return", "self", "static",
        "struct", "super", "trait", "true", "type", "unsafe", "use", "where",
        "while", "self", "none", "some", "ok", "err",
    },
    "go": {
        "break", "default", "func", "interface", "select", "case", "defer", "go",
        "map", "struct", "chan", "else", "goto", "package", "switch", "const",
        "fallthrough", "if", "range", "type", "continue", "for", "import", "return",
        "var", "nil", "true", "false",
    },
    "java": {
        "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
        "class", "const", "continue", "default", "do", "double", "else", "enum",
        "extends", "final", "finally", "float", "for", "goto", "if", "implements",
        "import", "instanceof", "int", "interface", "long", "native", "new",
        "package", "private", "protected", "public", "return", "short", "static",
        "strictfp", "super", "switch", "synchronized", "this", "throw", "throws",
        "transient", "try", "void", "volatile", "while", "true", "false", "null",
    },
    "kotlin": {
        "as", "break", "class", "continue", "do", "else", "false", "for", "fun",
        "if", "in", "interface", "is", "null", "object", "package", "return",
        "super", "this", "throw", "true", "try", "typealias", "typeof", "val",
        "var", "when", "while", "by", "catch", "constructor", "delegate", "dynamic",
        "field", "file", "finally", "get", "import", "init", "param", "property",
        "receiver", "set", "setparam", "where", "abstract", "actual", "annotation",
        "companion", "const", "crossinline", "data", "enum", "expect", "external",
        "final", "infix", "inline", "inner", "lateinit", "noinline", "open",
        "operator", "out", "override", "private", "protected", "public", "reified",
        "sealed", "suspend", "tailrec", "vararg",
    },
    "c": {
        "auto", "break", "case", "char", "const", "continue", "default", "do",
        "double", "else", "enum", "extern", "float", "for", "goto", "if", "inline",
        "int", "long", "register", "return", "short", "signed", "sizeof", "static",
        "struct", "switch", "typedef", "union", "unsigned", "void", "volatile",
        "while", "true", "false", "null", "nullptr",
    },
    "cpp": {
        "auto", "break", "case", "char", "const", "constexpr", "continue", "default",
        "do", "double", "else", "enum", "explicit", "extern", "false", "float",
        "for", "friend", "goto", "if", "inline", "int", "long", "mutable",
        "namespace", "new", "noexcept", "nullptr", "operator", "override", "private",
        "protected", "public", "register", "return", "short", "signed", "sizeof",
        "static", "struct", "switch", "template", "this", "throw", "true", "try",
        "typedef", "typename", "union", "unsigned", "using", "virtual", "void",
        "volatile", "while", "class", "delete", "explicit", "friend", "decltype",
    },
    "ruby": {
        "begin", "break", "case", "class", "def", "defined", "do", "else", "elsif",
        "end", "ensure", "false", "for", "if", "in", "module", "next", "nil", "not",
        "or", "redo", "rescue", "retry", "return", "self", "super", "then", "true",
        "undef", "unless", "until", "when", "while", "yield", "and", "alias",
    },
    "bash": {
        "if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done",
        "case", "esac", "function", "in", "select", "time", "coproc", "source",
        "export", "local", "readonly", "declare", "typeset", "unset", "eval",
        "exec", "exit", "return", "break", "continue", "true", "false",
    },
    "sql": {
        "select", "from", "where", "insert", "into", "values", "update", "set",
        "delete", "create", "table", "alter", "drop", "join", "inner", "left",
        "right", "outer", "full", "on", "group", "by", "order", "having", "limit",
        "offset", "as", "and", "or", "not", "null", "is", "in", "like", "between",
        "distinct", "union", "all", "case", "when", "then", "else", "end", "primary",
        "key", "foreign", "references", "index", "view", "asc", "desc", "count",
        "sum", "avg", "min", "max", "true", "false",
    },
    "json": {"true", "false", "null"},
    "yaml": {"true", "false", "null", "yes", "no", "on", "off"},
    "markdown": set(),
    "text": set(),
}

_HASH_COMMENT = {"python", "ruby", "bash", "yaml", "markdown"}
_SLASH_COMMENT = {"javascript", "typescript", "rust", "go", "java", "kotlin", "c", "cpp"}
_DASH_COMMENT = {"sql"}
_BLOCK_COMMENT = {"javascript", "typescript", "rust", "go", "java", "kotlin", "c", "cpp"}
_IDENT_START = re.compile(r"[A-Za-z_$]")
_IDENT_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_NUMBER_RE = re.compile(
    r"(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|"
    r"(?:\d[\d_]*(?:\.\d[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?)"
)


def resolve_language(language: str) -> str:
    """Normalise a language hint to a canonical keyword table key."""
    key = str(language or "").strip().lower()
    key = _LANGUAGE_ALIASES.get(key, key or "text")
    if key not in _KEYWORDS:
        return "text"
    return key


def _push(tokens: List[Token], text: str, kind: str) -> None:
    if not text:
        return
    if tokens and tokens[-1][1] == kind:
        previous, previous_kind = tokens[-1]
        tokens[-1] = (previous + text, previous_kind)
    else:
        tokens.append((text, kind))


def _scan_string(line: str, index: int, quote: str) -> int:
    length = len(line)
    triple = line[index : index + 3] == quote * 3
    marker = quote * 3 if triple else quote
    cursor = index + len(marker)
    while cursor < length:
        if line[cursor] == "\\" and cursor + 1 < length:
            cursor += 2
            continue
        if line.startswith(marker, cursor):
            return cursor + len(marker)
        cursor += 1
    return length


def tokenize_code_line(line: str, language: str = "") -> List[Token]:
    """Tokenize a single source line into ``(text, kind)`` spans."""
    text = str(line)
    lang = resolve_language(language)
    keywords = _KEYWORDS.get(lang, set())
    tokens: List[Token] = []
    index = 0
    length = len(text)
    allow_hash = lang in _HASH_COMMENT or lang == "text"
    allow_slash = lang in _SLASH_COMMENT or lang == "text"
    allow_dash = lang in _DASH_COMMENT
    allow_block = lang in _BLOCK_COMMENT or lang == "text"

    while index < length:
        if allow_hash and text.startswith("#", index):
            _push(tokens, text[index:], "comment")
            break
        if allow_slash and text.startswith("//", index):
            _push(tokens, text[index:], "comment")
            break
        if allow_dash and text.startswith("--", index):
            _push(tokens, text[index:], "comment")
            break
        if allow_block and text.startswith("/*", index):
            close = text.find("*/", index + 2)
            end = close + 2 if close != -1 else length
            _push(tokens, text[index:end], "comment")
            index = end
            continue

        char = text[index]
        if char in "\"'`":
            end = _scan_string(text, index, char)
            _push(tokens, text[index:end], "string")
            index = end
            continue

        if char.isdigit() or (char == "." and index + 1 < length and text[index + 1].isdigit()):
            match = _NUMBER_RE.match(text, index)
            if match:
                _push(tokens, match.group(0), "number")
                index = match.end()
                continue

        if _IDENT_START.match(char) and not (char == "$" and lang not in {"javascript", "typescript", "bash"}):
            match = _IDENT_RE.match(text, index)
            if match:
                word = match.group(0)
                if word.lower() in keywords:
                    _push(tokens, word, "keyword")
                else:
                    _push(tokens, word, "text")
                index = match.end()
                continue

        _push(tokens, char, "text")
        index += 1
    return tokens


highlight_code_line = tokenize_code_line


# ---------------------------------------------------------------------------
# Widget
# ---------------------------------------------------------------------------


class CodeBlock(Widget):
    """Selectable, scrollable code viewer with semantic highlighting.

    Up/Down (j/k) move the selected line, Home/End jump to the ends, PageUp/
    PageDown scroll a screen, Enter/Space activates the selected line, and
    ``c`` fires ``on_copy`` with the selected line.  Clicking selects a line
    and hovering tracks it.  A block narrower than 24 cells hides the line
    number gutter while preserving the code.
    """

    widget_name = "CodeBlock"
    focusable = True

    def __init__(
        self,
        code: Any = "",
        *,
        language: str = "",
        title: str = "",
        filename: str = "",
        width: Optional[int] = None,
        line_numbers: bool = True,
        start_line: int = 1,
        max_lines: Optional[int] = None,
        selected_line: int = 0,
        highlight_lines: Optional[Iterable[int]] = None,
        show_header: bool = True,
        tab_size: int = 4,
        on_select: Optional[Callable[..., Any]] = None,
        on_activate: Optional[Callable[..., Any]] = None,
        on_copy: Optional[Callable[..., Any]] = None,
        on_change: Optional[Callable[..., Any]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(on_change=on_change, **kwargs)
        self.language = str(language)
        self.title = str(title or filename)
        if self.title and self._accessible_label is None:
            self._accessible_label = self.title
        self.width = width
        self.line_numbers = bool(line_numbers)
        self.start_line = int(start_line) if start_line is not None else 1
        self.max_lines = max(1, int(max_lines)) if max_lines is not None else None
        self.highlight_lines: Set[int] = set()
        self.show_header = bool(show_header)
        self.tab_size = max(1, int(tab_size))
        self.on_select = on_select
        self.on_activate = on_activate
        self.on_copy = on_copy
        self.hover_line: Optional[int] = None
        self.scroll_offset = 0
        self.selected_line = max(0, int(selected_line))
        self._code_start_row = 0
        self._visible_line_indexes: List[int] = []
        self._lines: List[str] = self._split_code(self._coerce_code(code))
        if highlight_lines:
            for index in highlight_lines:
                try:
                    self.highlight_lines.add(int(index))
                except Exception:
                    continue
        self._clamp_selected()
        self._clamp_scroll()

    # -- data API ----------------------------------------------------------
    def _coerce_code(self, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (list, tuple)):
            return "\n".join(str(line) for line in value)
        if isinstance(value, Mapping):
            return str(value.get("code", value.get("source", value.get("text", ""))) or "")
        return str(value)

    def _split_code(self, code: str) -> List[str]:
        if not code:
            return []
        normalised = code.replace("\r\n", "\n").replace("\r", "\n")
        return normalised.split("\n")

    def set_code(self, code: Any, *, language: Optional[str] = None, title: Optional[str] = None) -> "CodeBlock":
        self._lines = self._split_code(self._coerce_code(code))
        if language is not None:
            self.language = str(language)
        if title is not None:
            self.title = str(title)
            if self.title and self._accessible_label is None:
                self._accessible_label = self.title
        self.selected_line = min(self.selected_line, max(0, len(self._lines) - 1))
        self.hover_line = None
        self._clamp_selected()
        self._clamp_scroll()
        self.refresh()
        return self

    def set_data(self, value: Any) -> None:
        if isinstance(value, Mapping) and any(key in value for key in ("code", "source", "text")):
            self.set_code(
                value.get("code", value.get("source", value.get("text", ""))),
                language=value.get("language") if "language" in value else None,
                title=(value.get("title", value.get("filename")) if ("title" in value or "filename" in value) else None),
            )
            return
        self.set_code(value)

    def append_code(self, chunk: Any) -> "CodeBlock":
        addition = self._coerce_code(chunk)
        if not self._lines:
            self._lines = self._split_code(addition)
        else:
            self._lines[-1] += addition
            # Re-split keeps line numbering/length coherent when the chunk
            # contains newlines.
            full = "\n".join(self._lines)
            self._lines = self._split_code(full)
        self._clamp_selected()
        self.refresh()
        return self

    @property
    def lines(self) -> List[str]:
        return list(self._lines)

    @property
    def code(self) -> str:
        return "\n".join(self._lines)

    def set_highlight_lines(self, indexes: Optional[Iterable[int]]) -> "CodeBlock":
        self.highlight_lines = {int(index) for index in (indexes or [])}
        self.refresh()
        return self

    # -- cursor / scrolling -------------------------------------------------
    def _line_count(self) -> int:
        return len(self._lines)

    def _clamp_selected(self) -> None:
        if not self._lines:
            self.selected_line = 0
            self.scroll_offset = 0
            return
        self.selected_line = max(0, min(int(self.selected_line), len(self._lines) - 1))

    def _clamp_scroll(self) -> None:
        total = len(self._lines)
        if self.max_lines is None or total <= self.max_lines:
            self.scroll_offset = 0
            return
        if self.selected_line < self.scroll_offset:
            self.scroll_offset = self.selected_line
        elif self.selected_line >= self.scroll_offset + self.max_lines:
            self.scroll_offset = self.selected_line - self.max_lines + 1
        self.scroll_offset = max(0, min(self.scroll_offset, total - self.max_lines))

    # -- rendering ---------------------------------------------------------
    def _header_lines(self, outer: int) -> List[Line]:
        lines: List[Line] = []
        if not self.show_header:
            return lines
        title = self.title
        language = self.language
        if not title and not language:
            return lines
        title_style = self.style("text", bold=True)
        lang_style = self.style("text_muted")
        line = Line()
        if language:
            lang_text = f"[{language}]"
            lang_width = display_width(lang_text)
            title_room = max(0, outer - lang_width - (1 if title else 0))
            if title and title_room >= 1:
                line.add(self.resolver.truncate(title, title_room), title_style)
                gap = max(1, outer - line.width - lang_width)
                line.add(" " * gap)
            if line.width + lang_width <= outer:
                line.add(lang_text, lang_style)
            elif not title:
                line.add(self.resolver.truncate(lang_text, outer), lang_style)
        else:
            line.add(self.resolver.truncate(title, outer), title_style)
        lines.append(line.truncate(outer))
        rule_char = self.resolver.glyph("light_rule", "-")
        lines.append(Line(rule_char * max(0, outer), self.style("border_subtle")))
        return lines

    def _token_style(self, kind: str, selected: bool, hovered: bool, highlighted: bool) -> str:
        if self.state == "disabled":
            return self.style("text_subtle", dim=True)
        token = {
            "keyword": "code_keyword",
            "string": "code_string",
            "number": "code_number",
            "comment": "code_comment",
            "text": "code_text",
        }.get(kind, "code_text")
        bg: Optional[str] = None
        if selected:
            bg = "selection" if self.state == "focus" else "accent_soft"
        elif hovered:
            bg = "hover"
        elif highlighted:
            bg = "warning_soft"
        bold = kind == "keyword" or selected
        italic = kind == "comment"
        if self.state == "active":
            bold = True
        return self.style(token, bg=bg, bold=bold, italic=italic)

    def _render_code_line(self, index: int, outer: int, gutter_width: int, show_numbers: bool) -> Line:
        raw = self._lines[index].replace("\t", " " * self.tab_size)
        selected = index == self.selected_line
        hovered = index == self.hover_line
        highlighted = index in self.highlight_lines
        line = Line()
        if selected:
            marker = self.resolver.glyph("focus", ">") if self.state == "focus" else self.resolver.glyph("selected", ">")
        else:
            marker = " "
        marker_style = self.style("focus", bold=True) if selected and self.state == "focus" else (
            self.style("accent", bold=True) if selected else self.style("text_subtle")
        )
        if self.state == "disabled":
            marker_style = self.style("text_subtle", dim=True)
        line.add(marker + " ", marker_style)
        if show_numbers:
            number_text = str(self.start_line + index)
            number_text = self.resolver.pad(number_text, gutter_width, align="right")
            number_style = self.style("text_subtle")
            if selected:
                number_style = self.style("focus" if self.state == "focus" else "accent", bold=True)
            if self.state == "disabled":
                number_style = self.style("text_subtle", dim=True)
            line.add(number_text + " ", number_style)
        if highlighted and not selected and self.state != "disabled":
            line.add(" ", self.style("warning", bg="warning_soft"))
        for text_chunk, kind in tokenize_code_line(raw, self.language):
            style = self._token_style(kind, selected, hovered, highlighted)
            line.add(text_chunk, style)
        ellipsis = self.resolver.glyph("ellipsis", "...")
        return line.truncate(outer, ellipsis=ellipsis)

    def _render(self, width: int) -> List[Line]:
        outer = min(int(self.width), width) if self.width is not None else width
        outer = max(1, int(outer))
        if self.state == "loading":
            return self.loading_lines(width)
        if self.state == "error":
            return self.error_lines(width)
        if self.state == "empty" or not self._lines:
            return self.empty_lines(width, self.empty_text if self._lines or self.state == "empty" else "No code")

        self._clamp_selected()
        self._clamp_scroll()
        lines: List[Line] = []
        lines.extend(self._header_lines(outer))
        self._code_start_row = len(lines)

        show_numbers = self.line_numbers and outer >= 24
        gutter_width = max(2, len(str(self.start_line + max(0, len(self._lines) - 1))))
        total = len(self._lines)
        if self.max_lines is not None and total > self.max_lines:
            start = max(0, min(self.scroll_offset, total - self.max_lines))
            end = start + self.max_lines
            self.scroll_offset = start
        else:
            start, end = 0, total

        self._visible_line_indexes = []
        for index in range(start, end):
            lines.append(self._render_code_line(index, outer, gutter_width, show_numbers))
            self._visible_line_indexes.append(index)

        if self.max_lines is not None and total > self.max_lines:
            footer = Line()
            footer.add(f"{start + 1}-{end} of {total}", self.style("text_muted"))
            if self.state == "focus":
                arrows = self.resolver.glyph("arrow_up", "^") + self.resolver.glyph("arrow_down", "v")
                footer.add(f"  {arrows} move  enter select  c copy", self.style("text_subtle"))
            lines.append(footer)
        return lines

    # -- interaction -------------------------------------------------------
    def _select_line(self, index: int, *, activate: bool = False) -> bool:
        if not self._lines:
            return False
        target = max(0, min(int(index), len(self._lines) - 1))
        changed = target != self.selected_line
        self.selected_line = target
        self._clamp_scroll()
        if changed:
            line_text = self._lines[target]
            line_number = self.start_line + target
            if self.on_select is not None:
                try:
                    self.on_select(line_text, target, line_number)
                except TypeError:
                    try:
                        self.on_select(line_text, target)
                    except TypeError:
                        self.on_select(line_text)
            self._emit_change(line_text, target)
        if activate:
            line_text = self._lines[target]
            line_number = self.start_line + target
            if self.on_activate is not None:
                try:
                    self.on_activate(line_text, target, line_number)
                except TypeError:
                    try:
                        self.on_activate(line_text, target)
                    except TypeError:
                        self.on_activate(line_text)
            self._emit_submit(line_text, target)
        self.refresh()
        return changed or activate

    def _copy_selected(self) -> bool:
        if not self._lines:
            return False
        index = max(0, min(self.selected_line, len(self._lines) - 1))
        line_text = self._lines[index]
        line_number = self.start_line + index
        if self.on_copy is not None:
            try:
                self.on_copy(line_text, index, line_number)
            except TypeError:
                try:
                    self.on_copy(line_text)
                except TypeError:
                    self.on_copy()
        self.refresh()
        return True

    def _page_size(self) -> int:
        if self.max_lines:
            return max(1, self.max_lines)
        return max(1, min(10, len(self._lines)))

    def _handle_key(self, key: str) -> bool:
        if not self._lines:
            return False
        if key in {"down", "j"}:
            return self._select_line(self.selected_line + 1)
        if key in {"up", "k"}:
            return self._select_line(self.selected_line - 1)
        if key == "home":
            return self._select_line(0)
        if key == "end":
            return self._select_line(len(self._lines) - 1)
        if key == "pagedown":
            return self._select_line(self.selected_line + self._page_size())
        if key == "pageup":
            return self._select_line(self.selected_line - self._page_size())
        if key in {"enter", "space"}:
            return self._select_line(self.selected_line, activate=True)
        if key in {"c", "ctrl+c"}:
            return self._copy_selected()
        return super()._handle_key(key)

    def _default_activate(self) -> bool:
        return self._select_line(self.selected_line, activate=True)

    def _index_at_row(self, row: int) -> Optional[int]:
        offset = row - self._code_start_row
        if 0 <= offset < len(self._visible_line_indexes):
            return self._visible_line_indexes[offset]
        return None

    def _handle_click(self, row: int, col: int) -> bool:
        index = self._index_at_row(row)
        if index is None:
            return False
        return self._select_line(index)

    def _handle_hover(self, row: int, col: int) -> bool:
        index = self._index_at_row(row)
        if index != self.hover_line:
            self.hover_line = index
            return True
        return False

    # -- accessibility -----------------------------------------------------
    def aria(self) -> dict:
        info = super().aria()
        info["role"] = "document"
        info["language"] = self.language or "text"
        info["lines"] = len(self._lines)
        if self._lines:
            index = max(0, min(self.selected_line, len(self._lines) - 1))
            info["selected_line"] = self.start_line + index
            info["line_index"] = index
            info["valuetext"] = self._lines[index]
        return info

    def describe(self) -> str:
        label = self.title or self.language or self.accessible_label
        if not self._lines:
            return f"{label}: {self.state}, no code"
        index = max(0, min(self.selected_line, len(self._lines) - 1))
        line_no = self.start_line + index
        preview = self._lines[index].strip()
        if len(preview) > 60:
            preview = preview[:57] + "..."
        return (
            f"{label}: {self.state}, line {line_no} of "
            f"{self.start_line + len(self._lines) - 1}: {preview or 'blank'}"
        )


CodeBlockWidget = CodeBlock

__all__ = [
    "CodeBlock",
    "CodeBlockWidget",
    "Token",
    "highlight_code_line",
    "resolve_language",
    "tokenize_code_line",
]
