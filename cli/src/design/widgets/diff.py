"""Unified and side-by-side diff viewer (Rich renderable + Textual widget)."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from rich.console import Console, ConsoleOptions, Group
from rich.text import Text
from textual import events
from textual.message import Message

from .base import AnimatedWidget
from .theme import glyph, spinner_spec, text_width, tint, token, truncate

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


@dataclass
class DiffLine:
    """One line inside a diff hunk."""

    kind: str  # "context" | "add" | "remove" | "meta"
    old_lineno: Optional[int]
    new_lineno: Optional[int]
    text: str
    changed_ranges: List[Tuple[int, int]] = field(default_factory=list)

    @property
    def old_no(self) -> Optional[int]:
        return self.old_lineno

    @property
    def new_no(self) -> Optional[int]:
        return self.new_lineno

    @property
    def content(self) -> str:
        return self.text


@dataclass
class DiffHunk:
    """A unified diff hunk and its lines."""

    old_start: int
    old_count: int
    new_start: int
    new_count: int
    header: str
    lines: List[DiffLine] = field(default_factory=list)

    def __rich_repr__(self):
        yield "old_start", self.old_start
        yield "new_start", self.new_start
        yield "lines", len(self.lines), 0


def intraline_ranges(old: str, new: str) -> Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]:
    """Return changed character ranges for paired old/new line strings."""
    old_ranges: List[Tuple[int, int]] = []
    new_ranges: List[Tuple[int, int]] = []
    if not old and not new:
        return old_ranges, new_ranges
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i2 > i1:
            old_ranges.append((i1, i2))
        if j2 > j1:
            new_ranges.append((j1, j2))

    def merge(ranges: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
        if len(ranges) <= 1:
            return ranges
        merged = [ranges[0]]
        for start, end in ranges[1:]:
            prev_start, prev_end = merged[-1]
            if start <= prev_end:
                merged[-1] = (prev_start, max(prev_end, end))
            else:
                merged.append((start, end))
        return merged

    return merge(old_ranges), merge(new_ranges)


def annotate_intraline(hunks: Sequence[DiffHunk]) -> None:
    """Populate ``changed_ranges`` for paired remove/add lines in hunks."""
    for hunk in hunks:
        lines = hunk.lines
        i = 0
        while i < len(lines):
            if lines[i].kind == "remove":
                removes: List[DiffLine] = []
                while i < len(lines) and lines[i].kind == "remove":
                    removes.append(lines[i])
                    i += 1
                adds: List[DiffLine] = []
                while i < len(lines) and lines[i].kind == "add":
                    adds.append(lines[i])
                    i += 1
                for old_line, new_line in zip(removes, adds):
                    old_ranges, new_ranges = intraline_ranges(old_line.text, new_line.text)
                    old_line.changed_ranges = old_ranges
                    new_line.changed_ranges = new_ranges
            elif lines[i].kind == "add":
                # Unpaired additions stay fully highlighted.
                i += 1
            else:
                i += 1


def parse_unified_diff(diff_text: str, *, annotate: bool = True) -> List[DiffHunk]:
    """Parse unified diff text into :class:`DiffHunk` objects."""
    hunks: List[DiffHunk] = []
    current: Optional[DiffHunk] = None
    old_no = 0
    new_no = 0
    for raw in (diff_text or "").splitlines():
        raw = raw.rstrip("\r")
        match = _HUNK_RE.match(raw)
        if match:
            old_start = int(match.group(1))
            old_count = int(match.group(2)) if match.group(2) is not None else 1
            new_start = int(match.group(3))
            new_count = int(match.group(4)) if match.group(4) is not None else 1
            current = DiffHunk(old_start, old_count, new_start, new_count, raw, [])
            hunks.append(current)
            old_no = old_start
            new_no = new_start
            continue
        if current is None:
            continue
        if raw.startswith("\\"):
            current.lines.append(DiffLine("meta", None, None, raw))
            continue
        if raw.startswith("+"):
            current.lines.append(DiffLine("add", None, new_no, raw[1:]))
            new_no += 1
        elif raw.startswith("-"):
            current.lines.append(DiffLine("remove", old_no, None, raw[1:]))
            old_no += 1
        elif raw.startswith(" "):
            current.lines.append(DiffLine("context", old_no, new_no, raw[1:]))
            old_no += 1
            new_no += 1
        elif raw == "":
            # Tolerate stripped empty context lines from external tools.
            current.lines.append(DiffLine("context", old_no, new_no, ""))
            old_no += 1
            new_no += 1
    if annotate:
        annotate_intraline(hunks)
    return hunks


def _to_lines(value: Union[str, Sequence[str], None]) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return value.splitlines()
    return [str(line) for line in value]


def make_unified_diff(
    old_text: Union[str, Sequence[str]],
    new_text: Union[str, Sequence[str]],
    *,
    fromfile: str = "a",
    tofile: str = "b",
    context: int = 3,
) -> str:
    """Create unified diff text using :func:`difflib.unified_diff`."""
    old_lines = _to_lines(old_text)
    new_lines = _to_lines(new_text)
    diff = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=fromfile,
        tofile=tofile,
        n=max(0, int(context)),
        lineterm="",
    )
    return "\n".join(diff)


def build_diff(
    old_text: Union[str, Sequence[str]],
    new_text: Union[str, Sequence[str]],
    *,
    fromfile: str = "a",
    tofile: str = "b",
    context: int = 3,
    annotate: bool = True,
) -> List[DiffHunk]:
    """Build parsed diff hunks directly from two texts."""
    text = make_unified_diff(old_text, new_text, fromfile=fromfile, tofile=tofile, context=context)
    return parse_unified_diff(text, annotate=annotate)


def _kind_bg(kind: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return ``(base_fg, base_bg, intra_bg)`` for a diff line kind."""
    text_color = token("text")
    if kind == "add":
        bg = tint(token("surface"), 0.05)
        bg = tint(token("success"), -0.78)
        intra = tint(token("success"), -0.60)
        return text_color, bg, intra
    if kind == "remove":
        bg = tint(token("error"), -0.78)
        intra = tint(token("error"), -0.60)
        return text_color, bg, intra
    return text_color, None, None


def _append_segments(
    line: Text,
    text: str,
    ranges: Sequence[Tuple[int, int]],
    base_style: str,
    intra_style: Optional[str],
) -> None:
    if not ranges or intra_style is None:
        if text:
            line.append(text, style=base_style)
        return
    cursor = 0
    length = len(text)
    for start, end in sorted(ranges):
        start = max(0, min(length, int(start)))
        end = max(start, min(length, int(end)))
        if start > cursor:
            line.append(text[cursor:start], style=base_style)
        if end > start:
            line.append(text[start:end], style=intra_style)
        cursor = end
    if cursor < length:
        line.append(text[cursor:], style=base_style)


def _pad_line(line: Text, width: int, style: Optional[str] = None) -> None:
    current = text_width(line.plain)
    if current < width:
        line.append(" " * (width - current), style=style or "")
    line.truncate(width, overflow="ellipsis")


def _unified_specs(
    hunks: Sequence[DiffHunk],
    *,
    show_hunk_headers: bool,
    file_header: Optional[Tuple[str, str]],
) -> List[Tuple[str, Any]]:
    specs: List[Tuple[str, Any]] = []
    if file_header is not None:
        specs.append(("file", file_header))
    for hunk in hunks:
        if show_hunk_headers:
            specs.append(("hunk", hunk))
        for line in hunk.lines:
            if line.kind == "meta":
                specs.append(("meta", line))
            else:
                specs.append(("line", line))
    return specs


def _split_specs(
    hunks: Sequence[DiffHunk],
    *,
    show_hunk_headers: bool,
    file_header: Optional[Tuple[str, str]],
) -> List[Tuple[str, Any]]:
    specs: List[Tuple[str, Any]] = []
    if file_header is not None:
        specs.append(("file", file_header))
    for hunk in hunks:
        if show_hunk_headers:
            specs.append(("hunk", hunk))
        lines = hunk.lines
        i = 0
        while i < len(lines):
            line = lines[i]
            if line.kind == "meta":
                specs.append(("meta", line))
                i += 1
            elif line.kind == "context":
                specs.append(("pair", (line, line)))
                i += 1
            elif line.kind == "remove":
                removes: List[DiffLine] = []
                while i < len(lines) and lines[i].kind == "remove":
                    removes.append(lines[i])
                    i += 1
                adds: List[DiffLine] = []
                while i < len(lines) and lines[i].kind == "add":
                    adds.append(lines[i])
                    i += 1
                for index in range(max(len(removes), len(adds))):
                    left = removes[index] if index < len(removes) else None
                    right = adds[index] if index < len(adds) else None
                    specs.append(("pair", (left, right)))
            elif line.kind == "add":
                adds = []
                while i < len(lines) and lines[i].kind == "add":
                    adds.append(lines[i])
                    i += 1
                for added in adds:
                    specs.append(("pair", (None, added)))
            else:
                specs.append(("pair", (None, line)))
                i += 1
    return specs


def _number_widths(hunks: Sequence[DiffHunk]) -> Tuple[int, int]:
    old_max = 1
    new_max = 1
    for hunk in hunks:
        for line in hunk.lines:
            if line.old_lineno is not None:
                old_max = max(old_max, line.old_lineno)
            if line.new_lineno is not None:
                new_max = max(new_max, line.new_lineno)
    return len(str(old_max)), len(str(new_max))


class Diff:
    """Pure Rich diff renderer supporting unified and side-by-side layouts."""

    def __init__(
        self,
        old_text: Union[str, Sequence[str], None] = None,
        new_text: Union[str, Sequence[str], None] = None,
        *,
        hunks: Optional[Sequence[DiffHunk]] = None,
        diff_text: Optional[str] = None,
        mode: str = "unified",
        show_line_numbers: bool = True,
        show_hunk_headers: bool = True,
        show_file_header: bool = True,
        old_label: Optional[str] = None,
        new_label: Optional[str] = None,
        context: int = 3,
        max_height: Optional[int] = None,
        scroll_line: int = 0,
        tab_width: int = 4,
        width: Optional[int] = None,
        empty: bool = False,
        loading: bool = False,
        empty_text: str = "No differences",
        loading_text: str = "Loading diff…",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        focused: bool = False,
    ) -> None:
        if hunks is not None:
            self.hunks: List[DiffHunk] = list(hunks)
        elif diff_text is not None:
            self.hunks = parse_unified_diff(diff_text)
        elif old_text is not None or new_text is not None:
            self.hunks = build_diff(
                old_text if old_text is not None else "",
                new_text if new_text is not None else "",
                fromfile=old_label or "a",
                tofile=new_label or "b",
                context=context,
            )
        else:
            self.hunks = []
        annotate_intraline(self.hunks)
        self.mode = self._normalize_mode(mode)
        self.show_line_numbers = bool(show_line_numbers)
        self.show_hunk_headers = bool(show_hunk_headers)
        self.old_label = old_label
        self.new_label = new_label
        self.show_file_header = bool(show_file_header) and (old_label is not None or new_label is not None)
        self.old_text = old_text
        self.new_text = new_text
        self.max_height = max(1, int(max_height)) if max_height is not None else None
        self.scroll_line = max(0, int(scroll_line))
        self.tab_width = max(1, int(tab_width))
        self.width = width
        self.empty = bool(empty)
        self.loading = bool(loading)
        self.empty_text = empty_text
        self.loading_text = loading_text
        self.loading_frame = loading_frame
        self.disabled = bool(disabled)
        self.focused = bool(focused)

    @staticmethod
    def _normalize_mode(mode: str) -> str:
        key = (mode or "unified").strip().lower().replace("_", "-")
        if key in ("split", "side", "side-by-side", "sidebyside", "sbs"):
            return "split"
        return "unified"

    def _file_header(self) -> Optional[Tuple[str, str]]:
        if not self.show_file_header:
            return None
        return (self.old_label or "old", self.new_label or "new")

    def _specs(self, mode: Optional[str] = None) -> List[Tuple[str, Any]]:
        current = self._normalize_mode(mode or self.mode)
        header = self._file_header()
        if current == "split":
            return _split_specs(self.hunks, show_hunk_headers=self.show_hunk_headers, file_header=header)
        return _unified_specs(self.hunks, show_hunk_headers=self.show_hunk_headers, file_header=header)

    def row_count(self, *, mode: Optional[str] = None) -> int:
        return len(self._specs(mode))

    # -- rendering ---------------------------------------------------------
    def _render_file_row(self, width: int, old_label: str, new_label: str, *, split: bool) -> Text:
        if split:
            sep = " │ "
            col = max(1, (width - text_width(sep)) // 2)
            left = Text(truncate(old_label, col), style=f"bold {token('text')}")
            right = Text(truncate(new_label, col), style=f"bold {token('text')}")
            line = Text()
            line.append_text(left)
            line.append(sep, style=token("muted"))
            line.append_text(right)
            return line
        line = Text(f"{old_label} → {new_label}", style=f"bold {token('text')}")
        line.truncate(width, overflow="ellipsis")
        return line

    def _render_hunk_row(self, width: int, hunk: DiffHunk) -> Text:
        line = Text(str(hunk.header), style=f"bold {token('info')}")
        line.truncate(width, overflow="ellipsis")
        return line

    def _render_meta_row(self, width: int, diff_line: DiffLine) -> Text:
        line = Text(str(diff_line.text), style=f"italic {token('muted')}")
        line.truncate(width, overflow="ellipsis")
        return line

    def _render_unified_line(
        self, width: int, diff_line: DiffLine, old_w: int, new_w: int
    ) -> Text:
        kind = diff_line.kind
        fg, bg, intra_bg = _kind_bg(kind)
        base_style = fg or token("text")
        if bg:
            base_style = f"{base_style} on {bg}"
        intra_style = f"bold {fg or token('text')} on {intra_bg}" if intra_bg else None
        if self.disabled:
            base_style = f"{token('muted')} dim"
            intra_style = None

        line = Text()
        num_style = token("muted") if not self.disabled else base_style
        if bg and not self.disabled:
            num_style = f"{token('muted')} on {bg}"

        if self.show_line_numbers:
            if kind == "add":
                old_field = " " * old_w
                new_field = f"{diff_line.new_lineno:>{new_w}}" if diff_line.new_lineno is not None else " " * new_w
            elif kind == "remove":
                old_field = f"{diff_line.old_lineno:>{old_w}}" if diff_line.old_lineno is not None else " " * old_w
                new_field = " " * new_w
            else:
                old_field = f"{diff_line.old_lineno:>{old_w}}" if diff_line.old_lineno is not None else " " * old_w
                new_field = f"{diff_line.new_lineno:>{new_w}}" if diff_line.new_lineno is not None else " " * new_w
            line.append(old_field, style=num_style)
            line.append(" ", style=num_style)
            line.append(new_field, style=num_style)
            line.append(" ", style=num_style)

        if kind == "add":
            marker, marker_style = "+", f"bold {token('success')}" + (f" on {bg}" if bg and not self.disabled else "")
        elif kind == "remove":
            marker, marker_style = "-", f"bold {token('error')}" + (f" on {bg}" if bg and not self.disabled else "")
        else:
            marker, marker_style = " ", base_style
        if self.disabled:
            marker_style = base_style
        line.append(marker, style=marker_style)
        line.append(" ", style=base_style)

        content = diff_line.text.replace("\t", " " * self.tab_width)
        _append_segments(line, content, diff_line.changed_ranges, base_style, intra_style)
        _pad_line(line, width, base_style if bg and not self.disabled else None)
        return line

    def _render_cell(
        self,
        width: int,
        diff_line: Optional[DiffLine],
        *,
        side: str,
        num_width: int,
    ) -> Text:
        cell = Text()
        if width <= 0:
            return cell
        if diff_line is None:
            return Text(" " * width)
        kind = diff_line.kind
        if kind == "context":
            fg, bg, intra_bg = _kind_bg("context")
        elif side == "left":
            fg, bg, intra_bg = _kind_bg("remove")
        else:
            fg, bg, intra_bg = _kind_bg("add")
        base_style = fg or token("text")
        if bg:
            base_style = f"{base_style} on {bg}"
        intra_style = f"bold {fg or token('text')} on {intra_bg}" if intra_bg else None
        if self.disabled:
            base_style = f"{token('muted')} dim"
            intra_style = None
        num_style = f"{token('muted')} on {bg}" if bg and not self.disabled else (token("muted") if not self.disabled else base_style)
        if self.show_line_numbers:
            number = diff_line.old_lineno if side == "left" else diff_line.new_lineno
            field = f"{number:>{num_width}}" if number is not None else " " * num_width
            cell.append(field, style=num_style)
            cell.append(" ", style=num_style)
            if kind == "remove" and side == "left":
                marker, marker_style = "-", f"bold {token('error')} on {bg}" if bg and not self.disabled else base_style
            elif kind == "add" and side == "right":
                marker, marker_style = "+", f"bold {token('success')} on {bg}" if bg and not self.disabled else base_style
            else:
                marker, marker_style = " ", base_style
            if self.disabled:
                marker_style = base_style
            cell.append(marker, style=marker_style)
            cell.append(" ", style=base_style)
        content = diff_line.text.replace("\t", " " * self.tab_width)
        _append_segments(cell, content, diff_line.changed_ranges, base_style, intra_style)
        _pad_line(cell, width, base_style if bg and not self.disabled else None)
        return cell

    def _render_pair(
        self,
        width: int,
        left: Optional[DiffLine],
        right: Optional[DiffLine],
        *,
        old_w: int,
        new_w: int,
    ) -> Text:
        sep = " │ "
        sep_width = text_width(sep)
        col_width = max(1, (width - sep_width) // 2)
        left_cell = self._render_cell(col_width, left, side="left", num_width=old_w)
        right_cell = self._render_cell(col_width, right, side="right", num_width=new_w)
        line = Text()
        line.append_text(left_cell)
        line.append(sep, style=token("muted"))
        line.append_text(right_cell)
        line.truncate(width, overflow="ellipsis")
        return line

    def render_lines(self, width: int, *, mode: Optional[str] = None) -> List[Text]:
        total_width = max(1, int(self.width or width))
        result: List[Text] = []
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            line = Text(f"{frame} {self.loading_text}", style=token("primary"))
            line.truncate(total_width, overflow="ellipsis")
            return [line]
        if self.empty or not self.hunks:
            line = Text(self.empty_text if self.empty or not self.hunks else self.empty_text, style=token("muted"))
            line.truncate(total_width, overflow="ellipsis")
            return [line]

        current_mode = self._normalize_mode(mode or self.mode)
        specs = self._specs(current_mode)
        old_w, new_w = _number_widths(self.hunks)
        start = max(0, min(len(specs), self.scroll_line))
        end = len(specs) if self.max_height is None else min(len(specs), start + self.max_height)
        for kind, payload in specs[start:end]:
            if kind == "file":
                result.append(self._render_file_row(total_width, payload[0], payload[1], split=(current_mode == "split")))
            elif kind == "hunk":
                result.append(self._render_hunk_row(total_width, payload))
            elif kind == "meta":
                result.append(self._render_meta_row(total_width, payload))
            elif kind == "line":
                result.append(self._render_unified_line(total_width, payload, old_w, new_w))
            elif kind == "pair":
                left, right = payload
                result.append(self._render_pair(total_width, left, right, old_w=old_w, new_w=new_w))
        return result

    def lines(self, width: int) -> List[Text]:
        return self.render_lines(width)

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        yield Group(*self.render_lines(options.max_width))

    def __rich_repr__(self):
        yield "mode", self.mode, "unified"
        yield "hunks", len(self.hunks), 0


class DiffWidget(AnimatedWidget):
    """Focusable, scrollable diff widget with unified/split toggle."""

    can_focus = True
    BINDINGS = [
        ("t", "toggle_mode", "Toggle split view"),
    ]

    DEFAULT_CSS = """
    DiffWidget {
        width: 100%;
        height: auto;
        color: $text;
        background: transparent;
    }
    DiffWidget:focus {
        background: transparent;
    }
    """

    class ModeChanged(Message):
        def __init__(self, diff_widget: "DiffWidget", mode: str) -> None:
            super().__init__()
            self.diff_widget = diff_widget
            self.mode = mode

        @property
        def control(self) -> "DiffWidget":
            return self.diff_widget

    class ScrollChanged(Message):
        def __init__(self, diff_widget: "DiffWidget", scroll_line: int) -> None:
            super().__init__()
            self.diff_widget = diff_widget
            self.scroll_line = scroll_line

        @property
        def control(self) -> "DiffWidget":
            return self.diff_widget

    def __init__(
        self,
        old_text: Union[str, Sequence[str], None] = None,
        new_text: Union[str, Sequence[str], None] = None,
        *,
        hunks: Optional[Sequence[DiffHunk]] = None,
        diff_text: Optional[str] = None,
        mode: str = "unified",
        show_line_numbers: bool = True,
        show_hunk_headers: bool = True,
        show_file_header: bool = True,
        old_label: Optional[str] = None,
        new_label: Optional[str] = None,
        context: int = 3,
        max_height: Optional[int] = None,
        scroll_line: int = 0,
        tab_width: int = 4,
        loading: bool = False,
        empty: bool = False,
        empty_text: str = "No differences",
        loading_text: str = "Loading diff…",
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
        self._old_text = old_text
        self._new_text = new_text
        if hunks is not None:
            self.hunks = list(hunks)
        elif diff_text is not None:
            self.hunks = parse_unified_diff(diff_text)
        else:
            self.hunks = build_diff(
                old_text if old_text is not None else "",
                new_text if new_text is not None else "",
            )
        annotate_intraline(self.hunks)
        self.mode = Diff._normalize_mode(mode)
        self.show_line_numbers = bool(show_line_numbers)
        self.show_hunk_headers = bool(show_hunk_headers)
        self.show_file_header = bool(show_file_header)
        self.old_label = old_label
        self.new_label = new_label
        self.context = max(0, int(context))
        self.max_height = max(1, int(max_height)) if max_height is not None else None
        self._scroll_line = max(0, int(scroll_line))
        self.tab_width = max(1, int(tab_width))
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    # -- animation ---------------------------------------------------------
    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- API ---------------------------------------------------------------
    def _make_renderable(self) -> Diff:
        return Diff(
            hunks=self.hunks,
            mode=self.mode,
            show_line_numbers=self.show_line_numbers,
            show_hunk_headers=self.show_hunk_headers,
            show_file_header=self.show_file_header,
            old_label=self.old_label,
            new_label=self.new_label,
            max_height=self.max_height,
            scroll_line=self._scroll_line,
            tab_width=self.tab_width,
            loading=bool(self.loading),
            empty=bool(self.empty),
            empty_text=self.empty_text,
            loading_text=self.loading_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
        )

    def _row_count(self) -> int:
        return self._make_renderable().row_count(mode=self.mode)

    def _visible_rows(self) -> int:
        if self.max_height is not None:
            return self.max_height
        if self.size.height and self.size.height > 0:
            return max(1, int(self.size.height))
        total = self._row_count()
        return max(1, total)

    @property
    def max_scroll(self) -> int:
        if len(self.hunks) == 0 or self.loading or self.empty:
            return 0
        return max(0, self._row_count() - self._visible_rows())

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

    def set_text(
        self,
        old_text: Union[str, Sequence[str]],
        new_text: Union[str, Sequence[str]],
        *,
        old_label: Optional[str] = None,
        new_label: Optional[str] = None,
        context: Optional[int] = None,
    ) -> None:
        self._old_text = old_text
        self._new_text = new_text
        if old_label is not None:
            self.old_label = old_label
        if new_label is not None:
            self.new_label = new_label
        if context is not None:
            self.context = max(0, int(context))
        self.hunks = build_diff(
            old_text,
            new_text,
            fromfile=self.old_label or "a",
            tofile=self.new_label or "b",
            context=self.context,
        )
        self._scroll_line = 0
        self.refresh(layout=True)

    def set_diff(self, diff_text: str) -> None:
        self.hunks = parse_unified_diff(diff_text)
        self._scroll_line = 0
        self.refresh(layout=True)

    def set_hunks(self, hunks: Sequence[DiffHunk]) -> None:
        self.hunks = list(hunks)
        annotate_intraline(self.hunks)
        self._scroll_line = 0
        self.refresh(layout=True)

    def set_mode(self, mode: str, *, post_message: bool = True) -> None:
        new_mode = Diff._normalize_mode(mode)
        if new_mode == self.mode:
            return
        self.mode = new_mode
        self._scroll_line = 0
        self.refresh(layout=True)
        if post_message:
            self.post_message(self.ModeChanged(self, self.mode))

    def toggle_mode(self) -> None:
        self.set_mode("split" if self.mode == "unified" else "unified")

    def action_toggle_mode(self) -> None:
        self.toggle_mode()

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
    def renderable(self) -> Diff:
        return self._make_renderable()


__all__ = [
    "DiffLine",
    "DiffHunk",
    "intraline_ranges",
    "annotate_intraline",
    "parse_unified_diff",
    "make_unified_diff",
    "build_diff",
    "Diff",
    "DiffWidget",
]
