"""Cell-based drawing canvas with plain and Rich renderers.

Components draw into a :class:`Canvas` using semantic :class:`ShellStyle`
objects; the same canvas can be emitted as plain text (for fallback terminals,
tests, and snapshots) or as a Rich ``Text`` renderable without duplicating
layout logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Optional, Sequence

from .glyphs import ShellGlyphs, pad, text_width, truncate
from .models import Rect
from .theme import ShellStyle


@dataclass(frozen=True)
class Segment:
    """A run of text sharing one style."""

    text: str
    style: ShellStyle = field(default_factory=ShellStyle)


class StyledLine:
    """A sequence of styled segments rendered as a single row."""

    def __init__(self, segments: Optional[Iterable[Segment]] = None) -> None:
        self.segments: list[Segment] = list(segments or ())

    def append(self, text: str, style: Optional[ShellStyle] = None) -> "StyledLine":
        if text:
            self.segments.append(Segment(str(text), style or ShellStyle()))
        return self

    @property
    def plain(self) -> str:
        return "".join(seg.text for seg in self.segments)

    @property
    def width(self) -> int:
        return sum(text_width(seg.text) for seg in self.segments)

    def to_rich(self) -> Any:
        from rich.text import Text  # lazy import

        out = Text()
        for seg in self.segments:
            out.append(seg.text, style=_rich_style(seg.style))
        return out

    def __len__(self) -> int:
        return len(self.segments)


def _rich_style(style: ShellStyle) -> Any:
    from rich.style import Style  # lazy import

    return Style(
        color=style.fg or None,
        bgcolor=style.bg or None,
        bold=style.bold,
        dim=style.dim,
        underline=style.underline,
        reverse=style.reverse,
        italic=style.italic,
    )


class Canvas:
    """Fixed-size cell buffer using top-left coordinates."""

    def __init__(
        self,
        width: int,
        height: int,
        *,
        default_style: Optional[ShellStyle] = None,
        glyphs: Optional[ShellGlyphs] = None,
    ) -> None:
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.glyphs = glyphs or ShellGlyphs()
        self.default_style = default_style or ShellStyle()
        blank = (" ", self.default_style)
        self._cells: list[list[tuple[str, ShellStyle]]] = [
            [blank for _ in range(self.width)] for _ in range(self.height)
        ]

    @property
    def bounds(self) -> Rect:
        return Rect(0, 0, self.width, self.height)

    def _in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def _break_wide(self, x: int, y: int) -> None:
        if not self._in_bounds(x, y):
            return
        text, style = self._cells[y][x]
        if text == "" and x > 0:
            prev_text, _ = self._cells[y][x - 1]
            if prev_text:
                self._cells[y][x - 1] = (" ", style)
            self._cells[y][x] = (" ", style)
        elif text_width(text) == 2 and x + 1 < self.width:
            nxt, nstyle = self._cells[y][x + 1]
            if nxt == "":
                self._cells[y][x + 1] = (" ", nstyle)

    def set_cell(self, x: int, y: int, ch: str, style: Optional[ShellStyle] = None) -> None:
        if not self._in_bounds(x, y):
            return
        self._break_wide(x, y)
        if x + 1 < self.width:
            self._break_wide(x + 1, y)
        self._cells[y][x] = (ch, style or self.default_style)

    def fill(
        self,
        rect: Rect,
        ch: str = " ",
        style: Optional[ShellStyle] = None,
        *,
        clip: Optional[Rect] = None,
    ) -> None:
        bounds = self.bounds
        if clip is not None:
            bounds = bounds.intersect(clip)
        area = rect.intersect(bounds)
        if area.is_empty:
            return
        style = style or self.default_style
        symbol = ch[:1] if ch else " "
        for y in range(area.y, area.bottom):
            row = self._cells[y]
            for x in range(area.x, area.right):
                row[x] = (symbol, style)

    def fill_style(
        self,
        rect: Rect,
        style: ShellStyle,
        *,
        ch: str = " ",
        clip: Optional[Rect] = None,
    ) -> None:
        """Overlay a style without erasing existing glyphs (background tint)."""

        bounds = self.bounds if clip is None else self.bounds.intersect(clip)
        area = rect.intersect(bounds)
        for y in range(area.y, area.bottom):
            row = self._cells[y]
            for x in range(area.x, area.right):
                text, old = row[x]
                row[x] = (text, style)

    def put(
        self,
        x: int,
        y: int,
        text: Any,
        style: Optional[ShellStyle] = None,
        *,
        max_width: Optional[int] = None,
        align: str = "left",
    ) -> int:
        """Draw *text* starting at cell ``(x, y)``; returns cells consumed."""

        if y < 0 or y >= self.height:
            return 0
        raw = str(text)
        if max_width is None:
            available = self.width - x
        else:
            available = min(int(max_width), self.width - x)
        if available <= 0:
            return 0
        if align in ("right", "center"):
            raw = pad(raw, available, align=align)
        elif text_width(raw) > available:
            raw = truncate(raw, available, self.glyphs.ellipsis)
        style = style or self.default_style
        cursor = x
        used = 0
        for ch in raw:
            if cursor >= self.width or used >= available:
                break
            w = text_width(ch)
            if w == 0:
                continue
            if cursor < 0:
                cursor += w
                continue
            if w == 2 and cursor + 1 >= self.width:
                break
            self._break_wide(cursor, y)
            self._cells[y][cursor] = (ch, style)
            if w == 2:
                if cursor + 1 < self.width:
                    self._break_wide(cursor + 1, y)
                    self._cells[y][cursor + 1] = ("", style)
            used += w
            cursor += w
        return used

    def put_line(
        self,
        y: int,
        segments: Iterable[Segment | tuple[str, ShellStyle]],
        *,
        x: int = 0,
        max_width: Optional[int] = None,
        clip: Optional[Rect] = None,
    ) -> None:
        cursor = x
        limit = self.width if max_width is None else min(self.width, x + max_width)
        if clip is not None:
            limit = min(limit, clip.right)
            cursor = max(cursor, clip.x)
        for item in segments:
            if isinstance(item, Segment):
                text, style = item.text, item.style
            else:
                text, style = item
            remaining = limit - cursor
            if remaining <= 0:
                break
            used = self.put(cursor, y, text, style, max_width=remaining)
            cursor += used

    def hline(
        self,
        x: int,
        y: int,
        width: int,
        *,
        char: Optional[str] = None,
        style: Optional[ShellStyle] = None,
        left: str = "",
        right: str = "",
    ) -> None:
        if width <= 0:
            return
        symbol = char or self.glyphs.glyph("rule")
        line = left + symbol * max(0, width - text_width(left) - text_width(right)) + right
        self.put(x, y, line, style, max_width=width)

    def vline(
        self,
        x: int,
        y: int,
        height: int,
        *,
        char: Optional[str] = None,
        style: Optional[ShellStyle] = None,
    ) -> None:
        symbol = char or self.glyphs.glyph("pipe")
        for offset in range(max(0, height)):
            self.put(x, y + offset, symbol, style, max_width=1)

    def draw_box(
        self,
        rect: Rect,
        *,
        title: str = "",
        style: Optional[ShellStyle] = None,
        border_style: Optional[ShellStyle] = None,
        fill_style: Optional[ShellStyle] = None,
        clip: Optional[Rect] = None,
    ) -> None:
        """Draw a rounded (or ASCII) box with optional inset title."""

        area = rect.intersect(self.bounds)
        if clip is not None:
            area = area.intersect(clip)
        if area.is_empty:
            return
        box = self.glyphs.box
        fill = fill_style or style or self.default_style
        edge = border_style or style or self.default_style
        self.fill(area, " ", fill)
        if area.width == 1:
            for y in range(area.y, area.bottom):
                self.set_cell(area.x, y, box.v, edge)
            return
        if area.height == 1:
            self.put(area.x, area.y, box.h * area.width, edge)
            return
        # horizontal edges
        top_text = self.glyphs.top_border(area.width, title)
        self.put(area.x, area.y, top_text, edge, max_width=area.width)
        bottom_text = self.glyphs.bottom_border(area.width)
        self.put(area.x, area.bottom - 1, bottom_text, edge, max_width=area.width)
        for y in range(area.y + 1, area.bottom - 1):
            self.put(area.x, y, box.v, edge, max_width=1)
            self.put(area.right - 1, y, box.v, edge, max_width=1)

    def scrim(self, style: ShellStyle, *, clip: Optional[Rect] = None) -> None:
        """Dim an existing region by replacing its style (keeps glyphs)."""

        bounds = self.bounds if clip is None else self.bounds.intersect(clip)
        for y in range(bounds.y, bounds.bottom):
            row = self._cells[y]
            for x in range(bounds.x, bounds.right):
                text, old = row[x]
                row[x] = (
                    text,
                    ShellStyle(
                        fg=style.fg or old.fg,
                        bg=style.bg or old.bg,
                        dim=True,
                    ),
                )

    # -- output ------------------------------------------------------------

    def row_cells(self, y: int) -> list[tuple[str, ShellStyle]]:
        if 0 <= y < self.height:
            return list(self._cells[y])
        return []

    def row_plain(self, y: int) -> str:
        if not 0 <= y < self.height:
            return ""
        return "".join(text for text, _ in self._cells[y])

    def plain_lines(self) -> list[str]:
        return [self.row_plain(y) for y in range(self.height)]

    def to_plain(self) -> str:
        return "\n".join(self.plain_lines())

    def to_rich_lines(self) -> list[Any]:
        from rich.text import Text  # lazy import

        lines: list[Any] = []
        for y in range(self.height):
            line = Text()
            row = self._cells[y]
            index = 0
            while index < self.width:
                text, style = row[index]
                if text == "":
                    index += 1
                    continue
                # merge consecutive identical styles
                run = [text]
                j = index + 1
                while j < self.width:
                    nxt, nstyle = row[j]
                    if nxt == "":
                        j += 1
                        continue
                    if nstyle != style:
                        break
                    run.append(nxt)
                    j += 1
                line.append("".join(run), style=_rich_style(style))
                index = j
            lines.append(line)
        return lines

    def to_rich(self) -> Any:
        from rich.text import Text  # lazy import

        lines = self.to_rich_lines()
        combined = Text()
        for i, line in enumerate(lines):
            if i:
                combined.append("\n")
            combined.append_text(line)
        return combined

    def render(self, mode: str = "plain") -> Any:
        if mode == "rich":
            return self.to_rich()
        return self.to_plain()


def lines_to_canvas(
    lines: Sequence[str],
    width: int,
    height: int,
    *,
    style: Optional[ShellStyle] = None,
    glyphs: Optional[ShellGlyphs] = None,
) -> Canvas:
    canvas = Canvas(width, height, default_style=style, glyphs=glyphs)
    for y, line in enumerate(lines[:height]):
        canvas.put(0, y, line, style, max_width=width)
    return canvas


__all__ = ["Canvas", "Segment", "StyledLine", "lines_to_canvas"]
