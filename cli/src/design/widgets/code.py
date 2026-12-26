"""Syntax-highlighted code block (self-contained lexer + Rich + Textual)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Pattern, Sequence, Set, Tuple

from rich.console import Console, ConsoleOptions, Group
from rich.text import Text
from textual import events
from textual.message import Message

from .base import AnimatedWidget
from .theme import glyph, spinner_spec, text_width, token, truncate


@dataclass
class Token:
    """A lexical token with line-relative column offsets."""

    text: str
    kind: str = "plain"
    start: int = 0
    end: int = 0

    def __rich_repr__(self):
        yield "text", self.text
        yield "kind", self.kind, "plain"


_KIND_STYLES: Dict[str, Tuple[str, bool, bool]] = {
    # kind: (semantic token name, bold, italic)
    "plain": ("text", False, False),
    "name": ("text", False, False),
    "keyword": ("primary", True, False),
    "string": ("success", False, False),
    "number": ("warning", False, False),
    "comment": ("muted", False, True),
    "operator": ("accent", False, False),
    "punctuation": ("muted", False, False),
    "function": ("info", False, False),
    "class": ("accent", True, False),
    "builtin": ("secondary", False, False),
    "constant": ("warning", True, False),
    "decorator": ("accent", False, False),
    "variable": ("info", False, False),
    "flag": ("warning", False, False),
    "key": ("primary", False, False),
}


def style_for_kind(kind: str, *, disabled: bool = False) -> str:
    """Return the Rich style string for a token kind (token-driven)."""
    semantic, bold, italic = _KIND_STYLES.get(kind, _KIND_STYLES["plain"])
    color = token(semantic)
    style = color
    if bold:
        style = f"bold {color}"
    if italic:
        style = f"italic {style}"
    if disabled:
        style = f"{style} dim"
    return style


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------

_PY_STRING = (
    r"(?:[rRbBuUfF]{0,2})(?:"
    r'"""[\s\S]*?"""'
    r"|'''[\s\S]*?'''"
    r'|"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'"
    r")"
)

_JS_STRING = (
    r'"(?:\\.|[^"\\\n])*"'
    r"|'(?:\\.|[^'\\\n])*'"
    r"|`(?:\\.|[^`\\])*`"
)

_SHELL_STRING = r'"(?:\\.|[^"\\])*"' + r"|'[^']*'"

_PY_RULES: Sequence[Tuple[str, str]] = (
    ("comment", r"#[^\n]*"),
    ("string", _PY_STRING),
    ("decorator", r"@[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"),
    ("number", r"\b(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[jJ]?)\b"),
    ("constant", r"\b(?:True|False|None|Ellipsis|NotImplemented)\b"),
    ("keyword", r"\b(?:and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|match|case)\b"),
    ("builtin", r"\b(?:print|len|range|str|int|float|bool|list|dict|set|tuple|open|type|isinstance|issubclass|enumerate|zip|map|filter|sum|min|max|abs|sorted|reversed|any|all|super|object|Exception|ValueError|TypeError|KeyError|IndexError|RuntimeError|StopIteration|iter|next|repr|hash|id|dir|getattr|setattr|hasattr|staticmethod|classmethod|property|input|format|round|bytes|bytearray|frozenset|complex|self|cls)\b"),
    ("function", r"\b[A-Za-z_]\w*(?=\s*\()"),
    ("operator", r"(?:\*\*|//|->|:=|==|!=|<=|>=|[+\-*/%@&|^~<>]=?|=)"),
    ("punctuation", r"[()\[\]{}:,.\\;]"),
    ("name", r"\b[A-Za-z_]\w*\b"),
)

_JSON_RULES: Sequence[Tuple[str, str]] = (
    ("comment", r"//[^\n]*"),
    ("key", r'"(?:\\.|[^"\\])*"(?=\s*:)'),
    ("string", r'"(?:\\.|[^"\\])*"'),
    ("number", r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?"),
    ("constant", r"\b(?:true|false|null)\b"),
    ("punctuation", r"[{}\[\]:,]"),
    ("name", r"[A-Za-z_]\w*"),
)

_JS_RULES: Sequence[Tuple[str, str]] = (
    ("comment", r"//[^\n]*|/\*[\s\S]*?\*/"),
    ("string", _JS_STRING),
    ("number", r"\b(?:0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?n?)\b"),
    ("constant", r"\b(?:true|false|null|undefined|NaN|Infinity)\b"),
    ("keyword", r"\b(?:async|await|break|case|catch|class|const|continue|debugger|default|delete|do|else|export|extends|finally|for|from|function|get|if|implements|import|in|instanceof|interface|let|new|of|package|private|protected|public|return|set|static|super|switch|this|throw|try|typeof|var|void|while|with|yield)\b"),
    ("builtin", r"\b(?:console|window|document|globalThis|Math|JSON|Object|Array|String|Number|Boolean|Promise|Map|Set|WeakMap|WeakSet|Symbol|Date|RegExp|Error|parseInt|parseFloat|isNaN|setTimeout|setInterval|clearTimeout|clearInterval|require|module|exports|process)\b"),
    ("function", r"\b[A-Za-z_$][\w$]*(?=\s*\()"),
    ("operator", r"(?:===|!==|==|!=|<=|>=|=>|&&|\|\||\?\?|\*\*|\+\+|--|[+\-*/%=<>!&|^~?:])"),
    ("punctuation", r"[()\[\]{};,.\\]"),
    ("name", r"[A-Za-z_$][\w$]*"),
)

_SHELL_RULES: Sequence[Tuple[str, str]] = (
    ("comment", r"#[^\n]*"),
    ("string", _SHELL_STRING),
    ("variable", r"\$\{[^}]+\}|\$[A-Za-z_]\w*|\$[0-9@#?$!*-]"),
    ("flag", r"(?<![\w-])--?[A-Za-z0-9][\w-]*"),
    ("number", r"\b\d+(?:\.\d+)?\b"),
    ("keyword", r"\b(?:if|then|else|elif|fi|for|while|until|do|done|case|esac|in|function|select|time|coproc|return|break|continue)\b"),
    ("builtin", r"\b(?:echo|printf|read|cd|pwd|test|export|local|readonly|declare|typeset|unset|shift|source|alias|bg|fg|jobs|trap|set|exit|eval|exec|true|false|grep|sed|awk|find|cat|ls|mkdir|rm|cp|mv|curl|wget|sort|uniq|head|tail|wc|xargs|chmod|chown|touch|kill|sleep)\b"),
    ("operator", r"(?:&&|\|\||;;|>>|<<|[|&;<>]|[=!]=?)"),
    ("punctuation", r"[()\[\]{}]"),
    ("name", r"[A-Za-z_][\w-]*"),
)

_GENERIC_RULES: Sequence[Tuple[str, str]] = (
    ("comment", r"//[^\n]*|#[^\n]*|/\*[\s\S]*?\*/"),
    ("string", _JS_STRING),
    ("number", r"\b(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\b"),
    ("constant", r"\b(?:true|false|null|nil|None|True|False)\b"),
    ("keyword", r"\b(?:if|else|elif|for|while|do|done|end|return|break|continue|function|func|fn|def|class|struct|enum|interface|import|from|export|let|const|var|new|try|catch|finally|throw|raise|switch|case|match|in|as|is|not|and|or|await|async|yield|public|private|protected|static|void|int|float|str|string|bool|boolean)\b"),
    ("function", r"\b[A-Za-z_$][\w$]*(?=\s*\()"),
    ("operator", r"(?:===|!==|==|!=|<=|>=|=>|&&|\|\||\?\?|\*\*|:=|[+\-*/%=<>!&|^~?:])"),
    ("punctuation", r"[()\[\]{}:,.\\;]"),
    ("name", r"[A-Za-z_$][\w$-]*"),
)

_LANGUAGE_ALIASES: Dict[str, str] = {
    "python": "python",
    "py": "python",
    "python3": "python",
    "json": "json",
    "jsonc": "json",
    "javascript": "javascript",
    "js": "javascript",
    "jsx": "javascript",
    "typescript": "javascript",
    "ts": "javascript",
    "tsx": "javascript",
    "node": "javascript",
    "shell": "shell",
    "sh": "shell",
    "bash": "shell",
    "zsh": "shell",
    "fish": "shell",
    "console": "shell",
    "generic": "generic",
    "text": "generic",
    "txt": "generic",
    "plain": "generic",
    "": "generic",
}

_LANGUAGE_RULES: Dict[str, Sequence[Tuple[str, str]]] = {
    "python": _PY_RULES,
    "json": _JSON_RULES,
    "javascript": _JS_RULES,
    "shell": _SHELL_RULES,
    "generic": _GENERIC_RULES,
}


def normalize_language(language: Optional[str]) -> str:
    key = (language or "").strip().lower()
    return _LANGUAGE_ALIASES.get(key, "generic")


@dataclass(frozen=True)
class _CompiledLexer:
    pattern: Pattern[str]
    kinds: Tuple[str, ...]


_COMPILED: Dict[str, _CompiledLexer] = {}


def _get_lexer(language: Optional[str]) -> _CompiledLexer:
    name = normalize_language(language)
    cached = _COMPILED.get(name)
    if cached is not None:
        return cached
    rules = _LANGUAGE_RULES[name]
    parts: List[str] = []
    kinds: List[str] = []
    for kind, regex in rules:
        parts.append(f"({regex})")
        kinds.append(kind)
    pattern = re.compile("|".join(parts), re.MULTILINE)
    compiled = _CompiledLexer(pattern=pattern, kinds=tuple(kinds))
    _COMPILED[name] = compiled
    return compiled


_FUNCTION_PREV = {"def", "function", "func", "fn"}
_CLASS_PREV = {"class", "struct", "interface", "enum", "type"}


def tokenize_lines(code: str, language: Optional[str] = "generic") -> List[List[Token]]:
    """Tokenize ``code`` into per-line lists of :class:`Token`."""
    source = "" if code is None else str(code)
    if source == "":
        return []
    lexer = _get_lexer(language)
    lines: List[List[Token]] = [[]]
    line_index = 0
    column = 0

    def append_text(text: str, kind: str) -> None:
        nonlocal line_index, column
        if text == "":
            return
        parts = text.split("\n")
        for part_index, part in enumerate(parts):
            if part:
                lines[line_index].append(
                    Token(part, kind, column, column + len(part))
                )
                column += len(part)
            if part_index < len(parts) - 1:
                line_index += 1
                lines.append([])
                column = 0

    position = 0
    for match in lexer.pattern.finditer(source):
        start, end = match.span()
        if start > position:
            append_text(source[position:start], "plain")
        if match.lastindex:
            kind = lexer.kinds[match.lastindex - 1]
        else:
            kind = "plain"
        append_text(match.group(0), kind)
        position = end
    if position < len(source):
        append_text(source[position:], "plain")

    # Contextual reclassification of definition names.
    for tokens in lines:
        previous_text: Optional[str] = None
        previous_kind: Optional[str] = None
        for token in tokens:
            if token.kind == "name" and previous_kind == "keyword":
                if previous_text in _FUNCTION_PREV:
                    token.kind = "function"
                elif previous_text in _CLASS_PREV:
                    token.kind = "class"
            if token.kind == "plain" and token.text.strip() == "":
                continue
            previous_text = token.text
            previous_kind = token.kind
    return lines


# ---------------------------------------------------------------------------
# CodeBlock renderable
# ---------------------------------------------------------------------------


def _expand_tabs(text: str, tab_width: int) -> str:
    if "\t" not in text:
        return text
    return text.replace("\t", " " * max(1, int(tab_width)))


class CodeBlock:
    """Pure Rich renderable for syntax-highlighted code."""

    def __init__(
        self,
        code: str = "",
        language: Optional[str] = "generic",
        *,
        title: Optional[str] = None,
        line_numbers: bool = True,
        highlight_lines: Optional[Iterable[int]] = None,
        max_height: Optional[int] = None,
        scroll_line: int = 0,
        start_line: int = 1,
        tab_width: int = 4,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No code",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        focused: bool = False,
        width: Optional[int] = None,
    ) -> None:
        self.code = "" if code is None else str(code)
        self.language = language or "generic"
        self.title = title
        self.line_numbers = bool(line_numbers)
        self.highlight_lines: Set[int] = {int(n) for n in (highlight_lines or ())}
        self.max_height = max(1, int(max_height)) if max_height is not None else None
        self.scroll_line = max(0, int(scroll_line))
        self.start_line = int(start_line)
        self.tab_width = max(1, int(tab_width))
        self.loading = bool(loading)
        self.empty = bool(empty)
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.focused = bool(focused)
        self.width = width
        self._token_lines: Optional[List[List[Token]]] = None

    @property
    def total_lines(self) -> int:
        return len(self._get_token_lines())

    def _get_token_lines(self) -> List[List[Token]]:
        if self._token_lines is None:
            self._token_lines = tokenize_lines(self.code, self.language)
        return self._token_lines

    def _header(self, width: int) -> Optional[Text]:
        if self.title is None and not self.language:
            return None
        line = Text()
        if self.title:
            line.append(str(self.title), style=f"bold {token('text')}")
            if self.language:
                line.append("  ")
        if self.language:
            line.append(normalize_language(self.language), style=token("muted"))
        if not line.plain:
            return None
        line.truncate(width, overflow="ellipsis")
        return line

    def lines(self, width: int) -> List[Text]:
        total_width = max(1, int(self.width or width))
        result: List[Text] = []
        header = self._header(total_width)
        if header is not None:
            result.append(header)

        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(total_width, overflow="ellipsis")
            result.append(line)
            return result
        token_lines = self._get_token_lines()
        if self.empty or not token_lines:
            line = Text(self.empty_text, style=token("muted"))
            line.truncate(total_width, overflow="ellipsis")
            result.append(line)
            return result

        total = len(token_lines)
        start_index = max(0, min(total, self.scroll_line))
        end_index = total if self.max_height is None else min(total, start_index + self.max_height)
        number_width = len(str(self.start_line + total - 1))
        muted_style = token("muted") if not self.disabled else f"{token('muted')} dim"
        highlight_bg = token("highlight")

        for index in range(start_index, end_index):
            tokens = token_lines[index]
            highlighted = (index + 1) in self.highlight_lines
            line = Text()
            if self.line_numbers:
                number = f"{self.start_line + index:>{number_width}}"
                prefix = Text(f"{number} │ ", style=muted_style)
                if highlighted and not self.disabled:
                    prefix.stylize(f"on {highlight_bg}")
                line.append_text(prefix)
            prefix_width = text_width(line.plain)
            for tok in tokens:
                text_value = _expand_tabs(tok.text, self.tab_width)
                style = style_for_kind(tok.kind, disabled=self.disabled)
                if highlighted and not self.disabled:
                    style = f"{style} on {highlight_bg}"
                line.append(text_value, style=style)
            if highlighted and not self.disabled:
                current = text_width(line.plain)
                if current < total_width:
                    line.append(" " * (total_width - current), style=f"on {highlight_bg}")
                line.stylize(f"on {highlight_bg}")
            line.truncate(total_width, overflow="ellipsis")
            result.append(line)
        return result

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.lines(options.max_width))

    def __rich_repr__(self):
        yield "language", self.language, "generic"
        yield "title", self.title, None
        yield "lines", self.total_lines, 0


# ---------------------------------------------------------------------------
# Textual widget
# ---------------------------------------------------------------------------


class CodeBlockWidget(AnimatedWidget):
    """Focusable, scrollable code block with line-number and copy shortcuts."""

    can_focus = True
    BINDINGS = [
        ("n", "toggle_line_numbers", "Line numbers"),
        ("c", "copy", "Copy"),
    ]

    DEFAULT_CSS = """
    CodeBlockWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    CodeBlockWidget:focus {
        background: transparent;
    }
    """

    class Copied(Message):
        def __init__(self, code_block: "CodeBlockWidget", code: str) -> None:
            super().__init__()
            self.code_block = code_block
            self.code = code

        @property
        def control(self) -> "CodeBlockWidget":
            return self.code_block

    class ScrollChanged(Message):
        def __init__(self, code_block: "CodeBlockWidget", scroll_line: int) -> None:
            super().__init__()
            self.code_block = code_block
            self.scroll_line = scroll_line

        @property
        def control(self) -> "CodeBlockWidget":
            return self.code_block

    def __init__(
        self,
        code: str = "",
        language: Optional[str] = "generic",
        *,
        title: Optional[str] = None,
        line_numbers: bool = True,
        highlight_lines: Optional[Iterable[int]] = None,
        max_height: Optional[int] = None,
        scroll_line: int = 0,
        start_line: int = 1,
        tab_width: int = 4,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "No code",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(
            loading=loading,
            empty=empty,
            loading_text=loading_text,
            empty_text=empty_text,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self.code = "" if code is None else str(code)
        self.language = language or "generic"
        self.title = title
        self.line_numbers = bool(line_numbers)
        self.highlight_lines: Set[int] = {int(n) for n in (highlight_lines or ())}
        self.max_height = max(1, int(max_height)) if max_height is not None else None
        self._scroll_line = max(0, int(scroll_line))
        self.start_line = int(start_line)
        self.tab_width = max(1, int(tab_width))
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0
        self._token_lines_cache: Optional[List[List[Token]]] = None

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- token / scroll helpers -------------------------------------------
    def _token_lines(self) -> List[List[Token]]:
        if self._token_lines_cache is None:
            self._token_lines_cache = tokenize_lines(self.code, self.language)
        return self._token_lines_cache

    @property
    def total_lines(self) -> int:
        return len(self._token_lines())

    def _visible_rows(self) -> int:
        total = max(1, self.total_lines)
        if self.max_height is not None:
            return min(total, self.max_height)
        if self.size.height and self.size.height > 0:
            return max(1, int(self.size.height))
        return total

    @property
    def max_scroll(self) -> int:
        return max(0, self.total_lines - self._visible_rows())

    @property
    def scroll_line(self) -> int:
        return self._scroll_line

    @scroll_line.setter
    def scroll_line(self, line: int) -> None:
        self.set_scroll_line(line)

    def set_scroll_line(self, line: int, *, post_message: bool = True) -> None:
        new_value = max(0, min(self.max_scroll, int(line)))
        if new_value == self._scroll_line:
            return
        self._scroll_line = new_value
        self.refresh()
        if post_message:
            self.post_message(self.ScrollChanged(self, new_value))

    def scroll_by(self, delta: int) -> None:
        self.set_scroll_line(self._scroll_line + int(delta))

    # -- data API ----------------------------------------------------------
    def set_code(
        self,
        code: str,
        *,
        language: Optional[str] = None,
        title: Optional[str] = None,
    ) -> None:
        self.code = "" if code is None else str(code)
        if language is not None:
            self.language = language
        if title is not None:
            self.title = title
        self._token_lines_cache = None
        self._scroll_line = 0
        self.refresh(layout=True)

    def set_language(self, language: str) -> None:
        self.language = language
        self._token_lines_cache = None
        self.refresh(layout=True)

    def set_highlight_lines(self, lines: Optional[Iterable[int]]) -> None:
        self.highlight_lines = {int(n) for n in (lines or ())}
        self.refresh()

    def toggle_line_numbers(self) -> None:
        self.line_numbers = not self.line_numbers
        self.refresh(layout=True)

    def action_toggle_line_numbers(self) -> None:
        self.toggle_line_numbers()

    def copy_code(self) -> None:
        try:
            self.app.copy_to_clipboard(self.code)
        except Exception:
            pass
        self.post_message(self.Copied(self, self.code))

    def action_copy(self) -> None:
        self.copy_code()

    # -- events ------------------------------------------------------------
    def on_click(self, event: events.Click) -> None:
        if not self.disabled:
            self.focus()

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        if self.disabled:
            return
        self.scroll_by(3)
        event.stop()

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        if self.disabled:
            return
        self.scroll_by(-3)
        event.stop()

    def on_key(self, event: events.Key) -> None:
        if self.disabled or self.loading or self.empty:
            return
        key = event.key
        page = max(1, self._visible_rows() - 1)
        if key == "down":
            self.scroll_by(1)
        elif key == "up":
            self.scroll_by(-1)
        elif key == "pagedown":
            self.scroll_by(page)
        elif key == "pageup":
            self.scroll_by(-page)
        elif key in ("home", "ctrl+home"):
            self.set_scroll_line(0)
        elif key in ("end", "ctrl+end"):
            self.set_scroll_line(self.max_scroll)
        else:
            return
        event.stop()
        event.prevent_default()

    # -- render ------------------------------------------------------------
    def renderable(self) -> CodeBlock:
        return CodeBlock(
            self.code,
            self.language,
            title=self.title,
            line_numbers=self.line_numbers,
            highlight_lines=self.highlight_lines,
            max_height=self.max_height if self.max_height is not None else None,
            scroll_line=self._scroll_line,
            start_line=self.start_line,
            tab_width=self.tab_width,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
        )


__all__ = [
    "Token",
    "style_for_kind",
    "normalize_language",
    "tokenize_lines",
    "CodeBlock",
    "CodeBlockWidget",
]
