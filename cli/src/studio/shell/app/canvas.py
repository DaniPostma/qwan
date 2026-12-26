"""Deterministic cell canvas with semantic style roles.

Cells store only semantic token names (never raw colours or ANSI escapes).
The plain renderer emits text; the Rich renderer resolves token names through
the design system's :func:`terminal_style` lazily so importing the shell never
requires Rich or Textual.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from studio.design.glyphs.unicode_width import cluster_width, split_clusters

DEFAULT_FG = "text"
DEFAULT_BG = "background"


@dataclass(frozen=True)
class CellStyle:
    """Semantic style role for one terminal cell."""

    fg: str = DEFAULT_FG
    bg: Optional[str] = None
    attrs: Tuple[str, ...] = ()

    def with_attrs(self, *attrs: str) -> "CellStyle":
        extra = tuple(a for a in attrs if a and a not in self.attrs)
        if not extra:
            return self
        return replace(self, attrs=self.attrs + extra)

    def with_fg(self, fg: str) -> "CellStyle":
        return replace(self, fg=fg)

    def with_bg(self, bg: Optional[str]) -> "CellStyle":
        return replace(self, bg=bg)


@dataclass
class Cell:
    ch: str = " "
    style: CellStyle = CellStyle()


def style(
    fg: str = DEFAULT_FG,
    bg: Optional[str] = None,
    attrs: Sequence[str] = (),
) -> CellStyle:
    return CellStyle(fg=fg, bg=bg, attrs=tuple(attrs))


class CellCanvas:
    """Fixed-size grid of :class:`Cell` objects."""

    def __init__(self, width: int, height: int, background: str = DEFAULT_BG) -> None:
        self.width = max(0, int(width))
        self.height = max(0, int(height))
        self.background = background
        base = style(DEFAULT_FG, background)
        self._rows: List[List[Cell]] = [
            [Cell(" ", base) for _ in range(self.width)]
            for _ in range(self.height)
        ]

    # -- geometry helpers -------------------------------------------------
    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def set_cell(
        self,
        x: int,
        y: int,
        ch: str,
        cell_style: Optional[CellStyle] = None,
        *,
        preserve: bool = False,
    ) -> None:
        if not self.in_bounds(x, y):
            return
        if ch == "" and not preserve:
            ch = " "
        self._rows[y][x] = Cell(ch, cell_style or style(DEFAULT_FG, self.background))

    def cell(self, x: int, y: int) -> Cell:
        if not self.in_bounds(x, y):
            return Cell(" ", style(DEFAULT_FG, self.background))
        return self._rows[y][x]

    def fill(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        ch: str = " ",
        cell_style: Optional[CellStyle] = None,
        *,
        preserve: bool = False,
    ) -> None:
        if not preserve and cell_style is None:
            cell_style = style(DEFAULT_FG, self.background)
        for row in range(max(0, y), min(self.height, y + max(0, height))):
            for col in range(max(0, x), min(self.width, x + max(0, width))):
                if preserve and ch == " " and cell_style is None:
                    continue
                self._rows[row][col] = Cell(ch, cell_style or self._rows[row][col].style)

    def style_rect(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        cell_style: CellStyle,
        *,
        only_spaces: bool = False,
    ) -> None:
        for row in range(max(0, y), min(self.height, y + max(0, height))):
            for col in range(max(0, x), min(self.width, x + max(0, width))):
                current = self._rows[row][col]
                if only_spaces and current.ch not in (" ", ""):
                    continue
                self._rows[row][col] = Cell(current.ch, cell_style)

    def put(
        self,
        x: int,
        y: int,
        text: Any,
        cell_style: Optional[CellStyle] = None,
        *,
        max_width: Optional[int] = None,
    ) -> int:
        """Write text at ``(x, y)`` clipped to the canvas/``max_width``."""

        if not self.in_bounds(x, y) or y < 0:
            return 0
        value = "" if text is None else str(text)
        if not value:
            return 0
        limit = self.width - max(0, x)
        if max_width is not None:
            limit = min(limit, max(0, int(max_width)))
        if limit <= 0:
            return 0
        cell_style = cell_style or style(DEFAULT_FG, self.background)
        cursor = x
        written = 0
        for cluster in split_clusters(value):
            if cluster in ("\n", "\r"):
                break
            width = cluster_width(cluster, 1)
            if width <= 0:
                continue
            if written + width > limit:
                break
            if cursor >= 0 and cursor < self.width:
                self._rows[y][cursor] = Cell(cluster, cell_style)
                if width == 2 and cursor + 1 < self.width:
                    self._rows[y][cursor + 1] = Cell("", cell_style)
            cursor += width
            written += width
        return written

    def put_right(
        self,
        right: int,
        y: int,
        text: Any,
        cell_style: Optional[CellStyle] = None,
        *,
        min_x: int = 0,
    ) -> int:
        value = "" if text is None else str(text)
        width = self.text_width(value)
        x = max(min_x, right - width)
        return self.put(x, y, value, cell_style, max_width=max(0, right - x))

    def put_centered(
        self,
        x: int,
        y: int,
        width: int,
        text: Any,
        cell_style: Optional[CellStyle] = None,
    ) -> int:
        value = "" if text is None else str(text)
        text_w = self.text_width(value)
        start = x + max(0, (width - text_w) // 2)
        return self.put(start, y, value, cell_style, max_width=max(0, width - (start - x)))

    def hline(
        self,
        x: int,
        y: int,
        width: int,
        ch: str = "-",
        cell_style: Optional[CellStyle] = None,
    ) -> None:
        for col in range(max(0, x), min(self.width, x + max(0, width))):
            if 0 <= y < self.height:
                self._rows[y][col] = Cell(ch, cell_style or style(DEFAULT_FG, self.background))

    def vline(
        self,
        x: int,
        y: int,
        height: int,
        ch: str = "|",
        cell_style: Optional[CellStyle] = None,
    ) -> None:
        for row in range(max(0, y), min(self.height, y + max(0, height))):
            if 0 <= x < self.width:
                self._rows[row][x] = Cell(ch, cell_style or style(DEFAULT_FG, self.background))

    def box(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        glyphs: Any,
        cell_style: Optional[CellStyle] = None,
        *,
        fill_style: Optional[CellStyle] = None,
        title: str = "",
        title_style: Optional[CellStyle] = None,
        title_align: str = "left",
    ) -> None:
        """Draw a bordered box using the glyph set's rounded box style."""

        if width <= 0 or height <= 0:
            return
        cell_style = cell_style or style("border", self.background)
        if width == 1 or height == 1:
            self.fill(
                x,
                y,
                width,
                height,
                glyphs.glyph("rule_light", "-"),
                fill_style or cell_style,
            )
            return
        chars = glyphs.box_chars("rounded")
        if fill_style is not None:
            self.fill(x + 1, y + 1, width - 2, height - 2, " ", fill_style)
        self.put(x, y, chars.tl, cell_style)
        self.put(x + width - 1, y, chars.tr, cell_style)
        self.put(x, y + height - 1, chars.bl, cell_style)
        self.put(x + width - 1, y + height - 1, chars.br, cell_style)
        for col in range(x + 1, x + width - 1):
            self.put(col, y, chars.h, cell_style)
            self.put(col, y + height - 1, chars.h, cell_style)
        for row in range(y + 1, y + height - 1):
            self.put(x, row, chars.v, cell_style)
            self.put(x + width - 1, row, chars.v, cell_style)
        if title and width >= 6:
            label = " " + str(title).strip() + " "
            fitted = self.truncate(label, max(0, width - 4), glyphs)
            if fitted:
                if title_align == "center" and width >= self.text_width(fitted) + 4:
                    start = x + max(2, (width - self.text_width(fitted)) // 2)
                else:
                    start = x + 2
                self.put(
                    start,
                    y,
                    fitted,
                    title_style or cell_style,
                    max_width=max(0, x + width - 2 - start),
                )

    # -- text helpers -----------------------------------------------------
    @staticmethod
    def text_width(text: Any) -> int:
        return sum(cluster_width(item, 1) for item in split_clusters(str(text or "")))

    def truncate(self, text: Any, width: int, glyphs: Any = None) -> str:
        value = "" if text is None else str(text)
        if width <= 0:
            return ""
        if glyphs is not None:
            return glyphs.truncate(value, width)
        if self.text_width(value) <= width:
            return value
        ellipsis = "..." if width >= 3 else ""
        budget = max(0, width - self.text_width(ellipsis))
        out: List[str] = []
        used = 0
        for cluster in split_clusters(value):
            cluster_w = cluster_width(cluster, 1)
            if used + cluster_w > budget:
                break
            out.append(cluster)
            used += cluster_w
        return "".join(out) + ellipsis

    def pad(self, text: Any, width: int, glyphs: Any = None, align: str = "left") -> str:
        value = self.truncate(text, width, glyphs)
        missing = max(0, width - self.text_width(value))
        if align == "right":
            return (" " * missing) + value
        if align == "center":
            left = missing // 2
            return (" " * left) + value + (" " * (missing - left))
        return value + (" " * missing)

    def wrap(self, text: Any, width: int, glyphs: Any = None) -> List[str]:
        """Greedy cell-width word wrap; never returns an empty list."""

        value = "" if text is None else str(text)
        if width <= 0:
            return []
        lines: List[str] = []
        for paragraph in value.split("\n"):
            words = paragraph.split()
            if not words:
                lines.append("")
                continue
            current = ""
            for word in words:
                candidate = word if not current else current + " " + word
                if self.text_width(candidate) <= width:
                    current = candidate
                    continue
                if current:
                    lines.append(current)
                if self.text_width(word) <= width:
                    current = word
                else:
                    piece = ""
                    for cluster in split_clusters(word):
                        if self.text_width(piece + cluster) > width:
                            if piece:
                                lines.append(piece)
                            piece = cluster
                        else:
                            piece += cluster
                    current = piece
            if current:
                lines.append(current)
        return lines or [""]

    # -- output -----------------------------------------------------------
    def to_plain(self) -> str:
        lines: List[str] = []
        for row in self._rows:
            lines.append("".join(cell.ch if cell.ch != "" else "" for cell in row))
        return "\n".join(lines)

    def to_rich(self, theme: Any = None, tier: Any = None) -> Any:
        """Build a :class:`rich.text.Text` renderable (lazy Rich import)."""

        from rich.text import Text  # lazy optional dependency

        theme_name = getattr(theme, "name", theme) or "dark"
        effective_tier = tier if tier is not None else getattr(theme, "effective_tier", "truecolor")
        cache: Dict[CellStyle, str] = {}

        def rich_style(cell_style: CellStyle) -> str:
            cached = cache.get(cell_style)
            if cached is not None:
                return cached
            from studio.design.tokens.export import terminal_style

            resolved = terminal_style(
                cell_style.fg,
                theme_name,
                effective_tier,
                background=cell_style.bg,
                attrs=cell_style.attrs,
            ).rich_style()
            cache[cell_style] = resolved
            return resolved

        out = Text()
        for row_index, row in enumerate(self._rows):
            start = 0
            while start < len(row):
                current_style = row[start].style
                end = start + 1
                while end < len(row) and row[end].style == current_style:
                    end += 1
                chunk = "".join(cell.ch for cell in row[start:end])
                if chunk:
                    out.append(chunk, style=rich_style(current_style))
                start = end
            if row_index < len(self._rows) - 1:
                out.append("\n")
        return out

    def to_roles(self) -> List[List[Dict[str, Any]]]:
        """Serializable semantic snapshot for fixtures and gates."""

        return [
            [
                {
                    "ch": cell.ch,
                    "fg": cell.style.fg,
                    "bg": cell.style.bg,
                    "attrs": list(cell.style.attrs),
                }
                for cell in row
            ]
            for row in self._rows
        ]


__all__ = [
    "Cell",
    "CellCanvas",
    "CellStyle",
    "DEFAULT_BG",
    "DEFAULT_FG",
    "style",
]
